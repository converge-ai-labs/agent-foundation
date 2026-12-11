"""Browser bookkeeping across control changes, target loss and concurrent Thread writes."""

import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from a13n_harness.capabilities.browser import BrowserError, BrowserHumanControl, BrowserRuntimeChanged
from a13n_harness.capabilities.browser.geometry import BrowserResizeResult, BrowserSize, ViewportSize
from a13n_harness.tool_execution import _CURRENT_TOOL_EXECUTION, ToolExecutionRecord
from a13n_service.infra import outbox
from a13n_service.infra.crypto import secret_hash
from a13n_service.infra.db import lock, now, short_session, transaction
from a13n_service.infra.ids import new_object_id
from a13n_service.runs.attempts import AttemptControl
from a13n_service.runs.browsers import admission, execution, geometry, lifecycle
from a13n_service.runs.browsers import service as browsers
from a13n_service.runs.browsers.delivery import handbacks
from a13n_service.runs.browsers.tables import (
    BrowserBlockedRow,
    BrowserOperationRow,
    BrowserRow,
    BrowserSelectionRow,
    BrowserTabRow,
)
from a13n_service.runs.claim import claim
from a13n_service.runs.execute import execute
from a13n_service.runs.seal import _expire
from a13n_service.runs.tables import AttemptRow, RunRow, ThreadRow, ToolExecutionRow
from sqlalchemy import select, text

from .test_browsers import bound_run, command, pending_browser_work, setup
from .test_browsers import invocation as invocation

pytestmark = pytest.mark.anyio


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
    if cause == "stop":
        response = await service.client.post(f"{service.api}/runs/{first.run_id}/cancel")
        assert response.status_code == 200, response.text
        attempt.stopped.set()  # Deliver the supervisor's cancellation signal to this directly driven attempt.
    else:
        scripted_model.say("Unrelated work complete")
    await execute(service.runtime, first, attempt)
    assert (await runs_kit.get_run(service, first.run_id))["status"] == (
        "cancelled" if cause == "stop" else "completed"
    )
    if cause == "rebind":
        thread = await runs_kit.get_thread(service, first.thread_id)
        binding = binding.model_copy(update={"tab_access": "global"})
        response = await service.client.put(
            f"{service.api}/threads/{first.thread_id}/browsers",
            json={"items": [binding.model_dump(mode="json")]},
            headers=runs_kit.if_match(thread),
        )
        assert response.status_code == 200, response.text
    elif cause == "expiry":
        async with transaction(service.runtime.storage) as session:
            (await session.get_one(BrowserBlockedRow, old_id)).expires_at = datetime.now(UTC) - timedelta(seconds=1)
    response = await runs_kit.submit(service, first.thread_id, runs_kit.message(agent, "New browser task"))
    assert response.status_code == 201, response.text
    (second,) = await claim(service.runtime, worker_id="second", worker_build="test", limit=1)
    async with transaction(service.runtime.storage) as session:
        # Ordinary input and acceptance alone must not renew an old obligation.
        old = await session.get_one(BrowserBlockedRow, old_id)
        assert old.run_id == first.run_id
        assert old.suppressed == (cause in {"rebind", "stop"})
    for _ in range(2):
        with pytest.raises(BrowserHumanControl, match="notice is registered"):
            await admission.admit(service.runtime, second, binding)
    async with transaction(service.runtime.storage) as session:
        registration = (await session.scalars(select(BrowserBlockedRow))).one()
        assert not registration.suppressed
        # Active obligations follow the episode, even if a pre-upgrade finite TTL elapsed.
        assert registration.expires_at is None or cause == "expiry"
        original = cause in {"valid", "expiry"}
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


@pytest.mark.parametrize(("tab_access", "close_kind"), [("thread", "explicit"), ("global", "external_during_list")])
async def test_target_loss_clears_durable_selection(
    service, runs_kit, scripted_model, invocation, monkeypatch, tab_access, close_kind
):
    supplier, browser = await setup(service, runs_kit)
    lease, binding = await bound_run(service, runs_kit, scripted_model, browser, tab_access=tab_access)
    async with execution.open_backend(
        service.runtime, lease, binding, invocation, frozenset({"tabs", "dialog"})
    ) as backend:
        await backend.tabs("new")
        supplier.pages.add("popup")
        supplier.openers["popup"] = "new-1"
        await backend.tabs("select", target="popup")
        if close_kind == "explicit":
            tabs = await backend.tabs("close", target="popup")
        elif close_kind == "event":
            supplier.pages.remove("popup")
            backend.native.browser._destroyed({"targetId": "popup"}, None)
            tabs = await backend.tabs("list")
        else:
            original = backend.native.tabs

            async def disappear(*args, **kwargs):
                supplier.pages.discard("popup")
                return await original(*args, **kwargs)

            monkeypatch.setattr(backend.native, "tabs", disappear)
            tabs = await backend.tabs("list")
        assert "new-1" in {tab.target for tab in tabs}
        assert not any(tab.selected for tab in tabs)
        async with transaction(service.runtime.storage) as session:
            assert (await session.get_one(BrowserSelectionRow, (browser["id"], lease.thread_id))).target_id is None
        with pytest.raises(BrowserError, match="No selected"):
            await backend.dialog("inspect")
        await backend.tabs("select", target="new-1")
        await backend.dialog("inspect")
        async with transaction(service.runtime.storage) as session:
            assert (await session.get_one(BrowserSelectionRow, (browser["id"], lease.thread_id))).target_id == "new-1"


async def wait_for_blocked_transaction(storage, blocker):
    """Observe the real PostgreSQL wait graph, not a timing assumption about Python tasks."""
    async with asyncio.timeout(5):
        while True:
            async with short_session(storage) as session:
                blocked = await session.scalar(
                    text("SELECT EXISTS (SELECT 1 FROM pg_stat_activity WHERE :pid = ANY(pg_blocking_pids(pid)))"),
                    {"pid": blocker},
                )
            if blocked:
                return
            await asyncio.sleep(0.01)


@pytest.mark.parametrize("phase", ["save", "popup_sync"])
async def test_ownership_write_and_rebind_keep_thread_first_lock_order(
    service, runs_kit, scripted_model, invocation, monkeypatch, phase
):
    supplier, browser = await setup(service, runs_kit)
    lease, binding = await bound_run(service, runs_kit, scripted_model, browser)
    thread_locked = asyncio.Event()
    write_entered = asyncio.Event()
    original_thread = browsers.get_thread

    async def get_thread(session, workspace_id, thread_id, *, lock=False, **kwargs):
        if asyncio.current_task().get_name() == "rebind" and lock:
            # Exercise the stricter case of a Thread writer holding FOR UPDATE, which
            # conflicts with the ownership foreign-key checks unlike FOR NO KEY UPDATE.
            row = await original_thread(session, workspace_id, thread_id, lock=True, **kwargs)
            pid = await session.scalar(text("SELECT pg_backend_pid()"))
            thread_locked.set()
            await wait_for_blocked_transaction(service.runtime.storage, pid)
        else:
            row = await original_thread(session, workspace_id, thread_id, lock=lock, **kwargs)
        return row

    monkeypatch.setattr(browsers, "get_thread", get_thread)
    async with execution.open_backend(service.runtime, lease, binding, invocation, frozenset({"tabs"})) as backend:
        if phase != "save":
            await backend.tabs("new")
        method = "_save" if phase == "save" else "_sync"
        original = getattr(execution.Backend, method)

        async def write(self, native, permit):
            write_entered.set()
            await thread_locked.wait()
            return await original(self, native, permit)

        monkeypatch.setattr(execution.Backend, method, write)
        if phase == "popup_sync":
            supplier.pages.add("popup")
            supplier.openers["popup"] = "new-1"
        call = asyncio.create_task(backend.tabs("new" if phase == "save" else "list"))
        await asyncio.wait_for(write_entered.wait(), 5)
        thread = await runs_kit.get_thread(service, lease.thread_id)
        rebind = asyncio.create_task(
            service.client.put(
                f"{service.api}/threads/{lease.thread_id}/browsers",
                json={"items": [binding.model_dump(mode="json")]},
                headers=runs_kit.if_match(thread),
            ),
            name="rebind",
        )
        results = await asyncio.wait_for(asyncio.gather(call, rebind, return_exceptions=True), 15)
    assert not any(isinstance(result, BaseException) for result in results), [str(result) for result in results]
    assert results[1].status_code == 200, results[1].text
    async with transaction(service.runtime.storage) as session:
        assert not await pending_browser_work(session, browser["id"])
        owners = {row.target_id: row.thread_id for row in await session.scalars(select(BrowserTabRow))}
        assert owners["new-1"] == lease.thread_id
        if phase != "save":
            assert owners["popup"] == lease.thread_id
    current = await command(service, runs_kit, browser["id"], "takeover", thread_id=lease.thread_id)
    assert current["control"] == "human" and len(supplier.grants) == 1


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


async def test_sealed_run_retained_execution_serializes_until_its_lease_expires(service, runs_kit, scripted_model):
    _, browser = await setup(service, runs_kit, supports_stop=True)
    runtime = service.runtime
    agent = await runs_kit.create_agent(service, scripted_model)
    lease, binding = await bound_run(service, runs_kit, scripted_model, browser, agent=agent)
    record = ToolExecutionRecord(
        execution_id=new_object_id("tex"),
        run_id=lease.run_id,
        thread_id=lease.thread_id,
        tool_call_id="call_code_act",
        tool_name="code_act",
        status="running",
    )
    async with transaction(runtime.storage) as session:
        session.add(
            ToolExecutionRow(
                id=record.execution_id,
                organization_id=lease.organization_id,
                workspace_id=lease.workspace_id,
                thread_id=lease.thread_id,
                run_id=lease.run_id,
                attempt_id=lease.attempt_id,
                worker_id=lease.worker_id,
                lease_token_hash=secret_hash(lease.token),
                lease_expires_at=await now(session) + timedelta(minutes=5),
                status=record.status,
                created_at=record.created_at,
                record=record.model_dump(mode="json"),
                environment_mounts=[],
            )
        )
    scripted_model.say("Done")
    await execute(runtime, lease, AttemptControl())
    async with transaction(runtime.storage) as session:
        run = await session.get_one(RunRow, lease.run_id)
        assert run.status == "completed" and run.current_attempt_id is None

    token = _CURRENT_TOOL_EXECUTION.set(record)
    try:
        permit = await admission.admit(runtime, lease, binding)
    finally:
        _CURRENT_TOOL_EXECUTION.reset(token)
    async with transaction(runtime.storage) as session:
        assert (await session.get_one(BrowserOperationRow, permit.id)).execution_id == record.execution_id

    path = f"{service.api}/browsers/{browser['id']}"
    for verb in ("stop", "release"):
        current = (await service.client.get(path)).json()
        response = await service.client.post(f"{path}/{verb}", headers=runs_kit.if_match(current))
        assert response.status_code == 409 and "browser_in_use" in response.text
    successor, _ = await bound_run(service, runs_kit, scripted_model, browser, agent=agent)
    with pytest.raises(BrowserError, match="operation is in progress"):
        await admission.admit(runtime, successor, binding)
    async with transaction(runtime.storage) as session:
        execution_row = await session.get_one(ToolExecutionRow, record.execution_id)
        execution_row.lease_expires_at = await now(session) - timedelta(seconds=1)
    await admission.settle(runtime, await admission.admit(runtime, successor, binding))
    scripted_model.say("Successor done")
    await execute(runtime, successor, AttemptControl())
    released = await command(service, runs_kit, browser["id"], "release")
    assert released["status"] == "deleted"


async def test_expired_worker_late_save_preserves_successor_selection(service, runs_kit, scripted_model, invocation):
    supplier, browser = await setup(service, runs_kit)
    runtime = service.runtime
    agent = await runs_kit.create_agent(service, scripted_model)
    lease, binding = await bound_run(service, runs_kit, scripted_model, browser, agent=agent)
    async with execution.open_backend(runtime, lease, binding, invocation, frozenset({"tabs"})) as expired:
        assert (await expired.tabs("new"))[0].target == "new-1"
        supplier.pages.add("popup")
        supplier.openers["popup"] = "new-1"
        permit = await admission.admit(runtime, lease, binding)
        async with transaction(runtime.storage) as session:
            attempt = await session.get_one(AttemptRow, lease.attempt_id)
            attempt.lease_expires_at = await now(session) - timedelta(seconds=1)
        await _expire(runtime, lease.thread_id, lease.run_id, lease.attempt_id)
        async with transaction(runtime.storage) as session:
            run = await session.get_one(RunRow, lease.run_id)
            assert run.status == "accepted"
            run.available_at = await now(session)  # Skip the retry delay, not lease recovery.
        (successor,) = await claim(runtime, worker_id="successor", worker_build="test", limit=1)
        assert successor.run_id == lease.run_id and successor.attempt_id != lease.attempt_id
        async with execution.open_backend(runtime, successor, binding, invocation, frozenset({"tabs"})) as backend:
            selected = "popup"
            tabs = await backend.tabs("select", target=selected)
            assert next(tab.target for tab in tabs if tab.selected) == selected

            # The old worker's native page still points to A; its delayed cleanup cannot replace B.
            assert expired.native.page.target == "new-1"
            await expired._save(expired.native, permit)
            assert next(tab.target for tab in await backend.tabs("list") if tab.selected) == selected
        await admission.settle(runtime, permit)


async def test_takeover_hint_takes_thread_lock_before_browser(service, runs_kit, scripted_model):
    _, browser = await setup(service, runs_kit)
    lease, _ = await bound_run(service, runs_kit, scripted_model, browser)
    storage = service.runtime.storage
    async with asyncio.TaskGroup() as tasks:
        async with transaction(storage) as delivery:
            # Pause handback delivery's lock sequence between Thread and Browser.
            await lock(delivery, ThreadRow, lease.thread_id)
            pid = await delivery.scalar(text("SELECT pg_backend_pid()"))
            takeover = tasks.create_task(
                command(service, runs_kit, browser["id"], "takeover", thread_id=lease.thread_id)
            )
            await wait_for_blocked_transaction(storage, pid)
            await delivery.execute(text("SET LOCAL lock_timeout = '1s'"))
            row = await lock(delivery, BrowserRow, browser["id"])
            assert row is not None and row.control == "automation"
    assert takeover.result()["control"] == "human"


async def test_completed_control_episode_fences_predispatch_call(service, runs_kit, scripted_model, invocation):
    supplier, browser = await setup(service, runs_kit)
    lease, binding = await bound_run(service, runs_kit, scripted_model, browser)
    runtime = service.runtime

    async def cycle(**kwargs):
        assert (await command(service, runs_kit, browser["id"], "takeover"))["control"] == "human"
        assert (await command(service, runs_kit, browser["id"], "handback"))["control"] == "automation"

    invocation.tool_call.side_effect = cycle  # After admission, before native dispatch.
    async with execution.open_backend(runtime, lease, binding, invocation, frozenset({"tabs"})) as backend:
        with pytest.raises(BrowserRuntimeChanged, match="control episode changed"):
            await backend.tabs("new")
        assert not any(method == "Target.createTarget" for method, *_ in supplier.protocol_calls)
        invocation.tool_call.side_effect = None
        assert (await backend.tabs("new"))[0].target == "new-1"


@pytest.mark.parametrize("interruption", ["geometry_revision", "episode", "human_control"])
async def test_worker_resize_keeps_newer_browser_geometry(
    service, runs_kit, scripted_model, invocation, monkeypatch, interruption
):
    supplier, browser = await setup(service, runs_kit)
    launch_display = BrowserSize(width=1280, height=800)
    supplier.display_geometry = AsyncMock(return_value=(launch_display, True))
    lease, binding = await bound_run(service, runs_kit, scripted_model, browser)
    runtime = service.runtime
    requested = ViewportSize(width=800, height=600)
    newer = BrowserSize(width=1540, height=940)
    observed_revision = None

    async def resize(browser_connection, page, size, display, set_display, *, authorize_write):
        nonlocal observed_revision
        authorize_write()
        if interruption != "geometry_revision":
            await command(service, runs_kit, browser["id"], "takeover")
            if interruption == "episode":
                await command(service, runs_kit, browser["id"], "handback")
        async with transaction(runtime.storage) as session:
            row = await lifecycle.find(session, lease.workspace_id, browser["id"], lock=True)
            if interruption == "geometry_revision":
                geometry.record(row, newer, True, changed=True)
            observed_revision = row.geometry_revision
        return BrowserResizeResult(status="ok", requested=size, actual=size, display=display, reobserve=True)

    monkeypatch.setattr(geometry, "resize_viewport", resize)
    async with execution.open_backend(runtime, lease, binding, invocation, frozenset({"tabs", "resize"})) as backend:
        await backend.tabs("new")
        with pytest.raises(BrowserError, match="geometry changed") as error:
            await backend.resize_viewport(requested)
        assert error.value.dispatch == "dispatched"
    async with transaction(runtime.storage) as session:
        row = await session.get_one(BrowserRow, browser["id"])
        assert row.geometry_revision == observed_revision
        if interruption == "geometry_revision":
            assert row.display_size == newer.model_dump()
