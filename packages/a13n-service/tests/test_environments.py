"""Environments: templates, desired mounts frozen at acceptance, the fenced lifecycle, maintenance and use."""

import asyncio
import json
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import httpx2
import pytest
from a13n_service.distribution import OSS
from a13n_service.infra.db import transaction
from a13n_service.providers.registry import Registry
from a13n_service.resources.agents.routes import router as agents_router
from a13n_service.resources.assets.routes import router as assets_router
from a13n_service.resources.environment_templates.routes import router as templates_router
from a13n_service.resources.models.routes import router as models_router
from a13n_service.resources.providers.routes import router as providers_router
from a13n_service.resources.uploads.routes import router as uploads_router
from a13n_service.runs.attempts import Lease
from a13n_service.runs.claim import claim as claim_run
from a13n_service.runs.devices.routes import router as devices_router
from a13n_service.runs.environments import lifecycle
from a13n_service.runs.environments.execution import open_mounts
from a13n_service.runs.environments.external import seal
from a13n_service.runs.environments.lifecycle import Fault, Outcome, claim, perform, publish
from a13n_service.runs.environments.lifecycle import advance as dispatch_pending
from a13n_service.runs.environments.maintenance import maintain_environments
from a13n_service.runs.environments.provider_routes import router as lifecycle_router
from a13n_service.runs.environments.routes import router as environments_router
from a13n_service.runs.environments.schemas import DEFAULT_MOUNT_PERMISSIONS, MAX_MOUNTS
from a13n_service.runs.environments.tables import EnvironmentRow
from a13n_service.runs.provider_routes import router as deletion_router
from a13n_service.runs.routes import router as runs_router
from a13n_service.runs.schemas import EnvironmentMount
from a13n_service.runs.tables import RunRow, ThreadRow
from a13n_service.tenancy.access import principal_for
from a13n_service.tenancy.authorize import ExecutionAuthority, WorkspaceScope
from a13n_service.tenancy.member_routes import router as members_router
from sqlalchemy import select, text

from .conftest import domain_http, flushing_now
from .environments_support import (
    BACKEND,
    DEFAULT_SESSION,
    EXPIRING,
    FAKE,
    FakeRecipe,
    act,
    backdate,
    environment,
    expiring_template,
    follow_up,
    interrupt,
    new_thread,
    reason,
    reserve,
    start,
    unmount,
    with_fake_providers,
)

pytestmark = pytest.mark.anyio


@pytest.fixture
async def env(runtime):
    async with domain_http(
        runtime,
        providers_router,
        lifecycle_router,
        deletion_router,
        models_router,
        agents_router,
        uploads_router,
        assets_router,
        devices_router,
        runs_router,
        templates_router,
        environments_router,
        members_router,
    ) as served:
        yield await with_fake_providers(served)


async def test_volume_overrides_require_matching_template(env):
    # Rejected requests leave the same template available for the other override shape.
    for overrides, message in (
        ({"volume_mounts": {"/data": "project-a"}}, "Volume mounts require an E2B template"),
        ({"volumes": []}, "Volumes require a boxd, Daytona, or Modal template"),
    ):
        response = await env.client.post(
            f"{env.api}/environments",
            json={"template_id": env.template["id"], "recipe_overrides": overrides},
        )
        assert response.status_code == 400, response.text
        assert message in response.text


async def test_boxd_disk_selection_is_frozen_per_instance(service, runs_kit):
    await runs_kit.pause_sweeps(service)
    client, runtime = service.client, service.runtime
    provider = await client.post(
        "/api/v1/environment-providers",
        json={"type": "boxd", "name": "boxd", "config": {"region": "fra"}, "credential": {"api_key": "test"}},
    )
    assert provider.status_code == 201, provider.text
    default = {"disk_id": "default", "mount_path": "/home/boxd/data", "read_only": True}
    selected = default | {"disk_id": "instance", "read_only": False}

    async def make_template(name, recipe):
        template = await client.post(
            "/api/v1/environment-templates",
            json={"name": name, "provider_id": provider.json()["id"], "config": {"recipe": recipe}},
        )
        assert template.status_code == 201, template.text
        return {"template_id": template.json()["id"]}

    snapshot = await make_template("Snapshot", {"from_snapshot": "base"})
    rejected = await client.post("/api/v1/environments", json=snapshot | {"recipe_overrides": {"volumes": [selected]}})
    assert rejected.status_code == 400 and "snapshot" in rejected.text

    base = await make_template("Mounted", {"volumes": [default]})
    for overrides, expected in [({}, [default]), ({"volumes": []}, []), ({"volumes": [selected]}, [selected])]:
        instance = await client.post("/api/v1/environments", json=base | {"recipe_overrides": overrides})
        assert instance.status_code == 201, instance.text
        op = await claim(runtime, instance.json()["id"], owner="test")
        assert op.target.recipe.get("volumes", []) == expected

    async with transaction(runtime.storage) as session:
        original = await session.get_one(EnvironmentRow, op.environment_id)
        scope = WorkspaceScope(original.organization_id, original.workspace_id)
        principal = await principal_for(session, runtime.access, original.created_by_id, confinement=scope)
        replacement = await lifecycle.reserve(
            session, principal, scope, original.template_id, limit=20, replaces=original
        )
        await lifecycle.begin(session, replacement, "creating")
        identifier = replacement.id
    successor = await claim(runtime, identifier, owner="test")
    assert successor.target.recipe["volumes"] == [selected]


async def test_settled_candidate_query_matches_locked_rule(env):
    from a13n_service.infra.db import now

    instance = await reserve(env, env.template["id"])
    async with transaction(env.runtime.storage) as session:
        row = await session.get_one(EnvironmentRow, instance["id"])
        current = await now(session)
        for certainty in (None, "not_dispatched", "known", "unknown"):
            for claimed, unsettled in ((False, False), (False, True), (True, False), (True, True)):
                row.operation_unsettled = unsettled
                row.lease_owner = "worker" if claimed else None
                row.lease_token_hash = "test" if claimed else None
                row.lease_expires_at = current + timedelta(seconds=30) if claimed else None
                row.failure = (
                    None
                    if certainty is None
                    else {
                        "code": "test_failure",
                        "message": "Test failure",
                        "certainty": certainty,
                        "permanent": False,
                        "operation_id": row.operation_id,
                        "at": current.isoformat(),
                    }
                )
                await session.flush()
                expected = not claimed and not unsettled and certainty != "unknown"
                assert lifecycle.settled(row) is expected
                assert (
                    await session.scalar(select(lifecycle.settled_clause()).where(EnvironmentRow.id == row.id))
                    is expected
                )
                assert (
                    await session.scalar(select(~lifecycle.settled_clause()).where(EnvironmentRow.id == row.id))
                    is not expected
                )


async def test_templates_validate_their_provider_and_recipe(env) -> None:  # type: ignore[no-untyped-def]
    client, templates = env.client, f"{env.api}/environment-templates"
    invalid = await client.post(
        templates,
        json={"name": "Bad", "provider_id": env.provider["id"], "config": {"recipe": {"cpu": 2}}},
    )
    assert invalid.status_code == 400, invalid.text
    path = f"{templates}/{env.template['id']}"
    body = {"config": {"recipe": {"image": "next"}, "stop_after_seconds": 600}}
    assert (await client.patch(path, json=body)).status_code == 428
    stale = await client.patch(path, json=body, headers={"if-match": f'"{env.template["id"]}:0"'})
    assert stale.status_code == 412
    current = (await client.get(path)).headers["etag"]
    updated = await client.patch(path, json=body, headers={"if-match": current})
    assert updated.status_code == 200 and updated.json()["config"]["recipe"] == {"image": "next"}
    disabled = await client.patch(path, json={"enabled": False}, headers={"if-match": updated.headers["etag"]})
    assert disabled.status_code == 200 and not disabled.json()["enabled"]
    # A disabled template refuses the primary sandbox a new thread would reserve: the entry fails in place.
    refused = await start(env)
    assert refused["run"] is None and refused["entry"]["failure"]["code"] == "disabled"


async def test_acceptance_freezes_mounts_and_edits_follow_the_thread_version(env) -> None:  # type: ignore[no-untyped-def]
    client = env.client
    first = await start(env)
    thread_id, run = first["thread"]["id"], first["run"]
    [primary] = run["environment_mounts"]
    assert primary["name"] == "workspace" and primary["working_directory"] is None
    assert (await environment(env, primary["environment_id"]))["status"] == "reserved"
    mounts = f"{env.api}/threads/{thread_id}/environments"
    listing = await client.get(mounts)
    assert [item["name"] for item in listing.json()["items"]] == ["workspace"]
    version = listing.headers["etag"]

    other = (await start(env, "another"))["run"]["environment_mounts"][0]["environment_id"]
    body = {"name": "data", "environment_id": other, "working_directory": "/work/data"}
    assert (await client.post(mounts, json=body)).status_code == 428
    assert (await client.post(mounts, json={**body, "working_directory": "/work/../etc"})).status_code == 400
    added = await client.post(mounts, json=body, headers={"if-match": version})
    assert added.status_code == 201 and added.headers["etag"] != version
    assert (await client.post(mounts, json=body, headers={"if-match": version})).status_code == 412
    again = await client.post(mounts, json=body, headers={"if-match": added.headers["etag"]})
    assert again.status_code == 409 and again.json()["error"]["code"] == "already_exists"
    twice = await client.post(mounts, json={**body, "name": "copy"}, headers={"if-match": added.headers["etag"]})
    assert twice.status_code == 201, twice.text
    assert twice.json()["session_binding"] == added.json()["session_binding"] == "default"
    copy_removed = await client.delete(f"{mounts}/copy", headers={"if-match": twice.headers["etag"]})
    assert copy_removed.status_code == 204
    removed = await client.delete(f"{mounts}/data", headers={"if-match": copy_removed.headers["etag"]})
    assert removed.status_code == 204
    assert (await client.delete(f"{mounts}/data", headers={"if-match": removed.headers["etag"]})).status_code == 404
    # The accepted run keeps the set frozen at its acceptance.
    frozen = await client.get(f"{env.api}/runs/{run['id']}")
    assert frozen.json()["environment_mounts"] == run["environment_mounts"]
    changed = {**body, "working_directory": "/work/next"}
    added_again = await client.post(mounts, json=changed, headers={"if-match": removed.headers["etag"]})
    assert added_again.status_code == 201, added_again.text
    await interrupt(env, run["id"])
    next_run = await follow_up(env, thread_id, "use next directory")
    assert next_run.status_code == 201, next_run.text
    assert {
        **changed,
        **DEFAULT_SESSION,
        "permission_ceiling": DEFAULT_MOUNT_PERMISSIONS.model_dump(mode="json"),
    } in next_run.json()["run"]["environment_mounts"]
    assert (await client.get(f"{env.api}/runs/{run['id']}")).json()["environment_mounts"] == run["environment_mounts"]


async def test_a_reserved_sandbox_is_created_by_maintenance_and_mounted_by_a_new_thread(env, monkeypatch) -> None:
    monkeypatch.setattr(lifecycle, "now", flushing_now)
    client, environments = env.client, f"{env.api}/environments"
    sandbox = await reserve(env, env.template["id"])
    assert (sandbox["status"], sandbox["template_id"], sandbox["name"]) == ("creating", env.template["id"], "Box")
    assert sandbox["operation_id"] and sandbox["operation_started_at"]
    assert sandbox["device_id"] is None and sandbox["owner_principal_id"] is None
    await maintain_environments(env.runtime, owner="sweep")
    assert (await environment(env, sandbox["id"]))["status"] == "ready"
    assert BACKEND.instances == {sandbox["id"]: "running"}

    # Mounted as `workspace` by a new thread, it replaces the primary sandbox the agent's template would reserve.
    mounts = [
        {
            "name": "workspace",
            "environment_id": sandbox["id"],
            "working_directory": "/work/app",
            "permission_ceiling": DEFAULT_MOUNT_PERMISSIONS.model_dump(mode="json"),
        }
    ]
    submitted = await start(env, environments=mounts)
    assert submitted["run"]["environment_mounts"] == [{**mount, **DEFAULT_SESSION} for mount in mounts]
    listing = await client.get(f"{env.api}/threads/{submitted['thread']['id']}/environments")
    assert listing.json()["items"] == [
        {**mount, "session_binding": "default", "desktop_enabled": False} for mount in mounts
    ]
    assert [item["id"] for item in (await client.get(environments)).json()["items"]] == [sandbox["id"]]

    # Initial mounts take the checks of mount edits, and a refused one stores nothing.
    retired = await reserve(env, env.template["id"])
    code, body = await act(env, "DELETE", retired["id"])
    assert (code, body["status"]) == (202, "deleted")
    for initial, status, refusal in (
        ([{"name": "data", "environment_id": sandbox["id"]}] * 2, 409, "already_exists"),
        ([{"name": "data", "environment_id": retired["id"]}], 409, "environment_deleted"),
        ([{"name": "data", "environment_id": f"env_{uuid4().hex}"}], 404, "not_found"),
        ([{"name": "data", "environment_id": sandbox["id"], "working_directory": "/work/../etc"}], 400, None),
    ):
        refused = await new_thread(env, "refused", environments=initial)
        error = refused.json()["error"]
        assert refused.status_code == status and refusal in {None, error["code"], error["details"].get("reason")}, error
    assert len((await client.get(f"{env.api}/threads")).json()["items"]) == 1

    # An unmounted sandbox follows its template's idle policy: deleted once idle past `delete_after_seconds`.
    spare = await reserve(env, env.template["id"], name="spare")
    await maintain_environments(env.runtime, owner="sweep")
    assert (await environment(env, spare["id"]))["status"] == "ready"
    template = f"{env.api}/environment-templates/{env.template['id']}"
    etag = (await client.get(template)).headers["etag"]
    policy = {"config": {"delete_after_seconds": 3600}}
    updated = await client.patch(template, json=policy, headers={"if-match": etag})
    assert updated.status_code == 200, updated.text
    await backdate(env, spare["id"], last_used_at=timedelta(hours=2))
    await backdate(env, sandbox["id"], last_used_at=timedelta(hours=2))
    await maintain_environments(env.runtime, owner="sweep")
    assert (await environment(env, spare["id"]))["status"] == "deleted"
    assert (await environment(env, sandbox["id"]))["status"] == "ready", "an accepted run uses it"

    # A disabled template refuses new sandboxes.
    disabled = await client.patch(template, json={"enabled": False}, headers={"if-match": updated.headers["etag"]})
    assert disabled.status_code == 200, disabled.text
    refused = await client.post(environments, json={"template_id": env.template["id"]})
    assert refused.status_code == 422 and refused.json()["error"]["code"] == "disabled", refused.text


async def test_a_fork_shares_its_origins_mounts_and_adds_its_own(env, scripted_model, runs_kit) -> None:  # type: ignore[no-untyped-def]
    # An agent without a template: its runs mount exactly what their threads name.
    agent = await runs_kit.create_agent(env, scripted_model)
    origin = await runs_kit.start_thread(env, agent, "hi")
    scripted_model.say("Hello")
    await (await runs_kit.attempt(env))
    first, second = [(await reserve(env, env.template["id"]))["id"] for _ in range(2)]
    thread = await runs_kit.get_thread(env, origin["thread"]["id"])
    added = await env.client.post(
        f"{env.api}/threads/{thread['id']}/environments",
        json={
            "name": "data",
            "environment_id": first,
            "session_binding": "analysis",
            "session_configuration": {"working_directory": "/analysis"},
            "permission_ceiling": {"operations": ["environment.computer.observe"]},
        },
        headers=runs_kit.if_match(thread),
    )
    assert added.status_code == 201, added.text

    async def fork(text: str, **fields: object) -> httpx2.Response:
        return await env.client.post(
            f"{env.api}/runs/{origin['run']['id']}/fork",
            json=runs_kit.message(agent, text, **fields),
            headers=runs_kit.fresh_key(),
        )

    def mounted(response: httpx2.Response) -> list[tuple[str, str]]:
        assert response.status_code == 201, response.text
        return [(mount["name"], mount["environment_id"]) for mount in response.json()["run"]["environment_mounts"]]

    extra = [{"name": "extra", "environment_id": second}]
    shared = await fork("shared", environments=extra)
    assert mounted(shared) == [("data", first), ("extra", second)]
    assert shared.json()["run"]["environment_mounts"][0]["permission_ceiling"] == {
        "operations": ["environment.computer.observe"]
    }
    shared_mount = shared.json()["run"]["environment_mounts"][0]
    assert shared_mount["session_binding"] == "analysis"
    assert shared_mount["session_configuration"]["working_directory"] == "/analysis"
    assert shared_mount["session_version"] == 1
    from a13n_service.runs.environments.tables import ThreadSessionBindingRow

    async with transaction(env.runtime.storage) as db:
        original = await db.get_one(ThreadSessionBindingRow, (thread["id"], first, "analysis"))
        copied = await db.get_one(ThreadSessionBindingRow, (shared.json()["thread"]["id"], first, "analysis"))
        assert original.head is None
        assert copied.configuration == original.configuration
        assert copied.head["session"] is None
    primary = [{"name": "workspace", "environment_id": second}]
    assert mounted(await fork("fresh", fresh_environments=True, environments=primary)) == [("workspace", second)]
    clash = await fork("clash", environments=[{"name": "data", "environment_id": second}])
    assert clash.status_code == 409 and clash.json()["error"]["code"] == "already_exists", clash.text


async def test_stop_and_delete_wait_for_active_use_and_a_run_restarts_a_stopped_sandbox(env) -> None:  # type: ignore[no-untyped-def]
    submitted = await start(env)
    run_id, environment_id = submitted["run"]["id"], submitted["run"]["environment_mounts"][0]["environment_id"]
    await advance(env.runtime, environment_id, owner="test")
    assert (await environment(env, environment_id))["status"] == "ready"
    assert BACKEND.instances == {environment_id: "running"}

    code, body = await act(env, "POST", f"{environment_id}/stop")
    assert (code, reason(body)) == (409, "in_use")
    code, body = await act(env, "DELETE", environment_id)
    assert (code, reason(body)) == (409, "mounted")

    await interrupt(env, run_id)
    code, body = await act(env, "POST", f"{environment_id}/stop")
    assert (code, body["status"]) == (202, "stopping") and body["operation_id"] is not None
    await advance(env.runtime, environment_id, owner="test")
    assert (await environment(env, environment_id))["status"] == "stopped"
    assert BACKEND.instances == {environment_id: "stopped"}

    # The next run's attempt starts the instance it mounts, then opens it without lifecycle authority.
    follow = await follow_up(env, submitted["thread"]["id"], "again")
    assert follow.status_code == 201, follow.text
    [lease] = await claim_run(env.runtime, worker_id="worker-test", worker_build="test", limit=1)
    mounts = await _prepare(env, lease)
    assert (await environment(env, environment_id))["status"] == "ready"
    assert BACKEND.instances == {environment_id: "running"}
    async with _open(env, lease, mounts) as opened:
        mount = opened["workspace"]
        assert mount.working_directory == "/work"
        assert mount.source.environment_id == environment_id


async def test_a_disabled_provider_still_stops_its_sandboxes(env) -> None:  # type: ignore[no-untyped-def]
    """Lifecycle maintenance reads the provider for no principal, enabled or not."""
    submitted = await start(env)
    run_id, environment_id = submitted["run"]["id"], submitted["run"]["environment_mounts"][0]["environment_id"]
    await advance(env.runtime, environment_id, owner="test")
    await interrupt(env, run_id)
    provider = f"{env.api}/environment-providers/{env.provider['id']}"
    current = (await env.client.get(provider)).headers["etag"]
    disabled = await env.client.patch(provider, json={"enabled": False}, headers={"if-match": current})
    assert disabled.status_code == 200, disabled.text

    code, body = await act(env, "POST", f"{environment_id}/stop")
    assert (code, body["status"]) == (202, "stopping")
    await advance(env.runtime, environment_id, owner="test")
    assert (await environment(env, environment_id))["status"] == "stopped"
    assert BACKEND.instances == {environment_id: "stopped"}


async def test_delete_never_retires_a_sandbox_its_type_cannot_destroy(env) -> None:  # type: ignore[no-untyped-def]
    """Retiring it would leave the instance running outside the Service, so deletion is refused instead."""
    submitted = await start(env)
    environment_id = submitted["run"]["environment_mounts"][0]["environment_id"]
    await advance(env.runtime, environment_id, owner="test")
    await interrupt(env, submitted["run"]["id"])
    await unmount(env, submitted["thread"]["id"])
    env.runtime = replace(env.runtime, registry=Registry.of((*OSS.providers, replace(FAKE, supports_destroy=False))))
    env.app.state.runtime = env.runtime

    code, body = await act(env, "DELETE", environment_id)
    assert (code, reason(body)) == (409, "destroy_unsupported")
    assert (await environment(env, environment_id))["status"] == "ready"
    assert BACKEND.instances == {environment_id: "running"}

    # Nor does its template's idle policy: maintenance only stops it.
    template = f"{env.api}/environment-templates/{env.template['id']}"
    etag = (await env.client.get(template)).headers["etag"]
    policy = {"config": {"delete_after_seconds": 3600}}
    assert (await env.client.patch(template, json=policy, headers={"if-match": etag})).status_code == 200
    await backdate(env, environment_id, last_used_at=timedelta(hours=2))
    await maintain_environments(env.runtime, owner="sweep")
    assert (await environment(env, environment_id))["status"] == "stopped"
    assert BACKEND.instances == {environment_id: "stopped"}


async def test_managed_sandboxes_are_bounded_per_workspace(env) -> None:  # type: ignore[no-untyped-def]
    limits = env.runtime.settings.environments.model_copy(update={"managed_count": 2})
    env.runtime = replace(env.runtime, settings=env.runtime.settings.model_copy(update={"environments": limits}))
    env.app.state.runtime = env.runtime
    reserved = await reserve(env, env.template["id"])
    await start(env)

    refused = await env.client.post(f"{env.api}/environments", json={"template_id": env.template["id"]})
    assert refused.status_code == 409 and reason(refused.json()) == "environment_limit", refused.text
    # Capacity is temporary: roll back the new Thread so the caller can retry its original request.
    failed = await new_thread(env, "one more")
    assert failed.status_code == 409 and reason(failed.json()) == "environment_limit", failed.text

    # A deleted instance no longer counts.
    code, body = await act(env, "DELETE", reserved["id"])
    assert (code, body["status"]) == (202, "deleted")
    assert (await reserve(env, env.template["id"]))["status"] == "creating"


async def test_acceptances_that_reserve_and_mount_in_one_workspace_do_not_deadlock(env, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """A new thread that mounts a sandbox and then reserves its primary, and a message whose run reserves a primary
    and then freezes that sandbox, lock in opposite orders. Neither waits for the other's sandbox lock: new use
    only share-locks a sandbox, and nothing that locks one exclusively reserves."""
    shared = await reserve(env, env.template["id"])
    data = {"name": "data", "environment_id": shared["id"]}
    # Thread Y mounts the shared sandbox and, without its primary, reserves a new one at its next acceptance.
    first = await start(env, "y", environments=[data])
    await interrupt(env, first["run"]["id"])
    await unmount(env, first["thread"]["id"])

    held, release = asyncio.Event(), asyncio.Event()
    original = lifecycle.advisory_lock

    async def holding(session, *key: str) -> None:  # type: ignore[no-untyped-def]
        await original(session, *key)
        if not held.is_set():
            held.set()
            await release.wait()

    monkeypatch.setattr(lifecycle, "advisory_lock", holding)
    body = {"agent_id": env.agent["id"], "input": {"content": [{"type": "text", "text": "again"}]}}
    message = asyncio.create_task(
        env.client.post(f"{env.api}/threads/{first['thread']['id']}/inbox", json=body, headers={"idempotency-key": "y"})
    )
    async with asyncio.timeout(10):
        await held.wait()
    # While the message's acceptance holds the reservation lock, a new thread that mounts the shared sandbox waits
    # to reserve its own primary.
    created = asyncio.create_task(new_thread(env, "x", environments=[data]))
    async with asyncio.timeout(10):
        while True:
            async with transaction(env.runtime.storage) as session:
                waiting = await session.scalar(
                    text(
                        "SELECT count(*) FROM pg_locks WHERE NOT granted"
                        " AND database = (SELECT oid FROM pg_database WHERE datname = current_database())"
                    )
                )
            if waiting:
                break
            await asyncio.sleep(0.02)
    release.set()
    for response in (await message, await created):
        assert response.status_code == 201 and response.json()["run"] is not None, response.text


async def test_new_use_of_a_sandbox_waits_for_no_reservation_and_no_other_use(env) -> None:  # type: ignore[no-untyped-def]
    """A run of a thread that already has its sandbox freezes it while another transaction reserves in the
    workspace and uses the same sandbox."""
    submitted = await start(env)
    thread_id, run_id = submitted["thread"]["id"], submitted["run"]["id"]
    environment_id = submitted["run"]["environment_mounts"][0]["environment_id"]
    await interrupt(env, run_id)
    async with transaction(env.runtime.storage) as session:
        await lifecycle.lock_reservations(session, env.tenant.workspace_id)
        await session.execute(
            select(EnvironmentRow.id).where(EnvironmentRow.id == environment_id).with_for_update(read=True)
        )
        async with asyncio.timeout(10):
            follow = await follow_up(env, thread_id, "again")
    assert follow.status_code == 201 and follow.json()["run"] is not None, follow.text


async def test_a_thread_mounts_a_bounded_number_of_environments(env) -> None:  # type: ignore[no-untyped-def]
    sandboxes = [(await reserve(env, env.template["id"]))["id"] for _ in range(MAX_MOUNTS + 1)]
    initial = [
        {"name": f"data{index}" if index else "workspace", "environment_id": environment_id}
        for index, environment_id in enumerate(sandboxes[:MAX_MOUNTS])
    ]
    extra = {"name": "extra", "environment_id": sandboxes[-1]}
    assert (await new_thread(env, "too many", environments=[*initial, extra])).status_code == 400

    thread_id = (await start(env, environments=initial))["thread"]["id"]
    mounts = f"{env.api}/threads/{thread_id}/environments"
    version = (await env.client.get(mounts)).headers["etag"]
    refused = await env.client.post(mounts, json=extra, headers={"if-match": version})
    assert refused.status_code == 409 and reason(refused.json()) == "mount_limit", refused.text


async def test_template_recipe_is_accepted_at_reservation(env):
    sandbox = await reserve(env, env.template["id"])
    template = f"{env.api}/environment-templates/{env.template['id']}"
    etag = (await env.client.get(template)).headers["etag"]
    patched = await env.client.patch(
        template, headers={"if-match": etag}, json={"enabled": True, "config": {"recipe": {"image": "new"}}}
    )
    assert patched.status_code == 200, patched.text
    operation = await claim(env.runtime, sandbox["id"], owner="test")
    assert operation.target.recipe["image"] == "base"
    newer = await reserve(env, env.template["id"])
    assert (await claim(env.runtime, newer["id"], owner="test")).target.recipe["image"] == "new"

    disabled_target = await reserve(env, env.template["id"])
    etag = (await env.client.get(template)).headers["etag"]
    disabled = await env.client.patch(
        template, headers={"if-match": etag}, json={"enabled": False, "config": {"recipe": {"image": "new"}}}
    )
    assert disabled.status_code == 200, disabled.text
    assert await claim(env.runtime, disabled_target["id"], owner="test") is None
    failure = (await environment(env, disabled_target["id"]))["failure"]
    assert failure["code"] == "environment_template_disabled" and failure["permanent"]


async def test_inline_creation_shares_the_managed_quota_and_requires_a_valid_recipe(env):
    limits = env.runtime.settings.environments.model_copy(update={"managed_count": 1})
    env.runtime = replace(env.runtime, settings=env.runtime.settings.model_copy(update={"environments": limits}))
    env.app.state.runtime = env.runtime
    url = f"{env.api}/environments"
    body = {"name": "Custom", "provider_id": env.provider["id"]}
    invalid = await env.client.post(url, json=body | {"recipe": {"unknown": True}})
    assert invalid.status_code == 400, invalid.text
    assert invalid.json()["error"]["details"]["fields"][0]["field"] == "recipe"
    invalid = await env.client.post(url, json=body | {"idle_policy": {}, "reclamation": {}})
    assert invalid.status_code == 400, invalid.text
    created = await env.client.post(url, json=body | {"recipe": {"image": "custom"}})
    assert created.status_code == 201, created.text
    value = created.json()
    assert (value["kind"], value["template_id"], value["idle_policy"]) == (
        "managed",
        None,
        {"stop_after_seconds": 1800, "delete_after_seconds": None},
    )
    assert "accepted_recipe" not in value
    refused = await env.client.post(url, json={"template_id": env.template["id"]})
    assert refused.status_code == 409 and reason(refused.json()) == "environment_limit"
    operation = await claim(env.runtime, value["id"], owner="test")
    assert operation.target.recipe["image"] == "custom"
    await publish(env.runtime, operation, await perform(env.runtime, operation))
    assert (await environment(env, value["id"]))["status"] == "ready"
    assert (await act(env, "DELETE", value["id"]))[0] == 202
    await maintain_environments(env.runtime, owner="sweep")
    assert (await environment(env, value["id"]))["status"] == "deleted"
    assert (await reserve(env, env.template["id"]))["status"] == "creating"


async def test_instance_idle_timers_override_and_reset_to_live_template(env):
    template_id = env.template["id"]
    inherited = await reserve(env, template_id)
    overridden = await reserve(env, template_id, idle_policy={"stop_after_seconds": None, "delete_after_seconds": None})
    inline = await env.client.post(
        f"{env.api}/environments",
        json={"name": "Custom", "provider_id": env.provider["id"], "idle_policy": {"delete_after_seconds": 60}},
    )
    assert inline.status_code == 201, inline.text
    inline_id = inline.json()["id"]
    assert inherited["idle_policy"] is None
    await maintain_environments(env.runtime, owner="create")
    for sandbox in (inherited["id"], overridden["id"], inline_id):
        await backdate(env, sandbox, last_used_at=timedelta(hours=4))
    template = f"{env.api}/environment-templates/{template_id}"
    change = await env.client.patch(
        template,
        headers={"if-match": (await env.client.get(template)).headers["etag"]},
        json={"config": {"stop_after_seconds": 60}},
    )
    assert change.status_code == 200, change.text
    await maintain_environments(env.runtime, owner="idle")
    assert (await environment(env, inherited["id"]))["status"] == "stopped"
    assert (await environment(env, overridden["id"]))["status"] == "ready"
    assert (await environment(env, inline_id))["status"] == "deleted"
    url = f"{env.api}/environments/{overridden['id']}"
    reset = await env.client.patch(
        url, json={"idle_policy": None}, headers={"if-match": (await env.client.get(url)).headers["etag"]}
    )
    assert reset.status_code == 200 and reset.json()["idle_policy"] is None, reset.text
    await maintain_environments(env.runtime, owner="idle")
    assert (await environment(env, overridden["id"]))["status"] == "stopped"


async def test_manual_start_requires_a_current_etag_and_dispatches_saved_handle(env):
    inline = await env.client.post(
        f"{env.api}/environments", json={"name": "Custom", "provider_id": env.provider["id"]}
    )
    assert inline.status_code == 201, inline.text
    instance = inline.json()["id"]
    url = f"{env.api}/environments/{instance}"
    code, body = await act(env, "POST", f"{instance}/start")
    assert (code, reason(body)) == (409, "environment_creating")
    clear = await env.client.patch(url, json={"idle_policy": None}, headers={"if-match": inline.headers["etag"]})
    assert clear.status_code == 400, clear.text
    await maintain_environments(env.runtime, owner="create")
    ready = await env.client.get(url)
    code, body = await act(env, "POST", f"{instance}/start")
    assert (code, reason(body)) == (409, "environment_ready")
    assert (await act(env, "POST", f"{instance}/stop"))[0] == 202
    await maintain_environments(env.runtime, owner="stop")
    stopped = await env.client.get(url)
    assert stopped.json()["status"] == "stopped"
    assert (await env.client.post(url + "/start")).status_code == 428
    stale = await env.client.post(url + "/start", headers={"if-match": ready.headers["etag"]})
    assert stale.status_code == 412, stale.text
    fresh = await env.client.post(url + "/start", headers={"if-match": stopped.headers["etag"]})
    assert fresh.status_code == 202, fresh.text
    assert fresh.json()["status"] == "starting" and fresh.json()["operation_id"]
    await maintain_environments(env.runtime, owner="start")
    assert (await environment(env, instance))["status"] == "ready"
    assert BACKEND.instances == {instance: "running"}


async def test_a_template_moved_to_another_provider_fails_its_uncreated_sandboxes(env) -> None:  # type: ignore[no-untyped-def]
    """A reservation keeps its provider; the recipe of another provider's template is never built on it."""
    sandbox = await reserve(env, env.template["id"])
    other = await env.client.post(f"{env.api}/environment-providers", json={"type": "fake", "name": "Other"})
    assert other.status_code == 201, other.text
    template = f"{env.api}/environment-templates/{env.template['id']}"
    etag = (await env.client.get(template)).headers["etag"]
    moved = await env.client.patch(template, json={"provider_id": other.json()["id"]}, headers={"if-match": etag})
    assert moved.status_code == 200, moved.text

    await maintain_environments(env.runtime, owner="sweep")
    failure = (await environment(env, sandbox["id"]))["failure"]
    assert (failure["code"], failure["permanent"]) == ("environment_template_moved", True), failure
    assert BACKEND.instances == {} and BACKEND.preparations == []


async def test_a_draining_worker_yields_while_a_sandbox_is_being_created(env, runs_kit) -> None:  # type: ignore[no-untyped-def]
    """Preparing mounts can wait minutes on a provider; a handoff ends the wait without charging an attempt."""
    run_id = (await start(env))["run"]["id"]
    async with asyncio.timeout(10):
        await (await runs_kit.attempt(env, handoff=True))
    assert (await runs_kit.get_run(env, run_id))["status"] == "accepted"
    attempts = (await env.client.get(f"{env.api}/runs/{run_id}/attempts")).json()["items"]
    assert [item["status"] for item in attempts] == ["yielded"]


async def test_each_async_edge_applies_its_own_environment_policy(env, scripted_model, runs_kit) -> None:  # type: ignore[no-untyped-def]
    """Edges pinning one revision still differ in what their children mount."""
    model = await runs_kit.create_model(env, scripted_model)
    unused_default = await reserve(env, env.template["id"])
    worker = await runs_kit.add_agent(
        env, "worker", model, instructions="Role: worker", default_environment_id=unused_default["id"]
    )
    pinned = {"agent_id": worker["id"], "revision_id": worker["default_revision_id"]}
    coordinator = await runs_kit.add_agent(
        env,
        "coordinator",
        model,
        instructions="Role: coordinator",
        default_environment_template_id=env.template["id"],
        subagents={
            "mode": "async",
            "named": {
                "researcher": {**pinned, "environment": {"mode": "none"}},
                "builder": {**pinned, "environment": {"mode": "shared"}},
                "tester": {**pinned, "environment": {"mode": "dedicated", "template_id": env.template["id"]}},
            },
        },
    )

    async def mounted(thread_id: str) -> list[dict]:
        return (await env.client.get(f"{env.api}/threads/{thread_id}/environments")).json()["items"]

    for skip_primary in (False, True):
        for name in ("researcher", "builder", "tester"):
            delegate = {"subagent_name": name, "prompt": "go"}
            scripted_model.call("delegate", delegate, call_id=f"call_{name}", to="Role: coordinator")
        scripted_model.say("Delegated", to="Role: coordinator")
        submitted = await runs_kit.start_thread(
            env,
            coordinator,
            "split the work",
            environments=[{"name": "workspace", "environment_id": unused_default["id"]}] if skip_primary else [],
            options={"environment": {"mode": "none"}} if skip_primary else {},
        )
        if not skip_primary:
            [primary] = submitted["run"]["environment_mounts"]
            await advance(env.runtime, primary["environment_id"], owner="test")
        await (await runs_kit.attempt(env))
        assert (await runs_kit.get_run(env, submitted["run"]["id"]))["status"] == "completed"

        async with transaction(env.runtime.storage) as session:
            spawned = await session.scalars(select(ThreadRow).where(ThreadRow.origin_run_id == submitted["run"]["id"]))
            children = {child.subagent: child.id for child in spawned}

        assert await mounted(children["researcher"]) == []
        assert bool(submitted["run"]["environment_mounts"]) == (not skip_primary)
        assert await mounted(children["builder"]) == ([] if skip_primary else await mounted(submitted["thread"]["id"]))
        [dedicated] = await mounted(children["tester"])
        [desired] = await mounted(submitted["thread"]["id"])
        assert dedicated["name"] == "workspace" and dedicated["environment_id"] != desired["environment_id"]
        # Prevent child runs from being claimed before the next coordinator run.
        async with transaction(env.runtime.storage) as session:
            from datetime import UTC, datetime

            from a13n_service.runs.tables import RunRow
            from sqlalchemy import update

            await session.execute(
                update(RunRow)
                .where(RunRow.thread_id.in_(list(children.values())), RunRow.status == "accepted")
                .values(available_at=datetime.now(UTC) + timedelta(hours=1))
            )


async def test_a_child_without_a_primary_gets_one_from_its_edge(env, scripted_model, runs_kit) -> None:  # type: ignore[no-untyped-def]
    """A dedicated child reserves a new primary from its edge's template; a shared child mounts its parent thread's
    current one, and none while the parent has none."""
    model = await runs_kit.create_model(env, scripted_model)
    worker = await runs_kit.add_agent(env, "worker", model, instructions="Role: worker")
    pinned = {"agent_id": worker["id"], "revision_id": worker["default_revision_id"]}
    coordinator = await runs_kit.add_agent(
        env,
        "coordinator",
        model,
        instructions="Role: coordinator",
        default_environment_template_id=env.template["id"],
        subagents={
            "mode": "async",
            "named": {
                "builder": {**pinned, "environment": {"mode": "shared"}},
                "tester": {**pinned, "environment": {"mode": "dedicated", "template_id": env.template["id"]}},
            },
        },
    )
    for name in ("builder", "tester"):
        delegate = {"subagent_name": name, "prompt": "go"}
        scripted_model.call("delegate", delegate, call_id=f"call_{name}", to="Role: coordinator")
    scripted_model.say("Delegated", to="Role: coordinator")
    submitted = await runs_kit.start_thread(env, coordinator, "split the work")
    parent = submitted["thread"]["id"]
    [primary] = submitted["run"]["environment_mounts"]
    await advance(env.runtime, primary["environment_id"], owner="test")
    await (await runs_kit.attempt(env))
    async with transaction(env.runtime.storage) as session:
        spawned = await session.scalars(select(ThreadRow).where(ThreadRow.origin_run_id == submitted["run"]["id"]))
        children = {child.subagent: (child.id, child.current_run_id) for child in spawned}
    for _, run_id in children.values():
        await interrupt(env, run_id)

    async def next_mounts(thread_id: str, agent: dict) -> list[dict]:
        """The mounts the thread's next run freezes; the run is then stopped."""
        response = await runs_kit.submit(env, thread_id, runs_kit.message(agent, "again"))
        assert response.status_code == 201, response.text
        await interrupt(env, response.json()["run"]["id"])
        return response.json()["run"]["environment_mounts"]

    tester, _ = children["tester"]
    [lost] = (await env.client.get(f"{env.api}/threads/{tester}/environments")).json()["items"]
    await unmount(env, tester)
    [restored] = await next_mounts(tester, worker)
    assert restored["name"] == "workspace"
    assert restored["environment_id"] not in {lost["environment_id"], primary["environment_id"]}

    builder, _ = children["builder"]
    await unmount(env, parent)
    await unmount(env, builder)
    assert await next_mounts(builder, worker) == [], "its parent has no primary to share yet"
    [renewed] = await next_mounts(parent, coordinator)
    assert renewed["environment_id"] != primary["environment_id"]
    assert await next_mounts(builder, worker) == [renewed]

    # A confirmed loss can replace a dedicated sandbox. A shared child must still refer to the parent's instance.
    for mount in (restored, renewed):
        await advance(env.runtime, mount["environment_id"], owner="test")
    async with transaction(env.runtime.storage) as session:
        for mount in (restored, renewed):
            row = await session.get_one(EnvironmentRow, mount["environment_id"])
            lifecycle.record_failure(row, lifecycle.LOST, row.created_at, unresolved=False)
    refused = await runs_kit.submit(env, builder, runs_kit.message(worker, "use shared sandbox"))
    assert refused.json()["entry"]["failure"]["code"] == "environment_lost"
    [replacement] = await next_mounts(tester, worker)
    assert replacement["environment_id"] != restored["environment_id"]


async def advance(runtime, environment_id: str, *, owner: str) -> None:
    """Explicitly prepare the reservation used by these lifecycle tests."""
    async with transaction(runtime.storage) as session:
        row = await session.get(EnvironmentRow, environment_id, with_for_update=True)
        if row.status == "reserved":
            await lifecycle.begin(session, row, "creating")
    await dispatch_pending(runtime, environment_id, owner=owner)


@asynccontextmanager
async def _open(env, lease, mounts=None):
    async with transaction(env.runtime.storage) as session:
        run = await session.get(RunRow, lease.run_id)
        assert run is not None
        scope = WorkspaceScope(run.organization_id, run.workspace_id)
        principal = await principal_for(session, env.runtime.access, run.principal_id, confinement=scope)
        authority = ExecutionAuthority.model_validate(run.authority)
        if mounts is None:
            mounts = [EnvironmentMount.model_validate(mount) for mount in run.environment_mounts]
    async with open_mounts(env.runtime, lease, principal, authority, mounts) as opened:
        yield opened


async def _prepare(env: SimpleNamespace, lease: Lease) -> list[EnvironmentMount]:
    async with _open(env, lease) as mounts:
        for mount in mounts.values():
            await mount.source.ensure_ready()
        return [mount.source.mount for mount in mounts.values()]


async def test_an_uncertain_operation_is_continued_never_replaced(env, caplog) -> None:  # type: ignore[no-untyped-def]
    submitted = await start(env)
    environment_id = submitted["run"]["environment_mounts"][0]["environment_id"]
    await interrupt(env, submitted["run"]["id"])
    thread = submitted["thread"]
    await unmount(env, thread["id"])

    # The instance is created, but the answer is lost: only the same operation may continue.
    BACKEND.lose_response = True
    await advance(env.runtime, environment_id, owner="test")
    lost = await environment(env, environment_id)
    assert lost["status"] == "creating" and lost["failure"]["certainty"] == "unknown"
    assert not lost["failure"]["permanent"] and BACKEND.instances == {environment_id: "running"}
    [failure] = [record for record in caplog.records if record.getMessage() == "Environment operation failed"]
    assert failure.environment_id == environment_id
    assert failure.operation_id == lost["failure"]["operation_id"]
    assert failure.phase == "creating"
    assert failure.exception_details[0]["frames"]
    assert failure.exc_info is None
    code, body = await act(env, "DELETE", environment_id)
    assert (code, reason(body)) == (409, "operation_unresolved")

    # A dispatcher claims the operation, calls the provider and dies before publishing.
    crashed = await claim(env.runtime, environment_id, owner="crashed")
    assert crashed is not None
    await perform(env.runtime, crashed)
    assert await claim(env.runtime, environment_id, owner="early") is None
    await backdate(env, environment_id, lease_expires_at=timedelta(seconds=1))
    await advance(env.runtime, environment_id, owner="recovery")
    ready = await environment(env, environment_id)
    assert ready["status"] == "ready" and ready["failure"] is None
    assert set(BACKEND.preparations) == {lost["operation_id"]} and len(BACKEND.preparations) == 3
    assert BACKEND.instances == {environment_id: "running"}

    # The crashed dispatcher's late answer is fenced out.
    await publish(env.runtime, crashed, Outcome(None, Fault("late", "late", "known", permanent=True)))
    assert (await environment(env, environment_id))["failure"] is None

    code, body = await act(env, "DELETE", environment_id)
    assert (code, body["status"]) == (202, "deleting")
    await advance(env.runtime, environment_id, owner="test")
    assert (await environment(env, environment_id))["status"] == "deleted" and BACKEND.instances == {}
    mounts = f"{env.api}/threads/{thread['id']}/environments"
    version = (await env.client.get(mounts)).headers["etag"]
    body = {"name": "old", "environment_id": environment_id}
    refused = await env.client.post(mounts, json=body, headers={"if-match": version})
    assert refused.status_code == 409 and reason(refused.json()) == "environment_deleted"


async def test_maintenance_stops_idle_sandboxes_and_deletes_them_with_their_mounts(env) -> None:  # type: ignore[no-untyped-def]
    submitted = await start(env)
    thread_id, environment_id = submitted["thread"]["id"], submitted["run"]["environment_mounts"][0]["environment_id"]
    await advance(env.runtime, environment_id, owner="test")
    assert (await environment(env, environment_id))["status"] == "ready"

    await backdate(env, environment_id, last_used_at=timedelta(hours=2))
    await maintain_environments(env.runtime, owner="sweep")
    assert (await environment(env, environment_id))["status"] == "ready", "an accepted run still uses it"

    await interrupt(env, submitted["run"]["id"])
    await maintain_environments(env.runtime, owner="sweep")
    assert (await environment(env, environment_id))["status"] == "stopped"
    assert BACKEND.instances == {environment_id: "stopped"}

    template = f"{env.api}/environment-templates/{env.template['id']}"
    etag = (await env.client.get(template)).headers["etag"]
    policy = {"config": {"delete_after_seconds": 3600}}
    assert (await env.client.patch(template, json=policy, headers={"if-match": etag})).status_code == 200
    async with transaction(env.runtime.storage) as session:
        await session.get(ThreadRow, thread_id, with_for_update=True)
        await maintain_environments(env.runtime, owner="sweep")
    assert (await environment(env, environment_id))["status"] == "stopped", "a thread locked elsewhere mounts it"
    await maintain_environments(env.runtime, owner="sweep")
    assert (await environment(env, environment_id))["status"] == "deleted" and BACKEND.instances == {}
    assert (await env.client.get(f"{env.api}/threads/{thread_id}/environments")).json()["items"] == []

    # Without its primary sandbox, the thread gets a new one at its next acceptance.
    next_run = await follow_up(env, thread_id, "again")
    assert next_run.status_code == 201, next_run.text
    [primary] = next_run.json()["run"]["environment_mounts"]
    assert primary["name"] == "workspace" and primary["environment_id"] != environment_id
    assert (await environment(env, primary["environment_id"]))["status"] == "reserved"


async def test_the_next_run_hears_once_which_mounts_changed(env, scripted_model, runs_kit) -> None:  # type: ignore[no-untyped-def]
    """The model reads the current mounts but not that its history's files are gone: the first input after a change
    says which names now mount another instance or none, hidden from viewers."""
    agent = await runs_kit.create_agent(env, scripted_model)
    first, second, data = [(await reserve(env, env.template["id"]))["id"] for _ in range(3)]
    await maintain_environments(env.runtime, owner="sweep")
    mounts = [{"name": "workspace", "environment_id": first}, {"name": "data", "environment_id": data}]
    started = await runs_kit.start_thread(env, agent, "hi", environments=mounts)
    thread_id = started["thread"]["id"]
    scripted_model.say("Hello")
    await (await runs_kit.attempt(env))
    assert "system-reminder" not in json.dumps((await scripted_model.request())["messages"])

    environments = f"{env.api}/threads/{thread_id}/environments"
    for name in ("workspace", "data"):
        thread = await runs_kit.get_thread(env, thread_id)
        assert (await env.client.delete(f"{environments}/{name}", headers=runs_kit.if_match(thread))).status_code == 204
    thread = await runs_kit.get_thread(env, thread_id)
    replaced = {"name": "workspace", "environment_id": second}
    assert (await env.client.post(environments, json=replaced, headers=runs_kit.if_match(thread))).status_code == 201
    reminder = "\n".join(
        [
            "<system-reminder>",
            "Changed since the previous turn of this conversation:",
            '- The environment mount "data" was removed.',
            '- The environment mount "workspace" is now a different environment. '
            "Files and processes from earlier turns are not in it.",
            "</system-reminder>",
        ]
    )
    changed = await runs_kit.submit(env, thread_id, runs_kit.message(agent, "again"))
    assert changed.status_code == 201, changed.text
    run_id = changed.json()["run"]["id"]
    scripted_model.say("Done")
    await (await runs_kit.attempt(env))
    sent = json.dumps((await scripted_model.request())["messages"])
    assert sent.count(json.dumps(reminder)[1:-1]) == 1 and sent.index("system-reminder") < sent.index("again")
    items = (await env.client.get(f"{env.api}/runs/{run_id}/items")).json()["items"]
    [notice] = [item["content"] for item in items if item["content"].get("text") == reminder]
    assert (notice["metadata"]["display"], notice["metadata"]["source_id"]) == (False, "a13n.service.reminder")

    # Its history keeps the reminder where it was read, and an unchanged run adds none.
    assert (await runs_kit.submit(env, thread_id, runs_kit.message(agent, "and again"))).status_code == 201
    scripted_model.say("Done")
    await (await runs_kit.attempt(env))
    assert json.dumps((await scripted_model.request())["messages"]).count("Changed since the previous turn") == 1


async def test_a_resume_after_an_idle_delete_reads_the_change_with_its_results(env, scripted_model, runs_kit) -> None:  # type: ignore[no-untyped-def]
    """Waiting is not use: the resume's calls run in a new primary sandbox, and the model reads why beside them."""
    review = {"name": "review", "description": "Ask a person to review", "parameters_json_schema": {"type": "object"}}
    agent = await runs_kit.create_agent(
        env, scripted_model, client_tools=[review], default_environment_template_id=env.template["id"]
    )
    started = await runs_kit.start_thread(env, agent, "Review it")
    [mount] = started["run"]["environment_mounts"]
    await maintain_environments(env.runtime, owner="sweep")
    scripted_model.call("review", {}, call_id="review")
    await (await runs_kit.attempt(env))
    await scripted_model.request()
    assert (await runs_kit.get_run(env, started["run"]["id"]))["status"] == "waiting"

    await backdate(env, mount["environment_id"], last_used_at=timedelta(hours=2))
    template = f"{env.api}/environment-templates/{env.template['id']}"
    etag = (await env.client.get(template)).headers["etag"]
    policy = {"config": {"delete_after_seconds": 3600}}
    assert (await env.client.patch(template, json=policy, headers={"if-match": etag})).status_code == 200
    await maintain_environments(env.runtime, owner="sweep")
    assert (await environment(env, mount["environment_id"]))["status"] == "deleted"

    results = {"approvals": {}, "calls": {"review": {"status": "returned", "value": {"approved": True}}}}
    resumed = await env.client.post(
        f"{env.api}/runs/{started['run']['id']}/resume", json=results, headers=runs_kit.fresh_key()
    )
    assert resumed.status_code == 201, resumed.text
    [primary] = resumed.json()["environment_mounts"]
    assert primary["name"] == "workspace" and primary["environment_id"] != mount["environment_id"]
    await maintain_environments(env.runtime, owner="sweep")
    scripted_model.say("Reviewed")
    await (await runs_kit.attempt(env))
    assert (await runs_kit.get_run(env, resumed.json()["id"]))["status"] == "completed"
    request = await scripted_model.request()
    reminder = "\n".join(
        [
            "<system-reminder>",
            "Changed since the previous turn of this conversation:",
            '- The environment mount "workspace" is now a different environment. '
            "Files and processes from earlier turns are not in it.",
            "</system-reminder>",
        ]
    )
    *_, result, notice = request["messages"]
    assert (result["role"], json.loads(result["content"])) == ("tool", {"approved": True})
    assert notice["role"] == "user" and json.dumps(reminder) in json.dumps(notice)


async def test_authorization_and_private_devices(env) -> None:  # type: ignore[no-untyped-def]
    client = env.client
    submitted = await start(env)
    environment_id = submitted["run"]["environment_mounts"][0]["environment_id"]
    thread = submitted["thread"]["id"]
    accounts = f"{env.workspace}/service-accounts"
    bearers = {}
    for role in ("viewer", "runner"):
        account = (await client.post(accounts, json={"name": role, "role": role})).json()
        key = await client.post(f"{accounts}/{account['id']}/keys", json={"name": role})
        bearers[role] = {"authorization": "Bearer " + key.json()["secret"]}

    assert (
        await client.post(f"{env.api}/environments/{environment_id}/computer/check", headers=bearers["viewer"])
    ).status_code == 403
    templates = f"{env.api}/environment-templates"
    body = {"name": "Other", "provider_id": env.provider["id"]}
    assert (await client.post(templates, json=body, headers=bearers["runner"])).status_code == 403
    assert (await client.get(templates, headers=bearers["viewer"])).status_code == 200
    etag = (await client.get(f"{env.api}/environments/{environment_id}")).headers["etag"]
    stop = await client.post(
        f"{env.api}/environments/{environment_id}/stop", headers={**bearers["runner"], "if-match": etag}
    )
    assert stop.status_code == 403
    start_refusal = await client.post(
        f"{env.api}/environments/{environment_id}/start", headers={**bearers["runner"], "if-match": etag}
    )
    assert start_refusal.status_code == 403
    inline = await client.post(
        f"{env.api}/environments", json=body | {"recipe": {"image": "custom"}}, headers=bearers["runner"]
    )
    assert inline.status_code == 403, inline.text

    # An external target registered by the administrator is private to them.
    device = f"env_{uuid4().hex}"
    async with transaction(env.runtime.storage) as session:
        target = EnvironmentRow(
            kind="external_http",
            id=device,
            organization_id=env.tenant.organization_id,
            workspace_id=env.tenant.workspace_id,
            device_id="laptop",
            endpoint="https://laptop.test",
            owner_principal_id=env.tenant.principal_id,
            name="laptop",
            status="ready",
            generation=0,
            created_by_id=env.tenant.principal_id,
        )
        target.token = seal(env.runtime.keys, target, "laptop-token")
        session.add(target)
    assert (
        await client.post(f"{env.api}/environments/{device}/computer/check", headers=bearers["runner"])
    ).status_code == 403

    assert (await environment(env, device))["device_id"] == "laptop"
    mounts = f"{env.api}/threads/{thread}/environments"
    version = (await client.get(mounts)).headers["etag"]
    attach = {"name": "data", "environment_id": device}
    # The viewer may not run; the runner may, but not on someone else's device, nor start a thread with it.
    for role in ("viewer", "runner"):
        refused = await client.post(mounts, json=attach, headers={**bearers[role], "if-match": version})
        assert refused.status_code == 403, role
    threads = f"{env.api}/threads"
    started = {"agent_id": env.agent["id"], "input": {"content": [{"type": "text", "text": "use it"}]}}
    refused = await client.post(
        threads, json={**started, "environments": [attach]}, headers={**bearers["runner"], "idempotency-key": "k"}
    )
    assert refused.status_code == 403, refused.text
    assert len((await client.get(threads)).json()["items"]) == 1
    assert (await client.post(mounts, json=attach, headers={"if-match": version})).status_code == 201
    code, body = await act(env, "POST", f"{device}/stop")
    assert (code, reason(body)) == (409, "connect_only")
    code, body = await act(env, "POST", f"{device}/start")
    assert (code, reason(body)) == (409, "connect_only")

    # Reserving a sandbox for threads is a run operation, like the reservation acceptance makes.
    body = {"template_id": env.template["id"]}
    viewer = await client.post(f"{env.api}/environments", json=body, headers=bearers["viewer"])
    assert viewer.status_code == 403, viewer.text
    runner = await client.post(f"{env.api}/environments", json=body, headers=bearers["runner"])
    assert runner.status_code == 201 and runner.json()["owner_principal_id"] is None, runner.text


async def test_the_local_provider_keeps_one_directory_per_environment(env, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    client = env.client
    provider = await client.post(f"{env.api}/environment-providers", json={"type": "local", "name": "Local"})
    assert provider.status_code == 201, provider.text
    template = await client.post(
        f"{env.api}/environment-templates",
        json={
            "name": "Local",
            "provider_id": provider.json()["id"],
            "config": {"recipe": {"root": {"path": str(tmp_path)}}},
        },
    )
    assert template.status_code == 201, template.text

    used = (await reserve(env, template.json()["id"], name="used"))["id"]
    unused = (await reserve(env, template.json()["id"], name="unused"))["id"]
    # Never dispatched, so nothing exists to destroy.
    code, body = await act(env, "DELETE", unused)
    assert (code, body["status"]) == (202, "deleted") and not (tmp_path / unused).exists()

    await advance(env.runtime, used, owner="test")
    assert (await environment(env, used))["status"] == "ready" and (tmp_path / used).is_dir()
    code, body = await act(env, "DELETE", used)
    assert (code, body["status"]) == (202, "deleting")
    await advance(env.runtime, used, owner="test")
    assert (await environment(env, used))["status"] == "deleted" and not (tmp_path / used).exists()


@pytest.fixture
async def local_instance(env: SimpleNamespace, tmp_path: Path) -> tuple[str, Path]:
    provider = await env.client.post(f"{env.api}/environment-providers", json={"type": "local", "name": "Local"})
    assert provider.status_code == 201, provider.text
    template = await env.client.post(
        f"{env.api}/environment-templates",
        json={
            "name": "Projects",
            "provider_id": provider.json()["id"],
            "config": {
                "recipe": {
                    "root": {"path": str(tmp_path)},
                    "environment": {"APP_MODE": "original"},
                    "allowed_environment_keys": ["APP_MODE"],
                    "shell_profiles": [{"profile_id": "sh", "executable": "/bin/sh"}],
                }
            },
        },
    )
    assert template.status_code == 201, template.text
    identity = (await reserve(env, template.json()["id"]))["id"]
    await advance(env.runtime, identity, owner="test")
    root = tmp_path / identity
    for project in ("a", "b"):
        (root / project).mkdir()
    return identity, root


async def test_shared_local_mounts_route_files_and_commands_per_thread(env, local_instance) -> None:  # type: ignore[no-untyped-def]
    from a13n_harness import RunBindings
    from a13n_harness.environment.advanced import create_environment_runtime
    from a13n_harness.environment.commands import CommandRequest, ShellCommand
    from a13n_harness.environment.retention import EnvironmentOutputPolicy

    identity, root = local_instance
    # A ready instance keeps the recipe frozen at creation, even for future Runs.
    instance = await environment(env, identity)
    template_url = f"{env.api}/environment-templates/{instance['template_id']}"
    saved = await env.client.get(template_url)
    configuration = saved.json()["config"]
    configuration["recipe"]["environment"] = {"APP_MODE": "edited"}
    updated = await env.client.patch(
        template_url, json={"config": configuration}, headers={"if-match": saved.headers["etag"]}
    )
    assert updated.status_code == 200, updated.text

    other = await env.client.post(f"{env.api}/agents", json={"name": "Collaborator", "config": {"model": "unused"}})
    assert other.status_code == 201, other.text
    paths = ("/a", "/b", "/a", None)
    submissions = [
        await start(
            env,
            agent_id=(env.agent if index == 0 else other.json())["id"],
            environments=[
                {
                    "name": "workspace",
                    "environment_id": identity,
                    "working_directory": str(root / path.lstrip("/")) if path else None,
                }
            ],
        )
        for index, path in enumerate(paths)
    ]
    leases = {
        lease.run_id: lease
        for lease in await claim_run(env.runtime, worker_id="worker-test", worker_build="test", limit=4)
    }
    for index, (submission, path) in enumerate(zip(submissions, paths, strict=True)):
        lease = leases[submission["run"]["id"]]
        prepared = await _prepare(env, lease)
        async with _open(env, lease, prepared) as mounts:
            runtime = create_environment_runtime(mounts=mounts, default_mount="workspace")
            async with runtime.bind(
                thread_id=submission["thread"]["id"],
                run_id=submission["run"]["id"],
                instance=RunBindings.embedded().instance,
                host_refs={},
            ) as bound:
                expected = root / path.lstrip("/") if path else root
                async with bound.open_files(bound.select_files("shared.txt")) as files:
                    if index == 2:
                        assert (await files.read_text("shared.txt")).text == "from /a"
                    await files.write_text(
                        "shared.txt", f"from {path or 'default'}", mode="replace" if index == 2 else "create"
                    )
                    assert (await files.read_text(str(expected / "shared.txt"))).text == f"from {path or 'default'}"
                    result = await bound.shell.exec(
                        CommandRequest(
                            command=ShellCommand(
                                profile_id="sh",
                                script="pwd; sh -c 'printf %s \"$APP_MODE\"' > defaults.txt; printf command > command.txt",
                            ),
                            output_policy=EnvironmentOutputPolicy(
                                max_inline_bytes=4096, max_output_bytes=4096, overflow="fail"
                            ),
                        )
                    )
                    assert result.status.exit_code == 0
                    assert (await files.read_text("defaults.txt")).text == "original"
                    assert Path(result.output.stdout.inline.decode().strip()) == expected.resolve()
                    assert (await files.read_text("command.txt")).text == "command"
        # Another adapter on the same instance, never another allocation.
        assert (await environment(env, identity))["status"] == "ready"
    assert (root / "b/shared.txt").read_text() == "from /b"
    assert (root / "a/shared.txt").read_text() == "from /a"
    assert (root / "shared.txt").read_text() == "from default"
    assert len((await env.client.get(f"{env.api}/environments")).json()["items"]) == 1


async def test_invalid_directory_fails_only_its_mount(env, local_instance) -> None:  # type: ignore[no-untyped-def]
    from a13n_harness.errors import EnvironmentActivationError
    from a13n_service.infra.errors import ServiceError

    identity, root = local_instance
    (root / "escape").symlink_to(root.parent)
    for path in (str(root / "missing"), str(root / "escape"), str(root.parent)):
        submitted = await start(
            env, environments=[{"name": "workspace", "environment_id": identity, "working_directory": path}]
        )
        [lease] = await claim_run(env.runtime, worker_id="worker-test", worker_build="test", limit=1)
        prepared = await _prepare(env, lease)
        with pytest.raises(EnvironmentActivationError) as failure:
            async with _open(env, lease, prepared) as mounts:
                async with await (await mounts["workspace"].source.ensure_ready()).open():
                    pytest.fail("Invalid mount was opened")
        error = failure.value.__cause__
        assert isinstance(error, ServiceError)
        assert "existing accessible directory" in error.message
        assert error.details["working_directory"] == path
        assert error.details["mount"] == "workspace"
        current = await environment(env, identity)
        assert current["status"] == "ready" and current["failure"] is None
        assert not (root / "missing").exists()
        # Another Thread's valid selection still works, with the very same shared instance.
        valid = prepared[0].model_copy(update={"working_directory": str(root / "a")})
        async with _open(env, lease, [valid]) as mounts:
            assert mounts["workspace"].working_directory == str(root / "a")
        assert submitted["run"]["environment_mounts"][0]["working_directory"] == path


async def test_directory_check_preserves_transient_provider_errors(env, local_instance, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from a13n_harness.environment.models import EnvironmentError
    from a13n_harness.providers.environment.direct_local.files import LocalFileOperator

    async def unavailable(*args, **kwargs):
        raise EnvironmentError("Connection interrupted", code="environment_unavailable")

    identity, _ = local_instance
    await start(env, environments=[{"name": "workspace", "environment_id": identity, "working_directory": "/a"}])
    [lease] = await claim_run(env.runtime, worker_id="worker-test", worker_build="test", limit=1)
    prepared = await _prepare(env, lease)
    monkeypatch.setattr(LocalFileOperator, "list", unavailable)
    with pytest.raises(EnvironmentError) as error:
        async with _open(env, lease, prepared) as mounts:
            async with await (await mounts["workspace"].source.ensure_ready()).open():
                pytest.fail("Disconnected mount was opened")
    assert error.value.code == "environment_unavailable"
    assert (await environment(env, identity))["failure"] is None


async def test_cancelled_management_publishes_observed_state_before_reraising(env, monkeypatch) -> None:
    from a13n_service.providers.environment.errors import EnvironmentManagementCancelled

    from .environments_support import FakeProvider, _state, stored

    identity = (await reserve(env, env.template["id"]))["id"]

    async def interrupted(self, environment, *, environment_id, operation_id, state=None):
        raise EnvironmentManagementCancelled(_state(environment_id), operation_id)

    monkeypatch.setattr(FakeProvider, "create", interrupted)
    with pytest.raises(EnvironmentManagementCancelled):
        await advance(env.runtime, identity, owner="interrupted-worker")
    row = await stored(env, identity)
    assert row.handle["state"]["state"] == {"instance": identity}
    assert row.failure["certainty"] == "unknown"
    assert row.status == "creating"


async def test_timed_out_management_publishes_observed_state(env, monkeypatch) -> None:
    import asyncio

    from a13n_service.providers.environment.errors import EnvironmentManagementCancelled

    from .environments_support import FakeProvider, _state, stored

    identity = (await reserve(env, env.template["id"]))["id"]
    operation = await claim(env.runtime, identity, owner="timed-out-worker")
    assert operation is not None

    async def interrupted(self, environment, *, environment_id, operation_id, state=None):
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError as error:
            raise EnvironmentManagementCancelled(_state(environment_id), operation_id) from error

    monkeypatch.setattr(FakeProvider, "create", interrupted)
    outcome = await perform(env.runtime, replace(operation, seconds=0.01))
    assert outcome.fault is not None and outcome.fault.code == "environment_operation_timeout"
    await publish(env.runtime, operation, outcome)
    row = await stored(env, identity)
    assert row.handle["state"]["state"] == {"instance": identity}
    assert row.failure["certainty"] == "unknown"


async def test_text_only_does_not_prepare_without_environment_tools(env, scripted_model, runs_kit):
    model = await runs_kit.create_model(env, scripted_model)
    for mode in ("on_demand", "warmup"):
        agent = await runs_kit.add_agent(
            env,
            f"text-only-{mode}",
            model,
            lazy_environment=mode,
            toolsets={toolset: {"enabled": False} for toolset in ("files", "shell", "computer")},
            default_environment_template_id=env.template["id"],
        )
        scripted_model.say("No tools needed")
        submitted = await runs_kit.start_thread(env, agent, "hello")
        [mount] = submitted["run"]["environment_mounts"]
        await (await runs_kit.attempt(env))
        assert (await runs_kit.get_run(env, submitted["run"]["id"]))["status"] == "completed"
        current = await environment(env, mount["environment_id"])
        assert current["status"] == "reserved"
        assert current["operation_id"] is None and current["last_used_at"] is None
        assert BACKEND.preparations == []


async def test_preparation_policy_applies_to_all_mounts_before_the_model(env, scripted_model, runs_kit):
    model = await runs_kit.create_model(env, scripted_model)
    for lazy, override in (("eager", None), (False, "on_demand")):
        BACKEND.instances.clear()
        BACKEND.preparations.clear()
        agent = await runs_kit.add_agent(
            env,
            f"prep-{lazy}-{override}",
            model,
            lazy_environment=lazy,
            default_environment_template_id=env.template["id"],
        )
        extra = await reserve(env, env.template["id"])
        gate = asyncio.Event()
        scripted_model.say("No tools needed", gate=gate)
        submitted = await runs_kit.start_thread(
            env,
            agent,
            "hello",
            environments=[{"name": "data", "environment_id": extra["id"]}],
            options={"overrides": {"lazy_environment": override}},
        )
        ids = {mount["environment_id"] for mount in submitted["run"]["environment_mounts"]}
        task = await runs_kit.attempt(env)
        try:
            await scripted_model.request()
            assert set(BACKEND.instances) == (ids if override is None else set())
        finally:
            gate.set()
            await task
        assert (await runs_kit.get_run(env, submitted["run"]["id"]))["status"] == "completed"
        assert len(BACKEND.preparations) == (len(ids) if override is None else 0)


async def test_eager_timeout_retries_with_the_accepted_policy(env, scripted_model, runs_kit, monkeypatch) -> None:
    import a13n_service.runs.environments.execution as execution

    model = await runs_kit.create_model(env, scripted_model)
    agent = await runs_kit.add_agent(env, "preparation", model, default_environment_template_id=env.template["id"])
    submitted = await runs_kit.start_thread(env, agent, "hello", options={"overrides": {"lazy_environment": False}})
    identity = submitted["run"]["environment_mounts"][0]["environment_id"]
    original = execution._ready
    preparations = []

    async def prepare_instance(runtime, lease, principal, authority, mount, deadline):
        preparations.append(mount.environment_id)
        if len(preparations) == 1:
            await asyncio.Event().wait()
        return await original(runtime, lease, principal, authority, mount, deadline)

    monkeypatch.setattr(execution, "_ready", prepare_instance)
    limits = env.runtime.settings.environments.model_copy(update={"wait_seconds": 0.05})
    runtime = replace(env.runtime, settings=env.runtime.settings.model_copy(update={"environments": limits}))
    await (await runs_kit.attempt(env, runtime=runtime))
    failed = await runs_kit.get_run(env, submitted["run"]["id"])
    assert failed["status"] == "accepted", failed
    assert scripted_model.requests.empty()
    assert preparations == [identity]
    changed = await env.client.post(
        f"{env.api}/agents/{agent['id']}/revisions",
        json={"config": {"model": model, "lazy_environment": True}, "make_default": True},
        headers={"if-match": f'"{agent["id"]}:{agent["version"]}"'},
    )
    assert changed.status_code == 201, changed.text
    scripted_model.say("Recovered")
    await (await runs_kit.attempt(env))
    current = await runs_kit.get_run(env, submitted["run"]["id"])
    assert current["status"] == "completed", current
    # Retry still prepares before inference. This provider has no file permissions.
    assert preparations == [identity, identity]
    assert len(BACKEND.preparations) == 1
    assert current["options"]["overrides"]["lazy_environment"] is False


async def test_guidance_opens_primary_execution_before_inference_and_reuses_it_for_tools(
    env, local_instance, scripted_model, runs_kit, monkeypatch
) -> None:
    from a13n_harness.providers.environment.direct_local.execution import DirectLocalExecution

    identity, root = local_instance
    (root / "proof.txt").write_text("prepared once")
    opened = []
    original = DirectLocalExecution.open

    async def open_execution(self, **kwargs):
        opened.append(self.environment_id)
        return await original(self, **kwargs)

    monkeypatch.setattr(DirectLocalExecution, "open", open_execution)
    agent = await runs_kit.create_agent(env, scripted_model, lazy_environment=False)
    gate = asyncio.Event()
    scripted_model.call("view", {"file_path": "proof.txt"}, call_id="prepared", gate=gate)
    scripted_model.say("Read it")
    submitted = await runs_kit.start_thread(
        env, agent, "read", environments=[{"name": "workspace", "environment_id": identity}]
    )
    task = await runs_kit.attempt(env)
    try:
        await scripted_model.request()
        assert opened == [identity]
    finally:
        gate.set()
        await task
    assert (await runs_kit.get_run(env, submitted["run"]["id"]))["status"] == "completed"
    request = await scripted_model.request()
    assert "prepared once" in str(request)
    assert opened == [identity]


async def test_eager_preparation_stops_before_inference_and_keeps_the_operation(
    env, scripted_model, runs_kit, monkeypatch
) -> None:
    signal = "stopped"
    from a13n_service.runs.attempts import AttemptControl
    from a13n_service.runs.execute import execute

    from .environments_support import FakeProvider

    started = asyncio.Event()

    async def creating(self, recipe, **kwargs):
        started.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(FakeProvider, "create", creating)
    model = await runs_kit.create_model(env, scripted_model)
    agent = await runs_kit.add_agent(
        env, "preparation", model, lazy_environment=False, default_environment_template_id=env.template["id"]
    )
    submitted = await runs_kit.start_thread(env, agent, "hello")
    [lease] = await claim_run(env.runtime, worker_id="worker-eager", worker_build="test", limit=1)
    control = AttemptControl()
    task = asyncio.create_task(execute(env.runtime, lease, control))
    try:
        await asyncio.wait_for(started.wait(), timeout=5)
        identity = submitted["run"]["environment_mounts"][0]["environment_id"]
        operation = (await environment(env, identity))["operation_id"]
        getattr(control, signal).set()
        await asyncio.wait_for(task, timeout=5)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    current = await runs_kit.get_run(env, submitted["run"]["id"])
    assert current["status"] == ("cancelled" if signal == "stopped" else "accepted"), current
    attempts = (await env.client.get(f"{env.api}/runs/{current['id']}/attempts")).json()["items"]
    assert attempts[0]["status"] == ("cancelled" if signal == "stopped" else "yielded")
    instance = await environment(env, identity)
    assert instance["status"] == "creating" and instance["operation_id"] == operation
    assert instance["failure"]["code"] == "environment_operation_interrupted"
    assert scripted_model.requests.empty()


async def test_first_readiness_claims_locally_and_publishes_before_returning(env, monkeypatch) -> None:
    from .environments_support import FakeProvider

    submitted = await start(env)
    environment_id = submitted["run"]["environment_mounts"][0]["environment_id"]
    [lease] = await claim_run(env.runtime, worker_id="worker-first-use", worker_build="test", limit=1)
    original = FakeProvider.create

    async def create(self, recipe, **kwargs):
        # A separate transaction can lock the row during external I/O: the begin/claim transaction ended.
        async with transaction(env.runtime.storage) as session:
            row = await session.scalar(
                select(EnvironmentRow).where(EnvironmentRow.id == environment_id).with_for_update(nowait=True)
            )
            assert row.status == "creating" and row.lease_owner == lease.worker_id
            assert row.operation_id == kwargs["operation_id"]
        return await original(self, recipe, **kwargs)

    async def no_poll(_seconds):
        pytest.fail("Locally completed creation must return without a polling sleep")

    monkeypatch.setattr(FakeProvider, "create", create)
    async with _open(env, lease) as mounts:
        source = mounts["workspace"].source
        assert (await environment(env, environment_id))["status"] == "reserved"
        # Patch only the readiness module's polling dependency, without changing all AnyIO users.
        import a13n_service.runs.environments.execution as execution

        original_anyio = execution.anyio
        monkeypatch.setattr(
            execution,
            "anyio",
            SimpleNamespace(
                current_time=original_anyio.current_time,
                fail_after=original_anyio.fail_after,
                sleep=no_poll,
                CancelScope=original_anyio.CancelScope,
                move_on_after=original_anyio.move_on_after,
            ),
        )
        connector = await source.ensure_ready()
        assert connector.environment_id == environment_id
        assert (await environment(env, environment_id))["status"] == "ready"
        assert len(BACKEND.preparations) == 1


async def test_readiness_waits_for_another_dispatcher_instead_of_returning_unready(env, monkeypatch) -> None:
    import a13n_service.runs.environments.execution as execution

    submitted = await start(env)
    environment_id = submitted["run"]["environment_mounts"][0]["environment_id"]
    [lease] = await claim_run(env.runtime, worker_id="waiting-worker", worker_build="test", limit=1)
    async with transaction(env.runtime.storage) as session:
        row = await session.get(EnvironmentRow, environment_id, with_for_update=True)
        await lifecycle.begin(session, row, "creating")
    operation = await claim(env.runtime, environment_id, owner="other-instance")
    assert operation is not None
    waiting = asyncio.Event()
    original = execution._inspect

    async def inspect(*args):
        result = await original(*args)
        if result == (None, None):
            waiting.set()
        return result

    monkeypatch.setattr(execution, "_inspect", inspect)
    monkeypatch.setattr(execution, "_POLL_SECONDS", 0.01)
    async with _open(env, lease) as mounts:
        ready = asyncio.create_task(mounts["workspace"].source.ensure_ready())
        await asyncio.wait_for(waiting.wait(), timeout=2)
        assert not ready.done() and BACKEND.instances == {}
        await lifecycle.dispatch(env.runtime, operation)
        connector = await asyncio.wait_for(ready, timeout=2)
        assert connector.environment_id == environment_id
        assert (await environment(env, environment_id))["status"] == "ready"
        assert len(BACKEND.preparations) == 1


async def test_readiness_timeout_preserves_another_dispatchers_operation(env) -> None:
    from a13n_service.infra.errors import ServiceError

    submitted = await start(env)
    environment_id = submitted["run"]["environment_mounts"][0]["environment_id"]
    [lease] = await claim_run(env.runtime, worker_id="waiting-worker", worker_build="test", limit=1)
    async with transaction(env.runtime.storage) as session:
        row = await session.get(EnvironmentRow, environment_id, with_for_update=True)
        await lifecycle.begin(session, row, "creating")
    operation = await claim(env.runtime, environment_id, owner="other-instance")
    assert operation is not None
    limits = env.runtime.settings.environments.model_copy(update={"wait_seconds": 0.02})
    env.runtime = replace(env.runtime, settings=env.runtime.settings.model_copy(update={"environments": limits}))
    async with _open(env, lease) as mounts:
        with pytest.raises(ServiceError) as failure:
            await mounts["workspace"].source.ensure_ready()
        assert failure.value.code == "unavailable"
        assert failure.value.details["reason"] == "environment_not_ready"
        current = await environment(env, environment_id)
        assert current["status"] == "creating" and current["operation_id"] == operation.operation_id
        assert BACKEND.instances == {}
    await lifecycle.dispatch(env.runtime, operation)
    assert (await environment(env, environment_id))["status"] == "ready"


async def test_unused_reservation_is_deleted_without_provider_calls(env) -> None:
    submitted = await start(env)
    environment_id = submitted["run"]["environment_mounts"][0]["environment_id"]
    await interrupt(env, submitted["run"]["id"])
    await unmount(env, submitted["thread"]["id"])
    status, response = await act(env, "DELETE", environment_id)
    assert status == 202 and response["status"] == "deleted"
    assert BACKEND.preparations == [] and BACKEND.instances == {}


async def test_environment_preparation_preserves_service_failure_and_attempt_policy(
    env,
    local_instance,
    scripted_model,
    runs_kit,
    monkeypatch,
) -> None:
    import a13n_service.runs.environments.execution as execution
    from a13n_service.infra.errors import ServiceError

    identity, _ = local_instance
    model = await runs_kit.create_model(env, scripted_model)
    scripted_model.call("view", {"file_path": "proof.txt"}, call_id="first-use")
    scripted_model.say("This must not run after a Host preparation failure")
    for code, lazy in (("unavailable", False), ("disabled", True)):
        while not scripted_model.requests.empty():
            scripted_model.requests.get_nowait()

        async def refused(*args, _code=code):
            raise ServiceError(_code, "Environment readiness refused", {"dependency": "environment"})

        with monkeypatch.context() as patch:
            patch.setattr(execution, "_ready", refused)
            agent = await runs_kit.add_agent(env, f"fail-{code}", model, lazy_environment=lazy)
            submitted = await runs_kit.start_thread(
                env,
                agent,
                "read the file",
                environments=[{"name": "workspace", "environment_id": identity}],
            )
            await (await runs_kit.attempt(env))
            current = await runs_kit.get_run(env, submitted["run"]["id"])
            if code == "unavailable":
                assert current["status"] == "accepted", current
                attempts = (await env.client.get(f"{env.api}/runs/{current['id']}/attempts")).json()["items"]
                assert [item["status"] for item in attempts] == ["failed"]
                # Keep the first run from being claimed by the second iteration.
                async with transaction(env.runtime.storage) as session:
                    from datetime import UTC, datetime

                    from a13n_service.runs.tables import RunRow
                    from sqlalchemy import update

                    await session.execute(
                        update(RunRow)
                        .where(RunRow.id == current["id"])
                        .values(available_at=datetime.now(UTC) + timedelta(hours=1))
                    )
            else:
                assert current["status"] == "failed", current
                assert current["failure"]["code"] == "environment_unavailable"
            assert current.get("output") != "This must not run after a Host preparation failure"
            if not lazy:
                assert scripted_model.requests.empty()


async def test_stored_recipe_refused_by_provider_schema_fails_run_with_its_reasons(
    env, local_instance, scripted_model, runs_kit
) -> None:
    identity, _ = local_instance
    async with transaction(env.runtime.storage) as session:
        row = await session.get(EnvironmentRow, identity, with_for_update=True)
        row.handle = {**row.handle, "recipe": {**row.handle["recipe"], "retired": True}}
    agent = await runs_kit.create_agent(env, scripted_model)
    submitted = await runs_kit.start_thread(
        env, agent, "read the file", environments=[{"name": "workspace", "environment_id": identity}]
    )
    await (await runs_kit.attempt(env))
    current = await runs_kit.get_run(env, submitted["run"]["id"])
    assert current["failure"] == {
        "code": "environment_unavailable",
        "message": "Environment provider input is invalid (local, provider_spec_invalid): "
        "retired: Extra inputs are not permitted.",
    }


def test_provider_fault_names_provider_and_code() -> None:
    from a13n_harness.environment.errors import EnvironmentProviderErrorCategory, provider_error

    error = provider_error(
        "e2b", "provider_denied", EnvironmentProviderErrorCategory.DENIED, description="raw 403 body"
    )
    fault = lifecycle.fault_of(error, dispatched=True)
    assert fault.message == "Environment provider operation was denied (e2b, provider_denied)."


async def test_tool_first_use_rejects_invalid_mount_directory_without_breaking_instance(
    env, local_instance, scripted_model, runs_kit
) -> None:
    identity, root = local_instance
    agent = await runs_kit.create_agent(env, scripted_model)
    scripted_model.call("view", {"file_path": "proof.txt"}, call_id="first-use")
    scripted_model.say("This must not run after invalid directory selection")
    submitted = await runs_kit.start_thread(
        env,
        agent,
        "read the file",
        environments=[{"name": "workspace", "environment_id": identity, "working_directory": "/missing"}],
    )
    await (await runs_kit.attempt(env))
    current = await runs_kit.get_run(env, submitted["run"]["id"])
    assert current["status"] == "failed", current
    assert current["failure"]["code"] == "invalid_argument"
    assert "existing accessible directory" in current["failure"]["message"]
    instance = await environment(env, identity)
    assert instance["status"] == "ready" and instance["failure"] is None
    assert not (root / "missing").exists()


async def test_mount_permission_changes_are_versioned_and_frozen_per_run(env) -> None:
    first = await start(env)
    thread_id, run = first["thread"]["id"], first["run"]
    path = f"{env.api}/threads/{thread_id}/environments"
    listing = await env.client.get(path)
    original = listing.json()["items"][0]["permission_ceiling"]
    assert original == DEFAULT_MOUNT_PERMISSIONS.model_dump(mode="json")
    assert not any(action.startswith("environment.computer.") for action in original["operations"])
    body = {"permission_ceiling": {"operations": ["environment.computer.describe", "environment.computer.observe"]}}
    assert (await env.client.patch(f"{path}/workspace", json=body)).status_code == 428
    changed = await env.client.patch(f"{path}/workspace", json=body, headers={"if-match": listing.headers["etag"]})
    assert changed.status_code == 200, changed.text
    assert changed.json()["permission_ceiling"] == body["permission_ceiling"]
    assert (
        await env.client.patch(f"{path}/workspace", json=body, headers={"if-match": listing.headers["etag"]})
    ).status_code == 412
    current = (await env.client.get(f"{env.api}/runs/{run['id']}")).json()
    assert current["environment_mounts"][0]["permission_ceiling"] == original
    await interrupt(env, run["id"])
    following = await follow_up(env, thread_id, "observe the desktop")
    assert following.status_code == 201, following.text
    assert following.json()["run"]["environment_mounts"][0]["permission_ceiling"] == body["permission_ceiling"]
    invalid = await env.client.patch(
        f"{path}/workspace",
        json={"permission_ceiling": {"operations": ["computer.*"]}},
        headers={"if-match": changed.headers["etag"]},
    )
    assert invalid.status_code == 400


def test_old_run_mounts_keep_file_execution_defaults() -> None:
    mount = EnvironmentMount.model_validate({"name": "workspace", "environment_id": "env_legacy"})
    assert mount.permission_ceiling == DEFAULT_MOUNT_PERMISSIONS


@pytest.mark.parametrize("tool_enabled,mount_enabled", [(True, True), (True, False)])
async def test_service_executes_computer_observation_and_retains_its_screenshot(
    env, scripted_model, runs_kit, monkeypatch, tool_enabled, mount_enabled
) -> None:
    import base64
    from datetime import UTC, datetime

    from a13n_harness.environment.computer import ComputerDescription, ComputerObservation, ComputerScreenshot
    from a13n_harness.environment.models import EnvironmentAvailability, EnvironmentPermissionSet
    from a13n_harness.environment.operations import EnvironmentOperations

    from . import environments_support as support

    permissions = EnvironmentPermissionSet(operations={"environment.computer.observe", "environment.computer.describe"})
    monkeypatch.setattr(
        support,
        "DESCRIPTOR",
        support.DESCRIPTOR.model_copy(
            update={"operation_families": frozenset({"computer"}), "permissions": permissions}
        ),
    )
    png = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aV2kAAAAASUVORK5CYII="
    )
    calls = []

    class Desktop:
        def __init__(self, execution):
            self.execution = execution

        async def describe(self):
            return ComputerDescription(targets=(), observe_ready=True, input_ready=False)

        async def observe(self, *, target_id=None, max_dimension=1280):
            calls.append((target_id, max_dimension))
            return ComputerScreenshot(
                ComputerObservation(
                    execution_id=self.execution.execution_id,
                    observed_generation="g1",
                    observation_id="frame-1",
                    target_id="screen-1",
                    width=1,
                    height=1,
                    mime_type="image/png",
                    captured_at=datetime.now(UTC),
                ),
                png,
            )

    monkeypatch.setattr(
        support.FakeExecution, "operations", property(lambda self: EnvironmentOperations(computer=Desktop(self)))
    )
    monkeypatch.setattr(
        support.FakeExecution,
        "availability",
        property(lambda self: EnvironmentAvailability(status="available", ready_families=frozenset({"computer"}))),
    )
    agent = await runs_kit.create_agent(env, scripted_model, toolsets={"computer": {"enabled": tool_enabled}})
    target = await reserve(env, env.template["id"])
    started = await runs_kit.start_thread(
        env,
        agent,
        "observe",
        environments=[
            {
                "name": "workspace",
                "environment_id": target["id"],
                "permission_ceiling": (permissions if mount_enabled else DEFAULT_MOUNT_PERMISSIONS).model_dump(
                    mode="json"
                ),
            }
        ],
    )
    if tool_enabled and mount_enabled:
        scripted_model.call("computer_observe", {}, call_id="observe")
    scripted_model.say("Observed the desktop.")
    await (await runs_kit.attempt(env))
    run = await runs_kit.get_run(env, started["run"]["id"])
    assert run["status"] == "completed", run
    request = await scripted_model.request()
    names = {tool["function"]["name"] for tool in request.get("tools", [])}
    # Service owns notification registration; native operations also require mount permission.
    assert ("computer_notify" in names) is tool_enabled
    if not (tool_enabled and mount_enabled):
        assert not calls
        assert {name for name in names if name.startswith("computer_")} == (
            {"computer_notify"} if tool_enabled else set()
        )
        return
    assert calls == [(None, 1280)]
    assert "computer_observe" in names and "computer_click" not in names
    observed = await runs_kit.items(env, run["id"])
    tool = next(item for item in observed["items"] if item["content"].get("toolCallId") == "observe")
    [image] = tool["content"]["tool_images"]
    response = await env.client.get(f"{env.api}/runs/{run['id']}/images/{image['id']}")
    assert response.status_code == 200 and response.content == png


async def test_computer_check_reports_unsupported_and_never_starts_stopped_targets(env) -> None:
    target = await reserve(env, env.template["id"])
    path = f"{env.api}/environments/{target['id']}/computer/check"
    before = list(BACKEND.preparations)
    response = await env.client.post(path)
    assert response.status_code == 200
    assert response.json()["status"] == "not_ready"
    assert BACKEND.preparations == before
    await dispatch_pending(env.runtime, target["id"], owner="desktop-check-test")
    response = await env.client.post(path)
    assert response.status_code == 200
    assert response.json() == {
        "status": "unsupported",
        "observe_ready": False,
        "input_ready": False,
        "display_count": 0,
        "operations": [],
    }


async def test_agent_default_reuses_a_managed_instance(env, scripted_model, runs_kit):
    selected = await reserve(env, env.template["id"])
    agent = await runs_kit.create_agent(env, scripted_model, default_environment_id=selected["id"])
    accepted = await runs_kit.start_thread(env, agent, "Reuse this sandbox")
    [mount] = accepted["run"]["environment_mounts"]
    assert mount["name"] == "workspace" and mount["environment_id"] == selected["id"]
    environments = (await env.client.get(f"{env.api}/environments")).json()["items"]
    assert [item["id"] for item in environments] == [selected["id"]]


async def test_pending_management_paces_continuation_and_controls_replacement(env, monkeypatch):
    settled = False
    from a13n_service.providers.environment.management import Completed, Pending

    from .environments_support import FakeProvider

    create = FakeProvider.create
    calls = []

    async def prepare(self, recipe, **kwargs):
        calls.append(kwargs)
        state = await create(self, recipe, **kwargs)
        return Pending(state, retry_after_seconds=60, settled=settled)

    monkeypatch.setattr(FakeProvider, "create", prepare)
    reserved = await reserve(env, env.template["id"])
    environment_id = reserved["id"]
    await dispatch_pending(env.runtime, environment_id, owner="first")
    current = await environment(env, environment_id)
    assert current["status"] == "creating" and current["failure"] is None
    async with transaction(env.runtime.storage) as session:
        row = await session.get(EnvironmentRow, environment_id)
        assert row.handle["state"]["state"] == {"instance": environment_id}
        assert row.lease_owner is None and row.operation_unsettled is not settled
        assert row.next_operation_at is not None
    assert await claim(env.runtime, environment_id, owner="worker") is None
    await maintain_environments(env.runtime, owner="control")
    assert len(calls) == 1

    code, body = await act(env, "DELETE", environment_id)
    if settled:
        assert (code, body["status"]) == (202, "deleting")
        assert body["operation_id"] != current["operation_id"]
    else:
        assert (code, reason(body)) == (409, "operation_unresolved")
        await backdate(env, environment_id, next_operation_at=timedelta(seconds=1))
        resumed = await claim(env.runtime, environment_id, owner="next")
        assert resumed is not None and resumed.operation_id == current["operation_id"]
        assert resumed.target.state.state == {"instance": environment_id}

        async def finish(self, recipe, **kwargs):
            return Completed(kwargs["state"])

        monkeypatch.setattr(FakeProvider, "create", finish)
        await publish(env.runtime, resumed, await perform(env.runtime, resumed))
        assert (await environment(env, environment_id))["status"] == "ready"
        code, body = await act(env, "DELETE", environment_id)
        assert (code, body["status"]) == (202, "deleting")

    await dispatch_pending(env.runtime, environment_id, owner="cleanup")
    assert (await environment(env, environment_id))["status"] == "deleted"
    assert BACKEND.instances == {}


async def test_pending_delete_preserves_identity_and_late_progress_is_fenced(env, monkeypatch):
    from a13n_service.providers.environment.management import Completed, Pending

    from .environments_support import FakeProvider

    reserved = await reserve(env, env.template["id"])
    environment_id = reserved["id"]
    await dispatch_pending(env.runtime, environment_id, owner="create")
    code, body = await act(env, "DELETE", environment_id)
    assert code == 202
    operation = await claim(env.runtime, environment_id, owner="delete")

    async def deleting(self, recipe, **kwargs):
        return Pending(kwargs["state"], retry_after_seconds=60, settled=True)

    monkeypatch.setattr(FakeProvider, "destroy", deleting)
    progress = await perform(env.runtime, operation)
    await publish(env.runtime, operation, progress)
    assert (await environment(env, environment_id))["status"] == "deleting"
    assert await claim(env.runtime, environment_id, owner="early") is None
    await backdate(env, environment_id, next_operation_at=timedelta(seconds=1))
    successor = await claim(env.runtime, environment_id, owner="next")
    assert successor.operation_id == body["operation_id"]
    assert successor.target.state == operation.target.state

    async def deleted(self, recipe, **kwargs):
        BACKEND.instances.pop(environment_id)
        return Completed()

    monkeypatch.setattr(FakeProvider, "destroy", deleted)
    await publish(env.runtime, successor, await perform(env.runtime, successor))
    await publish(env.runtime, operation, progress)
    assert (await environment(env, environment_id))["status"] == "deleted"
    async with transaction(env.runtime.storage) as session:
        row = await session.get(EnvironmentRow, environment_id)
        assert row.next_operation_at is None and not row.operation_unsettled


async def test_pending_allocation_uncertainty_survives_a_local_refusal(env, monkeypatch):
    from a13n_service.providers.environment.management import Pending

    from .environments_support import FakeProvider

    async def pending(self, recipe, **kwargs):
        return Pending(None, retry_after_seconds=60)

    monkeypatch.setattr(FakeProvider, "create", pending)
    reserved = await reserve(env, env.template["id"])
    environment_id = reserved["id"]
    await dispatch_pending(env.runtime, environment_id, owner="first")
    await backdate(env, environment_id, next_operation_at=timedelta(seconds=1))
    operation = await claim(env.runtime, environment_id, owner="next")
    assert operation.unresolved
    await publish(env.runtime, operation, Outcome(None, Fault("denied", "Denied", "not_dispatched", True)))
    result = await environment(env, environment_id)
    assert result["failure"]["certainty"] == "unknown"
    assert not result["failure"]["permanent"]
    code, body = await act(env, "DELETE", environment_id)
    assert (code, reason(body)) == (409, "operation_unresolved")


async def test_known_terminal_failure_settles_an_earlier_pending_allocation(env, monkeypatch):
    from a13n_service.providers.environment.management import Pending

    from .environments_support import FakeProvider

    create = FakeProvider.create

    async def pending(self, recipe, **kwargs):
        return Pending(await create(self, recipe, **kwargs), retry_after_seconds=60)

    monkeypatch.setattr(FakeProvider, "create", pending)
    reserved = await reserve(env, env.template["id"])
    identity = reserved["id"]
    await dispatch_pending(env.runtime, identity, owner="first")
    await backdate(env, identity, next_operation_at=timedelta(seconds=1))
    operation = await claim(env.runtime, identity, owner="reconcile")
    await publish(
        env.runtime, operation, Outcome(operation.target.state, Fault("failed", "Allocation failed", "known", True))
    )
    code, result = await act(env, "DELETE", identity)
    assert (code, result["status"]) == (202, "deleting")
    await dispatch_pending(env.runtime, identity, owner="cleanup")
    assert BACKEND.instances == {}


async def reclamation_template(env, **policy):
    path = f"{env.api}/environment-templates/{env.template['id']}"
    current = await env.client.get(path)
    response = await env.client.patch(
        path,
        json={"config": {"recipe": {}, "reclamation": policy}},
        headers={"if-match": current.headers["etag"]},
    )
    assert response.status_code == 200, response.text
    return response.json()


async def debug_hold(env, environment_id, seconds):
    path = f"{env.api}/environments/{environment_id}"
    current = await env.client.get(path)
    return await env.client.put(
        f"{path}/debug-hold", json={"seconds": seconds}, headers={"if-match": current.headers["etag"]}
    )


async def test_reclamation_opt_in_preserves_live_timers_for_existing_instances(env):
    path = f"{env.api}/environment-templates/{env.template['id']}"
    current = await env.client.get(path)
    configured = await env.client.patch(
        path,
        json={"config": {"stop_after_seconds": 60, "delete_after_seconds": 180}},
        headers={"if-match": current.headers["etag"]},
    )
    assert configured.status_code == 200, configured.text
    legacy = await reserve(env, env.template["id"])
    await dispatch_pending(env.runtime, legacy["id"], owner="create")
    # The HTTP API replaces config; opting in must retain its supplied legacy timers.
    opted_in = await env.client.patch(
        path,
        json={"config": {**configured.json()["config"], "reclamation": {"idle_delete_seconds": None}}},
        headers={"if-match": configured.headers["etag"]},
    )
    assert opted_in.status_code == 200, opted_in.text
    assert opted_in.json()["config"]["stop_after_seconds"] == 60
    assert opted_in.json()["config"]["delete_after_seconds"] == 180
    fresh = await reserve(env, env.template["id"])
    await dispatch_pending(env.runtime, fresh["id"], owner="create")
    assert legacy["reclamation"] is None
    assert fresh["reclamation"]["idle_delete_seconds"] is None
    for target in (legacy, fresh):
        await backdate(env, target["id"], last_used_at=timedelta(seconds=120))
    await maintain_environments(env.runtime, owner="stop")
    assert (await environment(env, legacy["id"]))["status"] == "stopped"
    assert (await environment(env, fresh["id"]))["status"] == "ready"
    # Later template changes do not replace the new instance's captured policy.
    changed = await env.client.patch(
        path,
        json={"config": {**opted_in.json()["config"], "reclamation": {"idle_delete_seconds": 60}}},
        headers={"if-match": opted_in.headers["etag"]},
    )
    assert changed.status_code == 200, changed.text
    for target in (legacy, fresh):
        await backdate(env, target["id"], last_used_at=timedelta(seconds=240))
    await maintain_environments(env.runtime, owner="delete")
    assert (await environment(env, legacy["id"]))["status"] == "deleted"
    assert (await environment(env, fresh["id"]))["status"] == "ready"


async def test_instance_reclamation_is_frozen_and_debug_hold_only_delays_automatic_cleanup(env):
    await reclamation_template(env, idle_delete_seconds=60)
    target = await reserve(env, env.template["id"])
    environment_id = target["id"]
    assert target["reclamation"]["idle_delete_seconds"] == 60
    assert target["preparation_deadline"] is not None
    await dispatch_pending(env.runtime, environment_id, owner="create")
    await reclamation_template(env, idle_delete_seconds=None)
    held = await debug_hold(env, environment_id, 3600)
    assert held.status_code == 200
    await backdate(env, environment_id, last_used_at=timedelta(hours=2))
    await maintain_environments(env.runtime, owner="held")
    current = await environment(env, environment_id)
    assert current["status"] == "ready"
    # Read-only inspection does not renew the hold or last-use timestamp.
    assert (await environment(env, environment_id)) == current
    await backdate(env, environment_id, debug_hold_until=timedelta(seconds=1))
    await maintain_environments(env.runtime, owner="expired")
    assert (await environment(env, environment_id))["status"] == "deleted"

    second = await reserve(env, env.template["id"])
    await dispatch_pending(env.runtime, second["id"], owner="create")
    assert (await debug_hold(env, second["id"], 86401)).status_code == 400
    assert (await debug_hold(env, second["id"], 3600)).status_code == 200
    code, deleted = await act(env, "DELETE", second["id"])
    assert code == 202 and deleted["status"] == "deleting"
    await dispatch_pending(env.runtime, second["id"], owner="delete")
    assert (await environment(env, second["id"]))["status"] == "deleted"


@pytest.mark.parametrize("result", ["pending", "unknown"])
async def test_preparation_deadline_preserves_state_and_reconciles_unknown_before_cleanup(env, result):
    await reclamation_template(env, preparation_seconds=30, failed_retention_seconds=60)
    target = await reserve(env, env.template["id"])
    environment_id = target["id"]
    operation = await claim(env.runtime, environment_id, owner="creator")
    completed = await perform(env.runtime, operation)
    await backdate(env, environment_id, preparation_deadline=timedelta(seconds=1))
    outcome = {
        "pending": Outcome(completed.state, pending=True, settled=True),
        "completed": completed,
        "unknown": Outcome(completed.state, Fault("network_failure", "Timed out", "unknown")),
    }[result]
    await publish(env.runtime, operation, outcome)
    current = await environment(env, environment_id)
    assert current["status"] == "creating"
    if result == "unknown":
        assert current["failure"]["certainty"] == "unknown"
        code, refused = await act(env, "DELETE", environment_id)
        assert code == 409 and reason(refused) == "operation_unresolved"
        recovered = await claim(env.runtime, environment_id, owner="reconcile")
        assert recovered.operation_id == operation.operation_id
        await publish(env.runtime, recovered, await perform(env.runtime, recovered))
        current = await environment(env, environment_id)
    assert current["failure"]["code"] == "environment_preparation_timeout"
    assert current["failure"]["permanent"]
    assert current["preparation_failed_at"] is not None
    assert await claim(env.runtime, environment_id, owner="no-new-dispatch") is None
    async with transaction(env.runtime.storage) as session:
        row = await session.get(EnvironmentRow, environment_id)
        assert row.handle["state"] == completed.state.model_dump(mode="json")
    await maintain_environments(env.runtime, owner="retained")
    assert (await environment(env, environment_id))["status"] == "creating"
    await backdate(env, environment_id, preparation_failed_at=timedelta(minutes=2))
    assert (await debug_hold(env, environment_id, 60)).status_code == 200
    await maintain_environments(env.runtime, owner="held-failure")
    assert (await environment(env, environment_id))["status"] == "creating"
    assert (await debug_hold(env, environment_id, None)).status_code == 200
    await maintain_environments(env.runtime, owner="cleanup")
    assert (await environment(env, environment_id))["status"] == "deleted"
    assert environment_id not in BACKEND.instances
    await publish(env.runtime, operation, completed)
    assert (await environment(env, environment_id))["status"] == "deleted"


async def test_deadline_before_first_dispatch_never_allocates(env):
    await reclamation_template(env, preparation_seconds=30, failed_retention_seconds=0)
    target = await reserve(env, env.template["id"])
    await backdate(env, target["id"], preparation_deadline=timedelta(seconds=1))
    assert await claim(env.runtime, target["id"], owner="expired") is None
    await maintain_environments(env.runtime, owner="cleanup")
    assert (await environment(env, target["id"]))["status"] == "deleted"
    assert not BACKEND.instances


async def test_instance_idle_delete_excludes_active_run_and_retained_tool(env):
    from a13n_service.infra.db import now
    from a13n_service.runs.schemas import Outcome as RunOutcome
    from a13n_service.runs.seal import seal_attempt
    from a13n_service.runs.tables import ToolExecutionRow

    await reclamation_template(env, idle_delete_seconds=60)
    submitted = await start(env)
    run = submitted["run"]
    environment_id = run["environment_mounts"][0]["environment_id"]
    # The accepted Run protects even an old reservation.
    await backdate(env, environment_id, last_used_at=timedelta(hours=2))
    await maintain_environments(env.runtime, owner="active")
    assert (await environment(env, environment_id))["status"] == "reserved"
    [lease] = await claim_run(env.runtime, worker_id="retained-worker", worker_build="test", limit=1)
    await seal_attempt(env.runtime, lease, RunOutcome.cancelled())
    # A retained invocation can outlive its terminal Run and still owns these mounts.
    async with transaction(env.runtime.storage) as session:
        current = await now(session)
        session.add(
            ToolExecutionRow(
                id="exec-retained",
                organization_id=lease.organization_id,
                workspace_id=lease.workspace_id,
                thread_id=lease.thread_id,
                run_id=lease.run_id,
                attempt_id=lease.attempt_id,
                worker_id=lease.worker_id,
                lease_token_hash="test",
                lease_expires_at=current + timedelta(minutes=1),
                status="running",
                created_at=current,
                record={},
                environment_mounts=run["environment_mounts"],
            )
        )
    await backdate(env, environment_id, last_used_at=timedelta(hours=2))
    await maintain_environments(env.runtime, owner="retained-tool")
    assert (await environment(env, environment_id))["status"] == "reserved"
    async with transaction(env.runtime.storage) as session:
        tool = await session.get(ToolExecutionRow, "exec-retained")
        tool.completed_at = await now(session)
        tool.status = "succeeded"
        tool.expires_at = tool.completed_at + timedelta(hours=1)
    await maintain_environments(env.runtime, owner="released")
    assert (await environment(env, environment_id))["status"] == "deleted"


async def test_retained_failure_does_not_starve_the_maintenance_batch(env):
    await reclamation_template(env, preparation_seconds=30, failed_retention_seconds=3600)
    failed = await reserve(env, env.template["id"])
    await backdate(env, failed["id"], preparation_deadline=timedelta(seconds=1))
    assert await claim(env.runtime, failed["id"], owner="expired") is None
    assert (await debug_hold(env, failed["id"], 3600)).status_code == 200
    other = await reserve(env, env.template["id"])
    limited = replace(
        env.runtime,
        settings=env.runtime.settings.model_copy(
            update={
                "environments": env.runtime.settings.environments.model_copy(update={"batch": 1}),
            }
        ),
    )
    await maintain_environments(limited, owner="create-next")
    assert (await environment(env, other["id"]))["status"] == "ready"
    assert (await act(env, "DELETE", other["id"]))[0] == 202
    await maintain_environments(limited, owner="delete-next")
    assert (await environment(env, other["id"]))["status"] == "deleted"
    assert (await environment(env, failed["id"]))["status"] == "creating"


@pytest.mark.parametrize("unsettled", [False, True])
async def test_unregistered_provider_does_not_starve_the_maintenance_batch(env, unsettled):
    await reclamation_template(env, preparation_seconds=600)
    missing = await reserve(env, env.template["id"])
    if unsettled:
        BACKEND.lose_response = True
        await dispatch_pending(env.runtime, missing["id"], owner="initial")
        unresolved = await environment(env, missing["id"])
        assert unresolved["failure"]["certainty"] == "unknown"
    dispatched = [missing["operation_id"]] if unsettled else []
    limited = replace(
        env.runtime,
        settings=env.runtime.settings.model_copy(
            update={"environments": env.runtime.settings.environments.model_copy(update={"batch": 1})}
        ),
        registry=Registry.of((*OSS.providers, EXPIRING)),
    )

    await maintain_environments(limited, owner="record-unavailable")
    refused = await environment(env, missing["id"])
    assert refused["status"] == "creating" and refused["operation_id"] == missing["operation_id"]
    assert refused["failure"]["code"] == "environment_provider_unavailable"
    assert refused["failure"]["certainty"] == ("unknown" if unsettled else "not_dispatched")
    assert not refused["failure"]["permanent"]
    assert BACKEND.preparations == dispatched

    # A new candidate sorts after the older failure; that failure must not consume the only slot.
    healthy = await reserve(env, await expiring_template(env))
    await maintain_environments(limited, owner="prepare-next")
    assert (await environment(env, healthy["id"]))["status"] == "ready"
    assert (await environment(env, missing["id"]))["failure"] == refused["failure"]
    assert BACKEND.preparations == [*dispatched, healthy["operation_id"]]

    await maintain_environments(replace(limited, registry=env.runtime.registry), owner="reconcile")
    restored = await environment(env, missing["id"])
    assert restored["status"] == "ready" and restored["failure"] is None
    assert BACKEND.preparations == [*dispatched, healthy["operation_id"], missing["operation_id"]]


async def test_outbound_transport_preserves_managed_directory_before_activation(env):
    from a13n_harness.providers.environment.remote_envd.websocket import WEBSOCKET_ENVD

    class OutboundRecipe(FakeRecipe):
        execution: str = "envd_ws"

    await start(env)
    [lease] = await claim_run(env.runtime, worker_id="worker-outbound", worker_build="test", limit=1)
    definition = replace(
        FAKE, environment_model=OutboundRecipe, execution=replace(FAKE.execution, environment_model=OutboundRecipe)
    )
    env.runtime = replace(env.runtime, registry=Registry.of((*OSS.providers, definition)))
    async with _open(env, lease) as opened:
        mount = opened["workspace"]
        assert mount.source.provider_key == WEBSOCKET_ENVD.type
        assert mount.working_directory == mount.source.descriptor.working_directory == "/work"
        assert mount.source.descriptor.path_style == "posix"
        assert not mount.source.activated


async def test_native_transport_rejects_session_configuration(env):
    from a13n_service.infra.errors import ServiceError
    from a13n_service.runs.environments.schemas import SessionConfiguration

    await start(env)
    [lease] = await claim_run(env.runtime, worker_id="worker-native-session", worker_build="test", limit=1)
    # The fake provider uses the ordinary native execution mode. Defaults remain valid.
    async with _open(env, lease) as opened:
        mount = opened["workspace"].source.mount
    configured = mount.model_copy(update={"session_configuration": SessionConfiguration(working_directory="/work")})
    with pytest.raises(ServiceError) as refused:
        async with _open(env, lease, [configured]):
            pytest.fail("Native transport silently ignored Session configuration")
    assert refused.value.code == "conflict"
    assert refused.value.details["reason"] == "session_configuration_unsupported"


async def test_bootstrap_projects_then_aligns_and_captures_final_files(env, local_instance, scripted_model, runs_kit):
    from a13n_service.resources.environment_instances.tables import EnvironmentBootstrapSnapshotRow

    identity, root = local_instance
    agent = await runs_kit.create_agent(env, scripted_model, lazy_environment="on_demand")

    async def run(mount):
        submitted = await runs_kit.start_thread(env, agent, "Read guidance", environments=[mount])
        await (await runs_kit.attempt(env))
        actual = await runs_kit.get_run(env, submitted["run"]["id"])
        assert actual["status"] == "completed", actual
        await unmount(env, submitted["thread"]["id"])

    for directory, initial in (("/a", None), ("/b", "old bootstrap guidance")):
        directory = str(root / directory.lstrip("/"))
        guide = Path(directory) / "AGENTS.md"
        guide.parent.mkdir(parents=True, exist_ok=True)
        if initial is not None:
            guide.write_text(initial + "\n")
        mount = {"name": "workspace", "environment_id": identity, "working_directory": directory}

        scripted_model.call("view", {"file_path": "AGENTS.md"}, call_id="seed")
        scripted_model.say("Seeded")
        await run(mount)
        assert "<file alias=" not in json.dumps(await scripted_model.request())
        await scripted_model.request()
        async with transaction(env.runtime.storage) as session:
            snapshot = await session.get(EnvironmentBootstrapSnapshotRow, (identity, directory))
            assert snapshot is not None
            [observation] = snapshot.snapshot["files"]
            assert observation["status"] == ("absent" if initial is None else "present")

        scripted_model.call(
            "write", {"file_path": "AGENTS.md", "content": "new bootstrap guidance\n"}, call_id="update"
        )
        scripted_model.say("Updated")
        await run(mount)
        first, second = [json.dumps(await scripted_model.request()) for _ in range(2)]
        if initial is None:
            assert "<file alias=" not in first
        else:
            assert initial in first
        assert guide.read_text() == "new bootstrap guidance\n", second
        # The tool arguments also contain the text; only count authored FileContext blocks.
        assert second.count('<file alias=\\"workspace\\" path=\\"AGENTS.md\\">') == (1 if initial is None else 2)
        async with transaction(env.runtime.storage) as session:
            snapshot = await session.get(EnvironmentBootstrapSnapshotRow, (identity, directory))
            assert snapshot is not None and snapshot.snapshot["files"][0]["text"] == "new bootstrap guidance\n"

        if initial is not None:
            # Unchanged content projects once and does not duplicate the bootstrap block.
            scripted_model.call("view", {"file_path": "AGENTS.md"}, call_id="same")
            scripted_model.say("Unchanged")
            await run(mount)
            first_same, second_same = [json.dumps(await scripted_model.request()) for _ in range(2)]
            assert "new bootstrap guidance" in first_same
            assert second_same.count('<file alias=\\"workspace\\" path=\\"AGENTS.md\\">') == 1

    current = await environment(env, identity)
    scripted_model.say("Restricted")
    await run(
        {
            "name": "workspace",
            "environment_id": identity,
            "working_directory": str(root / "a"),
            "permission_ceiling": {"operations": ["environment.computer.observe"]},
        }
    )
    assert "new bootstrap guidance" not in json.dumps(await scripted_model.request())
    assert (await environment(env, identity))["last_used_at"] == current["last_used_at"]

    assert (await act(env, "DELETE", identity))[0] == 202
    await advance(env.runtime, identity, owner="test")
    async with transaction(env.runtime.storage) as session:
        assert await session.get(EnvironmentBootstrapSnapshotRow, (identity, str(root / "a"))) is None
        assert await session.get(EnvironmentBootstrapSnapshotRow, (identity, str(root / "b"))) is None


async def test_warmup_reuses_the_inflight_operation_and_outlives_text_completion(
    env, scripted_model, runs_kit, monkeypatch
):
    from a13n_harness.environment import EnvironmentAction, EnvironmentPermissionSet
    from a13n_service.runs.environments.execution import Source

    from . import environments_support
    from .environments_support import FakeProvider

    ensure_ready = Source.ensure_ready
    create = FakeProvider.create
    model = await runs_kit.create_model(env, scripted_model)

    async def run_case(call_tool: bool, inline_only: bool) -> None:
        BACKEND.instances.clear()
        BACKEND.preparations.clear()
        dispatched = asyncio.Event()
        release = asyncio.Event()
        tool_entered = asyncio.Event()
        operations: list[str] = []

        async def observed_ready(self):
            tool_entered.set()
            return await ensure_ready(self)

        async def blocked(self, recipe, *, environment_id, operation_id, state=None):
            operations.append(operation_id)
            dispatched.set()
            await release.wait()
            return await create(self, recipe, environment_id=environment_id, operation_id=operation_id, state=state)

        with monkeypatch.context() as patch:
            patch.setattr(Source, "ensure_ready", observed_ready)
            if call_tool:
                patch.setattr(
                    environments_support,
                    "DESCRIPTOR",
                    environments_support.DESCRIPTOR.model_copy(
                        update={
                            "permissions": EnvironmentPermissionSet(
                                operations={EnvironmentAction.FILE_READ_TEXT, EnvironmentAction.FILE_STAT}
                            ),
                            "operation_families": frozenset({"files"}),
                        }
                    ),
                )
            patch.setattr(FakeProvider, "create", blocked)
            config = {"lazy_environment": "warmup", "default_environment_template_id": env.template["id"]}
            if inline_only:
                worker = await runs_kit.add_agent(
                    env, "warmup-worker", model, instructions="Role: worker", toolsets={"files": {"enabled": True}}
                )
                agent = await runs_kit.add_agent(
                    env,
                    "warmup-inline-parent",
                    model,
                    subagents={
                        "mode": "inline",
                        "named": {
                            "worker": {"agent_id": worker["id"], "revision_id": worker["default_revision_id"]},
                        },
                    },
                    toolsets={key: {"enabled": False} for key in ("files", "shell", "computer")},
                    **config,
                )
            else:
                agent = await runs_kit.add_agent(env, f"warmup-{call_tool}", model, **config)
            gate = asyncio.Event()
            if call_tool:
                scripted_model.call("view", {"file_path": "AGENTS.md"}, call_id="inflight", gate=gate)
                scripted_model.say("Handled")
            else:
                scripted_model.say("Text only", gate=gate)
            submitted = await runs_kit.start_thread(env, agent, "hello")
            [mount] = submitted["run"]["environment_mounts"]
            identity = mount["environment_id"]
            task = await runs_kit.attempt(env)
            try:
                await scripted_model.request()
                await asyncio.wait_for(dispatched.wait(), 5)
                [operation] = operations
                assert (await environment(env, identity))["operation_id"] == operation
                gate.set()
                if call_tool:
                    await asyncio.wait_for(tool_entered.wait(), 5)
                    assert not task.done()
                    assert (await environment(env, identity))["operation_id"] == operation
                else:
                    await asyncio.wait_for(asyncio.shield(task), 5)
                    assert (await runs_kit.get_run(env, submitted["run"]["id"]))["status"] == "completed"
                    assert (await environment(env, identity))["operation_id"] == operation
            finally:
                release.set()
                gate.set()
                await task
            async with asyncio.timeout(5):
                while (await environment(env, identity))["status"] != "ready":
                    await asyncio.sleep(0.005)
            assert operations == BACKEND.preparations == [operation]
            assert (await runs_kit.get_run(env, submitted["run"]["id"]))["status"] == "completed"

    for call_tool, inline_only in ((False, False), (True, False), (False, True)):
        await run_case(call_tool, inline_only)


@pytest.mark.parametrize("legacy", [True, False])
def test_legacy_environment_preparation_preserves_stored_digests(legacy):
    import hashlib

    from a13n_service.resources.agents import stored
    from a13n_service.resources.agents.schemas import AgentConfig
    from a13n_service.resources.revisions import config_digest
    from a13n_service.runs.schemas import RunOptions, canonical_json

    config = AgentConfig(model="scripted").model_dump(mode="json")
    config["lazy_environment"] = legacy
    reopened = stored.read(AgentConfig, config, kind="agent_revision", id="revision")
    assert reopened.lazy_environment is legacy
    assert config_digest(reopened.model_dump(mode="json")) == config_digest(config)

    options = RunOptions.model_validate({"overrides": {"lazy_environment": True}}).model_dump(mode="json")
    options["overrides"]["lazy_environment"] = legacy
    reopened = stored.read(RunOptions, options, kind="run", id="run")
    assert reopened.overrides is not None and reopened.overrides.lazy_environment is legacy
    old_digest = hashlib.sha256(
        canonical_json({k: v for k, v in options.items() if k not in {"configuration", "execution", "context"}})
    ).hexdigest()
    assert reopened.digest() == old_digest


async def test_bootstrap_storage_skips_equal_content_and_refreshes_only_directory_recency(env, monkeypatch):
    from datetime import UTC, datetime
    from unittest.mock import AsyncMock

    from a13n_harness.environment.bootstrap import (
        EnvironmentBootstrapSnapshot,
        FileBootstrapObservation,
        WorkspaceOutlineObservation,
    )
    from a13n_service.infra.db import short_session
    from a13n_service.resources.environment_instances.tables import EnvironmentBootstrapSnapshotRow as SnapshotRow
    from a13n_service.runs.environments import bootstrap_snapshots, execution
    from sqlalchemy import event

    identity = (await reserve(env, env.template["id"]))["id"]
    await advance(env.runtime, identity, owner="test")
    storage = env.runtime.storage
    async with short_session(storage) as session:
        row = await session.get(EnvironmentRow, identity)
        assert row is not None
        generation, last_used_at = row.generation, row.last_used_at

    start_at = datetime.now(UTC)
    cwd = "/active"
    absent = FileBootstrapObservation(path="AGENTS.md", limits=(512, 10, 80), status="absent")
    present = FileBootstrapObservation(path="README.md", limits=(512, 10, 80), status="present", text="old")
    outlines = (
        WorkspaceOutlineObservation(profile="a", content="first"),
        WorkspaceOutlineObservation(profile="z", content="last"),
    )
    initial = EnvironmentBootstrapSnapshot(files=(present, absent), workspace_outline=outlines[::-1])
    # Reapplying only the absence also moves it behind README in the merge's insertion order.
    unchanged = EnvironmentBootstrapSnapshot(files=(absent,))
    changed = EnvironmentBootstrapSnapshot(files=(present.model_copy(update={"text": "new"}),))

    async def record(at, snapshot, *, directory=cwd):
        async with transaction(storage) as session:
            await bootstrap_snapshots.save(session, identity, directory, generation, at, snapshot)

    async def fresh(at, snapshot, *, observed_generation=generation):
        async with short_session(storage) as session:
            return await bootstrap_snapshots.is_fresh(session, identity, cwd, observed_generation, at, snapshot)

    assert not await fresh(start_at, initial)
    await record(start_at, initial)
    async with short_session(storage) as session:
        saved = await session.get(SnapshotRow, (identity, cwd))
        assert saved is not None
        assert EnvironmentBootstrapSnapshot.model_validate(saved.snapshot) == EnvironmentBootstrapSnapshot(
            files=(absent, present), workspace_outline=outlines
        )

    sql = []

    def capture(_conn, _cursor, statement, _parameters, _context, _executemany):
        if "environment_bootstrap_snapshots" in statement:
            sql.append(statement)

    engine = storage.engine.sync_engine
    event.listen(engine, "before_cursor_execute", capture)
    try:
        early = start_at + timedelta(milliseconds=100)
        assert await fresh(early, unchanged)
        assert await fresh(early, initial)
        assert await fresh(early, changed, observed_generation=generation - 1)
        assert not await fresh(early, unchanged, observed_generation=generation + 1)
        assert len(sql) == 4
        assert all(stmt.startswith("SELECT") and "FOR UPDATE" not in stmt for stmt in sql)

        sql.clear()
        lock_owner = AsyncMock()
        with monkeypatch.context() as patch:
            patch.setattr(execution, "lock_owner", lock_owner)
            source = SimpleNamespace(
                environment_id=identity, observation=(cwd, generation, early, unchanged), lease=None
            )
            await execution._mark_used(env.runtime, [source])
        lock_owner.assert_not_awaited()
        assert len(sql) == 1 and sql[0].startswith("SELECT")
        async with short_session(storage) as session:
            row = await session.get(EnvironmentRow, identity)
            assert row is not None and row.last_used_at != last_used_at

        # A writer that passed the fast screen before another commit rechecks under the parent lock.
        sql.clear()
        await record(early, unchanged)
        await record(start_at - timedelta(milliseconds=1), changed)
        assert len(sql) == 2 and all(stmt.startswith("SELECT") for stmt in sql)

        assert not await fresh(early, changed)
        sql.clear()
        await record(early, changed)
        assert [stmt.split()[0] for stmt in sql] == ["SELECT", "INSERT"]
        assert await fresh(early, changed)
        assert await fresh(start_at, initial)

        for i in range(1, 8):
            await record(start_at + timedelta(seconds=i / 2), initial, directory=f"/other-{i}")
        refresh_at = early + bootstrap_snapshots.REFRESH_INTERVAL
        assert await fresh(refresh_at - timedelta(microseconds=1), changed)
        assert not await fresh(refresh_at, changed)
        sql.clear()
        await record(refresh_at, changed)
        assert [stmt.split()[0] for stmt in sql] == ["SELECT", "UPDATE"]
        assert sql[-1].split(" WHERE ")[0].startswith("UPDATE environment_bootstrap_snapshots SET observed_at=")

        await record(refresh_at + timedelta(seconds=1), initial, directory="/ninth")
        async with short_session(storage) as session:
            saved = await session.get(SnapshotRow, (identity, cwd))
            assert saved is not None and saved.observed_at == refresh_at
            final = EnvironmentBootstrapSnapshot.model_validate(saved.snapshot)
            assert final.files == (absent, *changed.files) and final.workspace_outline == outlines
            assert await session.get(SnapshotRow, (identity, "/other-1")) is None
            assert await session.get(SnapshotRow, (identity, "/ninth")) is not None
    finally:
        event.remove(engine, "before_cursor_execute", capture)


async def test_bootstrap_storage_replaces_malformed_historical_payload(env):
    from datetime import UTC, datetime

    from a13n_harness.environment.bootstrap import EnvironmentBootstrapSnapshot
    from a13n_service.infra.db import short_session
    from a13n_service.resources.environment_instances.tables import EnvironmentBootstrapSnapshotRow as SnapshotRow
    from a13n_service.runs.environments.bootstrap_snapshots import is_fresh, save

    identity = (await reserve(env, env.template["id"]))["id"]
    await advance(env.runtime, identity, owner="test")
    storage = env.runtime.storage
    cwd = "/legacy"
    at = datetime.now(UTC)
    snapshot = EnvironmentBootstrapSnapshot()
    async with transaction(storage) as session:
        row = await session.get(EnvironmentRow, identity)
        assert row is not None
        generation = row.generation
        await save(session, identity, cwd, generation, at, snapshot)
        previous = await session.get(SnapshotRow, (identity, cwd))
        assert previous is not None
        previous.snapshot = {"files": "malformed"}

    at += timedelta(milliseconds=100)
    async with short_session(storage) as session:
        assert not await is_fresh(session, identity, cwd, generation, at, snapshot)
    async with transaction(storage) as session:
        await save(session, identity, cwd, generation, at, snapshot)
    async with short_session(storage) as session:
        previous = await session.get(SnapshotRow, (identity, cwd))
        assert previous is not None and previous.observed_at == at
        assert EnvironmentBootstrapSnapshot.model_validate(previous.snapshot) == snapshot


async def test_bootstrap_storage_fences_writes_and_caps_directories(env):
    from datetime import UTC, datetime

    from a13n_harness.environment.bootstrap import (
        EnvironmentBootstrapSnapshot,
        FileBootstrapObservation,
        ProjectGuidanceObservation,
    )
    from a13n_service.resources.environment_instances.tables import EnvironmentBootstrapSnapshotRow as SnapshotRow
    from a13n_service.runs.environments.bootstrap_snapshots import save

    identity = (await reserve(env, env.template["id"]))["id"]
    await advance(env.runtime, identity, owner="test")
    async with transaction(env.runtime.storage) as session:
        row = await session.get(EnvironmentRow, identity)
        assert row is not None
        generation, version = row.generation, row.version

    now = datetime.now(UTC)
    snapshot = EnvironmentBootstrapSnapshot(
        files=(FileBootstrapObservation(path="AGENTS.md", limits=(512, 10, 80), status="absent"),)
    )

    async def record(cwd, at, value=snapshot, *, observed_generation=generation):
        async with transaction(env.runtime.storage) as session:
            await save(session, identity, cwd, observed_generation, at, value)

    # Concurrent cwd writers serialize on the Environment row and retain the newest eight.
    await asyncio.gather(*(record(f"/repo{i}", now + timedelta(seconds=i)) for i in range(10)))
    await record("/repo9", now, EnvironmentBootstrapSnapshot())
    await record(
        "/repo8",
        now + timedelta(seconds=11),
        EnvironmentBootstrapSnapshot(project_guidance=ProjectGuidanceObservation(agents_md=("src/AGENTS.md",))),
    )
    for offset, invalid_text in enumerate(("x" * (256 * 1024), "prefix\x00suffix"), start=12):
        invalid = FileBootstrapObservation(path="AGENTS.md", limits=(512, 10, 80), status="present", text=invalid_text)
        await record("/repo9", now + timedelta(seconds=offset), EnvironmentBootstrapSnapshot(files=(invalid,)))
    await record("/repo9", now + timedelta(seconds=10))
    await record("/other", now + timedelta(seconds=20), observed_generation=generation - 1)
    async with transaction(env.runtime.storage) as session:
        rows = (await session.scalars(select(SnapshotRow).where(SnapshotRow.environment_id == identity))).all()
        assert {row.working_directory for row in rows} == {f"/repo{i}" for i in range(2, 10)}
        snapshots = {row.working_directory: row.snapshot for row in rows}
        assert snapshots["/repo8"]["project_guidance"]["agents_md"] == ["src/AGENTS.md"]
        assert snapshots["/repo9"]["files"] == []
        assert all(snapshots[f"/repo{i}"]["files"][0]["status"] == "absent" for i in range(2, 9))
        row = await session.get(EnvironmentRow, identity)
        assert row is not None and row.version == version

    assert (await act(env, "DELETE", identity))[0] == 202
    await advance(env.runtime, identity, owner="test")
    await record("/late", now, observed_generation=generation + 1)
    async with transaction(env.runtime.storage) as session:
        assert not (await session.scalars(select(SnapshotRow).where(SnapshotRow.environment_id == identity))).all()
