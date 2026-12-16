"""Registration-only handback and read-only availability use current execution authority."""

import asyncio

import pytest
from a13n_harness.capabilities.browser import BrowserHumanControl
from a13n_service.infra import outbox
from a13n_service.infra.db import short_session, transaction
from a13n_service.infra.errors import ServiceError
from a13n_service.runs.attempts import AttemptControl
from a13n_service.runs.browsers import admission, execution
from a13n_service.runs.browsers.context import BrowserContextCapability
from a13n_service.runs.browsers.delivery import handbacks
from a13n_service.runs.browsers.tables import (
    BrowserBlockedRow,
    BrowserOperationRow,
    BrowserRow,
)
from a13n_service.runs.claim import claim
from a13n_service.runs.execute import execute
from sqlalchemy import func, select

from .test_browsers import bound_run, command, setup
from .test_browsers import invocation as invocation

pytestmark = pytest.mark.anyio


async def test_context_and_registration_never_prepare_or_admit_page_work(service, runs_kit, scripted_model):
    supplier, browser = await setup(service, runs_kit)
    lease, binding = await bound_run(service, runs_kit, scripted_model, browser)
    context = BrowserContextCapability(service.runtime, lease, (binding,))
    assert "browser_notify_on_handback" in context.get_toolset().tools
    for _ in range(2):
        assert await admission.availability(service.runtime, lease, binding) == "not_ready"
        assert (await context.notify_on_handback())["status"] == "not_ready"
    async with short_session(service.runtime.storage) as session:
        row = await session.get_one(BrowserRow, browser["id"])
        assert row.status == "reserved"
        assert row.observation_epoch == 0
        assert await session.scalar(select(func.count()).select_from(BrowserBlockedRow)) == 0
        assert await session.scalar(select(func.count()).select_from(BrowserOperationRow)) == 0
    assert not supplier.grants


@pytest.mark.parametrize("phase", ["draining", "human"])
async def test_explicit_registration_coalesces_with_blocked_calls(service, runs_kit, scripted_model, phase):
    _, browser = await setup(service, runs_kit)
    lease, binding = await bound_run(service, runs_kit, scripted_model, browser)
    await command(service, runs_kit, browser["id"], "takeover", thread_id=lease.thread_id)
    async with transaction(service.runtime.storage) as session:
        row = await session.get_one(BrowserRow, browser["id"])
        row.control = phase
        epoch, used = row.observation_epoch, row.last_used_at
    context = BrowserContextCapability(service.runtime, lease, (binding,))
    assert await admission.availability(service.runtime, lease, binding) == "takeover"
    async with short_session(service.runtime.storage) as session:
        assert await session.scalar(select(func.count()).select_from(BrowserBlockedRow)) == 0
    for _ in range(2):
        assert (await context.notify_on_handback())["status"] == "registered"
    with pytest.raises(BrowserHumanControl):
        await admission.admit(service.runtime, lease, binding)
    async with transaction(service.runtime.storage) as session:
        row = await session.get_one(BrowserRow, browser["id"])
        assert (row.observation_epoch, row.last_used_at) == (epoch, used)
        registrations = list(await session.scalars(select(BrowserBlockedRow)))
        assert len(registrations) == 1 and registrations[0].run_id == lease.run_id
        assert await session.scalar(select(func.count()).select_from(BrowserOperationRow)) == 0
        row.control = "human"
    await command(service, runs_kit, browser["id"], "handback")
    assert (await context.notify_on_handback())["status"] == "already_available"


@pytest.mark.parametrize("first", ["register", "handback"])
async def test_registration_and_handback_arbitrate_on_browser_lock(
    service, runs_kit, scripted_model, monkeypatch, first
):
    _, browser = await setup(service, runs_kit)
    lease, binding = await bound_run(service, runs_kit, scripted_model, browser)
    await command(service, runs_kit, browser["id"], "takeover", thread_id=lease.thread_id)
    context = BrowserContextCapability(service.runtime, lease, (binding,))
    if first == "handback":
        await command(service, runs_kit, browser["id"], "handback")
        assert (await context.notify_on_handback())["status"] == "already_available"
    else:
        locked, release = asyncio.Event(), asyncio.Event()
        checked = admission.checked

        async def hold(*args, **kwargs):
            result = await checked(*args, **kwargs)
            locked.set()
            await release.wait()
            return result

        monkeypatch.setattr(admission, "checked", hold)
        registering = asyncio.create_task(context.notify_on_handback())
        await locked.wait()
        returning = asyncio.create_task(command(service, runs_kit, browser["id"], "handback"))
        release.set()
        assert (await registering)["status"] == "registered"
        await returning
    async with short_session(service.runtime.storage) as session:
        rows = list(await session.scalars(select(BrowserBlockedRow)))
        assert len(rows) == (1 if first == "register" else 0)
        if rows:
            assert rows[0].expires_at is not None and not rows[0].suppressed


async def test_binding_change_is_not_reported_as_restoration(service, runs_kit, scripted_model):
    _, browser = await setup(service, runs_kit)
    lease, binding = await bound_run(service, runs_kit, scripted_model, browser)
    stale = binding.model_copy(update={"tab_access": "global"})
    with pytest.raises(ServiceError):
        await admission.availability(service.runtime, lease, stale, notify=True)
    async with short_session(service.runtime.storage) as session:
        assert await session.scalar(select(func.count()).select_from(BrowserBlockedRow)) == 0


async def test_cancel_replay_preserves_later_run_handback(service, runs_kit, scripted_model):
    from a13n_service.runs.claim import claim
    from a13n_service.runs.schemas import Outcome
    from a13n_service.runs.seal import seal_attempt

    _, browser = await setup(service, runs_kit)
    agent = await runs_kit.create_agent(service, scripted_model)
    first, binding = await bound_run(service, runs_kit, scripted_model, browser, agent=agent)
    cancel = f"{service.api}/runs/{first.run_id}/cancel"
    stopped = await service.client.post(cancel)
    assert stopped.status_code == 200, stopped.text
    await seal_attempt(service.runtime, first, Outcome.cancelled())

    submitted = await runs_kit.submit(service, first.thread_id, runs_kit.message(agent, "Next"))
    assert submitted.status_code == 201, submitted.text
    (second,) = await claim(service.runtime, worker_id="browser-worker", worker_build="test", limit=1)
    assert second.run_id != first.run_id and second.thread_id == first.thread_id
    await command(service, runs_kit, browser["id"], "takeover", thread_id=second.thread_id)
    context = BrowserContextCapability(service.runtime, second, (binding,))
    assert (await context.notify_on_handback())["status"] == "registered"

    replay = await service.client.post(cancel)
    assert replay.status_code == 200 and replay.json()["status"] == "cancelled"
    async with short_session(service.runtime.storage) as session:
        registration = await session.scalar(select(BrowserBlockedRow).where(BrowserBlockedRow.run_id == second.run_id))
        assert registration is not None and not registration.suppressed


@pytest.mark.parametrize("cause", ["rebind", "valid"])
async def test_new_block_replaces_only_suppressed_registration(service, runs_kit, scripted_model, cause):
    _, browser = await setup(service, runs_kit)
    agent = await runs_kit.create_agent(service, scripted_model)
    first, binding = await bound_run(service, runs_kit, scripted_model, browser, agent=agent)
    await command(service, runs_kit, browser["id"], "takeover", thread_id=first.thread_id)
    with pytest.raises(BrowserHumanControl):
        await admission.admit(service.runtime, first, binding)
    async with transaction(service.runtime.storage) as session:
        old_id = (await session.scalars(select(BrowserBlockedRow))).one().id
    attempt = AttemptControl(deadline=asyncio.get_running_loop().time() + 60)
    scripted_model.say("Unrelated work complete")
    await execute(service.runtime, first, attempt)
    assert (await runs_kit.get_run(service, first.run_id))["status"] == "completed"
    if cause == "rebind":
        thread = await runs_kit.get_thread(service, first.thread_id)
        binding = binding.model_copy(update={"tab_access": "global"})
        response = await service.client.put(
            f"{service.api}/threads/{first.thread_id}/browsers",
            json={"items": [binding.model_dump(mode="json")]},
            headers=runs_kit.if_match(thread),
        )
        assert response.status_code == 200, response.text
    response = await runs_kit.submit(service, first.thread_id, runs_kit.message(agent, "New browser task"))
    assert response.status_code == 201, response.text
    (second,) = await claim(service.runtime, worker_id="second", worker_build="test", limit=1)
    async with transaction(service.runtime.storage) as session:
        # Ordinary input and acceptance alone must not renew an old obligation.
        old = await session.get_one(BrowserBlockedRow, old_id)
        assert old.run_id == first.run_id
        assert old.suppressed == (cause == "rebind")
    for _ in range(2):
        with pytest.raises(BrowserHumanControl, match="notice is registered"):
            await admission.admit(service.runtime, second, binding)
    async with transaction(service.runtime.storage) as session:
        registration = (await session.scalars(select(BrowserBlockedRow))).one()
        assert not registration.suppressed
        assert registration.expires_at is None
        original = cause == "valid"
        assert registration.run_id == (first.run_id if original else second.run_id)
        assert (registration.id == old_id) == original
        registration_id = registration.id
    await command(service, runs_kit, browser["id"], "handback")
    (notice,) = await outbox.claim(
        service.runtime.storage, "browser_handback", owner="test", limit=10, lease_seconds=60, max_attempts=12
    )
    assert notice.payload["registration_id"] == registration_id
    await handbacks(service.runtime)(notice)
    entries = [entry for entry in await runs_kit.inbox(service, first.thread_id) if entry["kind"] == "browser_handback"]
    assert len(entries) == 1


async def test_browser_wide_control_does_not_connect_or_adopt_human_tabs(service, runs_kit, scripted_model, invocation):
    supplier, browser = await setup(service, runs_kit)
    current = await command(service, runs_kit, browser["id"], "takeover")
    assert current["control"] == "human" and not supplier.connections
    supplier.pages.add("human-tab")
    current = await command(service, runs_kit, browser["id"], "handback")
    assert current["control"] == "automation" and not supplier.connections
    lease, binding = await bound_run(service, runs_kit, scripted_model, browser)
    async with execution.open_backend(service.runtime, lease, binding, invocation, frozenset({"tabs"})) as backend:
        assert await backend.tabs("list") == ()
    assert "human-tab" in supplier.pages


async def test_idle_handback_freezes_exact_intersection_and_preserves_other_registrations(
    service, runs_kit, scripted_model
):
    from a13n_service.runs.browsers.schemas import BrowserBinding

    _, first = await setup(service, runs_kit)

    async def create(name):
        response = await service.client.post(
            f"{service.api}/browsers", json={"provider_id": first["provider_id"], "name": name}
        )
        assert response.status_code == 201, response.text
        return response.json()["id"]

    first_id, second, new = first["id"], await create("Second"), await create("New binding")
    agent = await runs_kit.create_agent(service, scripted_model)
    started = await runs_kit.start_thread(service, agent, "Work", browser_bindings=[first_id, second])
    thread_id = started["thread"]["id"]
    (origin,) = await claim(service.runtime, worker_id="origin-worker", worker_build="test", limit=1)
    for browser_id in (first_id, second):
        await command(service, runs_kit, browser_id, "takeover")
        with pytest.raises(BrowserHumanControl):
            await admission.admit(service.runtime, origin, BrowserBinding(browser_id=browser_id))
    scripted_model.say("Done without the browsers")
    await execute(service.runtime, origin, AttemptControl())
    assert (await runs_kit.get_run(service, origin.run_id))["status"] == "completed"
    path = f"{service.api}/threads/{thread_id}/browsers"
    current = await service.client.get(path)
    updated = await service.client.put(
        path, json={"items": [new, second]}, headers={"If-Match": current.headers["ETag"]}
    )
    assert updated.status_code == 200, updated.text
    async with short_session(service.runtime.storage) as session:
        registrations = {row.browser_id: row.suppressed for row in await session.scalars(select(BrowserBlockedRow))}
    assert registrations == {first_id: True, second: False}
    for browser_id in (first_id, second):
        await command(service, runs_kit, browser_id, "handback")
    (notice,) = await outbox.claim(
        service.runtime.storage, "browser_handback", owner="test", limit=10, lease_seconds=60, max_attempts=12
    )
    await handbacks(service.runtime)(notice)
    (continuation,) = await claim(service.runtime, worker_id="notice-worker", worker_build="test", limit=1)
    result = await runs_kit.get_run(service, continuation.run_id)
    assert result["browser_bindings"] == [BrowserBinding(browser_id=second).model_dump(mode="json")]
    assert result["browser_binding"]["browser_id"] == second
