"""Installed-App authority and native Service transactions against PostgreSQL and Redis."""

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from a13n_envd_client.eip.v1 import AllowlistDestinations, PublicDestinations
from a13n_service.app_plugins import AppCatalog, AppManifest
from a13n_service.app_sdk import agents, egress, projects, schedules, threads
from a13n_service.infra.audit import AuditEventRow
from a13n_service.infra.db import short_session, transaction
from a13n_service.infra.errors import ServiceError
from a13n_service.resources.agents.routes import router as agents_router
from a13n_service.resources.assets.routes import router as assets_router
from a13n_service.resources.egress_credentials.notifications import CHANNEL
from a13n_service.resources.egress_credentials.routes import router as egress_router
from a13n_service.resources.environment_templates.routes import router as templates_router
from a13n_service.resources.memories.space_routes import router as memories_router
from a13n_service.resources.models.routes import router as models_router
from a13n_service.resources.providers.routes import router as providers_router
from a13n_service.runs.browsers.routes import router as browsers_router
from a13n_service.runs.environments.routes import router as environments_router
from a13n_service.runs.routes import router as runs_router
from a13n_service.runs.schedules.routes import router as schedules_router
from a13n_service.runs.schedules.schemas import ScheduleCreate
from a13n_service.runs.schemas import SessionCreate
from a13n_service.runs.tables import ThreadRow
from a13n_service.tenancy.member_routes import router as members_router
from a13n_service.tenancy.organization_routes import router as organizations_router
from a13n_service.tenancy.tables import OrganizationRow
from sqlalchemy import select

from .conftest import domain_http

pytestmark = pytest.mark.anyio


@pytest.fixture
async def service(runtime):
    async with domain_http(
        runtime,
        agents_router,
        models_router,
        providers_router,
        runs_router,
        assets_router,
        egress_router,
        templates_router,
        memories_router,
        browsers_router,
        environments_router,
        schedules_router,
        organizations_router,
        members_router,
    ) as served:
        yield served


@pytest.fixture
async def app_runtime(service):
    runtime = replace(
        service.runtime,
        apps=AppCatalog(tuple(AppManifest(app_id, app_id, app_id, "1") for app_id in ("claw", "other", "disabled"))),
    )
    async with transaction(runtime.storage) as session:
        org = await session.get_one(OrganizationRow, service.tenant.organization_id)
        org.settings = {**org.settings, "app_plugins": {"enabled": ["claw", "other"]}}
    return runtime


@pytest.fixture
async def runner(service):
    response = await service.client.post(f"{service.workspace}/service-accounts", json={"name": "app-runner"})
    assert response.status_code == 201 and response.json()["role"] == "runner", response.text
    return response.json()["id"]


async def test_egress_app_ownership_and_live_version(service, app_runtime, runner):
    runtime, ws = app_runtime, service.tenant.workspace_id
    created = await egress.create_app_credential(
        runtime,
        ws,
        app_id="claw",
        actor_id=runner,
        name="App token",
        allowed_hosts=["example.com"],
        value="old",
    )
    assert created.app_id == "claw" and created.created_by_id == runner
    path = f"{service.api}/egress-credentials/{created.id}"
    read = await service.client.get(path)
    assert read.json()["app_id"] == "claw"
    assert (await service.client.get(f"{service.api}/egress-credentials")).json()["items"][0]["id"] == created.id
    headers = {"if-match": read.headers["etag"]}
    for method, suffix, body in [
        ("PATCH", "", {"name": "human"}),
        ("PUT", "/value", {"value": "human"}),
        ("POST", "/revoke", None),
    ]:
        refused = await service.client.request(method, path + suffix, headers=headers, json=body)
        assert refused.status_code == 409 and "app_managed_credential" in refused.text
    assert (await service.client.post(f"{path}/sync")).status_code == 200
    owner = {"app_id": "claw", "actor_id": runner, "credential_id": created.id}
    async with runtime.redis.pubsub() as subscriber:
        await subscriber.subscribe(CHANNEL)
        assert (await subscriber.get_message(timeout=2))["type"] == "subscribe"
        rotated = await egress.rotate_app_credential(runtime, ws, **owner, value="new")
        assert rotated.credential_version == 2 and rotated.id == created.id and rotated.updated_by_id == runner
        event = await subscriber.get_message(timeout=2)
        assert event is not None and json.loads(event["data"]) == {"credential_id": created.id, "version": 2}
        revoked = await egress.revoke_app_credential(runtime, ws, **owner)
        assert revoked.state == "revoked" and revoked.credential_version == 3
        event = await subscriber.get_message(timeout=2)
        assert event is not None and json.loads(event["data"])["version"] == 3
    async with short_session(runtime.storage) as session:
        events = (
            await session.scalars(
                select(AuditEventRow).where(
                    AuditEventRow.target_id == created.id,
                    AuditEventRow.action.in_(
                        ("egress_credential.create", "egress_credential.rotate", "egress_credential.revoke")
                    ),
                )
            )
        ).all()
        assert len(events) == 3 and all(
            event.actor_id == runner and event.details["app_id"] == "claw" for event in events
        )


async def test_egress_isolation(service, app_runtime, runner):
    runtime, tenant = app_runtime, service.tenant
    ws = tenant.workspace_id
    created = await egress.create_app_credential(
        runtime,
        ws,
        app_id="claw",
        actor_id=runner,
        name="App token",
        allowed_hosts=["example.com"],
        value="token",
    )
    assert await egress.get_app_credential(runtime, ws, app_id="other", credential_id=created.id) is None
    with pytest.raises(ServiceError) as disabled:
        await egress.get_app_credential(runtime, ws, app_id="disabled", credential_id=created.id)
    assert disabled.value.code == "disabled"
    with pytest.raises(ServiceError) as not_installed:
        await egress.revoke_app_credential(runtime, ws, app_id="unknown", actor_id=runner, credential_id=created.id)
    assert not_installed.value.code == "not_found"
    human = await service.client.post(
        f"{service.api}/egress-credentials",
        json={
            "name": "Human token",
            "allowed_hosts": ["example.org"],
            "value": "token",
        },
    )
    assert human.status_code == 201
    other = await service.client.post(f"{service.organization}/workspaces", json={"name": "Other"})
    assert other.status_code == 201, other.text
    for target_ws, app_id, target_id in [
        (ws, "other", created.id),
        (ws, "claw", human.json()["id"]),
        (other.json()["id"], "claw", created.id),
    ]:
        with pytest.raises(ServiceError) as denied:
            await egress.rotate_app_credential(
                runtime,
                target_ws,
                app_id=app_id,
                actor_id=tenant.principal_id,
                credential_id=target_id,
                value="different",
            )
        assert denied.value.code == "not_found"


async def test_native_thread_create_replay_submit_rollback_and_quiescence(
    service, app_runtime, runner, scripted_model, runs_kit
):
    runtime, ws = app_runtime, service.tenant.workspace_id
    agent = await runs_kit.create_agent(service, scripted_model)
    body = threads.NewThread.model_validate(runs_kit.message(agent, "first", delivery="next_run"))

    async def create():
        async with transaction(runtime.storage) as session:
            admission = await threads.prepare_admission(session, runtime, ws, runner, app_id="claw")
            return await threads.create_thread_in_transaction(
                session, runtime, admission, ws, body, request_key="claw:thread"
            )

    with pytest.raises(ValueError, match="rollback"):
        async with transaction(runtime.storage) as session:
            admission = await threads.prepare_admission(session, runtime, ws, runner, app_id="claw")
            rolled, receipt = await threads.create_thread_in_transaction(
                session, runtime, admission, ws, body, request_key="claw:thread"
            )
            assert receipt.run is not None
            raise ValueError("rollback")
    async with short_session(runtime.storage) as session:
        assert await session.get(ThreadRow, rolled.id) is None
    thread, receipt = await create()
    assert receipt.run is not None and thread.current_run_id == receipt.run.id
    replay, replay_receipt = await create()
    assert replay.id == thread.id and replay_receipt.entry.id == receipt.entry.id
    async with transaction(runtime.storage) as session:
        admission = await threads.prepare_admission(session, runtime, ws, runner, app_id="claw")
        submitted, created = await threads.submit_message_in_transaction(
            session,
            runtime,
            admission,
            ws,
            thread.id,
            threads.Message.model_validate(runs_kit.message(agent, "next", delivery="next_run")),
            request_key="claw:message",
        )
        assert created and submitted.entry.id != receipt.entry.id
        assert (await threads.get_thread_activity(session, ws, thread.id)).has_pending_native_entries
        assert not (await threads.list_child_threads(session, ws, session_id=thread.session_id)).items
        await threads.update_thread_resources(
            session, runtime, ws, app_id="claw", principal_id=runner, root_thread_id=thread.id, browser_id=None
        )
    with pytest.raises(ServiceError) as busy:
        async with transaction(runtime.storage) as session:
            await threads.update_thread_resources(
                session, runtime, ws, app_id="claw", principal_id=runner, root_thread_id=thread.id, environment_id=None
            )
    assert busy.value.details["reason"] == "thread_resources_busy"


async def test_app_egress_patch_checks_current_wait_for_run_without_primary(
    service, app_runtime, runner, scripted_model, runs_kit
):
    from a13n_service.runs.attempts import AttemptControl
    from a13n_service.runs.claim import claim
    from a13n_service.runs.execute import execute
    from a13n_service.runs.tables import RunRow

    runtime, ws = app_runtime, service.tenant.workspace_id
    agent = await runs_kit.create_agent(service, scripted_model, user_questions=True)
    scripted_model.call("ask_user_question", {"questions": [runs_kit.QUESTION]}, call_id="call_ask")
    async with transaction(runtime.storage) as db:
        admission = await threads.prepare_admission(db, runtime, ws, runner, app_id="claw")
        body = threads.NewThread.model_validate(runs_kit.message(agent, "first"))
        thread, receipt = await threads.create_thread_in_transaction(
            db, runtime, admission, ws, body, request_key="root"
        )
        assert receipt.run is not None and not receipt.run.environment_mounts

    (lease,) = await claim(runtime, worker_id="waiting", worker_build="test", limit=1)
    async with transaction(runtime.storage) as db:
        cached_run = await db.get_one(RunRow, receipt.run.id)
        await execute(runtime, lease, AttemptControl())
        current = await db.get_one(ThreadRow, thread.id)
        assert current.current_run_id is None and current.last_run_id == cached_run.id
        assert await db.scalar(select(RunRow.status).where(RunRow.id == cached_run.id)) == "waiting"
        assert cached_run.status == "running"
        with pytest.raises(ServiceError) as busy:
            await threads.update_app_egress_secrets(
                db, runtime, ws, app_id="claw", principal_id=runner, root_thread_id=thread.id, remove_envs=["OLD_TOKEN"]
            )
        assert busy.value.details["reason"] == "thread_resources_busy"


async def test_native_project_revision_and_schedule_facades(service, app_runtime, runner, scripted_model, runs_kit):
    runtime, tenant = app_runtime, service.tenant
    ws, actor = tenant.workspace_id, tenant.principal_id
    agent = await runs_kit.create_agent(service, scripted_model)
    async with transaction(runtime.storage) as session:
        space = await projects.create_memory_space(session, runtime, ws, app_id="claw", actor_id=actor, name="Project")
        assert space.startswith("mspace_")
        await projects.check_resources(session, runtime, ws, principal_id=runner)
        agent_id = agent["id"]
        head, default = await agents.get_agent_default_revision(session, ws, agent_id)
        unchanged = await agents.publish_derived_revision(
            session,
            runtime,
            ws,
            app_id="claw",
            actor_id=actor,
            agent_id=agent_id,
            mutate_config=lambda config: config,
            note=None,
        )
        assert unchanged.id == default.id == head.default_revision_id
        derived = await agents.publish_derived_revision(
            session,
            runtime,
            ws,
            app_id="claw",
            actor_id=actor,
            agent_id=agent_id,
            mutate_config=lambda config: config.model_copy(update={"instructions": "Derived instructions"}),
            note=None,
        )
        assert derived.id != default.id
        assert (await agents.get_agent_default_revision(session, ws, agent_id))[1].id == default.id
        session_id = await schedules.ensure_schedule_session(
            session,
            runtime,
            ws,
            app_id="claw",
            principal_id=runner,
            existing_session_id=None,
            session_create=SessionCreate(title="Scheduled"),
        )
        body = ScheduleCreate.model_validate(
            {
                "name": "Nightly",
                "schedule": {"type": "once", "run_at": datetime.now(UTC) + timedelta(hours=2)},
                "invocation": {
                    "agent_id": agent_id,
                    "agent_revision_id": None,
                    "payload": runs_kit.message(agent, "run")["input"],
                },
                "target": {"session_id": session_id},
            }
        )
        result, created = await schedules.create_fresh_schedule(
            session, runtime, ws, app_id="claw", actor_id=actor, body=body, request_key="claw:schedule"
        )
        assert created and result.app_id == "claw" and not result.labels
        assert (await schedules.list_app_schedules(session, ws, app_id="claw")).items == [result]
        assert await schedules.count_active_fresh_schedules(session, ws, app_id="other") == 0
        assert await schedules.count_active_fresh_schedules(session, ws, app_id="claw") == 1


async def test_rebind_shared_primary_retains_desired_policy_and_freezes_it_on_next_run(
    service,
    app_runtime,
    runner,
    scripted_model,
    runs_kit,
    monkeypatch,
):
    from a13n_service.app_sdk import _thread_resources
    from a13n_service.runs.environments.tables import ThreadEnvironmentRow, ThreadSessionBindingRow
    from a13n_service.runs.schemas import Outcome
    from a13n_service.runs.seal import seal
    from a13n_service.runs.tables import RunRow, SessionRow
    from a13n_service.runs.threads import new_thread

    from .environments_support import with_fake_providers
    from .test_session_credentials import selection

    env = await with_fake_providers(service)
    runtime = replace(env.runtime, apps=app_runtime.apps)
    ws = service.tenant.workspace_id
    agent = await runs_kit.delegating(service, scripted_model, "async")
    inputs = dict(app_id="claw", principal_id=runner)
    async with transaction(runtime.storage) as db:
        env_a, env_b = [
            await projects.reserve_environment(
                db,
                runtime,
                ws,
                **inputs,
                template_id=env.template["id"],
                name=name,
            )
            for name in ("A", "B")
        ]
    read = await egress.create_app_credential(
        runtime,
        ws,
        app_id="claw",
        actor_id=runner,
        name="App egress",
        allowed_hosts=["api.github.com"],
        value="synthetic",
    )
    configuration = threads.SessionConfiguration.model_validate(selection(read.id))
    async with transaction(runtime.storage) as db:
        admission = await threads.prepare_admission(db, runtime, ws, runner, app_id="claw")
        body = threads.NewThread.model_validate(
            runs_kit.message(
                agent,
                "first",
                environments=[{"name": "workspace", "environment_id": env_a}],
            )
        )
        root, receipt = await threads.create_thread_in_transaction(
            db, runtime, admission, ws, body, request_key="claw:new"
        )
        assert receipt.run is not None
    async with transaction(runtime.storage) as db:
        parent = await db.get_one(ThreadRow, root.id)
        origin = await db.get_one(RunRow, receipt.run.id)
        await seal(db, runtime, parent, origin, None, Outcome.cancelled(), at=datetime.now(UTC))
        owner = await db.get_one(SessionRow, root.session_id)
        children = [
            new_thread(
                owner,
                mcp_headers={},
                origin="child",
                origin_thread_id=root.id,
                origin_run_id=origin.id,
                origin_tool_call_id=key,
                subagent="helper",
            )
            for key in ("one", "two")
        ]
        db.add_all(children)
        await db.flush()
        child_ids = sorted(child.id for child in children)
        grandchild = new_thread(
            owner,
            mcp_headers={},
            origin="child",
            origin_thread_id=child_ids[0],
            origin_run_id=origin.id,
            origin_tool_call_id="three",
            subagent="helper",
        )
        db.add(grandchild)
        await db.flush()
        grandchild_id = grandchild.id
    locks = []
    get_thread = _thread_resources.get_thread

    async def track(db, scope, thread_id, **kwargs):
        locks.append(thread_id)
        return await get_thread(db, scope, thread_id, **kwargs)

    monkeypatch.setattr(_thread_resources, "get_thread", track)
    async with transaction(runtime.storage) as db:
        listed = await threads.list_child_threads(db, ws, session_id=root.session_id, origin_thread_id=root.id, limit=1)
        rest = await threads.list_child_threads(
            db, ws, session_id=root.session_id, origin_thread_id=root.id, limit=1, cursor=listed.next_cursor
        )
        assert listed.next_cursor and sorted(item.id for item in (*listed.items, *rest.items)) == child_ids
        await threads.update_thread_resources(
            db, runtime, ws, **inputs, root_thread_id=root.id, environment_id=env_b, session_configuration=configuration
        )
        assert locks == [root.id, *child_ids, grandchild_id]
        for thread_id in locks:
            mount = await db.get_one(ThreadEnvironmentRow, (thread_id, "workspace"))
            assert mount.environment_id == env_b
        await threads.update_thread_resources(db, runtime, ws, **inputs, root_thread_id=root.id, environment_id=env_a)
        saved = await db.get_one(ThreadSessionBindingRow, (root.id, env_a, "default"))
        assert threads.SessionConfiguration.model_validate(saved.configuration) == configuration
        admission = await threads.prepare_admission(db, runtime, ws, runner, app_id="claw")
        message = threads.Message.model_validate(runs_kit.message(agent, "second", delivery="next_run"))
        next_run, created = await threads.submit_message_in_transaction(
            db, runtime, admission, ws, root.id, message, request_key="claw:next"
        )
        assert created and next_run.run is not None
        [mount] = next_run.run.environment_mounts
        assert mount.environment_id == env_a and mount.session_configuration == configuration
        assert mount.session_version == 2


async def test_dynamic_child_blocks_rebinding_until_quiescent_then_inherits_new_policy(
    service,
    app_runtime,
    runner,
    scripted_model,
    runs_kit,
):
    from a13n_service.runs.attempts import AttemptControl
    from a13n_service.runs.claim import claim
    from a13n_service.runs.dynamic_subagents import Spawn
    from a13n_service.runs.environments.tables import ThreadEnvironmentRow, ThreadSessionBindingRow
    from a13n_service.runs.schemas import Outcome
    from a13n_service.runs.seal import seal_attempt
    from a13n_service.runs.subagents import ChildRuns
    from a13n_service.runs.tables import RunRow

    from .environments_support import with_fake_providers
    from .test_session_credentials import selection

    env = await with_fake_providers(service)
    runtime = replace(env.runtime, apps=app_runtime.apps)
    ws = service.tenant.workspace_id
    agent = await runs_kit.create_agent(service, scripted_model, subagents={"dynamic": {"enabled": True}})
    async with transaction(runtime.storage) as db:
        old, new = [
            await projects.reserve_environment(
                db,
                runtime,
                ws,
                app_id="claw",
                principal_id=runner,
                template_id=env.template["id"],
                name=name,
            )
            for name in ("Old", "New")
        ]
    credential = await egress.create_app_credential(
        runtime,
        ws,
        app_id="claw",
        actor_id=runner,
        name="App egress",
        allowed_hosts=["api.github.com"],
        value="synthetic",
    )
    desired = threads.SessionConfiguration.model_validate(selection(credential.id))
    context = {"instance": "parent"}
    async with transaction(runtime.storage) as db:
        admission = await threads.prepare_admission(db, runtime, ws, runner, app_id="claw", app_context=context)
        root, _ = await threads.create_thread_in_transaction(
            db,
            runtime,
            admission,
            ws,
            threads.NewThread.model_validate(
                runs_kit.message(agent, "Parent", environments=[{"name": "workspace", "environment_id": old}])
            ),
            request_key="app-parent",
        )
    parent = {"thread": root.model_dump(mode="json")}

    (parent_lease,) = await claim(runtime, worker_id="parent", worker_build="test", limit=1)
    spawned = await ChildRuns(runtime, parent_lease, AttemptControl(), {}).spawn(
        Spawn(name="worker", instructions="Task role", prompt="Child", selection={"toolsets": []}),
        "dynamic-child",
    )
    (child_lease,) = await claim(runtime, worker_id="child", worker_build="test", limit=1)
    assert child_lease.run_id == spawned.execution_id
    async with short_session(runtime.storage) as db:
        child_run = await db.get_one(RunRow, child_lease.run_id)
        child_thread = await db.get_one(ThreadRow, child_lease.thread_id)
        assert child_run.app_id == child_thread.app_id == "claw"
        assert child_run.app_context == child_thread.app_context == context
    await seal_attempt(runtime, parent_lease, Outcome.cancelled())
    root_id, child_id = parent["thread"]["id"], child_lease.thread_id

    async def rebind():
        async with transaction(runtime.storage) as db:
            return await threads.update_thread_resources(
                db,
                runtime,
                ws,
                app_id="claw",
                principal_id=runner,
                root_thread_id=root_id,
                environment_id=new,
                session_configuration=desired,
            )

    with pytest.raises(ServiceError) as busy:
        await rebind()
    assert busy.value.details["reason"] == "thread_resources_busy"
    assert busy.value.details["id"] == child_id
    async with short_session(runtime.storage) as db:
        assert (await db.get_one(ThreadEnvironmentRow, (child_id, "workspace"))).environment_id == old
    await seal_attempt(runtime, child_lease, Outcome.cancelled())
    assert (await rebind()).environment_id == new
    async with short_session(runtime.storage) as db:
        for thread_id in (root_id, child_id):
            assert (await db.get_one(ThreadEnvironmentRow, (thread_id, "workspace"))).environment_id == new
            binding = await db.get_one(ThreadSessionBindingRow, (thread_id, new, "default"))
            assert threads.SessionConfiguration.model_validate(binding.configuration) == desired
        historical = await db.get_one(RunRow, child_lease.run_id)
        assert historical.environment_mounts[0]["environment_id"] == old


async def test_template_rebinding_queues_and_audits_creation_and_returns_root_ids(service, app_runtime, runner):
    from a13n_service.app_provenance import AppProvenance
    from a13n_service.runs.browsers.tables import ThreadBrowserRow
    from a13n_service.runs.environments.tables import EnvironmentRow, ThreadEnvironmentRow
    from a13n_service.runs.sessions import new_session
    from a13n_service.runs.threads import new_thread

    from .environments_support import with_fake_providers

    env = await with_fake_providers(service)
    runtime = replace(env.runtime, apps=app_runtime.apps)
    tenant = service.tenant
    ws = tenant.workspace_id
    # Register only the desired browser resource; no provider connection is needed for rebinding.
    registered = await service.client.post(
        f"{service.api}/browsers/attach",
        json={
            "name": "Project browser",
            "cdp_url": "wss://browser.example/devtools/browser/project",
        },
    )
    assert registered.status_code == 201, registered.text
    browser_id = registered.json()["id"]
    async with transaction(runtime.storage) as db:
        owner = new_session(tenant.organization_id, ws, runner, provenance=AppProvenance("claw"))
        root = new_thread(owner, mcp_headers={})
        db.add(owner)
        await db.flush()
        db.add(root)
        await db.flush()
        updated = await threads.update_thread_resources(
            db,
            runtime,
            ws,
            app_id="claw",
            principal_id=runner,
            root_thread_id=root.id,
            environment_template_id=env.template["id"],
            template_name="Claw replacement",
            browser_id=browser_id,
        )
        assert isinstance(updated, threads.UpdatedThreadResources)
        assert updated.environment_id is not None and updated.browser_id == browser_id
        root_id = root.id
    async with short_session(runtime.storage) as db:
        row = await db.get_one(EnvironmentRow, updated.environment_id)
        assert (row.status, row.name) == ("creating", "Claw replacement") and row.operation_id is not None
        assert (await db.get_one(ThreadEnvironmentRow, (root_id, "workspace"))).environment_id == row.id
        assert (await db.get_one(ThreadBrowserRow, (root_id, browser_id))).browser_id == browser_id
        event = (
            await db.scalars(
                select(AuditEventRow).where(
                    AuditEventRow.target_id == row.id,
                    AuditEventRow.action == "environment.create",
                )
            )
        ).one()
        assert event.actor_id == runner and event.workspace_id == ws
    async with transaction(runtime.storage) as db:
        args = dict(app_id="claw", principal_id=runner, root_thread_id=root_id)
        assert await threads.update_thread_resources(db, runtime, ws, **args) == updated
        assert await threads.update_thread_resources(db, runtime, ws, **args, browser_id=None) == (
            threads.UpdatedThreadResources(updated.environment_id, None)
        )


async def test_fresh_schedules_filter_instance_labels_and_count_archived_pending(
    service, app_runtime, scripted_model, runs_kit
):
    from a13n_service.infra.db import now
    from a13n_service.runs.schedules.lifecycle import occurrence
    from a13n_service.runs.schedules.tables import ScheduleRow

    runtime, tenant = app_runtime, service.tenant
    ws = tenant.workspace_id
    agent = await runs_kit.create_agent(service, scripted_model)
    async with transaction(runtime.storage) as db:

        async def make(key, instance, app_id="claw"):
            body = ScheduleCreate.model_validate(
                {
                    "name": key,
                    "labels": {"instance": instance, "kind": "workflow"},
                    "schedule": {"type": "once", "run_at": datetime.now(UTC) + timedelta(hours=2)},
                    "invocation": {
                        "agent_id": agent["id"],
                        "agent_revision_id": None,
                        "payload": runs_kit.message(agent, "run")["input"],
                    },
                }
            )
            result, created = await schedules.create_fresh_schedule(
                db,
                runtime,
                ws,
                app_id=app_id,
                actor_id=tenant.principal_id,
                body=body,
                request_key=key,
            )
            assert created
            return result.id

        ids_a = {await make("a1", "a"), await make("a2", "a")}
        b = await make("b", "b")
        await make("other", "a", app_id="other")
        current = await now(db)
        row = await db.get_one(ScheduleRow, b)
        pending = await occurrence(
            db,
            runtime,
            row,
            current,
            trigger="manual",
            requested_by_id=tenant.principal_id,
            request_key="pending-b",
            request_digest="digest",
            status="pending",
        )
        # Exercise the stored-state predicate; the normal archive command first cancels unsubmitted work.
        row.state, row.pause_reason, row.archived_at = "archived", None, current
        await db.flush()
        assert row.pending_occurrence_id == pending.id
        assert await schedules.count_active_fresh_schedules(db, ws, app_id="claw", labels={"instance": "b"}) == 1
        assert await schedules.count_active_fresh_schedules(db, ws, app_id="claw", labels={"instance": "a"}) == 2
        page = await schedules.list_app_schedules(
            db, ws, app_id="claw", labels={"instance": "a", "kind": "workflow"}, limit=1
        )
        assert page.next_cursor is not None
        follow = await schedules.list_app_schedules(
            db, ws, app_id="claw", labels={"kind": "workflow", "instance": "a"}, cursor=page.next_cursor
        )
        assert {item.id for item in (*page.items, *follow.items)} == ids_a
        with pytest.raises(ServiceError) as wrong_filter:
            await schedules.list_app_schedules(db, ws, app_id="claw", labels={"instance": "b"}, cursor=page.next_cursor)
        assert wrong_filter.value.code == "invalid_cursor"
        assert [
            item.id
            for item in (
                await schedules.list_app_schedules(
                    db,
                    ws,
                    app_id="claw",
                    labels={"instance": "b", "app": "other"},
                )
            ).items
        ] == []
        idle = await db.get_one(ScheduleRow, await make("idle", "idle"))
        idle.state, idle.pause_reason, idle.archived_at = "archived", None, current
        await db.flush()
        assert await schedules.count_active_fresh_schedules(db, ws, app_id="claw", labels={"instance": "idle"}) == 0


async def test_app_credential_mutations_follow_outer_commit(service, app_runtime, runner):
    runtime, ws = app_runtime, service.tenant.workspace_id
    owner = dict(app_id="claw", actor_id=runner)
    definition = dict(name="Connector", allowed_hosts=["example.com"], value="original")
    async with short_session(runtime.storage) as db:
        with pytest.raises(RuntimeError, match="outer Service transaction"):
            await egress.create_app_credential_in_transaction(db, runtime, ws, **owner, **definition)

    with pytest.raises(RuntimeError, match="abort generation"):
        async with transaction(runtime.storage) as db:
            orphan = await egress.create_app_credential_in_transaction(db, runtime, ws, **owner, **definition)
            raise RuntimeError("abort generation")
    assert await egress.get_app_credential(runtime, ws, app_id="claw", credential_id=orphan.id) is None
    async with short_session(runtime.storage) as db:
        assert await db.scalar(select(AuditEventRow.id).where(AuditEventRow.target_id == orphan.id)) is None

    async with transaction(runtime.storage) as db:
        created = await egress.create_app_credential_in_transaction(db, runtime, ws, **owner, **definition)
    target = dict(**owner, credential_id=created.id)
    async with runtime.redis.pubsub() as subscriber:
        await subscriber.subscribe(CHANNEL)
        assert (await subscriber.get_message(timeout=2))["type"] == "subscribe"
        for command, extra in [
            (egress.rotate_app_credential_in_transaction, {"value": "new"}),
            (egress.revoke_app_credential_in_transaction, {}),
        ]:
            with pytest.raises(RuntimeError, match="abort generation"):
                async with transaction(runtime.storage) as db:
                    assert (await command(db, runtime, ws, **target, **extra)).credential_version == 2
                    raise RuntimeError("abort generation")
            assert await subscriber.get_message(timeout=0.1) is None
            assert await egress.get_app_credential(runtime, ws, app_id="claw", credential_id=created.id) == created
        async with transaction(runtime.storage) as db:
            assert (
                await egress.rotate_app_credential_in_transaction(db, runtime, ws, **target, value="new")
            ).credential_version == 2
            assert await subscriber.get_message(timeout=0.1) is None
        event = await subscriber.get_message(timeout=2)
        assert json.loads(event["data"]) == {"credential_id": created.id, "version": 2}
        async with transaction(runtime.storage) as db:
            assert (await egress.revoke_app_credential_in_transaction(db, runtime, ws, **target)).state == "revoked"
            assert await subscriber.get_message(timeout=0.1) is None
        event = await subscriber.get_message(timeout=2)
        assert json.loads(event["data"]) == {"credential_id": created.id, "version": 3}


@pytest.mark.parametrize(
    "policy",
    [
        {"egress_mode": "deny"},
        {"egress_mode": "inherit"},
        {"egress_mode": "controlled"},
        {"egress": {"destinations": {"mode": "public"}}},
        {"egress_mode": "controlled", "egress": {"destinations": {"mode": "allowlist", "hosts": ["example.com"]}}},
    ],
)
def test_app_secret_upsert_never_expands_configured_egress(policy):
    from a13n_service.app_sdk._thread_resources import _patch_secrets

    cfg = threads.SessionConfiguration.model_validate(policy)
    ref = egress.SecretReference(env="APP_TOKEN", credential_id="ecred_" + "a" * 24, inject_hosts=("example.org",))
    with pytest.raises(ServiceError) as denied:
        _patch_secrets(cfg, {ref.env: ref}, set(), PublicDestinations(mode="public"))
    assert denied.value.code == "invalid_argument"
    assert _patch_secrets(cfg, {}, {ref.env}, PublicDestinations(mode="public")) == cfg


@pytest.mark.parametrize(
    "initial_destinations",
    [
        PublicDestinations(mode="public"),
        AllowlistDestinations(mode="allowlist", hosts=("api.github.com", "example.org")),
    ],
    ids=["public", "allowlist"],
)
async def test_patch_app_egress_secrets_in_each_shared_binding(
    service, app_runtime, runner, scripted_model, runs_kit, initial_destinations
):
    from a13n_service.app_sdk._access import run_actor
    from a13n_service.resources.egress_credentials.tables import CredentialRow
    from a13n_service.runs.environments import mounts
    from a13n_service.runs.environments.schemas import MountCreate
    from a13n_service.runs.environments.tables import ThreadSessionBindingRow
    from a13n_service.runs.schemas import Outcome
    from a13n_service.runs.seal import seal
    from a13n_service.runs.tables import RunRow, SessionRow
    from a13n_service.runs.threads import new_thread
    from a13n_service.tenancy.authorize import WorkspaceScope

    from .environments_support import with_fake_providers
    from .test_session_credentials import selection

    env = await with_fake_providers(service)
    runtime = replace(env.runtime, apps=app_runtime.apps)
    ws = service.tenant.workspace_id
    agent = await runs_kit.delegating(service, scripted_model, "async")
    inputs = dict(app_id="claw", principal_id=runner)
    async with transaction(runtime.storage) as db:
        env_id = await projects.reserve_environment(
            db, runtime, ws, **inputs, template_id=env.template["id"], name="App"
        )
        admission = await threads.prepare_admission(db, runtime, ws, runner, app_id="claw")
        body = threads.NewThread.model_validate(
            runs_kit.message(agent, "first", environments=[{"name": "workspace", "environment_id": env_id}])
        )
        root, receipt = await threads.create_thread_in_transaction(db, runtime, admission, ws, body, request_key="root")
        assert receipt.run is not None
    args = dict(**inputs, root_thread_id=root.id)
    create_args = dict(actor_id=runner, allowed_hosts=["api.github.com", "example.org"], value="synthetic")
    other = await egress.create_app_credential(runtime, ws, app_id="other", name="Other", **create_args)
    operator = threads.SessionConfiguration.model_validate(
        {**selection(other.id, env="OPERATOR_TOKEN"), "working_directory": "/child", "commands": False}
    )
    async with transaction(runtime.storage) as db:
        owned = await egress.create_app_credential_in_transaction(
            db, runtime, ws, app_id="claw", name="App", **create_args
        )
        ref = egress.SecretReference.model_validate(selection(owned.id)["egress"]["secrets"][0])
    with pytest.raises(ServiceError) as busy:
        async with transaction(runtime.storage) as db:
            await threads.update_app_egress_secrets(db, runtime, ws, **args, set_secrets=[ref])
    assert busy.value.details["reason"] == "thread_resources_busy"

    async with transaction(runtime.storage) as db:
        origin = await db.get_one(RunRow, receipt.run.id)
        parent = await db.get_one(ThreadRow, root.id)
        await seal(db, runtime, parent, origin, None, Outcome.cancelled(), at=datetime.now(UTC))
        owner = await db.get_one(SessionRow, root.session_id)
        shared = new_thread(
            owner,
            mcp_headers={},
            origin="child",
            origin_thread_id=root.id,
            origin_run_id=origin.id,
            origin_tool_call_id="shared",
            subagent="helper",
        )
        fork = new_thread(owner, mcp_headers={}, origin="fork", origin_thread_id=root.id, origin_run_id=origin.id)
        db.add_all([shared, fork])
        await db.flush()
        shared_id, fork_id = shared.id, fork.id
        actor = await run_actor(db, runtime, WorkspaceScope(parent.organization_id, ws), runner)
        for thread in (shared, fork):
            await mounts.mount_environments(
                db,
                thread,
                [MountCreate(name="workspace", environment_id=env_id, session_configuration=operator)],
                principal=actor,
            )

    async def saved(db, thread_id):
        return await db.get_one(ThreadSessionBindingRow, (thread_id, env_id, "default"), populate_existing=True)

    # Use the native HTTP editor to claim a name on the child after the App's earlier read of the tree.
    path = f"{service.api}/threads/{shared_id}/session-bindings/{env_id}/default"
    before = await service.client.get(path)
    claimed = operator.model_dump(mode="json")
    claimed["egress"]["secrets"].append({**claimed["egress"]["secrets"][0], "env": ref.env})
    async with transaction(runtime.storage) as db:
        cached_child = await saved(db, shared_id)
        edited = await service.client.put(
            path, json={"configuration": claimed}, headers={"if-match": before.headers["etag"]}
        )
        assert edited.status_code == 200, edited.text
        assert cached_child.configuration == operator.model_dump(mode="json")
        for changes in ({"set_secrets": [ref]}, {"remove_envs": [ref.env]}):
            with pytest.raises(ServiceError) as conflict:
                await threads.update_app_egress_secrets(
                    db, runtime, ws, **args, initial_destinations=initial_destinations, **changes
                )
            assert conflict.value.details["reason"] == "egress_secret_owner_conflict"
        assert (await saved(db, root.id)).version == 1
    undone = await service.client.put(
        path, json={"configuration": operator.model_dump(mode="json")}, headers={"if-match": edited.headers["etag"]}
    )
    assert undone.status_code == 200, undone.text

    async with transaction(runtime.storage) as db:
        with pytest.raises(ServiceError) as missing_policy:
            await threads.update_app_egress_secrets(db, runtime, ws, **args, set_secrets=[ref])
        assert missing_policy.value.code == "invalid_argument"
        for edits in ({}, {"remove_envs": [ref.env]}):
            await threads.update_app_egress_secrets(
                db, runtime, ws, **args, initial_destinations=initial_destinations, **edits
            )
        root_binding = await saved(db, root.id)
        assert root_binding.version == 1
        assert threads.SessionConfiguration.model_validate(root_binding.configuration) == threads.SessionConfiguration()

    with pytest.raises(RuntimeError, match="rollback bindings"):
        async with transaction(runtime.storage) as db:
            await threads.update_app_egress_secrets(
                db, runtime, ws, **args, set_secrets=[ref], initial_destinations=initial_destinations
            )
            assert (await saved(db, root.id)).version == 2
            raise RuntimeError("rollback bindings")
    async with transaction(runtime.storage) as db:
        root_before = await saved(db, root.id)
        assert root_before.version == 1
        other_ref = ref.model_copy(update={"credential_id": other.id})
        with pytest.raises(ServiceError) as denied:
            await threads.update_app_egress_secrets(db, runtime, ws, **args, set_secrets=[other_ref])
        assert denied.value.code == "not_found"
        await threads.update_app_egress_secrets(
            db, runtime, ws, **args, set_secrets=[ref], initial_destinations=initial_destinations
        )
        root_cfg = threads.SessionConfiguration.model_validate((await saved(db, root.id)).configuration)
        child_cfg = threads.SessionConfiguration.model_validate((await saved(db, shared_id)).configuration)
        assert root_cfg.egress_mode == "controlled" and root_cfg.egress.destinations == initial_destinations
        assert root_cfg.credential_references == (ref,)
        assert child_cfg.credential_references == (*operator.credential_references, ref)
        assert child_cfg.model_dump(exclude={"egress"}) == operator.model_dump(exclude={"egress"})
        assert child_cfg.egress.destinations == operator.egress.destinations
        assert (await saved(db, fork_id)).configuration == operator.model_dump(mode="json")
        await threads.update_app_egress_secrets(db, runtime, ws, **args, set_secrets=[ref])
        assert (await saved(db, root.id)).version == 2
        assert (await db.get_one(RunRow, receipt.run.id)).environment_mounts[0]["session_configuration"][
            "egress"
        ] is None
    # The root would accept this host, but supplying initialization must not widen the child's existing allowlist.
    wide_ref = ref.model_copy(update={"env": "EXTRA_TOKEN", "inject_hosts": ("example.org",)})
    async with transaction(runtime.storage) as db:
        with pytest.raises(ServiceError) as narrow:
            await threads.update_app_egress_secrets(
                db, runtime, ws, **args, set_secrets=[wide_ref], initial_destinations=initial_destinations
            )
        assert narrow.value.code == "invalid_argument"
        assert (await saved(db, root.id)).version == 2

    async def set_child_policy(configuration):
        current = await service.client.get(path)
        changed = await service.client.put(
            path, json={"configuration": configuration}, headers={"if-match": current.headers["etag"]}
        )
        assert changed.status_code == 200, changed.text

    # With the configured root visited first, a later child refusal must leave both bindings unchanged.
    for policy in ({}, {"egress_mode": "deny"}, {"egress_mode": "inherit"}):
        await set_child_policy(policy)
        async with transaction(runtime.storage) as db:
            child_version = (await saved(db, shared_id)).version
            init = {"initial_destinations": initial_destinations} if policy else {}
            with pytest.raises(ServiceError) as refused:
                await threads.update_app_egress_secrets(db, runtime, ws, **args, set_secrets=[wide_ref], **init)
            assert refused.value.code == "invalid_argument"
            assert (await saved(db, root.id)).version == 2
            child_binding = await saved(db, shared_id)
            assert child_binding.version == child_version
            assert threads.SessionConfiguration.model_validate(child_binding.configuration) == (
                threads.SessionConfiguration.model_validate(policy)
            )
    await set_child_policy(child_cfg.model_dump(mode="json"))

    async with transaction(runtime.storage) as db:
        cached_credential = await db.get_one(CredentialRow, owned.id)
        # Revoke in a separate committed Service transaction before this caller takes its organization lock.
        await egress.revoke_app_credential(runtime, ws, app_id="claw", actor_id=runner, credential_id=owned.id)
        assert cached_credential.state == "active"
        root_before, child_before = (await saved(db, root.id)).version, (await saved(db, shared_id)).version
        alias = ref.model_copy(update={"env": "SECOND_APP_TOKEN"})
        with pytest.raises(ServiceError) as revoked:
            await threads.update_app_egress_secrets(db, runtime, ws, **args, set_secrets=[alias])
        assert revoked.value.details["fields"][0]["reason"] == "credential_revoked"
        assert cached_credential.state == "revoked"
        assert (await saved(db, root.id)).version == root_before
        assert (await saved(db, shared_id)).version == child_before
        await threads.update_app_egress_secrets(db, runtime, ws, **args, remove_envs=[ref.env])
        root_cfg = threads.SessionConfiguration.model_validate((await saved(db, root.id)).configuration)
        assert root_cfg.egress_mode == "controlled" and root_cfg.egress.destinations == initial_destinations
        assert root_cfg.credential_references == ()
        assert (await saved(db, shared_id)).configuration == operator.model_dump(mode="json")


async def test_is_app_enabled_checks_organization_and_workspace_policy(service, app_runtime):
    from a13n_service.app_sdk import is_app_enabled
    from a13n_service.app_sdk import short_session as sdk_short_session
    from a13n_service.infra.ids import new_object_id

    runtime, tenant = app_runtime, service.tenant
    org_id, ws_id = tenant.organization_id, tenant.workspace_id
    async with sdk_short_session(runtime.storage) as session:
        assert await is_app_enabled(session, runtime, "claw", organization_id=org_id) is True
        assert await is_app_enabled(session, runtime, "claw", workspace_id=ws_id) is True
        assert await is_app_enabled(session, runtime, "claw", organization_id=org_id, workspace_id=ws_id) is True
        assert await is_app_enabled(session, runtime, "disabled", organization_id=org_id) is False
        assert await is_app_enabled(session, runtime, "disabled", workspace_id=ws_id) is False
        assert await is_app_enabled(session, runtime, "claw", organization_id=new_object_id("org")) is False
        assert await is_app_enabled(session, runtime, "claw", workspace_id=new_object_id("ws")) is False
        assert (
            await is_app_enabled(session, runtime, "claw", organization_id=new_object_id("org"), workspace_id=ws_id)
            is False
        )
        with pytest.raises(ServiceError) as missing:
            await is_app_enabled(session, runtime, "uninstalled", organization_id=org_id)
        assert missing.value.code == "not_found"
        with pytest.raises(ValueError, match="organization_id or workspace_id"):
            await is_app_enabled(session, runtime, "claw")


async def test_get_run_output_reads_sealed_outputs_failures_assets_and_respects_scope(
    service, app_runtime, runner, scripted_model, runs_kit
):
    from a13n_service.app_sdk import short_session as sdk_short_session
    from a13n_service.infra.ids import new_object_id
    from a13n_service.resources.assets.schemas import AssetCreate
    from a13n_service.resources.assets.service import create_asset
    from a13n_service.resources.uploads import service as uploads
    from a13n_service.runs.attempts import AttemptControl
    from a13n_service.runs.claim import claim
    from a13n_service.runs.execute import execute
    from a13n_service.runs.schemas import Failure, Outcome
    from a13n_service.runs.seal import seal
    from a13n_service.runs.tables import RunRow
    from a13n_service.tenancy.authorize import WorkspaceScope

    runtime, tenant = app_runtime, service.tenant
    ws = tenant.workspace_id
    other_ws = (await service.client.post(f"{service.organization}/workspaces", json={"name": "Other WS"})).json()["id"]
    model_key = await runs_kit.create_model(service, scripted_model)
    agent = await runs_kit.add_agent(service, "text", model_key)
    structured_agent = await runs_kit.add_agent(
        service,
        "structured",
        model_key,
        output_spec={"schema": {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]}},
    )
    waiting_agent = await runs_kit.add_agent(service, "waiting", model_key, user_questions=True)

    # 1. Non-sealed accepted run returns status with sealed=False and empty output/assets.
    started = await runs_kit.start_thread(service, agent, "hello")
    text_run_id = started["run"]["id"]
    async with sdk_short_session(runtime.storage) as session:
        pending = await threads.get_run_output(session, ws, text_run_id)
        assert pending.run_id == text_run_id
        assert pending.status == "accepted"
        assert pending.sealed is False
        assert pending.sealed_at is None
        assert pending.output is None and pending.output_text is None
        assert pending.failure is None and pending.wait_reason is None
        assert pending.assets == ()

    # Execute to completion with text output and attach one asset sourced from this run plus one unrelated upload.
    scripted_model.say("final assistant reply")
    (lease,) = await claim(runtime, worker_id="sdk-out-text", worker_build="test", limit=1)
    assert lease.run_id == text_run_id
    await execute(runtime, lease, AttemptControl())

    scope = WorkspaceScope(tenant.organization_id, ws)
    from .test_connections import admin

    actor = admin(service)
    published_upload = await uploads.store(
        runtime.storage,
        runtime.objects,
        scope,
        tenant.principal_id,
        request_key="sdk-run-asset",
        filename="report.txt",
        content_type="text/plain",
        content=b"hello report",
    )
    published_asset, _ = await create_asset(
        runtime.storage,
        actor,
        ws,
        AssetCreate(upload_id=published_upload.upload_id, name="report.txt"),
        source={"run_id": text_run_id, "run_attempt_id": lease.attempt_id, "tool_call_id": "call_1"},
    )
    unrelated_upload = await uploads.store(
        runtime.storage,
        runtime.objects,
        scope,
        tenant.principal_id,
        request_key="sdk-unrelated-asset",
        filename="other.txt",
        content_type="text/plain",
        content=b"unrelated",
    )
    await create_asset(runtime.storage, actor, ws, AssetCreate(upload_id=unrelated_upload.upload_id, name="other.txt"))

    async with sdk_short_session(runtime.storage) as session:
        completed = await threads.get_run_output(session, ws, text_run_id)
        assert completed.sealed is True
        assert completed.status == "completed"
        assert completed.output == "final assistant reply"
        assert completed.output_text == "final assistant reply"
        assert completed.failure is None
        assert completed.wait_reason is None
        assert len(completed.assets) == 1
        assert completed.assets[0].id == published_asset.id
        assert completed.assets[0].name == "report.txt"
        assert completed.assets[0].content_type == "text/plain"
        assert completed.assets[0].size == len(b"hello report")
        assert completed.assets[0].digest == published_asset.digest

        # Wrong workspace and missing run ID both raise not_found.
        for target_ws, target_run in ((other_ws, text_run_id), (ws, new_object_id("run"))):
            with pytest.raises(ServiceError) as missing:
                await threads.get_run_output(session, target_ws, target_run)
            assert missing.value.code == "not_found"

    # 2. Structured output preserves raw JSON in `output` and leaves `output_text=None`.
    structured_start = await runs_kit.start_thread(service, structured_agent, "structured")
    structured_run_id = structured_start["run"]["id"]
    scripted_model.call("final_result", {"ok": True}, call_id="call_struct")
    (struct_lease,) = await claim(runtime, worker_id="sdk-out-struct", worker_build="test", limit=1)
    assert struct_lease.run_id == structured_run_id
    await execute(runtime, struct_lease, AttemptControl())
    async with sdk_short_session(runtime.storage) as session:
        structured = await threads.get_run_output(session, ws, structured_run_id)
        assert structured.sealed is True and structured.status == "completed"
        assert structured.output == {"ok": True}
        assert structured.output_text is None
        assert structured.assets == ()

    # 3. Failed run exposes Failure details and empty output.
    failed_start = await runs_kit.start_thread(service, agent, "fail")
    failed_run_id = failed_start["run"]["id"]
    async with transaction(runtime.storage) as session:
        thread_row = await session.get_one(ThreadRow, failed_start["thread"]["id"])
        run_row = await session.get_one(RunRow, failed_run_id)
        await seal(
            session,
            runtime,
            thread_row,
            run_row,
            None,
            Outcome(status="failed", failure=Failure(code="provider_error", message="upstream failed")),
            at=datetime.now(UTC),
        )
    async with sdk_short_session(runtime.storage) as session:
        failed = await threads.get_run_output(session, ws, failed_run_id)
        assert failed.sealed is True and failed.status == "failed"
        assert failed.output is None and failed.output_text is None
        assert failed.failure == Failure(code="provider_error", message="upstream failed")

    # 4. Waiting run reports status="waiting" and wait_reason.
    waiting_start = await runs_kit.start_thread(service, waiting_agent, "ask")
    waiting_run_id = waiting_start["run"]["id"]
    scripted_model.call("ask_user_question", {"questions": [runs_kit.QUESTION]}, call_id="call_wait")
    (wait_lease,) = await claim(runtime, worker_id="sdk-out-wait", worker_build="test", limit=1)
    assert wait_lease.run_id == waiting_run_id
    await execute(runtime, wait_lease, AttemptControl())
    async with sdk_short_session(runtime.storage) as session:
        waiting = await threads.get_run_output(session, ws, waiting_run_id)
        assert waiting.sealed is True and waiting.status == "waiting"
        assert waiting.wait_reason == "call"
        assert waiting.output is None and waiting.failure is None


async def test_read_asset_content_returns_verified_bytes_respects_scope_retirement_and_bounds(
    service, app_runtime, monkeypatch
):
    from a13n_service.infra.ids import new_object_id
    from a13n_service.resources.assets.schemas import AssetCreate
    from a13n_service.resources.assets.service import create_asset, retire_asset
    from a13n_service.resources.uploads import service as uploads
    from a13n_service.tenancy.authorize import WorkspaceScope

    from .test_connections import admin

    runtime, tenant = app_runtime, service.tenant
    ws = tenant.workspace_id
    other_ws = (await service.client.post(f"{service.organization}/workspaces", json={"name": "Other Assets"})).json()[
        "id"
    ]
    payload = b"hello asset bytes"
    upload = await uploads.store(
        runtime.storage,
        runtime.objects,
        WorkspaceScope(tenant.organization_id, ws),
        tenant.principal_id,
        request_key="sdk-read-asset",
        filename="diagram.bin",
        content_type="application/octet-stream",
        content=payload,
    )
    created, _ = await create_asset(
        runtime.storage,
        admin(service),
        ws,
        AssetCreate(upload_id=upload.upload_id, name="diagram.bin"),
    )

    # Active asset reads back matching metadata and bytes (both unbounded and at exact max_bytes).
    for limit in (None, len(payload)):
        meta, data = await threads.read_asset_content(runtime, ws, created.id, max_bytes=limit)
        assert meta == threads.RunAsset(
            id=created.id,
            name="diagram.bin",
            content_type="application/octet-stream",
            size=len(payload),
            digest=created.digest,
            retired_at=None,
            created_at=created.created_at,
        )
        assert data == payload

    # Wrong workspace and unknown asset ID both raise not_found.
    for target_ws, target_asset in ((other_ws, created.id), (ws, new_object_id("ast"))):
        with pytest.raises(ServiceError) as missing:
            await threads.read_asset_content(runtime, target_ws, target_asset)
        assert missing.value.code == "not_found"

    # Invalid max_bytes and over-limit reads fail before touching object storage.
    object_reads = 0
    original_get = runtime.objects.get

    async def counting_get(key: str) -> bytes | None:
        nonlocal object_reads
        object_reads += 1
        return await original_get(key)

    monkeypatch.setattr(runtime.objects, "get", counting_get)
    for bad_limit in (0, -1, False, True):
        with pytest.raises(ServiceError) as invalid_limit:
            await threads.read_asset_content(runtime, ws, created.id, max_bytes=bad_limit)
        assert invalid_limit.value.code == "invalid_argument"
        assert invalid_limit.value.details["fields"][0]["field"] == "max_bytes"

    with pytest.raises(ServiceError) as too_large:
        await threads.read_asset_content(runtime, ws, created.id, max_bytes=len(payload) - 1)
    assert too_large.value.code == "payload_too_large"
    assert too_large.value.details["limit"] == len(payload) - 1
    assert object_reads == 0

    # Digest mismatch in object storage fails with unavailable.
    async def tampered_get(key: str) -> bytes | None:
        return b"X" * len(payload)

    monkeypatch.setattr(runtime.objects, "get", tampered_get)
    with pytest.raises(ServiceError) as corrupted:
        await threads.read_asset_content(runtime, ws, created.id)
    assert corrupted.value.code == "unavailable"

    # Restore object store, retire the asset, and confirm retired assets remain readable.
    monkeypatch.setattr(runtime.objects, "get", original_get)
    fetched = await service.client.get(f"{service.api}/assets/{created.id}")
    assert fetched.status_code == 200, fetched.text
    retired = await retire_asset(runtime.storage, admin(service), ws, created.id, if_match=fetched.headers["etag"])
    assert retired.retired_at is not None

    retired_meta, retired_data = await threads.read_asset_content(runtime, ws, created.id)
    assert retired_meta.id == created.id
    assert retired_meta.retired_at == retired.retired_at
    assert retired_data == payload


async def test_app_objects_namespace_authority_and_references(service, app_runtime):
    from a13n_service.app_sdk.objects import AppObjects

    workspace = service.tenant.workspace_id
    owner = AppObjects(app_runtime, workspace, "claw")
    other = AppObjects(app_runtime, workspace, "other")
    snapshot = await owner.put(b"seed\x00bytes", content_type="application/octet-stream", prefix="snapshots/a")
    assert snapshot.key.startswith(f"apps/claw/{service.tenant.organization_id}/{workspace}/snapshots/a/")
    assert await owner.get(snapshot.key) == await owner.read(snapshot) == b"seed\x00bytes"
    assert await owner.keys("snapshots") == [snapshot.key]
    assert await owner.keys("snapshots", after=snapshot.key) == []
    assert await other.keys() == []
    for request in (
        lambda: other.get(snapshot.key),
        lambda: other.read(snapshot),
        lambda: other.delete(snapshot.key),
        lambda: other.keys(after=snapshot.key),
        lambda: owner.get(snapshot.key.replace(f"/{workspace}/", "/other-workspace/")),
        lambda: owner.put(b"no", content_type="text/plain", prefix="../other"),
        lambda: owner.keys("snapshots/../other"),
    ):
        with pytest.raises(ValueError):
            await request()
    await owner.delete(snapshot.key)
    assert await owner.get(snapshot.key) is None and await owner.keys() == []
    async with transaction(app_runtime.storage) as db:
        org = await db.get_one(OrganizationRow, service.tenant.organization_id)
        org.settings = {**org.settings, "app_plugins": {"enabled": ["other"]}}
    with pytest.raises(ServiceError) as denied:
        await owner.keys()
    assert denied.value.code == "disabled"


async def test_public_threads_cannot_stamp_or_create_app_roots(service, app_runtime, runner, scripted_model, runs_kit):
    from a13n_service.runs.tables import InboxEntryRow, RunRow, SessionRow
    from psycopg.errors import RaiseException
    from sqlalchemy import update
    from sqlalchemy.exc import DBAPIError

    tenant = service.tenant
    agent = await runs_kit.create_agent(service, scripted_model)
    message = runs_kit.message(agent, "first")
    context = {"instance": "a"}
    async with transaction(app_runtime.storage) as db:
        admission = await threads.prepare_admission(
            db, app_runtime, tenant.workspace_id, runner, app_id="claw", app_context=context
        )
        root, receipt = await threads.create_thread_in_transaction(
            db,
            app_runtime,
            admission,
            tenant.workspace_id,
            threads.NewThread.model_validate(message),
            request_key="owned-root",
        )
        assert receipt.run is not None and root.app_id == receipt.entry.app_id == receipt.run.app_id == "claw"
        assert receipt.run.trigger_app_id == "claw"
        session = await db.get_one(SessionRow, root.session_id)
        run = await db.get_one(RunRow, receipt.run.id)
        assert session.app_context == run.app_context == context

    async def read(path, **params):
        response = await service.client.get(f"{service.api}/{path}", params=params)
        assert response.status_code == 200, response.text
        return response.json()

    for value in (
        (await read("runs", thread_id=root.id))["items"][0],
        (await read(f"threads/{root.id}/runs"))["items"][0],
        await read(f"runs/{receipt.run.id}", view="compact"),
    ):
        assert value["id"] == receipt.run.id
        assert value["app_id"] == value["trigger_app_id"] == "claw"
        assert "app_context" not in value
    for entry in (
        (await read(f"threads/{root.id}/inbox", view="compact"))["items"][0],
        await read(f"threads/{root.id}/inbox/{receipt.entry.id}", view="compact"),
    ):
        assert (entry["id"], entry["app_id"]) == (receipt.entry.id, "claw")

    path = f"{service.api}/threads"
    refused = await service.client.post(
        path, json={**message, "session_id": root.session_id}, headers=runs_kit.fresh_key()
    )
    assert refused.status_code == 409, refused.text
    assert refused.json()["error"]["details"]["reason"] == "app_managed_session"
    forged = await service.client.post(
        path, json={**message, "app_id": "claw", "app_context": context}, headers=runs_kit.fresh_key()
    )
    assert forged.status_code == 400, forged.text
    assert {item["field"]: item["reason"] for item in forged.json()["error"]["details"]["fields"]} == {
        "body.app_id": "extra_forbidden",
        "body.app_context": "extra_forbidden",
    }
    for table, key, values in (
        (SessionRow, root.session_id, {"app_id": "other"}),
        (ThreadRow, root.id, {"app_context": {"instance": "forged"}}),
        (InboxEntryRow, receipt.entry.id, {"app_id": None}),
        (RunRow, receipt.run.id, {"trigger_app_id": None}),
    ):
        with pytest.raises(DBAPIError) as rejected:
            async with transaction(app_runtime.storage) as db:
                await db.execute(update(table).where(table.id == key).values(**values))
        assert isinstance(rejected.value.orig, RaiseException)
    with pytest.raises(ServiceError) as denied:
        async with transaction(app_runtime.storage) as db:
            await threads.update_thread_resources(
                db,
                app_runtime,
                tenant.workspace_id,
                app_id="other",
                principal_id=runner,
                root_thread_id=root.id,
                browser_id=None,
            )
    assert denied.value.code == "conflict" and denied.value.details["reason"] == "app_owner_mismatch"

    from .environments_support import interrupt

    await interrupt(service, receipt.run.id)
    fork = await service.client.post(
        f"{service.api}/runs/{receipt.run.id}/fork", json=message, headers=runs_kit.fresh_key()
    )
    assert fork.status_code == 201, fork.text
    forked = fork.json()
    assert forked["run"]["app_id"] == forked["thread"]["app_id"] == "claw"
    assert forked["run"]["trigger_app_id"] is None
    async with short_session(app_runtime.storage) as db:
        fork_thread = await db.get_one(ThreadRow, forked["thread"]["id"])
        fork_run = await db.get_one(RunRow, forked["run"]["id"])
        assert fork_thread.app_context == fork_run.app_context == context


async def test_app_schedule_stamps_occurrence_and_rejects_public_retarget(
    service, app_runtime, scripted_model, runs_kit
):
    from a13n_service.runs.schedules import dispatch
    from a13n_service.runs.schedules.tables import OccurrenceRow, ScheduleRow
    from a13n_service.runs.tables import InboxEntryRow, RunRow, SessionRow

    tenant = service.tenant
    agent = await runs_kit.create_agent(service, scripted_model)
    context = {"instance": "weekly"}
    body = ScheduleCreate.model_validate(
        {
            "name": "Owned schedule",
            "schedule": {"type": "once", "run_at": datetime.now(UTC) + timedelta(hours=2)},
            "invocation": {
                "agent_id": agent["id"],
                "agent_revision_id": None,
                "payload": runs_kit.message(agent, "roll up")["input"],
            },
        }
    )
    async with transaction(app_runtime.storage) as db:
        schedule, created = await schedules.create_fresh_schedule(
            db,
            app_runtime,
            tenant.workspace_id,
            app_id="claw",
            app_context=context,
            actor_id=tenant.principal_id,
            body=body,
            request_key="owned-schedule",
        )
        assert created and schedule.app_id == "claw"
        scoped = await schedules.list_app_schedules(db, tenant.workspace_id, app_id="claw", app_context=context)
        assert [item.id for item in scoped.items] == [schedule.id]
        assert not (
            await schedules.list_app_schedules(
                db, tenant.workspace_id, app_id="claw", app_context={"instance": "other"}
            )
        ).items
    path = f"{service.api}/schedules/{schedule.id}"
    headers = {"if-match": (await service.client.get(path)).headers["etag"]}
    edit = await service.client.patch(path, headers=headers, json={"target": {"mode": "thread"}})
    assert edit.status_code == 409 and edit.json()["error"]["details"]["reason"] == "app_managed_schedule_target", (
        edit.text
    )
    result = await service.client.post(f"{path}/dispatch", headers={**headers, **runs_kit.fresh_key()}, json={})
    assert result.status_code == 202, result.text
    await dispatch.process(app_runtime, schedule.id)
    async with short_session(app_runtime.storage) as db:
        occurrence = await db.get_one(OccurrenceRow, result.json()["id"])
        assert occurrence.status == "submitted"
        entry = await db.get_one(InboxEntryRow, occurrence.entry_id)
        thread = await db.get_one(ThreadRow, occurrence.thread_id)
        session = await db.get_one(SessionRow, thread.session_id)
        run = await db.get_one(RunRow, entry.assigned_run_id)
        for row in (await db.get_one(ScheduleRow, schedule.id), occurrence, thread, session, run):
            assert row.app_id == "claw" and row.app_context == context
        assert entry.app_id == run.trigger_app_id == "claw"


async def test_app_memory_space_provenance_is_read_only(service, app_runtime):
    from a13n_service.resources.memories.tables import MemorySpaceRow
    from psycopg.errors import RaiseException
    from sqlalchemy import update
    from sqlalchemy.exc import DBAPIError

    tenant = service.tenant
    context = {"instance": "library"}
    async with transaction(app_runtime.storage) as db:
        space_id = await projects.create_memory_space(
            db,
            app_runtime,
            tenant.workspace_id,
            app_id="claw",
            app_context=context,
            actor_id=tenant.principal_id,
            name="App library",
        )
        row = await db.get_one(MemorySpaceRow, space_id)
        assert row.app_id == "claw" and row.app_context == context
    view = await service.client.get(f"{service.api}/memory-spaces/{space_id}")
    assert view.status_code == 200 and view.json()["app_id"] == "claw", view.text
    with pytest.raises(DBAPIError) as rejected:
        async with transaction(app_runtime.storage) as db:
            await db.execute(update(MemorySpaceRow).where(MemorySpaceRow.id == space_id).values(app_context=None))
    assert isinstance(rejected.value.orig, RaiseException)


async def test_reusing_app_owned_targets_preserves_existing_context(
    service, app_runtime, runner, scripted_model, runs_kit
):
    from a13n_service.app_provenance import AppProvenance
    from a13n_service.app_sdk._access import app_actor, app_workspace
    from a13n_service.runs.schedules import service as schedule_service
    from a13n_service.runs.schedules.schemas import ScheduleInvocation, ScheduleTarget

    workspace = service.tenant.workspace_id
    agent = await runs_kit.create_agent(service, scripted_model)
    message = runs_kit.message(agent, "Reuse a target")
    context = {"instance": "shared"}
    async with transaction(app_runtime.storage) as db:

        async def ensure(existing=None, app_context=None):
            return await schedules.ensure_schedule_session(
                db,
                app_runtime,
                workspace,
                app_id="claw",
                principal_id=runner,
                existing_session_id=existing,
                session_create=SessionCreate(title="Owned Session"),
                app_context=app_context,
            )

        existing = await ensure(app_context=context)
        assert await ensure(existing) == await ensure(existing, context) == existing
        empty = await ensure()
        assert await ensure(empty, {}) == empty
        for mismatch in ({}, {"instance": "wrong"}):
            with pytest.raises(ServiceError) as denied:
                await ensure(existing, mismatch)
            assert denied.value.details["reason"] == "app_owner_mismatch"

        body = threads.NewThread.model_validate({**message, "session_id": existing})
        admission = await threads.prepare_admission(db, app_runtime, workspace, runner, app_id="claw")
        root, receipt = await threads.create_thread_in_transaction(
            db,
            app_runtime,
            admission,
            workspace,
            body,
            request_key="reuse-owned-target",
        )
        assert receipt.run is not None
        assert (await db.get_one(ThreadRow, root.id)).app_context == context
        scope = await app_workspace(db, app_runtime, workspace, "claw")
        actor = await app_actor(db, app_runtime, scope, runner)
        invocation = ScheduleInvocation.model_validate(
            {"agent_id": agent["id"], "agent_revision_id": None, "payload": message["input"]}
        )
        for target, expected in (
            (ScheduleTarget(session_id=existing), (existing, None)),
            (ScheduleTarget(mode="thread", thread_id=root.id), (existing, root.id)),
        ):
            assert (
                await schedule_service.resolve_target(
                    db,
                    app_runtime,
                    actor,
                    scope,
                    target,
                    invocation,
                    provenance=AppProvenance("claw"),
                )
                == expected
            )
            with pytest.raises(ServiceError) as denied:
                await schedule_service.resolve_target(
                    db,
                    app_runtime,
                    actor,
                    scope,
                    target,
                    invocation,
                    provenance=AppProvenance("claw", {"instance": "different"}),
                )
            assert denied.value.details["reason"] == "app_owner_mismatch"

    async with transaction(app_runtime.storage) as db:
        admission = await threads.prepare_admission(db, app_runtime, workspace, runner, app_id="claw")
        replayed, replay = await threads.create_thread_in_transaction(
            db, app_runtime, admission, workspace, body, request_key="reuse-owned-target"
        )
        assert replayed.id == root.id
        assert replay.entry.id == receipt.entry.id
        assert replay.run is not None and replay.run.id == receipt.run.id


async def test_managed_browser_provenance_is_transactional_and_read_only(service, app_runtime, runner, runs_kit):
    from a13n_service.infra.ids import new_object_id
    from a13n_service.runs.browsers.tables import BrowserRow
    from sqlalchemy import update
    from sqlalchemy.exc import DBAPIError

    from .test_browsers import setup

    supplier, public = await setup(service, runs_kit)
    runtime = replace(service.runtime, apps=app_runtime.apps)
    ws = service.tenant.workspace_id
    path = f"{service.api}/browsers"
    body = {"provider_id": public["provider_id"], "name": "App project"}
    provenance = {"app_id": "claw", "app_context": {"project": "private-context"}}

    async def reserve(db, **overrides):
        return await projects.reserve_browser(
            db, runtime, ws, **(body | provenance | {"principal_id": runner} | overrides)
        )

    for suffix, request in [("", body), ("/attach", {"name": "External", "cdp_url": "wss://browser.example/cdp"})]:
        for key, value in provenance.items():
            response = await service.client.post(f"{path}{suffix}", json={**request, key: value})
            assert response.status_code == 400, response.text
            assert response.json()["error"]["details"]["fields"] == [
                {"field": f"body.{key}", "reason": "extra_forbidden"}
            ]
        response = await service.client.post(f"{path}{suffix}", json=request)
        assert response.status_code == 201, response.text
        assert response.json()["app_id"] is None and "app_context" not in response.json()

    with pytest.raises(RuntimeError, match="outer Service transaction"):
        async with short_session(runtime.storage) as db:
            await reserve(db)
    for overrides, code in [
        (dict(app_id="disabled"), "disabled"),
        (dict(principal_id=service.tenant.principal_id), "forbidden"),
    ]:
        with pytest.raises(ServiceError) as refused:
            async with transaction(runtime.storage) as db:
                await reserve(db, **overrides)
        assert refused.value.code == code

    with pytest.raises(RuntimeError, match="abort project"):
        async with transaction(runtime.storage) as db:
            rolled_back = await reserve(db)
            assert (await db.get_one(BrowserRow, rolled_back)).app_id == "claw"
            raise RuntimeError("abort project")
    assert (await service.client.get(f"{path}/{rolled_back}")).status_code == 404

    async with transaction(runtime.storage) as db:
        browser_id = await reserve(db)
        row = await db.get_one(BrowserRow, browser_id)
        assert row.app_id == "claw" and row.app_context == provenance["app_context"]
        assert row.status == "reserved" and row.created_by_id == runner
    assert supplier.creates == 0
    read = await service.client.get(f"{path}/{browser_id}")
    assert read.status_code == 200 and read.json()["app_id"] == "claw", read.text
    assert "app_context" not in read.json() and "private-context" not in read.text

    for patch in ({"app_id": "other"}, {"app_id": None}, {"app_context": {"project": "new"}}, {"app_context": None}):
        with pytest.raises(DBAPIError, match="immutable"):
            async with transaction(runtime.storage) as db:
                await db.execute(update(BrowserRow).where(BrowserRow.id == browser_id).values(**patch))
    with pytest.raises(DBAPIError, match="ck_browsers_app_context_owner"):
        async with transaction(runtime.storage) as db:
            db.add(
                BrowserRow(
                    id=new_object_id("browser"),
                    organization_id=service.tenant.organization_id,
                    workspace_id=ws,
                    name="No owner",
                    provider_id=public["provider_id"],
                    recipe={},
                    provider_identity={},
                    app_context={"project": "missing owner"},
                ),
            )
            await db.flush()


async def test_app_list_filters_bind_pagination_to_exact_provenance(
    service, app_runtime, runner, runs_kit, scripted_model
):
    from .environments_support import reserve as reserve_environment
    from .environments_support import with_fake_providers
    from .test_browsers import setup

    ws, actor = service.tenant.workspace_id, service.tenant.principal_id
    _, public_browser = await setup(service, runs_kit)
    browser_runtime = replace(service.runtime, apps=app_runtime.apps)
    paths = ("sessions", "environments", "browsers", "memory-spaces", "schedules", "egress-credentials")
    owned: dict[str, dict[str, set[str]]] = {path: {"claw": set(), "other": set()} for path in paths}
    # Two owned rows per App ensure that both App selections issue a cursor.
    apps = [(app_id, f"{app_id}-{index}") for app_id in ("claw", "other") for index in range(2)]
    async with transaction(browser_runtime.storage) as db:
        for app_id, name in apps:
            browser_id = await projects.reserve_browser(
                db,
                browser_runtime,
                ws,
                principal_id=runner,
                app_id=app_id,
                provider_id=public_browser["provider_id"],
                name=name,
            )
            owned["browsers"][app_id].add(browser_id)

    env = await with_fake_providers(service)
    runtime = replace(env.runtime, apps=app_runtime.apps)
    agent = await runs_kit.create_agent(service, scripted_model)
    schedule_body = {
        "schedule": {"type": "once", "run_at": datetime.now(UTC) + timedelta(hours=2)},
        "invocation": {
            "agent_id": agent["id"],
            "agent_revision_id": None,
            "payload": runs_kit.message(agent, "report")["input"],
        },
    }
    origin = {"application": "claw", "name": "Imported"}
    unowned = {"browsers": public_browser["id"]}
    unowned["environments"] = (await reserve_environment(env, env.template["id"], name="Operator"))["id"]
    for path, body in [
        ("sessions", {"title": "Operator", "origin": origin}),
        ("memory-spaces", {"name": "Operator"}),
        ("schedules", ScheduleCreate.model_validate({**schedule_body, "name": "Operator"}).model_dump(mode="json")),
        ("egress-credentials", {"name": "Operator", "allowed_hosts": ["example.com"], "value": "synthetic"}),
    ]:
        response = await service.client.post(f"{service.api}/{path}", json=body, headers=runs_kit.fresh_key())
        assert response.status_code == 201, response.text
        unowned[path] = response.json()["id"]

    for app_id, name in apps:
        async with transaction(runtime.storage) as db:
            session_id = await schedules.ensure_schedule_session(
                db,
                runtime,
                ws,
                principal_id=runner,
                app_id=app_id,
                existing_session_id=None,
                session_create=SessionCreate.model_validate({"title": name, "origin": origin}),
            )
            owned["sessions"][app_id].add(session_id)
            owned["environments"][app_id].add(
                await projects.reserve_environment(
                    db,
                    runtime,
                    ws,
                    principal_id=runner,
                    app_id=app_id,
                    template_id=env.template["id"],
                    name=name,
                )
            )
            owned["memory-spaces"][app_id].add(
                await projects.create_memory_space(
                    db,
                    runtime,
                    ws,
                    app_id=app_id,
                    actor_id=actor,
                    name=name,
                )
            )
            schedule, _ = await schedules.create_fresh_schedule(
                db,
                runtime,
                ws,
                app_id=app_id,
                actor_id=actor,
                body=ScheduleCreate.model_validate(
                    {**schedule_body, "name": name, "target": {"mode": "new_thread", "session_id": session_id}}
                ),
                request_key=name,
            )
            owned["schedules"][app_id].add(schedule.id)
        credential = await egress.create_app_credential(
            runtime,
            ws,
            app_id=app_id,
            actor_id=runner,
            name=name,
            allowed_hosts=["example.com"],
            value="synthetic",
        )
        owned["egress-credentials"][app_id].add(credential.id)

    for path in paths:
        url = f"{service.api}/{path}"
        response = await service.client.get(url)
        assert response.status_code == 200, (path, response.text)
        ids = {row["id"]: row["app_id"] for row in response.json()["items"]}
        assert unowned[path] in ids and ids[unowned[path]] is None, (path, ids)
        cursors = {}
        for app_id in (None, "claw", "other"):
            params = {"app_id": app_id} if app_id is not None else {}
            first = await service.client.get(url, params={**params, "limit": 1})
            assert first.status_code == 200, (path, first.text)
            page = first.json()
            assert page["next_cursor"], (path, page)
            cursors[app_id] = page["next_cursor"]
            second = await service.client.get(url, params={**params, "limit": 1, "cursor": page["next_cursor"]})
            assert second.status_code == 200, (path, second.text)
            if app_id is not None:
                assert second.json()["next_cursor"] is None, path
                pair = page["items"] + second.json()["items"]
                assert {item["id"] for item in pair} == owned[path][app_id], (path, pair)
                assert all(item["app_id"] == app_id and "app_context" not in item for item in pair), (path, pair)
        for source, target in [(None, "claw"), ("claw", None), ("claw", "other")]:
            params = {"app_id": target} if target is not None else {}
            response = await service.client.get(url, params={**params, "cursor": cursors[source]})
            assert response.json()["error"]["code"] == "invalid_cursor", (path, response.text)
        unknown = await service.client.get(url, params={"app_id": "cl"})
        assert unknown.status_code == 200 and not unknown.json()["items"], (path, unknown.text)
        for invalid in ("", "claw/other", "a" * 129):
            response = await service.client.get(url, params={"app_id": invalid})
            assert response.status_code == 400 and response.json()["error"]["code"] == "invalid_argument", (
                path,
                response.text,
            )
