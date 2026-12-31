"""Native-target control through real SQL; provider I/O is an explicit fake guest."""

import asyncio
import json
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

import anyio
import pytest
from a13n_harness.environment.models import EnvironmentState
from a13n_service.infra.db import lock, now, transaction
from a13n_service.infra.http import etag
from a13n_service.providers.environment import desktop_access as wire
from a13n_service.resources.agents.routes import router as agents_router
from a13n_service.resources.environment_templates.routes import router as templates_router
from a13n_service.resources.models.routes import router as models_router
from a13n_service.resources.providers.routes import router as providers_router
from a13n_service.resources.providers.service import read_provider
from a13n_service.resources.providers.tables import EnvironmentProviderRow
from a13n_service.runs.browsers.routes import router as browsers_router
from a13n_service.runs.environments.adapters import provider_identity
from a13n_service.runs.environments.desktop import access, control, maintenance, viewer
from a13n_service.runs.environments.desktop.routes import router as desktop_router
from a13n_service.runs.environments.desktop.schemas import DesktopTakeover, OpenViewer, Renew
from a13n_service.runs.environments.desktop.tables import DesktopControlRow
from a13n_service.runs.environments.routes import router as environments_router
from a13n_service.runs.environments.schemas import Handle
from a13n_service.runs.environments.tables import EnvironmentRow
from a13n_service.runs.routes import router as runs_router
from a13n_service.runs.tables import ThreadRow
from a13n_service.tenancy.access import principal_for
from pydantic import SecretStr
from sqlalchemy import select, text

from .conftest import domain_http
from .test_browser_control_leases import wait_for_blocked_transaction

pytestmark = pytest.mark.anyio
GENERATION = "a" * 32


@pytest.fixture
async def service(runtime):
    async with domain_http(
        runtime,
        agents_router,
        models_router,
        providers_router,
        runs_router,
        templates_router,
        environments_router,
        desktop_router,
        browsers_router,
    ) as served:
        yield served


@pytest.fixture
async def desktop(service, scripted_model, runs_kit, monkeypatch, request):
    return await create_desktop(service, scripted_model, runs_kit, monkeypatch, getattr(request, "param", None))


async def create_native_environment(service):
    response = await service.client.post(
        f"{service.api}/environment-providers",
        json={"type": "e2b", "name": "Desktop", "credential": {"api_key": "test-unused-key"}, "config": {}},
    )
    assert response.status_code == 201, response.text
    recipe = {"desktop": True, "desktop_assistance": True, "template": "test-desktop", "execution": "envd_http"}
    response = await service.client.post(
        f"{service.api}/environment-templates",
        json={"name": "Desktop", "provider_id": response.json()["id"], "config": {"recipe": recipe}},
    )
    assert response.status_code == 201, response.text
    response = await service.client.post(f"{service.api}/environments", json={"template_id": response.json()["id"]})
    assert response.status_code == 201, response.text
    environment_id = response.json()["id"]
    async with transaction(service.runtime.storage) as session:
        environment = await session.get(EnvironmentRow, environment_id)
        environment.provider_identity = provider_identity(
            service.runtime.registry, await read_provider(session, EnvironmentProviderRow, environment.provider_id)
        )
        environment.status = "ready"
        environment.operation_id = environment.operation_started_at = None
        environment.handle = Handle(
            recipe=recipe,
            state=EnvironmentState(
                provider_key="e2b",
                state_version="1",
                state={"sandbox_id": "test-" + uuid4().hex},
            ),
        ).model_dump(mode="json")
    return environment_id


async def create_desktop(service, scripted_model, runs_kit, monkeypatch, selection=None):
    environment_id = await create_native_environment(service)
    agent = await runs_kit.create_agent(service, scripted_model, toolsets={"computer": {"enabled": True}})
    run_only = selection == "run_only"
    permissions = ["environment.computer.observe", "environment.computer.click"]
    first = await runs_kit.start_thread(
        service,
        agent,
        "Work on the desktop",
        options={
            "environment": {
                "mode": "existing",
                "environment_id": environment_id,
                "permission_ceiling": {"operations": permissions},
            }
        }
        if run_only
        else {},
        environments=[]
        if run_only
        else [
            {
                "name": "workspace",
                "environment_id": environment_id,
                "permission_ceiling": {"operations": permissions if selection is None else selection},
            }
        ],
    )
    calls, grants, state = fake_desktop_guest(monkeypatch)
    async with transaction(service.runtime.storage) as session:
        actor = await principal_for(session, service.runtime.access, service.tenant.principal_id)
    return first, environment_id, actor, calls, grants, state


def fake_desktop_guest(monkeypatch):
    calls, grants = [], {}
    state = {"fail_revoke": False, "grant_entered": None, "grant_release": None}

    @asynccontextmanager
    async def connection(runtime, selected, operation_id):
        async def send(request):
            calls.append(request)
            if isinstance(request, wire.Describe):
                return wire.Description(
                    protocol_version=2,
                    generation=GENERATION,
                    port=6081,
                    max_ttl_seconds=60,
                    read_only_enforced=True,
                    revocation_fences_grants=True,
                    websocket_url="wss://desktop.example/ws",
                )
            if isinstance(request, wire.Settle):
                assert not any(item.state == "active" and item.mode == "control" for item in grants.values())
                return wire.Settlement(generation=GENERATION, input_cleanup_complete=True)
            if isinstance(request, wire.Grant):
                if state["grant_entered"] is not None:
                    state["grant_entered"].set()
                    await state["grant_release"].wait()
                if request.id not in grants:
                    grants[request.id] = wire.AccessGrant(
                        id=request.id,
                        generation=GENERATION,
                        epoch=request.epoch,
                        mode=request.mode,
                        state="active",
                        remaining_seconds=60,
                        token=SecretStr("token"),
                        password=SecretStr("password"),
                    )
                return grants[request.id]
            if isinstance(request, wire.Inspect):
                if state["fail_revoke"]:
                    raise RuntimeError("unconfirmed revocation")
                grants[request.id] = grants[request.id].model_copy(
                    update={"state": "revoked", "remaining_seconds": 0, "token": None, "password": None}
                )
                return grants[request.id]
            raise AssertionError(request)

        yield send

    monkeypatch.setattr(access, "connection", connection)
    return calls, grants, state


@pytest.mark.parametrize("desktop", [[]], indirect=True)
async def test_mount_desktop_projection_uses_frozen_opt_in_without_computer_permissions(service, desktop):
    first, environment_id, actor, calls, *_ = desktop
    thread_id = first["run"]["thread_id"]
    path = f"{service.api}/threads/{thread_id}/environments"
    for enabled in (False, True):
        async with transaction(service.runtime.storage) as session:
            environment = await session.get(EnvironmentRow, environment_id)
            handle = Handle.model_validate(environment.handle)
            environment.handle = handle.model_copy(
                update={"recipe": {**handle.recipe, "desktop_assistance": enabled}}
            ).model_dump(mode="json")
        # The template still enables access. The instance's frozen recipe owns the projection.
        listing = await service.client.get(path)
        assert listing.status_code == 200, listing.text
        [mount] = listing.json()["items"]
        assert mount["desktop_enabled"] is enabled
        assert mount["permission_ceiling"] == {"operations": []}
        assert "desktop_enabled" not in first["run"]["environment_mounts"][0]
        updated = await service.client.patch(
            f"{path}/workspace",
            json={"permission_ceiling": {"operations": []}},
            headers={"if-match": listing.headers["etag"]},
        )
        assert updated.status_code == 200, updated.text
        assert updated.json()["desktop_enabled"] is enabled
        removed = await service.client.delete(f"{path}/workspace", headers={"if-match": updated.headers["etag"]})
        assert removed.status_code == 204, removed.text
        added = await service.client.post(
            path,
            json={"name": "workspace", "environment_id": environment_id, "permission_ceiling": {"operations": []}},
            headers={"if-match": removed.headers["etag"]},
        )
        assert added.status_code == 201, added.text
        assert added.json()["desktop_enabled"] is enabled
        assert not calls
        if enabled:
            # Human access is independently authorized, even with no Agent Computer actions.
            await control.get(service.runtime, actor, service.tenant.workspace_id, environment_id)


async def begin(service, desktop):
    first, environment_id, actor, *_ = desktop
    initial = await control.get(service.runtime, actor, service.tenant.workspace_id, environment_id)
    return await control.takeover(
        service.runtime,
        actor,
        service.tenant.workspace_id,
        environment_id,
        DesktopTakeover(thread_id=first["run"]["thread_id"]),
        if_match=etag(initial.id, initial.version),
    )


@pytest.mark.parametrize("action", ["takeover", "handback"])
async def test_inline_control_owns_intent_before_maintenance_can_claim(service, desktop, monkeypatch, action):
    _, environment_id, actor, calls, _, _ = desktop
    runtime, workspace_id = service.runtime, service.tenant.workspace_id
    human = await begin(service, desktop) if action == "handback" else None
    replica = replace(runtime)
    inline_ready, resume_inline = asyncio.Event(), asyncio.Event()
    sweep_io, resume_sweep = asyncio.Event(), asyncio.Event()
    reconcile, connection = control.reconcile, access.connection

    async def pause_inline(owner, control_id, **kwargs):
        if owner is runtime:
            inline_ready.set()
            await resume_inline.wait()
        await reconcile(owner, control_id, **kwargs)

    @asynccontextmanager
    async def pause_sweep(owner, selected, operation_id):
        if owner is replica:
            sweep_io.set()
            await resume_sweep.wait()
        async with connection(owner, selected, operation_id) as send:
            yield send

    with monkeypatch.context() as patch:
        patch.setattr(control, "reconcile", pause_inline)
        patch.setattr(access, "connection", pause_sweep)
        command = (
            begin(service, desktop)
            if human is None
            else control.handback(runtime, actor, workspace_id, environment_id, if_match=etag(human.id, human.version))
        )
        calls_before = len(calls)
        task = asyncio.create_task(command)
        sweep = maintenance.Maintenance(replica)
        work = []
        try:
            await asyncio.wait_for(inline_ready.wait(), 5)
            pending = await control.get(runtime, actor, workspace_id, environment_id)
            assert pending.control == ("draining" if human is None else "returning")
            await sweep()
            work = [task for task in runtime.tasks.pending if task.get_name() == f"desktop-control-{pending.id}"]
            if work:
                await asyncio.wait_for(sweep_io.wait(), 5)
            resume_inline.set()
            result = await asyncio.wait_for(task, 5)
            assert result.control == ("human" if human is None else "automation")
            assert len(calls) > calls_before and not work
        finally:
            resume_inline.set()
            resume_sweep.set()
            await asyncio.gather(task, *work)
    if action == "takeover":
        returned = await control.handback(
            runtime, actor, workspace_id, environment_id, if_match=etag(result.id, result.version)
        )
        assert returned.control == "automation"


@pytest.mark.parametrize("cancelled", [False, True])
async def test_inline_reconcile_error_releases_desktop_dispatch_reservation(service, desktop, monkeypatch, cancelled):
    _, environment_id, actor, _, _, _ = desktop
    runtime, workspace_id = service.runtime, service.tenant.workspace_id
    human = await begin(service, desktop)

    scope = anyio.CancelScope()

    async def unavailable(*args, **kwargs):
        if cancelled:
            scope.cancel()
            await anyio.lowlevel.checkpoint()
        raise RuntimeError("reconcile interrupted before claiming guest I/O")

    with monkeypatch.context() as patch:
        patch.setattr(control, "reconcile", unavailable)
        with scope if cancelled else pytest.raises(RuntimeError, match="before claiming"):
            await control.handback(runtime, actor, workspace_id, environment_id, if_match=etag(human.id, human.version))
    assert scope.cancelled_caught == cancelled
    sweep = maintenance.Maintenance(runtime)
    await sweep()
    (work,) = [task for task in runtime.tasks.pending if task.get_name() == f"desktop-control-{human.id}"]
    await asyncio.wait_for(work, 5)
    assert (await control.get(runtime, actor, workspace_id, environment_id)).control == "automation"


@pytest.mark.parametrize("failure", ["describe", "controller"])
async def test_predispatch_failure_remains_visible_until_takeover_retry(service, desktop, monkeypatch, failure):
    from unittest.mock import AsyncMock

    _, environment_id, actor, calls, grants, _ = desktop
    with monkeypatch.context() as patch:
        patch.setattr(control, "reconcile", AsyncMock())
        pending = await begin(service, desktop)
    connection = access.connection

    @asynccontextmanager
    async def failed_connection(runtime, selected, operation_id):
        async with connection(runtime, selected, operation_id) as send:

            async def failing_send(request):
                assert isinstance(request, wire.Describe)
                await send(request)
                raise TimeoutError("Describe timed out")

            yield failing_send

    with monkeypatch.context() as patch:
        if failure == "describe":
            patch.setattr(access, "connection", failed_connection)
        else:
            patch.setattr(control, "controller_allowed", AsyncMock(return_value=False))
        await control.reconcile(service.runtime, pending.id)
    expected = "desktop_controller_unavailable" if failure == "controller" else "desktop_grant_failed"
    failed = await control.get(service.runtime, actor, service.tenant.workspace_id, environment_id)
    assert failed.control == "automation" and failed.failure == expected
    assert not grants and all(isinstance(call, wire.Describe) for call in calls)
    async with transaction(service.runtime.storage) as session:
        row = await session.get_one(DesktopControlRow, pending.id)
        assert row.claim_id is None and row.grant_id is None and row.due_at is None
    retried = await begin(service, desktop)
    assert retried.control == "human" and retried.failure is None
    assert retried.episode == pending.episode + 1


@pytest.mark.parametrize(("failure", "cleanup_failure"), [("timeout", "revoke"), ("inactive", None)])
async def test_postdispatch_failure_survives_cleanup_and_clears_on_retry(
    service, desktop, monkeypatch, failure, cleanup_failure
):
    _, environment_id, actor, calls, grants, state = desktop
    connection = access.connection

    @asynccontextmanager
    async def failed_connection(runtime, selected, operation_id):
        async with connection(runtime, selected, operation_id) as send:

            async def failing_send(request):
                reply = await send(request)
                if isinstance(request, wire.Grant):
                    if failure == "timeout":
                        raise TimeoutError("Grant response lost after dispatch")
                    return reply.model_copy(update={"state": "failed", "token": None, "password": None})
                return reply

            yield failing_send

    with monkeypatch.context() as patch:
        patch.setattr(access, "connection", failed_connection)
        failed = await begin(service, desktop)
    assert failed.control == "returning" and failed.failure == "desktop_grant_failed"
    assert any(isinstance(call, wire.Grant) for call in calls)
    async with transaction(service.runtime.storage) as session:
        row = await session.get_one(DesktopControlRow, failed.id)
        assert row.grant_dispatched and row.viewer is None

    if cleanup_failure:
        state["fail_revoke"] = True
        await control.reconcile(service.runtime, failed.id)
        pending = await control.get(service.runtime, actor, service.tenant.workspace_id, environment_id)
        assert pending.control == "returning" and pending.failure == "desktop_grant_failed"
        async with transaction(service.runtime.storage) as session:
            row = await session.get_one(DesktopControlRow, failed.id)
            assert row.due_at is not None
            row.due_at = None
        state["fail_revoke"] = False
    await control.reconcile(service.runtime, failed.id)
    recovered = await control.get(service.runtime, actor, service.tenant.workspace_id, environment_id)
    assert recovered.control == "automation" and recovered.failure == "desktop_grant_failed"
    assert all(grant.state == "revoked" for grant in grants.values())
    assert isinstance(calls[-1], wire.Settle)
    retried = await begin(service, desktop)
    assert retried.control == "human" and retried.failure is None
    assert retried.episode == failed.episode + 1


@pytest.mark.parametrize(("phase", "outcome"), [("draining", "lease_expired"), ("human", "grant_failed")])
async def test_expiry_during_grant_distinguishes_normal_end_from_failure(service, desktop, monkeypatch, phase, outcome):
    from unittest.mock import AsyncMock

    _, environment_id, actor, calls, grants, _ = desktop
    with monkeypatch.context() as patch:
        if phase == "draining":
            patch.setattr(control, "reconcile", AsyncMock())
        initial = await begin(service, desktop)
    async with transaction(service.runtime.storage) as session:
        current = await now(session)
        row = await session.get_one(DesktopControlRow, initial.id)
        row.expires_at = current + timedelta(seconds=5)
        row.due_at = None
    connection = access.connection

    async def clock(session):
        return current

    @asynccontextmanager
    async def delayed_connection(runtime, selected, operation_id):
        async with connection(runtime, selected, operation_id) as send:

            async def delayed_send(request):
                nonlocal current
                reply = await send(request)
                if isinstance(request, wire.Grant):
                    current += timedelta(seconds=6)
                    if outcome == "grant_failed":
                        raise TimeoutError("Grant response lost across lease expiry")
                return reply

            yield delayed_send

    expected = None if outcome == "lease_expired" else "desktop_grant_failed"
    with monkeypatch.context() as patch:
        patch.setattr(control, "now", clock)
        patch.setattr(access, "connection", delayed_connection)
        await control.reconcile(service.runtime, initial.id)
        pending = await control.get(service.runtime, actor, service.tenant.workspace_id, environment_id)
        assert pending.control == "returning" and pending.failure == expected
        async with transaction(service.runtime.storage) as session:
            row = await session.get_one(DesktopControlRow, initial.id)
            assert row.grant_dispatched and row.viewer is None and row.claim_id is None
        await control.reconcile(service.runtime, initial.id)
    recovered = await control.get(service.runtime, actor, service.tenant.workspace_id, environment_id)
    assert recovered.control == "automation" and recovered.failure == expected
    assert all(grant.state == "revoked" for grant in grants.values())
    assert isinstance(calls[-1], wire.Settle)


async def test_control_renewal_and_verified_return(service, desktop):
    _, environment_id, actor, calls, grants, _ = desktop
    human = await begin(service, desktop)
    assert human.control == "human"
    assert [item.mode for item in grants.values()] == ["control"]
    other = replace(service.runtime)
    long, short = await asyncio.gather(
        *[
            control.renew(
                runtime,
                actor,
                service.tenant.workspace_id,
                environment_id,
                Renew(generation=human.generation, episode=human.episode, lease_seconds=seconds),
            )
            for runtime, seconds in [(service.runtime, 600), (other, 60)]
        ]
    )
    current = await control.get(other, actor, service.tenant.workspace_id, environment_id)
    assert current.expires_at >= max(long.expires_at, short.expires_at)
    granted = await viewer.open_viewer(
        other,
        actor,
        service.tenant.workspace_id,
        environment_id,
        OpenViewer(mode="control", generation=human.generation, episode=human.episode),
    )
    assert granted.password == "password"
    async with transaction(other.storage) as session:
        row = await session.get_one(DesktopControlRow, human.id)
        before = row.viewer
        row.due_at = None
    sweep = maintenance.Maintenance(other)
    await sweep()
    (work,) = [task for task in other.tasks.pending if task.get_name() == f"desktop-control-{human.id}"]
    await asyncio.wait_for(work, 5)
    async with transaction(other.storage) as session:
        row = await session.get_one(DesktopControlRow, human.id)
        assert row.viewer != before and row.due_at > await now(session)
    assert await control.get(other, actor, service.tenant.workspace_id, environment_id) == current
    returned = await control.handback(
        other, actor, service.tenant.workspace_id, environment_id, if_match=etag(current.id, current.version)
    )
    assert returned.control == "automation" and returned.expires_at is None
    assert grants[next(iter(grants))].state == "revoked"
    assert isinstance(calls[-1], wire.Settle)


async def test_failed_revoke_retry_is_not_reset_by_repeated_handback(service, desktop):
    _, environment_id, actor, calls, _, state = desktop
    human = await begin(service, desktop)
    state["fail_revoke"] = True
    returning = await control.handback(
        service.runtime, actor, service.tenant.workspace_id, environment_id, if_match=etag(human.id, human.version)
    )
    assert returning.control == "returning" and returning.failure == "desktop_revoke_failed"
    before = len(calls)
    async with transaction(service.runtime.storage) as session:
        due = (await session.get(DesktopControlRow, human.id)).due_at
    await control.handback(
        service.runtime,
        actor,
        service.tenant.workspace_id,
        environment_id,
        if_match=etag(returning.id, returning.version),
    )
    assert len(calls) == before
    async with transaction(service.runtime.storage) as session:
        row = await session.get(DesktopControlRow, human.id)
        assert row.due_at == due
        row.due_at = await now(session) - timedelta(seconds=1)
    state["fail_revoke"] = False
    await control.reconcile(service.runtime, human.id)
    current = await control.get(service.runtime, actor, service.tenant.workspace_id, environment_id)
    assert current.control == "automation" and current.failure is None


def restarted_guest(desktop, monkeypatch, tmp_path):
    from unittest.mock import AsyncMock

    from a13n_service.providers.environment import desktop_guest

    instance = desktop_guest.Supervisor(tmp_path, ":99", None, 6081, "websockify")
    monkeypatch.setattr(instance, "settle", AsyncMock())
    calls = desktop[3]
    calls.clear()

    @asynccontextmanager
    async def connection(runtime, selected, operation_id):
        async def send(request):
            calls.append(request)
            result = await instance.dispatch(request.model_dump(mode="json"))
            return wire.decode("test", request, json.dumps({"result": result}))

        yield send

    monkeypatch.setattr(access, "connection", connection)
    return instance


async def test_supervisor_restart_returns_control_after_verified_cleanup(service, desktop, monkeypatch, tmp_path):
    _, environment_id, actor, calls, _, _ = desktop
    human = await begin(service, desktop)
    guest = restarted_guest(desktop, monkeypatch, tmp_path)
    async with transaction(service.runtime.storage) as session:
        row = await session.get(DesktopControlRow, human.id)
        grant_id = row.grant_id
        row.due_at = None
    await control.reconcile(service.runtime, human.id)
    current = await control.get(service.runtime, actor, service.tenant.workspace_id, environment_id)
    assert current.control == "returning" and current.failure == "desktop_grant_failed"
    assert [type(call) for call in calls] == [wire.Describe]
    calls.clear()
    await control.reconcile(service.runtime, human.id)
    current = await control.get(service.runtime, actor, service.tenant.workspace_id, environment_id)
    assert current.control == "automation" and current.failure == "desktop_grant_failed"
    assert [type(call) for call in calls] == [wire.Describe, wire.Inspect, wire.Settle]
    assert calls[1].operation == "revoke"
    assert calls[1].generation == calls[2].generation == guest.generation != GENERATION
    assert guest.revocations == {grant_id: human.episode}
    guest.settle.assert_awaited_once()


async def test_supervisor_restart_cleanup_failure_keeps_computer_blocked_until_retry(
    service, desktop, monkeypatch, tmp_path
):
    from a13n_harness.environment.computer import ComputerCall
    from a13n_harness.environment.models import EnvironmentAction, EnvironmentError
    from a13n_service.runs.environments.desktop import admission

    lease, mount, state = await admitted(service, desktop)
    _, environment_id, actor, calls, _, _ = desktop
    human = await begin(service, desktop)
    guest = restarted_guest(desktop, monkeypatch, tmp_path)
    guest.settle.side_effect = RuntimeError("input cleanup unconfirmed")
    returned = await control.handback(
        service.runtime, actor, service.tenant.workspace_id, environment_id, if_match=etag(human.id, human.version)
    )
    assert returned.control == "returning" and returned.failure == "desktop_revoke_failed"
    assert isinstance(calls[-1], wire.Settle)
    with pytest.raises(EnvironmentError, match="human control"):
        await admission.admit(service.runtime, lease, mount, state, ComputerCall(EnvironmentAction.COMPUTER_CLICK))
    async with transaction(service.runtime.storage) as session:
        row = await session.get(DesktopControlRow, human.id)
        assert row.viewer is None and row.claim_id is None and row.due_at is not None
        row.due_at = None
    guest.settle.side_effect = None
    await control.reconcile(service.runtime, human.id)
    current = await control.get(service.runtime, actor, service.tenant.workspace_id, environment_id)
    assert current.control == "automation"
    assert guest.settle.await_count == 2
    await admission.admit(service.runtime, lease, mount, state, ComputerCall(EnvironmentAction.COMPUTER_OBSERVE))


async def test_supervisor_restart_cleanup_cannot_publish_past_fence(service, desktop, monkeypatch, tmp_path):
    _, environment_id, actor, _, _, _ = desktop
    human = await begin(service, desktop)
    guest = restarted_guest(desktop, monkeypatch, tmp_path)

    async def settle():
        async with transaction(service.runtime.storage) as session:
            row = await session.get(DesktopControlRow, human.id)
            row.generation += 1

    guest.settle.side_effect = settle
    returned = await control.handback(
        service.runtime, actor, service.tenant.workspace_id, environment_id, if_match=etag(human.id, human.version)
    )
    guest.settle.assert_awaited_once()
    assert returned.control == "returning"


async def test_grant_publication_waits_for_thread_before_locking_desktop(service, desktop):
    first, environment_id, _, _, _, state = desktop
    thread_id = first["run"]["thread_id"]
    storage = service.runtime.storage
    state["grant_entered"], state["grant_release"] = asyncio.Event(), asyncio.Event()

    async with asyncio.timeout(10), asyncio.TaskGroup() as tasks:
        takeover = tasks.create_task(begin(service, desktop))
        await state["grant_entered"].wait()
        async with transaction(storage) as registration:
            await lock(registration, ThreadRow, thread_id)
            control_id = await registration.scalar(
                select(DesktopControlRow.id).where(DesktopControlRow.controller_thread_id == thread_id)
            )
            assert control_id is not None
            blocker = await registration.scalar(text("SELECT pg_backend_pid()"))
            state["grant_release"].set()
            await wait_for_blocked_transaction(storage, blocker)
            # A concurrent worker can still proceed from its Thread lock to Environment and desktop.
            assert await registration.get(EnvironmentRow, environment_id, with_for_update={"nowait": True})
            assert await registration.get(DesktopControlRow, control_id, with_for_update={"nowait": True})
    assert takeover.result().control == "human"


async def test_return_during_possible_grant_fences_publication(service, desktop):
    _, environment_id, actor, _, grants, state = desktop
    state["grant_entered"], state["grant_release"] = asyncio.Event(), asyncio.Event()
    pending = asyncio.create_task(begin(service, desktop))
    await asyncio.wait_for(state["grant_entered"].wait(), 5)
    try:
        current = await control.get(service.runtime, actor, service.tenant.workspace_id, environment_id)
        returned = await control.handback(
            service.runtime,
            actor,
            service.tenant.workspace_id,
            environment_id,
            if_match=etag(current.id, current.version),
        )
        assert returned.control == "returning"
    finally:
        state["grant_release"].set()
    result = await asyncio.wait_for(pending, 5)
    assert result.control == "returning"
    await control.reconcile(service.runtime, result.id)
    assert all(item.state == "revoked" for item in grants.values())


async def test_read_only_view_does_not_start_control_lease(service, desktop):
    _, environment_id, actor, _, grants, _ = desktop
    read = await viewer.open_viewer(service.runtime, actor, service.tenant.workspace_id, environment_id, OpenViewer())
    assert read.mode == "view"
    idle = await control.get(service.runtime, actor, service.tenant.workspace_id, environment_id)
    assert idle.control == "automation" and idle.expires_at is None and idle.episode == 0
    human = await begin(service, desktop)
    assert human.control == "human"
    assert {item.mode for item in grants.values()} == {"view", "control"}


async def admitted(service, desktop):
    from a13n_service.runs.claim import claim
    from a13n_service.runs.schemas import EnvironmentMount

    first, environment_id, *_ = desktop
    (lease,) = await claim(service.runtime, worker_id="desktop-worker", worker_build="test", limit=1)
    mount = EnvironmentMount.model_validate(first["run"]["environment_mounts"][0])
    async with transaction(service.runtime.storage) as session:
        environment = await session.get(EnvironmentRow, environment_id)
        state = Handle.model_validate(environment.handle).state
    return lease, mount, state


async def test_takeover_allows_admitted_call_to_finish_and_blocks_later_calls(service, desktop):
    from a13n_harness.environment.computer import ComputerCall
    from a13n_harness.environment.models import EnvironmentAction, EnvironmentError
    from a13n_service.runs.environments.desktop import admission
    from a13n_service.runs.environments.desktop.tables import DesktopBlockedRow
    from sqlalchemy import select

    lease, mount, state = await admitted(service, desktop)
    call = ComputerCall(EnvironmentAction.COMPUTER_CLICK)
    entered, release = asyncio.Event(), asyncio.Event()
    finished = []

    async def invoke():
        async with admission.operation(service.runtime, lease, mount, state, call):
            entered.set()
            await release.wait()
            finished.append(True)

    pending = asyncio.create_task(invoke())
    await asyncio.wait_for(entered.wait(), 5)
    try:
        human = await begin(service, desktop)
        assert human.control == "human" and desktop[4]
        assert not pending.done()
        for _ in range(2):
            with pytest.raises(EnvironmentError, match="human control"):
                await admission.admit(
                    service.runtime, lease, mount, state, ComputerCall(EnvironmentAction.COMPUTER_CLICK)
                )
    finally:
        release.set()
        await asyncio.wait_for(pending, 5)
    assert finished == [True]
    async with transaction(service.runtime.storage) as session:
        registrations = list(await session.scalars(select(DesktopBlockedRow)))
        assert len(registrations) == 1
        assert registrations[0].run_id == lease.run_id
        assert registrations[0].mount == mount.model_dump(mode="json")


async def test_provider_error_does_not_block_takeover(service, desktop):
    from a13n_harness.environment.computer import ComputerCall
    from a13n_harness.environment.models import EnvironmentAction, EnvironmentError
    from a13n_service.runs.environments.desktop import admission

    lease, mount, state = await admitted(service, desktop)
    call = ComputerCall(EnvironmentAction.COMPUTER_CLICK)
    with pytest.raises(EnvironmentError, match="Provider refused input"):
        async with admission.operation(service.runtime, lease, mount, state, call):
            raise EnvironmentError(
                "Provider refused input",
                code="environment_operation_failed",
                details={"dispatch_stage": "dispatched"},
            )
    assert (await begin(service, desktop)).control == "human"


async def test_abandoned_computer_call_does_not_poison_later_takeover_or_retirement(service, desktop):
    from a13n_harness.environment.computer import ComputerCall
    from a13n_harness.environment.models import EnvironmentAction
    from a13n_service.runs.environments import lifecycle
    from a13n_service.runs.environments.desktop import admission
    from a13n_service.runs.schemas import Outcome
    from a13n_service.runs.seal import seal_attempt
    from sqlalchemy import select

    lease, mount, state = await admitted(service, desktop)
    await admission.admit(service.runtime, lease, mount, state, ComputerCall(EnvironmentAction.COMPUTER_CLICK))
    human = await begin(service, desktop)
    assert human.control == "human"
    async with transaction(service.runtime.storage) as session:
        row = await session.get(DesktopControlRow, human.id)
        row.expires_at = await now(session) - timedelta(seconds=1)
        row.due_at = None
    await control.reconcile(service.runtime, human.id)
    assert (
        await control.get(service.runtime, desktop[2], service.tenant.workspace_id, desktop[1])
    ).control == "automation"
    response = await service.client.post(f"{service.api}/runs/{lease.run_id}/cancel")
    assert response.status_code == 200, response.text
    async with transaction(service.runtime.storage) as session:
        assert await session.scalar(select(lifecycle.in_use(mount.environment_id)))
    await seal_attempt(service.runtime, lease, Outcome.cancelled())
    async with transaction(service.runtime.storage) as session:
        assert not await session.scalar(select(lifecycle.in_use(mount.environment_id)))


async def test_control_sweep_revokes_without_a_live_run(service, desktop):
    from a13n_service.runs.environments.desktop.maintenance import Maintenance

    _, environment_id, actor, _, grants, _ = desktop
    human = await begin(service, desktop)
    async with transaction(service.runtime.storage) as session:
        row = await session.get(DesktopControlRow, human.id)
        row.due_at = None
        row.expires_at = await now(session) - timedelta(seconds=1)
    sweep = Maintenance(service.runtime)
    await sweep()
    (work,) = [task for task in service.runtime.tasks.pending if task.get_name() == f"desktop-control-{human.id}"]
    await asyncio.wait_for(work, 5)
    assert not sweep.inflight
    result = await control.get(service.runtime, actor, service.tenant.workspace_id, environment_id)
    assert result.control == "automation"
    assert all(item.state == "revoked" for item in grants.values())


async def test_native_alias_is_retained_by_control_and_read_only_view(service, desktop):
    from a13n_service.runs.environments import lifecycle
    from a13n_service.runs.environments.desktop.tables import DesktopViewerRow
    from sqlalchemy import select, update

    _, environment_id, actor, *_ = desktop
    async with transaction(service.runtime.storage) as session:
        original = await session.get(EnvironmentRow, environment_id)
        template_id, handle, provider = original.template_id, original.handle, original.provider_identity
    response = await service.client.post(f"{service.api}/environments", json={"template_id": template_id})
    assert response.status_code == 201, response.text
    alias_id = response.json()["id"]
    async with transaction(service.runtime.storage) as session:
        alias = await session.get(EnvironmentRow, alias_id)
        alias.status, alias.handle, alias.provider_identity = "ready", handle, provider
        alias.operation_id = alias.operation_started_at = None
    # The alias has no Run. Its native desktop still has to remain alive while a viewer owns it.
    await viewer.open_viewer(service.runtime, actor, service.tenant.workspace_id, environment_id, OpenViewer())
    async with transaction(service.runtime.storage) as session:
        assert await session.scalar(select(lifecycle.in_use(alias_id)))
        await session.execute(update(DesktopViewerRow).values(expires_at=await now(session) - timedelta(seconds=1)))
    async with transaction(service.runtime.storage) as session:
        assert not await session.scalar(select(lifecycle.in_use(alias_id)))
    human = await begin(service, desktop)
    alias_control = await control.get(service.runtime, actor, service.tenant.workspace_id, alias_id)
    assert alias_control.id == human.id
    async with transaction(service.runtime.storage) as session:
        assert await session.scalar(select(lifecycle.in_use(alias_id)))
    await control.handback(
        service.runtime, actor, service.tenant.workspace_id, alias_id, if_match=etag(human.id, human.version)
    )
    async with transaction(service.runtime.storage) as session:
        assert not await session.scalar(select(lifecycle.in_use(alias_id)))


async def test_http_control_is_independent_of_resume_and_keeps_credentials_out_of_metadata(service, desktop, runs_kit):
    first, environment_id, *_ = desktop
    root = f"{service.api}/environments/{environment_id}"
    initial = await service.client.get(root + "/desktop-control")
    assert initial.status_code == 200, initial.text
    assert initial.headers["etag"] == etag(initial.json()["id"], initial.json()["version"])
    body = {"thread_id": first["run"]["thread_id"]}
    missing = await service.client.post(root + "/desktop-control/takeover", json=body)
    assert missing.status_code == 428, missing.text
    human = await service.client.post(
        root + "/desktop-control/takeover", json=body, headers={"If-Match": initial.headers["etag"]}
    )
    assert human.status_code == 200, human.text
    assert human.json()["control"] == "human"
    assert "password" not in human.text and "websocket" not in human.text
    renewed = await service.client.post(
        root + "/desktop-control/renew",
        json={
            "generation": human.json()["generation"],
            "episode": human.json()["episode"],
            "lease_seconds": 600,
        },
    )
    assert renewed.status_code == 200, renewed.text
    opened = await service.client.post(
        root + "/desktop-viewer",
        json={
            "mode": "control",
            "generation": human.json()["generation"],
            "episode": human.json()["episode"],
        },
    )
    assert opened.status_code == 200, opened.text
    assert opened.headers["cache-control"] == "no-store"
    assert opened.json()["password"] == "password"
    returned = await service.client.post(
        root + "/desktop-control/handback", headers={"If-Match": renewed.headers["etag"]}
    )
    assert returned.status_code == 200, returned.text
    assert returned.json()["control"] == "automation"
    run = await runs_kit.get_run(service, first["run"]["id"])
    assert run["status"] == first["run"]["status"] == "accepted"


def test_desktop_control_and_viewer_routes_are_not_admitted_to_mcp():
    from a13n_service.runs.environments.desktop.routes import router
    from fastapi.routing import APIRoute

    assert len(router.routes) == 5
    assert all(
        isinstance(route, APIRoute) and not (route.openapi_extra or {}).get("x-a13n-mcp") for route in router.routes
    )


async def test_live_capture_watches_takeover_without_tools_and_only_counts_stable_delivery(service, desktop):
    from contextlib import suppress
    from types import SimpleNamespace

    from a13n_service.infra import outbox
    from a13n_service.runs.environments.desktop.delivery import handbacks
    from a13n_service.runs.environments.desktop.freshness import Freshness
    from a13n_service.runs.environments.desktop.live import Capture
    from a13n_service.runs.environments.desktop.tables import DesktopBlockedRow
    from sqlalchemy import select

    lease, mount, state = await admitted(service, desktop)
    root = SimpleNamespace(runtime=service.runtime, lease=lease, mount=mount, management_state=state)
    provenance = Freshness(realtime=True)
    capture = Capture(root, provenance)
    paused = asyncio.Event()

    class Controller:
        async def pause(self):
            paused.set()

        async def resume(self):
            paused.clear()

    controller = Controller()
    await capture.reconcile(controller)
    async with capture.frame_delivery() as allowed:
        assert allowed
    assert not provenance.streamed

    human = await begin(service, desktop)
    watcher = asyncio.create_task(capture.watch(controller))
    try:
        # Watcher observes the episode before any Computer calls or frame callbacks.
        async with asyncio.timeout(3):
            await paused.wait()
            while True:
                async with transaction(service.runtime.storage) as session:
                    row = await session.scalar(
                        select(DesktopBlockedRow).where(DesktopBlockedRow.run_id == lease.run_id)
                    )
                if row is not None:
                    break
                await asyncio.sleep(0.01)
        assert row.episode == human.episode
        async with capture.frame_delivery() as allowed:
            assert not allowed
        await control.handback(
            service.runtime, desktop[2], service.tenant.workspace_id, desktop[1], if_match=etag(human.id, human.version)
        )
        (event,) = await outbox.claim(
            service.runtime.storage, "desktop_handback", owner="test", limit=10, lease_seconds=60, max_attempts=12
        )
        await handbacks(service.runtime)(event)
        await capture.reconcile(controller)
        assert not paused.is_set()

        with pytest.raises(RuntimeError, match="send failed"):
            async with capture.frame_delivery() as allowed:
                assert allowed
                raise RuntimeError("send failed")
        assert not provenance.streamed
        async with capture.frame_delivery() as allowed:
            assert allowed
        assert tuple(provenance.streamed.values()) == ((human.id, human.generation, human.episode),)
        async with capture.frame_delivery() as allowed:
            assert allowed
            retaken = await begin(service, desktop)
        assert tuple(provenance.streamed.values()) == ((human.id, human.generation, human.episode),)
        assert retaken.episode == human.episode + 1
        async with capture.frame_delivery() as allowed:
            assert not allowed
    finally:
        watcher.cancel()
        with suppress(asyncio.CancelledError):
            await watcher


async def returned_notice(service, desktop):
    from a13n_harness.environment.computer import ComputerCall
    from a13n_harness.environment.models import EnvironmentAction, EnvironmentError
    from a13n_service.infra import outbox
    from a13n_service.runs.environments.desktop import admission

    lease, mount, state = await admitted(service, desktop)
    human = await begin(service, desktop)
    for _ in range(2):
        with pytest.raises(EnvironmentError):
            await admission.admit(
                service.runtime, lease, mount, state, ComputerCall(EnvironmentAction.COMPUTER_OBSERVE)
            )
    await control.handback(
        service.runtime, desktop[2], service.tenant.workspace_id, desktop[1], if_match=etag(human.id, human.version)
    )
    (notice,) = await outbox.claim(
        service.runtime.storage, "desktop_handback", owner="test", limit=10, lease_seconds=60, max_attempts=12
    )
    return lease, mount, notice


async def test_handback_delivers_once_across_retake(service, desktop, runs_kit):
    from a13n_service.runs import inbox
    from a13n_service.runs.environments.desktop import admission
    from a13n_service.runs.environments.desktop.context import project
    from a13n_service.runs.environments.desktop.delivery import handbacks
    from a13n_service.runs.environments.desktop.tables import DesktopBlockedRow
    from a13n_service.runs.notices import require_notice
    from a13n_service.runs.tables import InboxEntryRow, RunRow
    from sqlalchemy import select

    lease, mount, notice = await returned_notice(service, desktop)
    await begin(service, desktop)
    await handbacks(service.runtime)(notice)
    await handbacks(replace(service.runtime))(notice)
    entries = [item for item in await runs_kit.inbox(service, lease.thread_id) if item["kind"] == "desktop_handback"]
    assert len(entries) == 1
    async with transaction(service.runtime.storage) as session:
        entry = await session.get_one(InboxEntryRow, entries[0]["id"])
        run = await session.get_one(RunRow, lease.run_id)
        assert entry.input["mount"] == mount.model_dump(mode="json")
        assert inbox.steers_into(entry, run, run)
        await require_notice(session, service.runtime, entry)
        environment = await session.get_one(EnvironmentRow, desktop[1])
        state = Handle.model_validate(environment.handle).state
        registrations = list(await session.scalars(select(DesktopBlockedRow)))
        assert len(registrations) == 1
        assert registrations[0].episode == entry.input["episode"]
    current = await project(service.runtime.storage, {mount.name: state})
    assert current[0]["admission"] == "human_control"
    assert current[0]["episode"] == entry.input["episode"] + 1
    assert await admission.register_handback(service.runtime, lease, mount.name, state)
    async with transaction(service.runtime.storage) as session:
        registrations = list(await session.scalars(select(DesktopBlockedRow).order_by(DesktopBlockedRow.episode)))
        assert len(registrations) == 2
        assert registrations[0].entry_id == entry.id and registrations[0].expires_at is not None
        assert registrations[1].entry_id is None and registrations[1].expires_at is None


@pytest.mark.parametrize("change", ["authority", "target"])
async def test_obsolete_handback_is_suppressed_before_delivery(service, desktop, runs_kit, change):
    from a13n_service.runs.environments.desktop.delivery import handbacks
    from a13n_service.runs.environments.desktop.tables import DesktopBlockedRow

    lease, _, notice = await returned_notice(service, desktop)
    async with transaction(service.runtime.storage) as session:
        if change == "authority":
            from .test_platform_tools import set_role

            await set_role(session, service, "viewer")
        else:
            row = await session.get_one(EnvironmentRow, desktop[1])
            handle = Handle.model_validate(row.handle)
            handle.state.state["sandbox_id"] = "replaced-target"
            row.handle = handle.model_dump(mode="json")
    await handbacks(service.runtime)(notice)
    assert not [item for item in await runs_kit.inbox(service, lease.thread_id) if item["kind"] == "desktop_handback"]
    async with transaction(service.runtime.storage) as session:
        assert (await session.get_one(DesktopBlockedRow, notice.payload["registration_id"])).suppressed


async def test_idle_handback_inherits_origin_authority_and_mount_without_resume(service, desktop):
    from a13n_service.runs.attempts import AttemptControl
    from a13n_service.runs.environments.desktop.delivery import handbacks
    from a13n_service.runs.execute import _Attempt, _plan
    from a13n_service.runs.schemas import Outcome
    from a13n_service.runs.tables import RunRow, ThreadRow
    from a13n_service.tenancy.authorize import ExecutionAuthority

    lease, mount, notice = await returned_notice(service, desktop)
    plan = await _plan(service.runtime, lease)
    attempt = _Attempt(service.runtime, lease, AttemptControl(), plan)
    attempt.offers.requested = True
    await attempt._commit(
        plan.state,
        cursors={},
        snapshot=attempt._snapshot(),
        outcome=Outcome(status="completed", output="Other work finished"),
    )
    await handbacks(service.runtime)(notice)
    async with transaction(service.runtime.storage) as session:
        thread = await session.get_one(ThreadRow, lease.thread_id)
        successor = await session.get_one(RunRow, thread.current_run_id)
        origin = await session.get_one(RunRow, lease.run_id)
        assert successor.trigger == "desktop_handback"
        assert successor.principal_id == origin.principal_id
        assert ExecutionAuthority.model_validate(successor.authority) == ExecutionAuthority.model_validate(
            origin.authority
        )
        assert mount.model_dump(mode="json") in successor.environment_mounts
        assert successor.resume is None and successor.parent_run_id == origin.id


async def test_notice_locks_browser_before_desktop_targets(service, desktop, runs_kit, monkeypatch):
    from a13n_harness.capabilities.browser import BrowserHumanControl
    from a13n_service.infra import outbox
    from a13n_service.infra.db import lock
    from a13n_service.runs import notices
    from a13n_service.runs.browsers import admission as browser_admission
    from a13n_service.runs.browsers import delivery as browser_delivery
    from a13n_service.runs.browsers import lifecycle
    from a13n_service.runs.browsers.schemas import BrowserBinding
    from a13n_service.runs.browsers.tables import BrowserRow
    from a13n_service.runs.environments.desktop import delivery
    from a13n_service.runs.tables import InboxEntryRow
    from sqlalchemy import select

    from .test_browsers import command, setup

    _, browser = await setup(service, runs_kit)
    binding = BrowserBinding(browser_id=browser["id"])
    first = desktop[0]["run"]
    thread = await runs_kit.get_thread(service, first["thread_id"])
    response = await service.client.put(
        f"{service.api}/threads/{thread['id']}/browsers",
        json={"items": [binding.model_dump(mode="json")]},
        headers=runs_kit.if_match(thread),
    )
    assert response.status_code == 200, response.text
    await service.client.post(f"{service.api}/runs/{first['id']}/cancel")
    response = await runs_kit.submit(
        service, thread["id"], runs_kit.message({"id": first["agent_id"]}, "Use both targets")
    )
    assert response.status_code == 201, response.text
    thread = await runs_kit.get_thread(service, thread["id"])
    run = await runs_kit.get_run(service, thread["current_run_id"])
    desktop = ({"run": run}, *desktop[1:])
    lease, _, notice = await returned_notice(service, desktop)
    await lifecycle.prepare(service.runtime, service.tenant.workspace_id, browser["id"])
    await command(service, runs_kit, browser["id"], "takeover", thread_id=lease.thread_id)
    with pytest.raises(BrowserHumanControl):
        await browser_admission.admit(service.runtime, lease, binding)
    await command(service, runs_kit, browser["id"], "handback")
    (browser_notice,) = await outbox.claim(
        service.runtime.storage, "browser_handback", owner="test", limit=10, lease_seconds=60, max_attempts=12
    )
    await browser_delivery.handbacks(service.runtime)(browser_notice)
    await delivery.handbacks(service.runtime)(notice)
    acquired = []

    async def record(session, model, identity, **kwargs):
        result = await lock(session, model, identity, **kwargs)
        acquired.append((model, identity))
        return result

    for module in (notices, browser_delivery, delivery):
        monkeypatch.setattr(module, "lock", record)
    async with transaction(service.runtime.storage) as session:
        entries = list(
            await session.scalars(
                select(InboxEntryRow).where(
                    InboxEntryRow.thread_id == lease.thread_id, InboxEntryRow.kind.in_(notices.KINDS)
                )
            )
        )
        assert len(entries) == 2
        await notices.require_notices(session, service.runtime, entries)
    assert acquired[0] == (BrowserRow, browser["id"])
    browser_positions = [index for index, (model, _) in enumerate(acquired) if model is BrowserRow]
    environment_positions = [index for index, (model, _) in enumerate(acquired) if model is EnvironmentRow]
    assert max(browser_positions) < min(environment_positions)


async def test_full_inbox_defers_handback_without_losing_registration(service, desktop, monkeypatch):
    from unittest.mock import AsyncMock

    from a13n_service.infra import outbox
    from a13n_service.runs import inbox
    from a13n_service.runs.environments.desktop.delivery import handbacks
    from a13n_service.runs.environments.desktop.tables import DesktopBlockedRow

    _, _, notice = await returned_notice(service, desktop)
    monkeypatch.setattr(inbox, "has_room", AsyncMock(return_value=False))
    await handbacks(service.runtime)(notice)
    async with transaction(service.runtime.storage) as session:
        row = await session.get_one(DesktopBlockedRow, notice.payload["registration_id"])
        assert not row.suppressed and row.entry_id is None
        queued = await session.get_one(outbox.OutboxRow, notice.id)
        assert queued.status == "pending" and queued.last_error == "inbox_full"


async def test_pending_output_preserves_historical_desktop_wait_but_cannot_create_one():
    from a13n_service.runs.schemas import HistoricalDesktopPending, Pending
    from pydantic import ValidationError

    old = {"approvals": [], "calls": [], "desktop_control_id": "dtop_old"}
    assert HistoricalDesktopPending.model_validate(old).desktop_control_id == "dtop_old"
    with pytest.raises(ValidationError):
        Pending.model_validate(old)


async def test_pending_handback_retains_native_alias_until_suppressed(service, desktop):
    from a13n_service.runs.environments import lifecycle
    from a13n_service.runs.environments.desktop.delivery import suppress
    from sqlalchemy import select

    lease, _, _ = await returned_notice(service, desktop)
    async with transaction(service.runtime.storage) as session:
        original = await session.get_one(EnvironmentRow, desktop[1])
        template_id, handle, provider = original.template_id, original.handle, original.provider_identity
    response = await service.client.post(f"{service.api}/environments", json={"template_id": template_id})
    assert response.status_code == 201, response.text
    alias_id = response.json()["id"]
    async with transaction(service.runtime.storage) as session:
        alias = await session.get_one(EnvironmentRow, alias_id)
        alias.status, alias.handle, alias.provider_identity = "ready", handle, provider
        alias.operation_id = alias.operation_started_at = None
    async with transaction(service.runtime.storage) as session:
        assert await session.scalar(select(lifecycle.in_use(alias_id)))
        await suppress(session, lease.thread_id)
    async with transaction(service.runtime.storage) as session:
        assert not await session.scalar(select(lifecycle.in_use(alias_id)))


@pytest.mark.parametrize("same_target", [False, True])
async def test_computer_admission_is_scoped_to_native_target_across_threads(service, desktop, runs_kit, same_target):
    from a13n_harness.environment.computer import ComputerCall
    from a13n_harness.environment.models import EnvironmentAction, EnvironmentError
    from a13n_service.runs.environments.desktop import admission
    from a13n_service.runs.environments.desktop.tables import DesktopBlockedRow
    from sqlalchemy import select

    origin, environment_id, actor, *_ = desktop
    await admitted(service, desktop)
    human = await begin(service, desktop)
    async with transaction(service.runtime.storage) as session:
        original = await session.get_one(EnvironmentRow, environment_id)
        template_id, provider = original.template_id, original.provider_identity
        handle = Handle.model_validate(original.handle)
    if not same_target:
        handle.state.state["sandbox_id"] = "independent-desktop"
    response = await service.client.post(f"{service.api}/environments", json={"template_id": template_id})
    assert response.status_code == 201, response.text
    other_id = response.json()["id"]
    async with transaction(service.runtime.storage) as session:
        other = await session.get_one(EnvironmentRow, other_id)
        other.status, other.handle, other.provider_identity = "ready", handle.model_dump(mode="json"), provider
        other.operation_id = other.operation_started_at = None
    other_run = await runs_kit.start_thread(
        service,
        {"id": origin["run"]["agent_id"]},
        "Work independently",
        environments=[
            {
                "name": "workspace",
                "environment_id": other_id,
                "permission_ceiling": {"operations": ["environment.computer.observe"]},
            }
        ],
    )
    lease, mount, state = await admitted(service, (other_run, other_id))
    call = ComputerCall(EnvironmentAction.COMPUTER_OBSERVE)
    if same_target:
        with pytest.raises(EnvironmentError, match="human control"):
            await admission.admit(service.runtime, lease, mount, state, call)
    else:
        await admission.admit(service.runtime, lease, mount, state, call)
    async with transaction(service.runtime.storage) as session:
        registrations = list(await session.scalars(select(DesktopBlockedRow)))
        assert len(registrations) == int(same_target)
        if same_target:
            assert registrations[0].thread_id == lease.thread_id
            assert registrations[0].mount["environment_id"] == other_id
    assert (await control.get(service.runtime, actor, service.tenant.workspace_id, environment_id)).id == human.id


@pytest.mark.parametrize("failure", ["lost", "network"])
async def test_native_loss_retires_desktop_obligations_and_fences_aliases(service, desktop, failure):
    from a13n_harness.environment.computer import ComputerCall
    from a13n_harness.environment.errors import EnvironmentProviderErrorCategory, provider_error
    from a13n_harness.environment.models import EnvironmentAction, EnvironmentError
    from a13n_service.infra.errors import ServiceError
    from a13n_service.runs.environments import lifecycle, renewal
    from a13n_service.runs.environments.desktop import admission
    from a13n_service.runs.environments.desktop.tables import DesktopBlockedRow, DesktopViewerRow
    from sqlalchemy import select

    _, environment_id, actor, calls, *_ = desktop
    lease, mount, state = await admitted(service, desktop)
    call = ComputerCall(EnvironmentAction.COMPUTER_OBSERVE)
    await admission.admit(service.runtime, lease, mount, state, call)
    read = await viewer.open_viewer(service.runtime, actor, service.tenant.workspace_id, environment_id, OpenViewer())
    human = await begin(service, desktop)
    with pytest.raises(EnvironmentError):
        await admission.admit(service.runtime, lease, mount, state, call)
    async with transaction(service.runtime.storage) as session:
        original = await session.get(EnvironmentRow, environment_id)
        template_id, handle, provider = original.template_id, original.handle, original.provider_identity
        original.renew_at = await now(session)
    response = await service.client.post(f"{service.api}/environments", json={"template_id": template_id})
    assert response.status_code == 201, response.text
    alias_id = response.json()["id"]
    async with transaction(service.runtime.storage) as session:
        alias = await session.get(EnvironmentRow, alias_id)
        alias.status, alias.handle, alias.provider_identity = "ready", handle, provider
        alias.operation_id = alias.operation_started_at = None
        await session.flush()
        assert await session.scalar(select(lifecycle.in_use(alias_id)))
    claim = await renewal.claim(service.runtime, environment_id)
    assert claim is not None
    error = (
        RuntimeError("network unavailable")
        if failure == "network"
        else provider_error("e2b", "missing", EnvironmentProviderErrorCategory.MISSING)
    )
    before = len(calls)
    await renewal.publish(service.runtime, claim, error)
    await renewal.publish(service.runtime, claim, error)
    async with transaction(service.runtime.storage) as session:
        row = await session.get(DesktopControlRow, human.id)
        blocked = await session.scalar(select(DesktopBlockedRow).where(DesktopBlockedRow.control_id == row.id))
        reader = await session.scalar(select(DesktopViewerRow).where(DesktopViewerRow.control_id == row.id))
        if failure == "lost":
            assert row.generation == human.generation + 1
            assert row.control == "automation" and row.failure == "environment_lost"
            assert row.viewer is None and row.claim_id is None and row.due_at is None
            assert blocked.suppressed and blocked.entry_id is None
            assert reader.expires_at < read.expires_at
            assert not await session.scalar(select(lifecycle.in_use(alias_id)))
        else:
            assert row.generation == human.generation and row.control == "human"
            assert not blocked.suppressed
            assert await session.scalar(select(lifecycle.in_use(alias_id)))
    if failure == "lost":
        with pytest.raises(ServiceError, match="environment lost"):
            await viewer.open_viewer(service.runtime, actor, service.tenant.workspace_id, alias_id, OpenViewer())
        await control.reconcile(service.runtime, human.id)
        assert len(calls) == before


async def test_read_viewer_renews_one_identity_at_capacity(service, desktop):
    from a13n_service.runs.environments.desktop.tables import DesktopViewerRow
    from sqlalchemy import func, select

    _, environment_id, actor, calls, grants, _ = desktop
    readers = [
        await viewer.open_viewer(service.runtime, actor, service.tenant.workspace_id, environment_id, OpenViewer())
        for _ in range(16)
    ]
    original = readers[0]
    renewed = await viewer.open_viewer(
        service.runtime,
        actor,
        service.tenant.workspace_id,
        environment_id,
        OpenViewer(viewer_id=original.viewer_id),
    )
    assert renewed.viewer_id == original.viewer_id
    assert (renewed.websocket_url, renewed.password) == (original.websocket_url, original.password)
    assert renewed.expires_at >= original.expires_at
    assert len(grants) == 16
    assert {request.id for request in calls[-2:] if isinstance(request, wire.Grant)} == {original.viewer_id}
    async with transaction(service.runtime.storage) as session:
        assert await session.scalar(select(func.count()).select_from(DesktopViewerRow)) == 16


@pytest.mark.parametrize("change", ["expired", "authority"])
async def test_read_viewer_renewal_rechecks_authority_and_never_resurrects(service, desktop, change):
    from a13n_service.infra.errors import ServiceError
    from a13n_service.runs.environments.desktop.tables import DesktopViewerRow

    from .test_platform_tools import set_role

    _, environment_id, actor, calls, grants, _ = desktop
    original = await viewer.open_viewer(
        service.runtime, actor, service.tenant.workspace_id, environment_id, OpenViewer()
    )
    async with transaction(service.runtime.storage) as session:
        reader = await session.get(DesktopViewerRow, original.viewer_id)
        if change == "expired":
            reader.expires_at = await now(session) - timedelta(seconds=1)
        else:
            await set_role(session, service, "viewer")
    if change == "authority":
        async with transaction(service.runtime.storage) as session:
            actor = await principal_for(session, service.runtime.access, actor.id)
    before = len([request for request in calls if isinstance(request, wire.Grant)])
    with pytest.raises(ServiceError):
        await viewer.open_viewer(
            service.runtime,
            actor,
            service.tenant.workspace_id,
            environment_id,
            OpenViewer(viewer_id=original.viewer_id),
        )
    assert len(grants) == 1
    assert len([request for request in calls if isinstance(request, wire.Grant)]) == before


async def test_control_viewer_binds_connect_intent_to_initiating_episode(service, desktop):
    from a13n_service.infra.errors import ServiceError

    _, environment_id, actor, *_ = desktop
    first = await begin(service, desktop)
    intent = OpenViewer(mode="control", generation=first.generation, episode=first.episode)
    await control.handback(
        service.runtime, actor, service.tenant.workspace_id, environment_id, if_match=etag(first.id, first.version)
    )
    second = await begin(service, desktop)
    assert second.episode == first.episode + 1
    for body in [intent, OpenViewer(mode="control")]:
        with pytest.raises(ServiceError):
            await viewer.open_viewer(service.runtime, actor, service.tenant.workspace_id, environment_id, body)
    grant = await viewer.open_viewer(
        service.runtime,
        actor,
        service.tenant.workspace_id,
        environment_id,
        OpenViewer(mode="control", generation=second.generation, episode=second.episode),
    )
    assert grant.episode == second.episode


async def test_loss_fences_inflight_viewer_publication(service, desktop):
    from a13n_harness.environment.errors import EnvironmentProviderErrorCategory, provider_error
    from a13n_service.infra.errors import ServiceError
    from a13n_service.runs.environments import renewal

    _, environment_id, actor, _, _, state = desktop
    initial = await control.get(service.runtime, actor, service.tenant.workspace_id, environment_id)
    state["grant_entered"], state["grant_release"] = asyncio.Event(), asyncio.Event()
    pending = asyncio.create_task(begin(service, desktop))
    await asyncio.wait_for(state["grant_entered"].wait(), 5)
    try:
        async with transaction(service.runtime.storage) as session:
            (await session.get(EnvironmentRow, environment_id)).renew_at = await now(session)
        claim = await renewal.claim(service.runtime, environment_id)
        assert claim is not None
        await renewal.publish(
            service.runtime, claim, provider_error("e2b", "missing", EnvironmentProviderErrorCategory.MISSING)
        )
    finally:
        state["grant_release"].set()
    with pytest.raises(ServiceError):
        await asyncio.wait_for(pending, 5)
    async with transaction(service.runtime.storage) as session:
        row = await session.get(DesktopControlRow, initial.id)
        assert row.generation == initial.generation + 1
        assert row.failure == "environment_lost" and row.viewer is None and row.claim_id is None


async def test_pending_takeover_completion_notifies_without_guest_dispatch(service, desktop, monkeypatch):
    from unittest.mock import AsyncMock

    from a13n_harness.environment.computer import ComputerCall
    from a13n_harness.environment.models import EnvironmentAction, EnvironmentError
    from a13n_service.infra import outbox
    from a13n_service.runs.environments.desktop import admission
    from a13n_service.runs.environments.desktop.delivery import handbacks
    from a13n_service.runs.environments.desktop.tables import DesktopBlockedRow
    from sqlalchemy import select

    lease, mount, state = await admitted(service, desktop)
    with monkeypatch.context() as patch:
        patch.setattr(control, "reconcile", AsyncMock())
        pending = await begin(service, desktop)
    assert pending.control == "draining" and not desktop[4]
    with pytest.raises(EnvironmentError, match="human control"):
        await admission.admit(service.runtime, lease, mount, state, ComputerCall(EnvironmentAction.COMPUTER_OBSERVE))
    await control.handback(
        service.runtime,
        desktop[2],
        service.tenant.workspace_id,
        desktop[1],
        if_match=etag(pending.id, pending.version),
    )
    returned = await control.get(service.runtime, desktop[2], service.tenant.workspace_id, desktop[1])
    assert returned.control == "automation" and not desktop[4]
    (notice,) = await outbox.claim(
        service.runtime.storage, "desktop_handback", owner="test", limit=10, lease_seconds=60, max_attempts=12
    )
    await handbacks(service.runtime)(notice)
    async with transaction(service.runtime.storage) as session:
        blocked = await session.scalar(select(DesktopBlockedRow))
        assert not blocked.suppressed and blocked.entry_id is not None
        assert blocked.expires_at is not None
        row = await session.get_one(DesktopControlRow, pending.id)
        assert row.claim_id is None and row.grant_id is None and row.failure is None
    await admission.admit(service.runtime, lease, mount, state, ComputerCall(EnvironmentAction.COMPUTER_OBSERVE))


@pytest.mark.parametrize("transition", ["none", "takeover"])
async def test_observation_registration_requires_unchanged_automation_episode(service, desktop, transition):
    from a13n_harness.environment.computer import ComputerCall, ComputerScreenshot
    from a13n_harness.environment.models import EnvironmentAction
    from a13n_service.runs.environments.desktop import admission, freshness

    from .test_computer_freshness import observation

    lease, mount, state = await admitted(service, desktop)
    owner = freshness.Freshness()
    source = freshness.Invocation("agent", (), owner)
    token = freshness.current.set(source)
    try:
        call = ComputerCall(EnvironmentAction.COMPUTER_OBSERVE)
        async with admission.operation(service.runtime, lease, mount, state, call):
            call.result = ComputerScreenshot(observation().reference, b"captured-pixels")
            if transition == "takeover":
                await begin(service, desktop)
    finally:
        freshness.current.reset(token)
    if transition == "none":
        assert owner.observations["agent"][call.result.image_identifier].reference == call.result.observation
    else:
        assert owner.observations == {}


async def test_context_reads_current_alias_control_without_registering_or_creating_rows(service, desktop):
    from a13n_service.runs.environments.desktop.context import project
    from a13n_service.runs.environments.desktop.tables import DesktopBlockedRow
    from sqlalchemy import select

    async with transaction(service.runtime.storage) as session:
        environment = await session.get_one(EnvironmentRow, desktop[1])
        state = Handle.model_validate(environment.handle).state
    states = {"workspace": state, "alias": state}
    initial = await project(service.runtime.storage, states)
    assert [item["admission"] for item in initial] == ["open", "open"]
    async with transaction(service.runtime.storage) as session:
        assert not list(await session.scalars(select(DesktopControlRow)))
        assert not list(await session.scalars(select(DesktopBlockedRow)))
    human = await begin(service, desktop)
    blocked = await project(service.runtime.storage, states)
    assert [item["admission"] for item in blocked] == ["human_control", "human_control"]
    assert all(item["episode"] == human.episode for item in blocked)
    async with transaction(service.runtime.storage) as session:
        assert not list(await session.scalars(select(DesktopBlockedRow)))
        row = await session.get_one(DesktopControlRow, human.id)
        row.control = "automation"
        row.failure = "environment_lost"
    lost = await project(service.runtime.storage, states)
    assert [item["admission"] for item in lost] == ["unavailable", "unavailable"]
    assert all(set(item) == {"alias", "admission", "hint", "control", "generation", "episode"} for item in lost)


@pytest.mark.parametrize("failure", ["unknown_alias", "cancelled"])
async def test_explicit_notify_rechecks_authority_without_registering_on_failure(service, desktop, failure):
    from a13n_service.infra.errors import ServiceError
    from a13n_service.runs.attempts import LeaseLost
    from a13n_service.runs.environments.desktop import admission
    from a13n_service.runs.environments.desktop.tables import DesktopBlockedRow
    from a13n_service.runs.tables import RunRow
    from sqlalchemy import select

    lease, mount, state = await admitted(service, desktop)
    await begin(service, desktop)
    alias = mount.name
    async with transaction(service.runtime.storage) as session:
        run = await session.get_one(RunRow, lease.run_id)
        if failure == "unknown_alias":
            alias = "not-mounted"
        else:
            run.cancel_requested_at = await now(session)
    with pytest.raises((ServiceError, LeaseLost)):
        await admission.register_handback(service.runtime, lease, alias, state)
    async with transaction(service.runtime.storage) as session:
        assert not list(await session.scalars(select(DesktopBlockedRow)))


@pytest.mark.parametrize("desktop", [[]], indirect=True)
async def test_explicit_notify_requires_computer_mount_permission(service, desktop):
    from a13n_service.infra.errors import ServiceError
    from a13n_service.runs.environments.desktop.admission import register_handback
    from a13n_service.runs.environments.desktop.tables import DesktopBlockedRow
    from sqlalchemy import select

    lease, mount, state = await admitted(service, desktop)
    await begin(service, desktop)
    with pytest.raises(ServiceError, match="Computer use"):
        await register_handback(service.runtime, lease, mount.name, state)
    async with transaction(service.runtime.storage) as session:
        assert not list(await session.scalars(select(DesktopBlockedRow)))


def test_openapi_desktop_mutations_use_the_control_etag(service_app, settings):
    paths = service_app(role="control", settings=settings).openapi()["paths"]
    for action in ("takeover", "handback"):
        operation = paths[f"/api/v1/environments/{{environment_id}}/desktop-control/{action}"]["post"]
        assert operation["x-a13n-if-match"] == {"owner": "desktop_control", "required": True}
