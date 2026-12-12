"""Ownerless execution admission, settlement and delivery through the Service boundaries."""

import asyncio
from dataclasses import replace

import pytest
from a13n_harness import ExternalExecutionState
from a13n_harness.tool_execution import StoredToolExecution, ToolExecutionAdmissionRejected
from a13n_service.infra.db import now, transaction
from a13n_service.infra.errors import ServiceError
from a13n_service.infra.ids import new_object_id
from a13n_service.infra.outbox import OutboxRow
from a13n_service.runs.accept import ThreadAdvancer
from a13n_service.runs.attempts import AttemptControl
from a13n_service.runs.backlog import report_backlog
from a13n_service.runs.claim import claim
from a13n_service.runs.execute import execute
from a13n_service.runs.schemas import Outcome
from a13n_service.runs.seal import seal_attempt
from a13n_service.runs.tables import RunRow, ToolExecutionRow
from a13n_service.runs.tool_executions import settlement
from a13n_service.runs.tool_executions.cleanup import reconcile
from a13n_service.runs.tool_executions.store import ORIGIN, Store
from a13n_service.tenancy.authorize import BUILT_IN_ROLES, Grant
from pydantic_ai.exceptions import ToolFailed
from sqlalchemy import func, select

from .test_platform_execution import context
from .test_tool_execution_store import _deliver, _origin, _record, _save

pytestmark = pytest.mark.anyio

QUESTION_TOOL = "ask_user_question_async"
ANSWER = {"status": "succeeded", "value": {"answers": {"Which color?": "blue"}}}


def _base(service, thread_id):
    return f"{service.api}/threads/{thread_id}/tool-executions"


async def _open_questions(service, thread_id):
    response = await service.client.get(_base(service, thread_id), params={"kind": "external", "active": True})
    assert response.status_code == 200, response.text
    return response.json()["items"]


async def _open(service, lease, runs_kit, *, name="exec-question"):
    external = ExternalExecutionState(
        kind="ask_user_question", tool_identity="question", arguments={"questions": [runs_kit.QUESTION]}
    )
    record = _record(lease, name).model_copy(
        update={
            "tool_name": QUESTION_TOOL,
            "status": "running",
            "external_kind": external.kind,
            "foreground_released": True,
        }
    )
    stored = StoredToolExecution(record, external=external)
    await _save(Store(service.runtime), lease, stored)
    return stored


async def test_external_admission_is_create_once_bounded_and_ownerless(service, scripted_model, runs_kit):
    started, lease = await _origin(service, scripted_model, runs_kit)
    external = ExternalExecutionState(kind="client_tool", tool_identity="job", arguments={"job": "original"})
    runtime = service.runtime.executions

    async def admit(state, call_id):
        return await runtime.admit_external(
            state,
            thread_id=lease.thread_id,
            run_id=lease.run_id,
            tool_name="job",
            tool_call_id=call_id,
            tool_call_id_verified=True,
        )

    token = ORIGIN.set(lease)
    try:
        first, retry = await asyncio.gather(admit(external, "same-call"), admit(external, "same-call"))
        assert first == retry
        changed = external.model_copy(update={"arguments": {"job": "altered"}})
        with pytest.raises(ToolExecutionAdmissionRejected):
            await _save(
                Store(service.runtime),
                replace(lease, token="not-the-owner"),
                StoredToolExecution(first, external=changed),
            )
        with pytest.raises(ToolFailed, match="already used"):
            await admit(changed, "same-call")
        for index in range(7):
            await admit(external, f"call-{index}")
        assert await admit(external, "same-call") == first
        with pytest.raises(ToolExecutionAdmissionRejected, match="eight open external requests"):
            await admit(external, "overflow")
    finally:
        ORIGIN.reset(token)

    active = await _open_questions(service, lease.thread_id)
    assert len(active) == 8
    assert all(row["worker_id"] is None and row["external"]["arguments"] == external.arguments for row in active)
    assert await reconcile(service.runtime) == 0
    assert (await report_backlog(service.runtime.storage))["execution_lease_expired"][0] == 0
    async with transaction(service.runtime.storage) as session:
        row = await session.get_one(ToolExecutionRow, first.execution_id)
        assert row.worker_id is row.lease_expires_at is row.lease_token_hash is None
        assert row.shell is row.mcp_task is row.result_ref is None
    await seal_attempt(service.runtime, lease, Outcome.failed("test", "origin ended"))
    follow = await runs_kit.submit(
        service, lease.thread_id, runs_kit.message({"id": started["run"]["agent_id"]}, "next")
    )
    assert follow.status_code in {201, 202}, follow.text
    (newer,) = await claim(service.runtime, worker_id="worker-b", worker_build="test", limit=1)
    token = ORIGIN.set(newer)
    try:
        await asyncio.wait_for(runtime.before_dispatch(_record(newer), sequential=True), timeout=2)
    finally:
        ORIGIN.reset(token)


async def test_external_response_scope_validation_rollback_and_single_winner(
    service, scripted_model, runs_kit, monkeypatch
):
    _, lease = await _origin(service, scripted_model, runs_kit)
    pending = await _open(service, lease, runs_kit)
    endpoint = f"{_base(service, lease.thread_id)}/{pending.record.execution_id}/respond"
    actor = context(service).actor
    tenant = service.tenant
    viewer = replace(actor, grants=(Grant(tenant.organization_id, tenant.workspace_id, BUILT_IN_ROLES["viewer"]),))
    for refused in (viewer, replace(actor, kind="service_account")):
        with pytest.raises(ServiceError, match=r"cannot|Only a user") as forbidden:
            await settlement.respond(
                service.runtime,
                refused,
                lease.workspace_id,
                lease.thread_id,
                pending.record.execution_id,
                settlement.SuccessfulResponse.model_validate(ANSWER),
            )
        assert forbidden.value.code == "forbidden"
    assert (
        await service.client.post(endpoint, json=ANSWER, headers={"x-workspace-id": new_object_id("ws")})
    ).status_code == 404
    invalid = await service.client.post(
        endpoint, json={"status": "succeeded", "value": {"answers": {"wrong question": "blue"}}}
    )
    assert invalid.status_code == 400, invalid.text
    before = (await runs_kit.get_thread(service, lease.thread_id))["version"]
    original_notify = settlement.notify

    async def fail_outbox(*args, **kwargs):
        await original_notify(*args, **kwargs)
        raise ServiceError("unavailable", "outbox failure")

    with monkeypatch.context() as patch:
        patch.setattr(settlement, "notify", fail_outbox)
        assert (await service.client.post(endpoint, json=ANSWER)).status_code == 503
    assert (await _open_questions(service, lease.thread_id))[0]["status"] == "running"
    assert (await runs_kit.get_thread(service, lease.thread_id))["version"] == before
    assert not await _deliver(service.runtime)

    other = {"status": "failed", "error": "No answer available"}
    responses = await asyncio.gather(*(service.client.post(endpoint, json=body) for body in (ANSWER, other)))
    assert sorted(response.status_code for response in responses) == [200, 409]
    winner = next(response.json() for response in responses if response.status_code == 200)
    retry_body = ANSWER if winner["status"] == "succeeded" else other
    retry = await service.client.post(endpoint, json=retry_body)
    assert retry.status_code == 200 and retry.json() == winner
    assert winner["external"]["awaiting_response"] is False
    assert not await _open_questions(service, lease.thread_id)
    async with transaction(service.runtime.storage) as session:
        assert (
            await session.scalar(
                select(func.count()).select_from(OutboxRow).where(OutboxRow.dedupe_key == winner["execution_id"])
            )
            == 1
        )
    stored = await Store(service.runtime).get(lease.thread_id, winner["execution_id"])
    assert stored is not None and stored.record.status == winner["status"] and stored.result is not None


@pytest.mark.parametrize("status", ["completed", "failed", "cancelled"])
async def test_external_response_wakes_idle_thread_and_checkpoint_acknowledges_it(
    service, scripted_model, runs_kit, status, monkeypatch
):
    if status == "completed":
        await runs_kit.pause_sweeps(service)
        agent = await runs_kit.create_agent(service, scripted_model, async_user_questions=True)
        started = await runs_kit.start_thread(service, agent, "choose a color")
        thread_id, run_id = started["thread"]["id"], started["run"]["id"]
        scripted_model.call(QUESTION_TOOL, {"questions": [runs_kit.QUESTION]}, call_id="call_async")
        scripted_model.say("I'll carry on while you decide.")
        await (await runs_kit.attempt(service))
        await scripted_model.request()
        assert "Awaiting an external response" in str(await scripted_model.request())
        (pending,) = await _open_questions(service, thread_id)
        execution_id = pending["execution_id"]
    else:
        _, lease = await _origin(service, scripted_model, runs_kit)
        thread_id, run_id = lease.thread_id, lease.run_id
        execution_id = (await _open(service, lease, runs_kit)).record.execution_id
        if status == "cancelled":
            async with transaction(service.runtime.storage) as session:
                row = await session.get_one(RunRow, lease.run_id)
                row.cancel_requested_at = await now(session)
        await seal_attempt(
            service.runtime, lease, Outcome.cancelled() if status == "cancelled" else Outcome.failed("test", "failed")
        )
    assert (await runs_kit.get_run(service, run_id))["status"] == status
    responded = await service.client.post(f"{_base(service, thread_id)}/{execution_id}/respond", json=ANSWER)
    assert responded.status_code == 200, responded.text
    if status == "failed":
        # If Control stops after appending the notice, the periodic sweep must still wake the Thread.
        async def defer_advance(*_args, **_kwargs):
            return None

        monkeypatch.setattr("a13n_service.runs.tool_executions.delivery.advance", defer_advance)
    assert len(await _deliver(service.runtime)) == 1
    compact = await service.client.get(
        f"{service.api}/threads/{thread_id}/inbox", params={"view": "compact", "kind": "tool_result"}
    )
    assert compact.status_code == 200, compact.text
    assert [entry["kind"] for entry in compact.json()["items"]] == ["tool_result"]
    if status == "failed":
        assert (await runs_kit.get_thread(service, thread_id))["current_run_id"] is None
        await ThreadAdvancer(service.runtime, batch=1)()
    successor = (await runs_kit.get_thread(service, thread_id))["current_run_id"]
    assert successor and successor != run_id
    assert (await runs_kit.get_run(service, successor))["trigger"] == "tool_result"
    scripted_model.say("I will use blue.")
    await (await runs_kit.attempt(service))
    request = str(runs_kit.user_texts(await scripted_model.request()))
    assert execution_id in request and "Which color?" in request and "blue" in request
    stored = await Store(service.runtime).get(thread_id, execution_id)
    assert stored is not None and stored.record.delivery_acknowledged


async def test_waiting_run_keeps_external_response_pending_until_resume(service, scripted_model, runs_kit):
    await runs_kit.pause_sweeps(service)
    agent = await runs_kit.create_agent(service, scripted_model, user_questions=True, async_user_questions=True)
    started = await runs_kit.start_thread(service, agent, "choose a color")
    thread_id, run_id = started["thread"]["id"], started["run"]["id"]
    scripted_model.call(QUESTION_TOOL, {"questions": [runs_kit.QUESTION]}, call_id="async")
    scripted_model.call("ask_user_question", {"questions": [runs_kit.QUESTION]}, call_id="blocking")
    await (await runs_kit.attempt(service))
    assert (await runs_kit.get_run(service, run_id))["status"] == "waiting"
    (pending,) = await _open_questions(service, thread_id)
    result = await service.client.post(f"{_base(service, thread_id)}/{pending['execution_id']}/respond", json=ANSWER)
    assert result.status_code == 200, result.text
    assert len(await _deliver(service.runtime)) == 1
    await ThreadAdvancer(service.runtime, batch=1)()
    assert (await runs_kit.get_thread(service, thread_id))["current_run_id"] is None
    assert (await runs_kit.inbox(service, thread_id))[-1]["status"] == "pending"
    resumed = await service.client.post(
        f"{service.api}/runs/{run_id}/resume",
        json={"approvals": {}, "calls": {"blocking": {"status": "returned", "value": {"response": "red"}}}},
        headers=runs_kit.fresh_key(),
    )
    assert resumed.status_code == 201, resumed.text


async def test_external_dismiss_is_silent_and_archived_thread_rejects_responses(service, scripted_model, runs_kit):
    _, lease = await _origin(service, scripted_model, runs_kit)
    await _open(service, lease, runs_kit, name="exec-dismiss")
    await _open(service, lease, runs_kit, name="exec-archive")
    base = _base(service, lease.thread_id)
    cancelled = await service.client.post(f"{base}/exec-dismiss/cancel")
    assert cancelled.status_code == 202 and cancelled.json()["status"] == "cancelled", cancelled.text
    assert cancelled.json()["external"]["awaiting_response"] is False
    assert (await service.client.post(f"{base}/exec-dismiss/respond", json=ANSWER)).status_code == 409
    current = await runs_kit.get_thread(service, lease.thread_id)
    archived = await service.client.post(
        f"{service.api}/threads/{lease.thread_id}/archive", headers=runs_kit.if_match(current)
    )
    assert archived.status_code == 200, archived.text
    assert not await _open_questions(service, lease.thread_id)
    result = await service.client.post(f"{base}/exec-archive/respond", json=ANSWER)
    assert result.status_code == 409 and result.json()["error"]["details"]["reason"] == "archived"
    assert not await _deliver(service.runtime)


async def test_external_client_tool_responds_while_run_stays_active(service, scripted_model, runs_kit):
    await runs_kit.pause_sweeps(service)
    agent = await runs_kit.create_agent(
        service,
        scripted_model,
        async_user_questions=True,
        client_tools=[
            {
                "name": "queue_work",
                "description": "Queue a client job",
                "mode": "async",
                "parameters_json_schema": {"type": "object"},
            }
        ],
    )
    started = await runs_kit.start_thread(service, agent, "Keep working")
    thread_id, run_id = started["thread"]["id"], started["run"]["id"]
    (lease,) = await claim(service.runtime, worker_id="worker-test", worker_build="test", limit=1)
    # Gate the first model call at a tool boundary so an independent answer can steer the same Run.
    pending = await _open(service, lease, runs_kit)
    gate = asyncio.Event()
    scripted_model.call("queue_work", {}, call_id="client", gate=gate)
    scripted_model.say("Continuing")
    running = asyncio.create_task(execute(service.runtime, lease, AttemptControl()))
    try:
        await scripted_model.request()
        result = await service.client.post(
            f"{_base(service, thread_id)}/{pending.record.execution_id}/respond", json=ANSWER
        )
        assert result.status_code == 200, result.text
        assert len(await _deliver(service.runtime)) == 1
        assert (await runs_kit.get_thread(service, thread_id))["current_run_id"] == run_id
    finally:
        gate.set()
        await running
    request = await scripted_model.request()
    assert pending.record.execution_id in str(runs_kit.user_texts(request))
    assert (await runs_kit.get_run(service, run_id))["status"] == "completed"
    assert (await runs_kit.inbox(service, thread_id))[-1]["status"] == "consumed"
    (client_request,) = await _open_questions(service, thread_id)
    assert client_request["external"]["kind"] == "client_tool"
    body = {"status": "succeeded", "value": {"z": 1, "a": 2}}
    endpoint = f"{_base(service, thread_id)}/{client_request['execution_id']}/respond"
    first = await service.client.post(endpoint, json=body)
    retry = await service.client.post(endpoint, json={"status": "succeeded", "value": {"a": 2, "z": 1}})
    assert first.status_code == 200 and retry.status_code == 200 and retry.json() == first.json()


async def test_recovery_restores_silent_cancel_receipt_without_notifying(service, scripted_model, runs_kit):
    from a13n_harness import HarnessState
    from a13n_service.runs.tool_executions.recovery import restore
    from pydantic_ai.messages import ModelRequest, ModelResponse, ToolCallPart, ToolReturnPart

    _, lease = await _origin(service, scripted_model, runs_kit)
    pending = (await _open(service, lease, runs_kit)).record
    cancelled = await service.client.post(f"{_base(service, lease.thread_id)}/{pending.execution_id}/cancel")
    assert cancelled.status_code == 202 and cancelled.json()["status"] == "cancelled"
    state = HarnessState.new(
        thread_id=lease.thread_id,
        message_history=[ModelResponse(parts=[ToolCallPart(pending.tool_name, {}, pending.tool_call_id)])],
    )
    recovered = await restore(service.runtime, state, thread_id=lease.thread_id, origin_run_id=lease.run_id)
    last = recovered.message_history[-1]
    assert isinstance(last, ModelRequest)
    (part,) = last.parts
    assert isinstance(part, ToolReturnPart)
    assert part.tool_call_id == pending.tool_call_id and part.content["status"] == "cancelled"
    async with transaction(service.runtime.storage) as session:
        assert await session.scalar(select(OutboxRow.id).where(OutboxRow.dedupe_key == pending.execution_id)) is None
