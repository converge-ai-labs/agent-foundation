"""Two occupied Workers and concurrent input to one busy Thread."""

import asyncio
from itertools import pairwise

import pytest

from .api import eventually
from .scripted import user_texts
from .test_recovery import attempt_rows

pytestmark = pytest.mark.anyio


@pytest.mark.isolated_service(worker_slots=1, start_workers=1)
async def test_concurrent_input_is_consumed_once_in_order(stack) -> None:  # type: ignore[no-untyped-def]
    api, model = stack.api, stack.model
    agent = await api.create_agent("Helper", await api.create_model(model.base_url))
    await model.say("First response.", to="[busy]", hold="busy")
    first = await api.start(agent, "[busy] Original")
    first_run, thread = first["run"]["id"], first["thread"]["id"]
    try:
        await model.arrived("[busy]", status="held")
        await stack.start_worker(stack.workers[1])
        await model.say("Peer response.", to="[peer]", hold="peer")
        peer_run = (await api.start(agent, "[peer] Independent"))["run"]["id"]
        await model.arrived("[peer]", status="held")
        [occupied], [peer] = attempt_rows(stack, first_run), attempt_rows(stack, peer_run)
        assert occupied["worker_id"] != peer["worker_id"]

        queued = await asyncio.gather(
            *(api.send(thread, agent, f"[queued] Continue {index}", delivery="next_run") for index in range(2))
        )
        assert all(receipt["entry"]["status"] == "pending" and receipt["run"] is None for receipt in queued)
        assert (await api.run(first_run))["status"] == "running"
        await model.say("Continued.", to="[queued]", repeat=True)
    finally:
        await model.open("peer")
        await model.open("busy")

    assert (await api.sealed(peer_run))["output"] == "Peer response."

    async def drained():
        entries = await api.inbox(thread)
        idle = (await api.thread(thread))["current_run_id"] is None
        return entries if idle and all(entry["status"] == "consumed" for entry in entries) else None

    entries = await eventually(drained)
    assert len(entries) == 3
    assert {entry["id"] for entry in entries[1:]} == {receipt["entry"]["id"] for receipt in queued}
    runs = sorted(await api.runs(thread), key=lambda run: run["started_at"])
    assert all(run["status"] == "completed" and run["attempts"] == 1 for run in runs)
    assert runs[0]["id"] == first_run
    assert (await api.run(first_run))["output"] == "First response."
    assert all(
        later["parent_run_id"] == earlier["id"] and later["started_at"] >= earlier["sealed_at"]
        for earlier, later in pairwise(runs)
    )
    order = {run["id"]: index for index, run in enumerate(runs)}
    taken = [order[entry["assigned_run_id"]] for entry in entries]
    assert taken == sorted(taken)
    submitted = [entry["input"]["content"][0]["text"] for entry in entries]
    assert user_texts((await model.requests("[queued]"))[-1]) == submitted
