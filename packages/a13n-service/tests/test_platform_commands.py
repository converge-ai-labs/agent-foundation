"""Independent conversation controls preserve submission, authority and review semantics."""

import asyncio
import json
from dataclasses import replace

import pytest
from a13n_service.infra.audit import AuditEventRow
from a13n_service.infra.db import short_session, transaction
from a13n_service.infra.ids import new_object_id
from a13n_service.resources.agents import composer
from a13n_service.resources.agents.toolsets import catalog, default_toolsets
from a13n_service.runs.claim import claim
from a13n_service.runs.platform_commands import TOOLS
from a13n_service.runs.platform_tokens import issue
from a13n_service.runs.tables import RunRow, ThreadRow
from sqlalchemy import select

from .platform_support import call, client, rpc
from .test_platform_tools import lease_for, set_role

pytestmark = pytest.mark.anyio


def test_controls_are_opt_in_and_writes_require_review():
    group = default_toolsets()["execution_control"]
    assert not group.enabled
    assert set(group.tools) == {"create_thread", "send_thread_message", "interrupt_run"}
    definition = next(item for item in catalog().items if item.key == "execution_control")
    assert all(tool.default_permission == "ask" for tool in definition.tools)
    assert not composer.configuration("model").toolsets["execution_control"].enabled
    for tool in TOOLS[:2]:
        schema = tool.inputs.model_json_schema()
        assert "idempotency_key" in schema["required"]
        assert "Idempotency-Key" not in schema["properties"]


async def test_creation_replay_and_existing_session(service, scripted_model, runs_kit):
    lease, agent, original = await lease_for(service, scripted_model, runs_kit)
    token = await issue(service.runtime, lease, frozenset({"execution_control", "execution"}))
    async with client(service, {"secret": token}) as http:
        args = dict(
            agent_id=agent["id"],
            message="Independent task",
            title="New work",
            labels={"team": "test"},
            idempotency_key="independent",
        )
        first, again = await asyncio.gather(call(http, "create_thread", **args), call(http, "create_thread", **args))
        assert "error" not in first and "error" not in again, (first, again)
        assert {k: v for k, v in first.items() if k != "request_id"} == {
            k: v for k, v in again.items() if k != "request_id"
        }
        assert first["session_id"] != original["thread"]["session_id"]
        assert first["entry_status"] == "assigned" and first["run_status"] == "accepted"
        detail = await call(http, "get_thread", thread_id=first["thread_id"])
        assert detail["origin"] == "new" and detail["origin_run_id"] is None
        assert detail["mcp_headers"] == {} and detail["environment_mounts"] == []
        session = await call(http, "get_session", session_id=first["session_id"])
        assert session["title"] == "New work" and session["labels"] == {"team": "test"}
        other = await call(
            http,
            "create_thread",
            agent_id=agent["id"],
            message="Same session",
            session_id=first["session_id"],
            idempotency_key="other",
        )
        assert other["session_id"] == first["session_id"] and other["thread_id"] != first["thread_id"]
        failed = await call(http, "create_thread", **(args | {"message": "Different request"}))
        assert failed["error"]["code"] == "conflict"
        assert failed["error"]["details"]["reason"] == "idempotency_key_reused"
        for extra in ({"session_id": first["session_id"]}, {"mcp_headers": {}}, {"options": {}}, {"actor_id": "other"}):
            failed = await call(http, "create_thread", **(args | extra))
            assert "error" in failed, failed
        page = await call(http, "list_threads", session_id=first["session_id"])
        assert all("environment_mounts" not in item for item in page["items"])
    async with short_session(service.runtime.storage) as session:
        events = (
            await session.scalars(
                select(AuditEventRow).where(
                    AuditEventRow.target_id == first["thread_id"], AuditEventRow.action == "thread.create"
                )
            )
        ).all()
        assert len(events) == 1
        assert events[0].details["entry_id"] == first["entry_id"]
        assert events[0].details["execution_origin"]["run_id"] == lease.run_id
        assert "Independent task" not in str(events[0].details)
        history = await session.scalar(select(ThreadRow.message_history).where(ThreadRow.id == first["thread_id"]))
        assert history == []


async def test_inbox_delivery_and_interruption(service, scripted_model, runs_kit):
    lease, agent, _ = await lease_for(service, scripted_model, runs_kit)
    target = await runs_kit.start_thread(service, agent, "target")
    (target_lease,) = await claim(service.runtime, worker_id="target", worker_build="test", limit=1)
    token = await issue(service.runtime, lease, frozenset({"execution_control"}))
    async with client(service, {"secret": token}) as http:
        args = dict(
            thread_id=target["thread"]["id"], agent_id=agent["id"], message="Steer target", idempotency_key="steer"
        )
        steered = await call(http, "send_thread_message", **args)
        assert steered["run_id"] is None and steered["entry_status"] == "pending", steered
        queued = await call(
            http, "send_thread_message", **(args | {"delivery": "next_run", "idempotency_key": "queue"})
        )
        assert queued["run_id"] is None and queued["entry_status"] == "pending", queued
        entries = (await service.client.get(f"{service.api}/threads/{target_lease.thread_id}/inbox")).json()["items"]
        deliveries = {entry["id"]: entry["delivery"] for entry in entries}
        assert deliveries[steered["entry_id"]] == "steer" and deliveries[queued["entry_id"]] == "next_run"
        assert (await call(http, "send_thread_message", **args))["entry_id"] == steered["entry_id"]
        interrupted = await call(http, "interrupt_run", run_id=target_lease.run_id)
        assert interrupted["status"] == "running" and interrupted["cancel_requested_at"]
        assert (await call(http, "interrupt_run", run_id=target_lease.run_id))["cancel_requested_at"] == interrupted[
            "cancel_requested_at"
        ]
        accepted = await call(
            http, "create_thread", agent_id=agent["id"], message="Cancel before execution", idempotency_key="cancel"
        )
        cancelled = await call(http, "interrupt_run", run_id=accepted["run_id"])
        assert cancelled["status"] == "cancelled"
        assert (await call(http, "interrupt_run", run_id=accepted["run_id"]))["status"] == "cancelled"
    async with short_session(service.runtime.storage) as session:
        events = (
            await session.scalars(
                select(AuditEventRow).where(
                    AuditEventRow.target_id == target_lease.run_id, AuditEventRow.action == "run.interrupt"
                )
            )
        ).all()
        assert len(events) == 1 and events[0].details["thread_id"] == target_lease.thread_id
        assert events[0].details["execution_origin"]["run_id"] == lease.run_id


async def test_group_scope_and_delegated_authority(service, scripted_model, runs_kit):
    agent = await runs_kit.create_agent(service, scripted_model)
    async with transaction(service.runtime.storage) as session:
        await set_role(session, service, "runner")
    original = await runs_kit.start_thread(service, agent, "runner authority")
    (lease,) = await claim(service.runtime, worker_id="origin", worker_build="test", limit=1)
    token = await issue(service.runtime, lease, frozenset({"execution_control"}))
    read_token = await issue(service.runtime, lease, frozenset({"execution"}))
    args = dict(agent_id=agent["id"], message="bounded", idempotency_key="bounded")
    async with client(service, {"secret": read_token}) as http:
        result = (await rpc(http, "tools/call", name="create_thread", arguments=args)).json()["result"]
        assert result["isError"] and json.loads(result["content"][0]["text"])["error"]["code"] == "forbidden"
    async with transaction(service.runtime.storage) as session:
        await set_role(session, service, "admin")
    async with client(service, {"secret": token}) as http:
        names = {item["name"] for item in (await rpc(http, "tools/list")).json()["result"]["tools"]}
        assert names == {"create_thread", "send_thread_message", "interrupt_run"}
        assert (await http.post("/api/v1/threads", json={})).status_code == 403
        assert (await http.post(f"/api/v1/runs/{lease.run_id}/cancel")).status_code == 403
        created = await call(http, "create_thread", **args)
        assert "error" not in created, created
        async with short_session(service.runtime.storage) as session:
            run = await session.get_one(RunRow, created["run_id"])
            assert set(run.authority["verbs"]) == {"read", "run"}
        missing = await call(
            http, "send_thread_message", **(args | {"idempotency_key": "missing"}), thread_id=new_object_id("thread")
        )
        assert missing["error"]["code"] == "not_found"
        http.headers["x-workspace-id"] = "ws_other"
        assert (await rpc(http, "tools/call", name="create_thread", arguments=args)).status_code == 403
        del http.headers["x-workspace-id"]
        async with transaction(service.runtime.storage) as session:
            await set_role(session, service, "viewer")
        assert (await rpc(http, "tools/call", name="create_thread", arguments=args)).status_code == 401
    assert original["thread"]["id"] == lease.thread_id


async def test_model_control_requires_review_and_survives_resume(skill_service, scripted_model, runs_kit, listen):
    service = skill_service
    await runs_kit.pause_sweeps(service)
    worker = await runs_kit.create_agent(service, scripted_model)
    agent = await runs_kit.add_agent(
        service,
        "coordinator",
        "scripted",
        builtin_skills=["platform-operations"],
        toolsets={"execution_control": {"enabled": True}},
    )
    scripted_model.call(
        "view",
        {"alias": "builtin-skills", "file_path": "/platform-operations/references/conversations.md"},
        call_id="guide",
    )
    scripted_model.call(
        "create_thread",
        {"agent_id": worker["id"], "message": "Reviewed independent task", "idempotency_key": "reviewed"},
        call_id="create",
    )
    async with listen(service.app) as url:
        settings = service.runtime.settings
        runtime = replace(
            service.runtime,
            settings=settings.model_copy(update={"server": settings.server.model_copy(update={"control_url": url})}),
        )
        submitted = await runs_kit.start_thread(service, agent, "create work")
        await (await runs_kit.attempt(service, runtime=runtime))
        waiting = await runs_kit.get_run(service, submitted["run"]["id"])
        assert waiting["status"] == "waiting", waiting
        before = (await service.client.get(f"{service.api}/runs", params={"agent_id": worker["id"]})).json()
        assert before["items"] == []
        scripted_model.say("Submitted")
        resumed = await service.client.post(
            f"{service.api}/runs/{waiting['id']}/resume",
            json={"approvals": {"create": {"action": "approve"}}, "calls": {}},
            headers=runs_kit.fresh_key(),
        )
        assert resumed.status_code == 201, resumed.text
        await (await runs_kit.attempt(service, runtime=runtime))
        assert (await runs_kit.get_run(service, resumed.json()["id"]))["status"] == "completed"
        created = (await service.client.get(f"{service.api}/runs", params={"agent_id": worker["id"]})).json()["items"]
        assert len(created) == 1 and created[0]["thread_id"] != submitted["thread"]["id"]
        requests = []
        while not scripted_model.requests.empty():
            requests.append(scripted_model.requests.get_nowait())
        assert "# Independent conversations" in json.dumps(requests)


async def test_initial_mounts_and_thread_detail_share_the_saved_version(service, scripted_model, runs_kit):
    from .environments_support import reserve, with_fake_providers

    env = await with_fake_providers(service)
    lease, agent, _ = await lease_for(env, scripted_model, runs_kit)
    target = await reserve(env, env.template["id"])
    token = await issue(env.runtime, lease, frozenset({"execution_control", "execution"}))
    async with client(env, {"secret": token}) as http:
        result = await call(
            http,
            "create_thread",
            agent_id=agent["id"],
            message="Use the selected environment",
            environments=[{"name": "workspace", "environment_id": target["id"], "working_directory": "/project"}],
            idempotency_key="mounted",
        )
        assert "error" not in result, result
        detail = await call(http, "get_thread", thread_id=result["thread_id"])
        assert [(m["name"], m["environment_id"], m["working_directory"]) for m in detail["environment_mounts"]] == [
            ("workspace", target["id"], "/project")
        ]
        path = f"{env.api}/threads/{result['thread_id']}"
        response = await env.client.get(path)
        assert response.json() == {k: v for k, v in detail.items() if k != "request_id"}
        assert response.headers["etag"] == f'"{result["thread_id"]}:{detail["version"]}"'
        desired = await env.client.get(path + "/environments")
        assert desired.json()["items"] == detail["environment_mounts"]
        run = (await env.client.get(f"{env.api}/runs/{result['run_id']}")).json()
        assert run["environment_mounts"][0]["environment_id"] == target["id"]
        assert "environment_mounts" not in (await env.client.get(f"{env.api}/threads")).json()["items"][0]


async def test_waiting_and_archived_threads_keep_existing_lifecycle_rules(service, scripted_model, runs_kit):
    await runs_kit.pause_sweeps(service)
    lease, _, _ = await lease_for(service, scripted_model, runs_kit)
    waiter = await runs_kit.add_agent(
        service,
        "waiter",
        "scripted",
        client_tools=[
            {
                "name": "lookup",
                "description": "Wait for a result",
                "parameters_json_schema": {"type": "object", "properties": {}},
            }
        ],
    )
    scripted_model.call("lookup", {}, call_id="lookup")
    target = await runs_kit.start_thread(service, waiter, "wait")
    await (await runs_kit.attempt(service))
    assert (await runs_kit.get_run(service, target["run"]["id"]))["status"] == "waiting"
    token = await issue(service.runtime, lease, frozenset({"execution_control"}))
    async with client(service, {"secret": token}) as http:
        refused = await call(http, "interrupt_run", run_id=target["run"]["id"])
        assert refused["error"]["details"]["reason"] == "run_waiting"
        args = dict(
            thread_id=target["thread"]["id"], agent_id=waiter["id"], message="Follow up", idempotency_key="waiting"
        )
        queued = await call(http, "send_thread_message", **args)
        assert queued["entry_status"] == "pending" and queued["run_id"] is None, queued
        thread_path = f"{service.api}/threads/{target['thread']['id']}"
        thread = (await service.client.get(thread_path)).json()
        archive = await service.client.post(thread_path + "/archive", headers=runs_kit.if_match(thread))
        assert archive.status_code == 200, archive.text
        refused = await call(http, "send_thread_message", **(args | {"idempotency_key": "archived"}))
        assert refused["error"]["details"]["reason"] == "archived"
        # An exact retry still identifies the committed entry after the Thread changed state.
        replayed = await call(http, "send_thread_message", **args)
        assert replayed["entry_id"] == queued["entry_id"]
