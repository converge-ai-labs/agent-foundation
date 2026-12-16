"""Async child runs: their results reaching the parent thread, and the parent steering them.

The control sweeps are paused, so each test runs attempts and outbox deliveries itself, in order.
"""

import asyncio
import json
from collections.abc import Iterable
from datetime import timedelta
from types import SimpleNamespace

import pytest
from a13n_harness.capabilities import SubagentOperatorContext, SubagentSteerRequest
from a13n_service.distribution import OSS
from a13n_service.infra import outbox
from a13n_service.infra.db import transaction
from a13n_service.infra.errors import ServiceError
from a13n_service.infra.outbox import OutboxRow
from a13n_service.runs import accept as accept_module
from a13n_service.runs import subagents as subagents_module
from a13n_service.runs.attempts import AttemptControl
from a13n_service.runs.child_messages import send
from a13n_service.runs.children import FULL_INBOX_SECONDS, child_results
from a13n_service.runs.claim import claim
from a13n_service.runs.execute import execute
from a13n_service.runs.subagents import ChildRuns
from a13n_service.runs.tables import RunRow, ThreadRow
from sqlalchemy import func, select, update

from .conftest import domain_http

pytestmark = pytest.mark.anyio


@pytest.fixture
async def service(runtime):
    async with domain_http(runtime, *OSS.routers) as served:
        yield served


DELEGATE = {"subagent_name": "helper", "prompt": "compute"}


async def _deliver(service) -> list[outbox.Claim]:  # type: ignore[no-untyped-def]
    """Claim the due child results and deliver them, as one pass of the outbox sweep does."""
    claims = await outbox.claim(
        service.runtime.storage, "child_result", owner="test", limit=10, lease_seconds=60, max_attempts=12
    )
    for claimed in claims:
        await child_results(service.runtime)(claimed)
    return claims


def _tool_results(model) -> dict[str, str]:  # type: ignore[no-untyped-def]
    """What each tool call returned to the model, by call ID, from the requests received so far."""
    requests = [model.requests.get_nowait() for _ in range(model.requests.qsize())]
    return {
        message["tool_call_id"]: message["content"]
        for request in requests
        for message in request["messages"]
        if message["role"] == "tool"
    }


async def _child_run(service, parent_run_id: str) -> RunRow:  # type: ignore[no-untyped-def]
    """The active run of the one child thread the parent run spawned."""
    async with transaction(service.runtime.storage) as session:
        child = (await session.scalars(select(ThreadRow).where(ThreadRow.origin_run_id == parent_run_id))).one()
        return await session.get_one(RunRow, child.current_run_id)


async def test_a_child_can_message_its_parent_separately_from_its_result(service, scripted_model, runs_kit):
    await runs_kit.pause_sweeps(service)
    coordinator = await runs_kit.delegating(service, scripted_model, "async")
    scripted_model.call("delegate", DELEGATE, call_id="call_d", to="Role: coordinator")
    scripted_model.say("Delegated", to="Role: coordinator")
    parent = await runs_kit.start_thread(service, coordinator, "delegate")
    await (await runs_kit.attempt(service))
    child = await _child_run(service, parent["run"]["id"])
    scripted_model.call(
        "send_parent_message", {"message": "Which plan should I use?"}, call_id="call_message", to="Role: worker"
    )
    scripted_model.say("Child finished", to="Role: worker")
    await (await runs_kit.attempt(service))
    assert (result := await runs_kit.get_run(service, child.id))["status"] == "completed", result["failure"]
    receipt = json.loads(_tool_results(scripted_model)["call_message"])
    assert receipt["admission"] == "persisted" and receipt["child_run_id"] == child.id
    entries = await runs_kit.inbox(service, parent["thread"]["id"])
    assert [(entry["kind"], entry["status"]) for entry in entries] == [
        ("message", "consumed"),
        ("child_message", "assigned"),
    ]
    assert entries[1]["id"] == receipt["message_id"]
    resumed = await runs_kit.get_run(service, entries[1]["assigned_run_id"])
    assert resumed["trigger"] == "child_message"
    assert resumed["input"]["message"] == "Which plan should I use?"
    scripted_model.say("Use the simpler plan", to="Role: coordinator")
    await (await runs_kit.attempt(service))
    requests = [scripted_model.requests.get_nowait() for _ in range(scripted_model.requests.qsize())]
    assert any("Message from a delegated subagent (not a human reply)" in str(r["messages"]) for r in requests)
    assert len(await _deliver(service)) == 1
    assert [entry["kind"] for entry in await runs_kit.inbox(service, parent["thread"]["id"])] == [
        "message",
        "child_message",
        "child_result",
    ]


async def test_child_message_replay_and_full_parent_inbox(serve, settings, scripted_model, runs_kit):
    config = settings.model_copy(
        update={
            "control": settings.control.model_copy(update={"inbox_count": 1}),
            "worker": settings.worker.model_copy(update={"delivery_bytes": 1024}),
        }
    )
    async with serve(settings=config) as service:
        await runs_kit.pause_sweeps(service)
        coordinator = await runs_kit.delegating(service, scripted_model, "async", user_questions=True)
        scripted_model.call("delegate", DELEGATE, call_id="call_d", to="Role: coordinator")
        scripted_model.call(
            "ask_user_question", {"questions": [runs_kit.QUESTION]}, call_id="call_question", to="Role: coordinator"
        )
        parent = await runs_kit.start_thread(service, coordinator, "delegate and wait for me")
        await (await runs_kit.attempt(service))
        (lease,) = await claim(service.runtime, worker_id="test", worker_build="test", limit=1)
        with pytest.raises(ServiceError, match="worker steering byte limit"):
            await send(service.runtime, lease, "oversize", "a" * 1024)
        first = await send(service.runtime, lease, "one", "First")
        assert await send(service.runtime, lease, "one", " First ") == first
        with pytest.raises(ServiceError) as reused:
            await send(service.runtime, lease, "one", "Changed")
        assert reused.value.code == "conflict"
        with pytest.raises(ServiceError) as full:
            await send(service.runtime, lease, "two", "Second")
        assert full.value.code == "rate_limited"
        entries = await runs_kit.inbox(service, parent["thread"]["id"])
        assert [(e["id"], e["status"]) for e in entries if e["kind"] == "child_message"] == [
            (first["message_id"], "pending")
        ]
        assert (await runs_kit.get_run(service, parent["run"]["id"]))["status"] == "waiting"


async def test_parent_and_child_can_steer_each_other_without_waiting_for_completion(
    service, scripted_model, runs_kit, monkeypatch
):
    await runs_kit.pause_sweeps(service)
    coordinator = await runs_kit.delegating(service, scripted_model, "async")
    held_model = asyncio.Event()
    scripted_model.call("delegate", DELEGATE, call_id="call_d", to="Role: coordinator")
    scripted_model.say("This response is held", to="Role: coordinator", gate=held_model)
    scripted_model.say("Proceed", to="Message from a delegated subagent")
    parent = await runs_kit.start_thread(
        service, coordinator, "delegate", options={"execution": {"steering": "immediate"}}
    )
    (parent_lease,) = await claim(service.runtime, worker_id="parent", worker_build="test", limit=1)
    parent_control = AttemptControl(
        deadline=asyncio.get_running_loop().time() + service.runtime.settings.worker.lease_seconds
    )
    parent_task = asyncio.create_task(execute(service.runtime, parent_lease, parent_control))
    try:
        initial = await scripted_model.request()
        assert "send_parent_message" not in str(initial["tools"])
        await scripted_model.request()  # The parent is active, after committing delegation.
        (child_lease,) = await claim(service.runtime, worker_id="child", worker_build="test", limit=1)
        operator = ChildRuns(service.runtime, parent_lease, parent_control, {})
        context = SubagentOperatorContext(parent_lease.thread_id, parent_lease.run_id, "coordinator", {})
        parent_locked, send_started, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
        original_lock = subagents_module.lock_thread

        async def gated_child_lock(session, thread_id):
            if thread_id == child_lease.thread_id:
                parent_locked.set()
                await release.wait()
            return await original_lock(session, thread_id)

        from a13n_service.runs import child_messages as messages_module

        async def observed_parent_lock(session, thread_id):
            if thread_id == parent_lease.thread_id:
                # A worker checkpoint can hold this Thread while waiting for the Run
                # locked by steer. Release steer when send reaches the lock, not after it acquires it.
                send_started.set()
            return await original_lock(session, thread_id)

        monkeypatch.setattr(subagents_module, "lock_thread", gated_child_lock)
        monkeypatch.setattr(messages_module, "lock_thread", observed_parent_lock)
        async with asyncio.timeout(10), asyncio.TaskGroup() as tasks:
            steering = tasks.create_task(
                operator.steer(
                    context,
                    SubagentSteerRequest(
                        execution_id=child_lease.run_id, message="Use archived records only if relevant."
                    ),
                )
            )
            await parent_locked.wait()
            sending = tasks.create_task(send(service.runtime, child_lease, "call_send", "Which plan should I use?"))
            await send_started.wait()
            release.set()
        steer, receipt = steering.result(), sending.result()
        assert steer.accepted
        following = await scripted_model.request()
        assert "Which plan should I use?" in str(runs_kit.user_texts(following))
        await parent_task
        entries = await runs_kit.inbox(service, parent["thread"]["id"])
        message = next(e for e in entries if e["id"] == receipt["message_id"])
        assert (message["kind"], message["status"], message["assigned_run_id"]) == (
            "child_message",
            "consumed",
            parent_lease.run_id,
        )
        assert message["incorporated_checkpoint_seq"] is not None
        display = await runs_kit.items(service, parent_lease.run_id)
        assert any(
            item["content"].get("metadata", {}).get("a13n.steering-source") == "child_message"
            for item in display["items"]
        )
        assert (await runs_kit.get_run(service, child_lease.run_id))["status"] == "running"
    finally:
        held_model.set()
        if not parent_task.done():
            await parent_task


async def test_a_question_response_keeps_queued_child_results(service, scripted_model, runs_kit) -> None:  # type: ignore[no-untyped-def]
    await runs_kit.pause_sweeps(service)
    coordinator = await runs_kit.delegating(service, scripted_model, "async", user_questions=True)
    scripted_model.call("delegate", DELEGATE, call_id="call_d", to="Role: coordinator")
    scripted_model.call(
        "ask_user_question", {"questions": [runs_kit.QUESTION]}, call_id="call_ask", to="Role: coordinator"
    )
    context = {"headers": {"x-trace": "child-context"}}
    submitted = await runs_kit.start_thread(service, coordinator, "delegate, then ask me", options={"context": context})
    thread_id = submitted["thread"]["id"]
    await (await runs_kit.attempt(service))
    waiting = await runs_kit.get_run(service, submitted["run"]["id"])
    assert waiting["wait_reason"] == "call", waiting
    assert (await _child_run(service, waiting["id"])).options["context"] == context
    scripted_model.say("42", to="Role: worker")
    await (await runs_kit.attempt(service))
    await _deliver(service)
    # A child result cannot resolve a question; it remains queued for explicit continuation.
    assert [(entry["kind"], entry["status"]) for entry in await runs_kit.inbox(service, thread_id)] == [
        ("message", "consumed"),
        ("child_result", "pending"),
    ]

    await accept_module.ThreadAdvancer(service.runtime, batch=1)()
    assert (await runs_kit.get_thread(service, thread_id))["current_run_id"] is None
    reply = await service.client.post(
        f"{service.api}/runs/{waiting['id']}/resume",
        json={"approvals": {}, "calls": {"call_ask": {"status": "returned", "value": {"response": "blue"}}}},
        headers=runs_kit.fresh_key(),
    )
    assert reply.status_code == 201, reply.text
    run = reply.json()
    assert (run["trigger"], run["parent_run_id"]) == ("resume", waiting["id"])
    assert run["options"]["context"] == context
    scripted_model.say("Answer received", to="Role: coordinator")
    # The child steer can join this successor after its first request or start another Run.
    # Script both replies before execution: waiting until it seals deadlocks the first case.
    scripted_model.say("Child result received", to="Role: coordinator")
    await (await runs_kit.attempt(service))
    child_result = (await runs_kit.inbox(service, thread_id))[1]
    assert child_result["status"] in {"assigned", "consumed"}
    if child_result["status"] == "assigned":
        await (await runs_kit.attempt(service))
    assert [entry["status"] for entry in await runs_kit.inbox(service, thread_id)] == ["consumed", "consumed"]


async def test_a_child_result_waits_for_room_and_is_delivered_once(serve, settings, scripted_model, runs_kit) -> None:  # type: ignore[no-untyped-def]
    tight = settings.model_copy(update={"control": settings.control.model_copy(update={"inbox_count": 1})})
    async with serve(settings=tight) as service:
        await runs_kit.pause_sweeps(service)
        coordinator = await runs_kit.delegating(service, scripted_model, "async")
        scripted_model.call("delegate", DELEGATE, call_id="call_d", to="Role: coordinator")
        scripted_model.say("Delegated", to="Role: coordinator")
        thread_id = (await runs_kit.start_thread(service, coordinator, "delegate"))["thread"]["id"]
        await (await runs_kit.attempt(service))
        scripted_model.say("42", to="Role: worker")
        await (await runs_kit.attempt(service))

        # The parent's next run holds its source entry, so the inbox has no room for the result.
        busy = await runs_kit.submit(service, thread_id, runs_kit.message(coordinator, "next"))
        assert busy.status_code == 201, busy.text
        assert len(await _deliver(service)) == 1
        async with transaction(service.runtime.storage) as session:
            row = (await session.scalars(select(OutboxRow).where(OutboxRow.kind == "child_result"))).one()
            assert (row.status, row.last_error, row.attempts) == ("pending", "inbox_full", 0)
            # A full inbox is looked at again after a fixed delay, not at the retry backoff's first steps.
            deferred = await session.scalar(select(OutboxRow.available_at - func.now()).where(OutboxRow.id == row.id))
            assert deferred is not None and deferred > timedelta(seconds=FULL_INBOX_SECONDS - 5)
            await session.execute(update(OutboxRow).where(OutboxRow.id == row.id).values(available_at=func.now()))
        assert [entry["kind"] for entry in await runs_kit.inbox(service, thread_id)] == ["message", "message"]
        interrupted = await service.client.post(f"{service.api}/runs/{busy.json()['run']['id']}/cancel")
        assert interrupted.status_code == 200, interrupted.text

        # A sender whose lease ran out and was claimed again delivers nothing; the new claim delivers it once.
        storage, deliver = service.runtime.storage, child_results(service.runtime)
        (stale,) = await outbox.claim(storage, "child_result", owner="stale", limit=1, lease_seconds=0, max_attempts=12)
        (current,) = await outbox.claim(
            storage, "child_result", owner="current", limit=1, lease_seconds=60, max_attempts=12
        )
        await deliver(stale)
        await deliver(current)
        results = [entry for entry in await runs_kit.inbox(service, thread_id) if entry["kind"] == "child_result"]
        assert [entry["status"] for entry in results] == ["pending"]
        async with transaction(service.runtime.storage) as session:
            assert (await session.get_one(OutboxRow, row.id)).status == "delivered"


async def test_a_parent_steers_its_usage_limited_child(skill_service, scripted_model, runs_kit) -> None:  # type: ignore[no-untyped-def]
    service = skill_service
    await runs_kit.pause_sweeps(service)
    edge = {"usage_limits": {"request_limit": 5}}
    worker = runs_kit.LOOKUP
    coordinator = await runs_kit.delegating(service, scripted_model, "async", edge=edge, worker=worker)
    scripted_model.call("delegate", DELEGATE, call_id="call_d", to="Role: coordinator")
    scripted_model.say("Delegated", to="Role: coordinator")
    submitted = await runs_kit.start_thread(service, coordinator, "delegate")
    thread_id = submitted["thread"]["id"]
    await (await runs_kit.attempt(service))
    child = await _child_run(service, submitted["run"]["id"])
    child_run_id = child.id
    assert child.options["max_usage"] == {"requests": 5}

    # The parent's next run steers the child before the child starts.
    async with transaction(service.runtime.storage) as session:
        held = update(RunRow).where(RunRow.id == child_run_id)
        await session.execute(held.values(available_at=func.now() + timedelta(hours=1)))
    steer = {"execution_id": child_run_id, "message": "report it in metres"}
    scripted_model.call("steer_subagent", steer, call_id="call_s", to="Role: coordinator")
    scripted_model.say("Steered", to="Role: coordinator")
    assert (await runs_kit.submit(service, thread_id, runs_kit.message(coordinator, "steer it"))).status_code == 201
    await (await runs_kit.attempt(service))
    async with transaction(service.runtime.storage) as session:
        await session.execute(held.values(available_at=RunRow.created_at))

    # Steers join at the child's next boundary: after its tool call it reads the steer, or asks once more for it.
    runs_kit.lookup(scripted_model, call_id="call_find", to="Role: worker")
    scripted_model.say("42", to="Role: worker")
    scripted_model.say("42 metres", to="Role: worker")
    await (await runs_kit.attempt(service))
    (steered,) = [entry for entry in await runs_kit.inbox(service, child.thread_id) if entry["delivery"] == "steer"]
    assert (steered["status"], steered["assigned_run_id"]) == ("consumed", child_run_id), steered


async def test_a_failed_origin_stays_history_for_its_child_result(service, scripted_model, runs_kit) -> None:  # type: ignore[no-untyped-def]
    await runs_kit.pause_sweeps(service)
    coordinator = await runs_kit.delegating(service, scripted_model, "async")
    scripted_model.call("delegate", DELEGATE, call_id="call_d", to="Role: coordinator")
    # The origin spawns the child, then fails at its next request.
    submitted = await runs_kit.start_thread(service, coordinator, "delegate", options={"max_usage": {"requests": 1}})
    thread_id, origin_id = submitted["thread"]["id"], submitted["run"]["id"]
    await (await runs_kit.attempt(service))
    origin = await runs_kit.get_run(service, origin_id)
    assert (origin["status"], origin["failure"]["code"]) == ("failed", "usage_limit_exceeded"), origin
    scripted_model.say("42", to="Role: worker")
    await (await runs_kit.attempt(service))
    await _deliver(service)

    # After a failure only an explicit message continues the thread; the result joins that run or follows it.
    await accept_module.ThreadAdvancer(service.runtime, batch=1)()
    assert (await runs_kit.get_thread(service, thread_id))["current_run_id"] is None
    scripted_model.say("Continuing", to="Role: coordinator")
    scripted_model.say("The helper said 42", to="Role: coordinator")
    resumed = await runs_kit.submit(service, thread_id, runs_kit.message(coordinator, "go on"))
    assert resumed.status_code == 201, resumed.text
    await (await runs_kit.attempt(service))
    if (await runs_kit.inbox(service, thread_id))[1]["status"] != "consumed":
        # The result missed that run's last request, so it starts the next run.
        await accept_module.ThreadAdvancer(service.runtime, batch=1)()
        await (await runs_kit.attempt(service))
    assert [entry["status"] for entry in await runs_kit.inbox(service, thread_id)] == ["consumed"] * 3
    # Each continues the failed origin's history, so the model reads its spawning call's result.
    requests = [json.dumps(scripted_model.requests.get_nowait()) for _ in range(scripted_model.requests.qsize())]
    following = [request for request in requests if "go on" in request]
    assert following and all("call_d" in request for request in following) and "42" in following[-1]


async def test_a_refused_subagent_call_fails_only_that_tool_call(service, scripted_model, runs_kit) -> None:  # type: ignore[no-untyped-def]
    await runs_kit.pause_sweeps(service)
    coordinator = await runs_kit.delegating(service, scripted_model, "async")
    steer = {"execution_id": "run_missing", "message": "hi"}
    scripted_model.call("steer_subagent", steer, call_id="call_s", to="Role: coordinator")
    scripted_model.say("Recovered", to="Role: coordinator")
    submitted = await runs_kit.start_thread(service, coordinator, "steer a missing child")
    await (await runs_kit.attempt(service))

    run = await runs_kit.get_run(service, submitted["run"]["id"])
    assert (run["status"], run["output"]) == ("completed", "Recovered"), run
    assert "execution run_missing not found" in _tool_results(scripted_model)["call_s"]


async def test_a_parent_reads_its_children_a_page_at_a_time(service, scripted_model, runs_kit, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    await runs_kit.pause_sweeps(service)
    coordinator = await runs_kit.delegating(service, scripted_model, "async")
    for call_id in ("call_d1", "call_d2"):
        scripted_model.call("delegate", DELEGATE, call_id=call_id, to="Role: coordinator")
    scripted_model.say("Delegated", to="Role: coordinator")
    submitted = await runs_kit.start_thread(service, coordinator, "delegate twice")
    thread_id = submitted["thread"]["id"]
    await (await runs_kit.attempt(service))
    async with transaction(service.runtime.storage) as session:
        children = (
            await session.scalars(
                select(ThreadRow)
                .where(ThreadRow.origin_run_id == submitted["run"]["id"])
                .order_by(ThreadRow.created_at)
            )
        ).all()
        first, second = [child.current_run_id for child in children]
        await session.execute(
            update(RunRow).where(RunRow.id == second).values(available_at=func.now() + timedelta(hours=1))
        )
    scripted_model.say("one", to="Role: worker")
    await (await runs_kit.attempt(service))

    # The parent's next run reads the first page, then waits on the second one's still running child.
    scripted_model.call("subagent_info", {"execution_limit": 1}, call_id="call_info", to="Role: coordinator")
    wait = {"execution_offset": 1, "execution_limit": 1, "timeout_seconds": 0.5}
    scripted_model.call("wait_subagent", wait, call_id="call_wait", to="Role: coordinator")
    scripted_model.say("Checked", to="Role: coordinator")
    reads: list[str] = []
    page, statuses = ChildRuns._page, ChildRuns._statuses
    # This case tests paging and status-only polling, not database speed. Advance only the operator's
    # wait clock during polling sleeps, so the initial page cannot exhaust the test's 0.5-second budget.
    elapsed = 0.0
    clock = SimpleNamespace(time=lambda: elapsed)

    async def poll_sleep(seconds: float) -> None:
        nonlocal elapsed
        elapsed += seconds
        await asyncio.sleep(0)

    monkeypatch.setattr(subagents_module, "asyncio", SimpleNamespace(get_running_loop=lambda: clock, sleep=poll_sleep))

    async def paged(operator: ChildRuns, execution_id: str | None, offset: int, limit: int) -> tuple[list, int]:
        reads.append("page")
        return await page(operator, execution_id, offset, limit)

    async def polled(operator: ChildRuns, run_ids: Iterable[str]) -> dict[str, str]:
        reads.append("statuses")
        assert tuple(run_ids) == (second,)
        return await statuses(operator, run_ids)

    monkeypatch.setattr(ChildRuns, "_page", paged)
    monkeypatch.setattr(ChildRuns, "_statuses", polled)
    assert (await runs_kit.submit(service, thread_id, runs_kit.message(coordinator, "check"))).status_code == 201
    await (await runs_kit.attempt(service))

    results = _tool_results(scripted_model)
    info, waited = json.loads(results["call_info"]), json.loads(results["call_wait"])
    assert (info["total"], info["next_offset"]) == (2, 1)
    assert [(item["execution_id"], item["status"], json.loads(item["input"])) for item in info["executions"]] == [
        (first, "succeeded", {"delegated_task": "compute"})
    ]
    assert (waited["total"], waited["next_offset"]) == (2, None)
    assert [(item["execution_id"], item["status"]) for item in waited["executions"]] == [(second, "running")]
    # The info call and the wait each read their page once; the wait then polls only its runs' statuses.
    assert reads == ["page", "page", "statuses", "statuses"], reads


async def test_a_wait_for_children_ends_when_the_worker_drains(service, scripted_model, runs_kit, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """A draining worker's attempt yields at its next boundary instead of outwaiting the drain on a child."""
    await runs_kit.pause_sweeps(service)
    coordinator = await runs_kit.delegating(service, scripted_model, "async")
    scripted_model.call("delegate", DELEGATE, call_id="call_d", to="Role: coordinator")
    scripted_model.call("wait_subagent", {"timeout_seconds": 300}, call_id="call_w", to="Role: coordinator")
    run_id = (await runs_kit.start_thread(service, coordinator, "delegate and wait"))["run"]["id"]
    polling = asyncio.Event()
    statuses = ChildRuns._statuses

    async def polled(operator: ChildRuns, run_ids: Iterable[str]) -> dict[str, str]:
        polling.set()
        return await statuses(operator, run_ids)

    monkeypatch.setattr(ChildRuns, "_statuses", polled)
    (lease,) = await claim(service.runtime, worker_id="worker-test", worker_build="test", limit=1)
    control = AttemptControl(deadline=asyncio.get_running_loop().time() + service.runtime.settings.worker.lease_seconds)
    running = asyncio.create_task(execute(service.runtime, lease, control))
    async with asyncio.timeout(10):
        await polling.wait()
    # The request after the wait is cancelled as it starts; whether it reached the model does not matter.
    gate = asyncio.Event()
    scripted_model.say("Waited", gate=gate, to="Role: coordinator")
    control.handoff.set()
    async with asyncio.timeout(10):
        await running
    gate.set()
    scripted_model.turns.clear()

    assert (await runs_kit.get_run(service, run_id))["status"] == "accepted"
    attempts = (await service.client.get(f"{service.api}/runs/{run_id}/attempts")).json()["items"]
    assert [item["status"] for item in attempts] == ["yielded"]


async def test_periodic_budget_keeps_child_result_pending_until_manual_reset(service, scripted_model, runs_kit):
    from a13n_service.runs.accept import ThreadAdvancer

    from .test_budgets import create_budget, path, tagged

    await runs_kit.pause_sweeps(service)
    coordinator = await runs_kit.delegating(service, scripted_model, "async")
    scripted_model.call("delegate", DELEGATE, call_id="call_d", to="Role: coordinator")
    scripted_model.say("Delegated", to="Role: coordinator")
    parent = await runs_kit.start_thread(service, coordinator, "delegate")
    await (await runs_kit.attempt(service))
    assert (await runs_kit.sealed(service, parent["run"]["id"]))["status"] == "completed"
    policy = await create_budget(service, scope="agent", agent_id=coordinator["id"], metric="tokens", limit_amount=1)
    assert policy.status_code == 201 and policy.json()["blocking"], policy.text
    scripted_model.say("Result", to="Role: worker")
    await (await runs_kit.attempt(service))
    assert len(await _deliver(service)) == 1
    thread = parent["thread"]["id"]
    [entry] = [item for item in await runs_kit.inbox(service, thread) if item["kind"] == "child_result"]
    sweep = ThreadAdvancer(service.runtime, batch=20)
    await sweep()
    assert entry["status"] == "pending" and (await runs_kit.inbox(service, thread))[-1]["status"] == "pending"
    reset = await service.client.post(f"{path(service, policy.json())}/reset", headers=tagged(policy))
    assert reset.status_code == 200, reset.text
    await sweep()
    [continued] = [item for item in await runs_kit.inbox(service, thread) if item["kind"] == "child_result"]
    assert continued["id"] == entry["id"] and continued["status"] == "assigned"
