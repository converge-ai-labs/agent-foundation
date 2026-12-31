from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from a13n_harness_ui.errors import ThreadError
from a13n_harness_ui.goal import GoalCapability, saved_goal, with_goal
from a13n_harness_ui.model_runtime import HarnessUiModelResolver
from a13n_harness_ui.surfaces import NewThreadDefaults, ThreadMetadataMutation
from a13n_harness_ui.webui import create_webui
from anyio import Event, fail_after
from pydantic_ai.models.function import FunctionModel

from .acp_execution_support import _PEER, _resource
from .app_test_support import asgi_app
from .test_coordinators import coordinator_configuration
from .test_goal import _text

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("migrated_databases")]


def test_cancel_goal_openapi() -> None:
    document = create_webui(lambda: None, api_key=None).openapi()
    operation = document["paths"]["/api/threads/{thread_id}/cancel-goal"]["post"]
    schema = operation["requestBody"]["content"]["application/json"]["schema"]
    assert schema["required"] == ["expected_continuation_id"]
    assert operation["responses"]["200"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/ThreadDetail"
    }
    assert "waiting" in document["components"]["schemas"]["GoalView"]["properties"]["status"]["enum"]
    assert all("cancel-goal" not in route for route in document["paths"] if route.startswith("/api/share"))


@pytest.mark.parametrize("source", ["native", "acp", "native-restored"])
async def test_coordinator_waits_during_last_worker_settlement_and_does_not_wait_on_its_wake(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, source: str
) -> None:
    root = coordinator_configuration(tmp_path)
    if source == "acp":
        resources = tmp_path / "acp_agents"
        resources.mkdir()
        peer = _resource().model_copy(update={"args": (str(_PEER), "ui")})
        (resources / "fixture.yaml").write_text(yaml.safe_dump(peer.model_dump(mode="json", exclude_none=True)))
    worker_released, worker_settling, deliver, wake_done, first_reply = (Event() for _ in range(5))
    native_calls = []

    async def resolve(self, context, model_id):
        async def model(messages, info):
            if context.deps.thread_id == worker_id:
                await worker_released.wait()
                yield "The report is complete."
                return
            native_calls.append(_text(messages))
            if len(native_calls) == 1:
                await first_reply.wait()
                yield "Waiting for the report."
            elif source == "native-restored" or "<goal-check>" in native_calls[-1]:
                yield "All results checked.\n[GOAL_COMPLETE]"
            else:
                yield "The report covers the request."

        return FunctionModel(stream_function=model)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    if source == "native-restored":
        after_reply = GoalCapability.after_reply

        async def mark_restore(self, ctx, output, continue_with):
            if len(native_calls) == 1 and ctx.deps.thread_id == lead.thread_id:
                await self.observe_restore(ctx, "compaction")
            await after_reply(self, ctx, output, continue_with)

        monkeypatch.setattr(GoalCapability, "after_reply", mark_restore)
    async with asgi_app(tmp_path, configuration_path=root) as (api, app):
        lead = await app.create_thread(
            coordinator=True,
            defaults=NewThreadDefaults(
                project_id="project-main", agent_id="acp-fixture" if source == "acp" else "agent-assistant"
            ),
        )
        worker = await app.create_thread(
            defaults=NewThreadDefaults(project_id="project-main", agent_id="agent-assistant"),
            coordinator_thread_id=lead.thread_id,
        )
        worker_id = worker.thread_id
        root_runs = app._root_runs
        notify = root_runs._on_settled
        wakes = []

        async def settle(project_id, operation):
            if operation.receipt.thread_id == worker_id:
                worker_settling.set()
                await deliver.wait()
            await notify(project_id, operation)
            if operation.receipt.thread_id == lead.thread_id and operation.goal.status != "waiting":
                wakes.append(operation)
                wake_done.set()

        root_runs._on_settled = settle
        try:
            worker_run = await root_runs.submit_prompt(thread_id=worker_id, prompt="Prepare the report")
            worker_released.set()
            with fail_after(10):
                await worker_settling.wait()
            assert await root_runs.active(worker_id) is None
            assert (await root_runs.get(worker_run.receipt_id)).status == "completed"
            first_reply.set()
            objective = "goal-no-marker" if source == "acp" else "Verify the worker report"
            parked = await app.submit_thread(thread_id=lead.thread_id, prompt=objective, mode="goal")
            ended = await app.wait_root_operation(parked.receipt_id, timeout_seconds=10)
            assert ended.status == "completed"
            detail = (await api.get(f"/api/threads/{lead.thread_id}")).json()
            assert detail["thread"]["root_activity"]["state"] == "inactive"
            assert detail["thread"]["goal"]["status"] == "waiting"
            assert detail["thread"]["goal"]["iteration"] == 0
            assert detail["thread"]["goal"]["needs_restore_audit"] is (source == "native-restored")
            deliver.set()
            with fail_after(10):
                await wake_done.wait()
            assert len(wakes) == 1
            assert wakes[0].receipt != parked
            assert wakes[0].goal.status == "verified"
            assert wakes[0].goal.objective == objective
            assert wakes[0].goal.iteration == 1
            saved = await app.get_thread(lead.thread_id)
            assert saved.thread.goal == wakes[0].goal
            if source != "acp":
                assert len(native_calls) == 3
                assert "Host notification:" in native_calls[1]
                if source == "native-restored":
                    assert "<goal-post-restore-audit>" in native_calls[2]
                    assert not wakes[0].goal.needs_restore_audit
                assert wakes[0].goal.usage_id != ended.goal.usage_id
                assert wakes[0].goal.usage_input_base == ended.goal.input_tokens > 0
                assert wakes[0].goal.usage_output_base == ended.goal.output_tokens > 0
                assert wakes[0].goal.input_tokens > ended.goal.input_tokens
                assert wakes[0].goal.output_tokens > ended.goal.output_tokens
        finally:
            deliver.set()


@pytest.mark.parametrize(
    "action",
    ["cancel-first", "wake-first", "explicit-report", "peer-report", "human", "clear", "archive", "edit", "notify"],
)
async def test_waiting_goal_owner_commands_and_resumption(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, action: str):
    root = coordinator_configuration(tmp_path)
    document = yaml.safe_load(root.read_text())
    document["max_goal_iterations"] = 0
    root.write_text(yaml.safe_dump(document))
    worker_gate, wake_started, wake_released, worker_settled = (Event() for _ in range(4))
    calls = []

    async def resolve(self, context, model_id):
        async def model(messages, info):
            if context.deps.thread_id == worker_id:
                await worker_gate.wait()
                yield "Checks passed."
                return
            calls.append(_text(messages))
            if len(calls) == 1:
                yield "Waiting for checks."
                return
            wake_started.set()
            await wake_released.wait()
            yield "Reviewed checks.\n[GOAL_COMPLETE]"

        return FunctionModel(stream_function=model)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    async with asgi_app(tmp_path, configuration_path=root) as (api, app):
        lead = await app.create_thread(coordinator=True)
        worker = await app.create_thread(coordinator_thread_id=lead.thread_id)
        root_runs = app._root_runs
        worker_id = worker.thread_id
        if action in {"explicit-report", "peer-report", "human", "clear", "archive"}:
            await app.set_auto_followup(lead.thread_id, False)
        on_settled = root_runs._on_settled

        async def settle(project_id, operation):
            await on_settled(project_id, operation)
            if operation.receipt.thread_id == worker_id:
                worker_settled.set()

        root_runs._on_settled = settle
        try:
            worker_run = await root_runs.submit_prompt(thread_id=worker_id, prompt="Check the tests")
            submission = await app.submit_thread(thread_id=lead.thread_id, prompt="Review the tests", mode="goal")
            result = await app.wait_root_operation(submission.receipt_id, timeout_seconds=10)
            assert result.goal.status == "waiting" and result.goal.iteration == 0
            url = f"/api/threads/{lead.thread_id}"
            files = app._thread_files.directory(lead.thread_id)
            check_conflicts = action in {"cancel-first", "clear"}  # One case per auto-followup setting.
            if check_conflicts:
                upload = await api.post(
                    url + "/attachments", params={"name": "draft.txt"}, content=b"Not yet submitted."
                )
                assert upload.status_code in {200, 201}
                attachment_id = upload.json()["attachment_id"]
                staged = files / "tmp" / "uploads" / attachment_id
                assert staged.is_dir()
            before = (await api.get(url)).json()
            digest = before["continuation_id"]
            assert before["thread"]["goal"]["status"] == "waiting"
            cancel_body = {"expected_continuation_id": digest}
            if check_conflicts:
                for mode in ("goal", "worktree"):
                    conflict = await api.post(
                        url + "/submit",
                        json={"parts": ["Replace old Goal", {"attachment_id": attachment_id}], "mode": mode},
                    )
                    assert conflict.status_code == 409 and conflict.json()["error"]["code"] == "goal_mode_conflict", (
                        conflict.text
                    )
                assert staged.is_dir() and not (files / "attachments" / attachment_id).exists()
                assert (await api.get(url)).json()["thread"]["touched_at"] == before["thread"]["touched_at"]
                stale = await api.post(url + "/cancel-goal", json={"expected_continuation_id": "0" * 64})
                assert stale.status_code == 409

            if action in {"edit", "notify"}:
                obj = "Review only the relevant tests"
                edit = {"objective": obj, "expected_revision": 1, "expected_continuation_id": digest}
                assert (await api.patch(url + "/goal", json={**edit, "objective": " "})).status_code in {400, 422}
                assert (await api.patch(url + "/goal", json={**edit, "expected_revision": 5})).status_code == 409
                updated = await api.patch(url + "/goal", json={**edit, "notify": action == "notify"})
                assert updated.status_code == 200, updated.text
                detail = updated.json()
                goal = detail["thread"]["goal"]
                assert goal["objective"] == obj and goal["revision"] == 2 and goal["delivered_revision"] == 1
                if action == "edit":
                    assert goal["status"] == "waiting"
                    assert len(calls) == 1
                    assert root_runs.is_waiting_goal(lead.thread_id, detail["continuation_id"])
                assert not root_runs.is_waiting_goal(lead.thread_id, digest)
                assert (files / goal["goal_file_path"]).read_text() == obj
                assert (await api.patch(url + "/goal", json=edit)).status_code == 409
            if action == "clear":
                assert (await api.post(url + "/clear-context", json=cancel_body)).status_code == 200
                assert not root_runs.is_waiting_goal(lead.thread_id, digest)
                assert (await api.get(url)).json()["thread"]["goal"] is None
                return
            if action == "cancel-first":
                record = await app._store.threads.get(lead.thread_id)
                original = await app._store.read_continuation(lead.thread_id, record.continuation, include_display=True)
                cancelled = await api.post(url + "/cancel-goal", json=cancel_body)
                assert cancelled.status_code == 200, cancelled.text
                assert cancelled.json()["thread"]["goal"]["status"] == "cancelled"
                assert cancelled.json()["continuation_id"] != digest
                assert not root_runs.is_waiting_goal(lead.thread_id, digest)
                new_record = await app._store.threads.get(lead.thread_id)
                replaced = await app._store.read_continuation(
                    lead.thread_id, new_record.continuation, include_display=True
                )
                assert (
                    replaced.model_copy(
                        update={"harness_state": with_goal(replaced.harness_state, saved_goal(original.harness_state))}
                    )
                    == original
                )
                assert await root_runs.active(worker_id) is not None
                assert (await api.post(url + "/cancel-goal", json=cancel_body)).status_code == 409
            worker_gate.set()
            await app.wait_root_operation(worker_run.receipt_id, timeout_seconds=10)
            with fail_after(10):
                await worker_settled.wait()
            if action == "archive":
                await app.update_thread_metadata(
                    thread_id=lead.thread_id,
                    mutation=ThreadMetadataMutation.model_validate(
                        {"expected_version": before["thread"]["metadata_version"], "patch": {"archived": True}}
                    ),
                )
                assert not root_runs.is_waiting_goal(lead.thread_id, digest)
                assert (await api.get(url)).json()["thread"]["goal"]["status"] == "unverified_stop"
                return
            if action in {"explicit-report", "peer-report", "human"}:
                assert len(calls) == 1
                assert (await api.get(url)).json()["thread"]["goal"]["status"] == "waiting"
                if action in {"explicit-report", "peer-report"}:
                    if action == "peer-report":
                        peer = await app.create_thread()
                        with pytest.raises(ThreadError) as no_run:
                            await app._thread_tools.stop_thread(
                                source_thread_id=peer.thread_id,
                                thread_id=lead.thread_id,
                                expected_receipt_id=submission.receipt_id,
                            )
                        assert no_run.value.code == "thread_not_active"
                        assert root_runs.is_waiting_goal(lead.thread_id, digest)
                    sent = await app._thread_tools.send_thread_message(
                        source_thread_id=peer.thread_id if action == "peer-report" else worker_id,
                        thread_id=lead.thread_id,
                        message="Checks passed.",
                        kind="report",
                    )
                    assert sent["ok"]
                else:
                    assert (await api.post(url + "/submit", json={"parts": ["Checks passed."]})).status_code == 200
            with fail_after(10):
                await wake_started.wait()
            active = await root_runs.active(lead.thread_id)
            if action == "cancel-first":
                assert active.goal is None
            else:
                assert active.goal.status == "working" and active.goal.iteration == 0
            if action in {"edit", "notify"}:
                assert '<goal-updated from="1" to="2">' in calls[1]
            if action == "wake-first":
                rejected = await api.post(url + "/cancel-goal", json=cancel_body)
                assert rejected.status_code == 409 and rejected.json()["error"]["code"] == "thread_run_active"
                stale_edit = await api.patch(
                    url + "/goal",
                    json={**cancel_body, "expected_revision": 1, "objective": "Outdated waiting editor"},
                )
                assert stale_edit.status_code == 409
                assert stale_edit.json()["error"]["code"] == "goal_edit_conflict"
            wake_released.set()
            finished = await app.wait_root_operation(active.receipt.receipt_id, timeout_seconds=10)
            assert finished.goal is None if action == "cancel-first" else finished.goal.status == "verified"
        finally:
            worker_gate.set()
            wake_released.set()


async def test_native_steered_worker_settlement_transfers_before_enqueue_event(tmp_path, monkeypatch):
    from a13n_harness.capabilities.steering import SteeringBridge

    root = coordinator_configuration(tmp_path)
    lead_started, worker_release, respond, event_blocked, emit, worker_settled = (Event() for _ in range(6))
    calls = []
    original_emit = SteeringBridge._emit_enqueued

    async def delay_emit(self, *args, **kwargs):
        if kwargs["source"] == "external":
            event_blocked.set()
            await emit.wait()
        await original_emit(self, *args, **kwargs)

    async def resolve(self, context, model_id):
        async def model(messages, info):
            if context.deps.thread_id == worker.thread_id:
                await worker_release.wait()
                yield "Worker checked the report."
                return
            calls.append(_text(messages))
            if len(calls) == 1:
                lead_started.set()
                await respond.wait()
                yield "I am reviewing the report."
            elif "<goal-check>" in calls[-1]:
                yield "Report confirmed.\n[GOAL_COMPLETE]"
            else:
                yield "The worker results answer the question."

        return FunctionModel(stream_function=model)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    monkeypatch.setattr(SteeringBridge, "_emit_enqueued", delay_emit)
    async with asgi_app(tmp_path, configuration_path=root) as (_api, app):
        lead = await app.create_thread(coordinator=True)
        worker = await app.create_thread(coordinator_thread_id=lead.thread_id)
        root_runs = app._root_runs
        on_settled = root_runs._on_settled

        async def settle(project_id, operation):
            await on_settled(project_id, operation)
            if operation.receipt.thread_id == worker.thread_id:
                worker_settled.set()

        root_runs._on_settled = settle
        try:
            await root_runs.submit_prompt(thread_id=worker.thread_id, prompt="Check the report")
            run = await app.submit_thread(thread_id=lead.thread_id, prompt="Verify the report", mode="goal")
            with fail_after(10):
                await lead_started.wait()
                worker_release.set()
                await event_blocked.wait()
                assert not await root_runs._has_worker_work(lead.thread_id)
                respond.set()
                result = await app.wait_root_operation(run.receipt_id)
                assert result.goal.status == "verified" and result.goal.iteration == 1
                assert any("Host notification:" in request for request in calls[1:])
                assert "<goal-check>" in calls[-1]
                assert not worker_settled.is_set()
                emit.set()
                await worker_settled.wait()
        finally:
            worker_release.set()
            respond.set()
            emit.set()


async def test_waiting_checkpoint_requires_live_authority_in_a_fresh_app(tmp_path, monkeypatch):
    root = coordinator_configuration(tmp_path)
    calls = []
    worker_gate = Event()

    async def resolve(self, context, model_id):
        async def model(messages, info):
            if context.deps.thread_id == worker.thread_id:
                await worker_gate.wait()
                yield "The worker completed."
            else:
                calls.append(_text(messages))
                yield "Waiting for the worker." if len(calls) == 1 else "Ordinary follow-up."

        return FunctionModel(stream_function=model)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    async with asgi_app(tmp_path, configuration_path=root) as (_api, app):
        lead = await app.create_thread(coordinator=True)
        worker = await app.create_thread(coordinator_thread_id=lead.thread_id)
        await app.set_auto_followup(lead.thread_id, False)
        work = await app._root_runs.submit_prompt(thread_id=worker.thread_id, prompt="Review")
        run = await app.submit_thread(thread_id=lead.thread_id, prompt="Await review", mode="goal")
        assert (await app.wait_root_operation(run.receipt_id, timeout_seconds=10)).goal.status == "waiting"
        digest = (await app.get_thread(lead.thread_id)).continuation_id
        worker_gate.set()
        await app.wait_root_operation(work.receipt_id, timeout_seconds=10)

    # Reopen the same durable head with an empty in-process authority registry.
    async with asgi_app(tmp_path, configuration_path=root) as (api, app):
        before = await app.get_thread(lead.thread_id)
        assert before.continuation_id == digest
        assert before.thread.goal.status == "unverified_stop"
        record = await app._store.threads.get(lead.thread_id)
        checkpoint = await app._store.read_continuation(lead.thread_id, record.continuation)
        assert saved_goal(checkpoint.harness_state).status == "waiting"
        assert (
            await api.post(f"/api/threads/{lead.thread_id}/cancel-goal", json={"expected_continuation_id": digest})
        ).status_code == 409
        assert len(calls) == 1  # Recovery did not replay the waiting turn.
        resumed = await app.submit_thread(thread_id=lead.thread_id, prompt="An ordinary request")
        assert (await app.wait_root_operation(resumed.receipt_id, timeout_seconds=10)).goal is None
