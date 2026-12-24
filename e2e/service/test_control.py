"""Run control through the public API: interrupt, authority revocation, and approval."""

import pytest

from .api import expect
from .scripted import GUIDE, tool_results

pytestmark = pytest.mark.anyio


async def test_interrupt_cancels_a_running_model_request(stack) -> None:  # type: ignore[no-untyped-def]
    api, model = stack.api, stack.model
    agent = await api.create_agent("Helper", await api.create_model(model.base_url))
    await model.say("Never shown.", to="[poem]", hold="never")
    receipt = await api.start(agent, "[poem] Write a long poem")
    run_id = receipt["run"]["id"]
    await model.arrived("[poem]", status="held")

    expect(await api.interrupt(run_id), 200)
    run = await api.sealed(run_id)
    assert (run["status"], run["failure"]["code"]) == ("cancelled", "cancelled")
    # The running worker cancels its model request instead of waiting for an answer.
    await model.arrived("[poem]", status="abandoned")


async def test_revoking_the_grant_stops_the_run(stack) -> None:  # type: ignore[no-untyped-def]
    api, model = stack.api, stack.model
    agent = await api.create_agent("Helper", await api.create_model(model.base_url))
    account = expect(await api.client.post(f"{api.path}/service-accounts", json={"name": "Runner"}), 201)
    issued = await api.client.post(f"{api.path}/service-accounts/{account['id']}/keys", json={"name": "journey"})
    await model.say("Never shown.", to="[revoke]", hold="never")
    # An API key acts in its own workspace, so its client names none.
    async with stack.client(authorization=f"Bearer {expect(issued, 201)['secret']}") as runner:
        started = await runner.post(
            "/api/v1/threads",
            json={"agent_id": agent["id"], "input": {"content": [{"type": "text", "text": "[revoke] Keep going"}]}},
            headers={"idempotency-key": "revoke-1"},
        )
        run_id = expect(started, 201)["run"]["id"]
        await model.arrived("[revoke]", status="held")

        grants = expect(await api.client.get(f"{api.path}/grants"), 200)["items"]
        [grant] = [grant for grant in grants if grant["principal"]["id"] == account["id"]]
        expect(await api.client.delete(f"{api.path}/grants/{grant['id']}"), 204)
        run = await api.sealed(run_id)
        assert (run["status"], run["failure"]["code"]) == ("failed", "authority_revoked")
        assert (await runner.get(f"/api/v1/runs/{run_id}")).status_code in {401, 403}
    await model.arrived("[revoke]", status="abandoned")


async def test_an_approval_resumes_on_the_worker(stack) -> None:  # type: ignore[no-untyped-def]
    api, model = stack.api, stack.model
    asked = {"files": {"tools": {"view": {"permission": "ask"}}}, "shell": {"enabled": False}}
    agent = await api.create_agent(
        "Reader",
        await api.create_model(model.base_url),
        builtin_skills=["platform-operations"],
        toolsets=asked,
    )
    await model.call("view", {"alias": "builtin-skills", "file_path": GUIDE}, call_id="call_view", to="[read]")
    receipt = await api.start(agent, "[read] Read the platform guide")
    waiting = await api.sealed(receipt["run"]["id"])
    assert (waiting["status"], waiting["wait_reason"]) == ("waiting", "approval")
    assert waiting["environment_mounts"] == []
    assert [item["tool_call_id"] for item in waiting["pending"]["approvals"]] == ["call_view"]

    await model.say("Read the guide.", to="[read]")
    approve = {"approvals": {"call_view": {"action": "approve"}}, "calls": {}}
    successor = expect(await api.resume(waiting["id"], approve, key="approve-1"), 201)
    done = await api.sealed(successor["id"])
    assert (done["status"], done["output"], done["trigger"]) == ("completed", "Read the guide.", "resume")
    assert done["parent_run_id"] == waiting["id"]
    # The approved call ran once, after the approval.
    requests = await model.requests("[read]")
    assert len(requests) == 2 and len(tool_results(requests[1])) == 1
    assert "# Platform operations" in tool_results(requests[1])[0]
