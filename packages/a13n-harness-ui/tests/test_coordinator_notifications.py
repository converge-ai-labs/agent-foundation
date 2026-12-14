from __future__ import annotations

import json
from pathlib import Path

import httpx2
import pytest
from a13n_harness_ui.app import open_harness_ui_app
from a13n_harness_ui.errors import StoreConflictError
from a13n_harness_ui.live import HarnessUiSummaryHub, InboxNotice, RootOperationNotice
from a13n_harness_ui.model_runtime import HarnessUiModelResolver
from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
from a13n_harness_ui.storage import ThreadConfigurationMutation, open_local_store
from a13n_harness_ui.storage.contracts import ThreadReadReceipt
from a13n_harness_ui.surfaces import (
    NewThreadDefaults,
    RootOperationStatus,
    ThreadMetadataMutation,
    ThreadReadAcknowledgement,
)
from a13n_harness_ui.web_push import WebPush
from anyio import Event, create_task_group, fail_after
from pydantic_ai.messages import ToolReturnPart
from pydantic_ai.models.function import DeltaToolCall, FunctionModel

from .test_app import _settings
from .test_coordinators import coordinator_configuration, create_coordinator
from .test_restart_recovery import release_during_shutdown
from .test_thread_collaboration import controller

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("migrated_databases")]


@pytest.mark.parametrize("active", [False, True])
async def test_worker_completion_runs_or_steers_lead_and_notifies_only_for_lead(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, active: bool
) -> None:
    root = coordinator_configuration(tmp_path)
    lead_id = ""
    started, release, notified = Event(), Event(), Event()
    notices = []
    pushed: list[tuple[str, RootOperationNotice | InboxNotice]] = []
    original_enqueue = WebPush.enqueue

    def observe_enqueue(self: WebPush, thread_id: str, notice: RootOperationNotice | InboxNotice) -> None:
        pushed.append((thread_id, notice))
        original_enqueue(self, thread_id, notice)

    monkeypatch.setattr(WebPush, "enqueue", observe_enqueue)

    async def resolve(self, context, model_id):
        async def model(messages, info):
            if context.deps.thread_id == lead_id:
                if "Host notification:" in str(messages):
                    notices.append(str(messages))
                    notified.set()
                    yield "Checked the saved outcome."
                else:
                    yield "Coordinating."
                    started.set()
                    await release.wait()
            else:
                yield "Work completed."

        return FunctionModel(stream_function=model)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    settings = _settings(tmp_path / "data").model_copy(update={"pricing_auto_update": False})
    async with (
        open_harness_ui_app(settings, configuration_path=root, host_mode="webui", instrumentation=None) as app,
        app.summary_events() as summaries,
    ):
        lead = await create_coordinator(app, "project-main")
        lead_id = lead.thread_id
        worker = await app.create_thread(
            defaults=NewThreadDefaults(project_id="project-main"), coordinator_thread_id=lead_id
        )
        settled, lead_settled = Event(), Event()
        original = app._root_runs._on_settled
        assert original is not None

        async def observe(project_id, operation):
            await original(project_id, operation)
            if operation.receipt.thread_id == worker.thread_id:
                settled.set()
            if operation.receipt.thread_id == lead_id:
                lead_settled.set()

        app._root_runs._on_settled = observe
        with fail_after(15):
            initial = None
            if active:
                initial = await app.submit_thread(thread_id=lead_id, prompt="Coordinate")
                await started.wait()
            receipt = await app._root_runs.submit_prompt(thread_id=worker.thread_id, prompt="Work")
            assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.completed
            await settled.wait()
            release.set()
            await notified.wait()
            target = await app._root_runs.active(lead_id) or await app._root_runs.latest(lead_id)
            assert target is not None
            if initial is not None:
                assert target.receipt.receipt_id == initial.receipt_id
            assert (await app.wait_root_operation(target.receipt.receipt_id)).status is RootOperationStatus.completed
            await lead_settled.wait()
            assert await app._root_runs.active(lead_id) is None
            async for summary in summaries:
                if summary.thread_id == worker.thread_id:
                    assert summary.notice is None
                if summary.notice is not None and summary.notice.receipt_id == target.receipt.receipt_id:
                    assert summary.thread_id == lead_id and summary.notice.status == "completed"
                    assert pushed == [(lead_id, summary.notice)]
                    break
            else:
                pytest.fail("Coordinator completion notice was not published")
        assert len(notices) == 1
        assert receipt.receipt_id in notices[0] and worker.thread_id in notices[0]
        assert "Status: completed" in notices[0]
        history = await app.get_thread_transcript(thread_id=lead_id)
        notice_parts = [
            part for entry in history.entries for part in entry.parts if "Host notification:" in (part.text or "")
        ]
        assert len(notice_parts) == 1 and notice_parts[0].metadata.display is False


async def test_terminal_notice_respects_project_and_current_host_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = coordinator_configuration(tmp_path)
    settings = _settings(tmp_path / "data").model_copy(update={"pricing_auto_update": False})
    calls = []

    async def resolve(self, context, model_id):
        async def model(messages, info):
            calls.append(context.deps.thread_id)
            yield "Done."

        return FunctionModel(stream_function=model)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    async with open_harness_ui_app(settings, configuration_path=root, host_mode="webui", instrumentation=None) as app:
        original = app._root_runs._on_settled
        for case in ("mode_off", "other_project", "archived"):
            calls.clear()
            lead = await create_coordinator(app, "project-main")
            if case == "mode_off":
                await app.set_auto_followup(lead.thread_id, False)
            project_id = "project-other" if case == "other_project" else "project-main"
            worker = await app.create_thread(
                defaults=NewThreadDefaults(project_id=project_id),
                coordinator_thread_id=lead.thread_id if project_id == "project-main" else None,
            )
            if case == "archived":
                await app.update_thread_metadata(
                    thread_id=lead.thread_id,
                    mutation=ThreadMetadataMutation.model_validate(
                        {
                            "expected_version": lead.metadata_version,
                            "patch": {"archived": True},
                        }
                    ),
                )
            settled = Event()
            if original is not None:

                async def observe(project_id, operation, _settled=settled):
                    try:
                        await original(project_id, operation)
                    finally:
                        _settled.set()

                app._root_runs._on_settled = observe
            with fail_after(15):
                receipt = await app._root_runs.submit_prompt(thread_id=worker.thread_id, prompt="Work")
                assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.completed
                if original is not None:
                    await settled.wait()
            assert calls == [worker.thread_id]


async def test_coordinator_reconciles_worker_settlement_without_repeating_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = coordinator_configuration(tmp_path)
    prior_reply = "I shared the passing test results."
    blocker = "Worker discovered missing credentials."
    intermediate = "I published the release notes."
    answer = "The failing test was fixed."
    notices: list[RootOperationNotice] = []
    pushed: list[RootOperationNotice] = []
    original_publish = HarnessUiSummaryHub.publish
    original_enqueue = WebPush.enqueue

    async def observe_publish(self, **kwargs):
        if isinstance(notice := kwargs.get("notice"), RootOperationNotice):
            notices.append(notice)
        return await original_publish(self, **kwargs)

    def observe_enqueue(self, thread_id, notice):
        if isinstance(notice, RootOperationNotice):
            pushed.append(notice)
        original_enqueue(self, thread_id, notice)

    def tool(name: str, call_id: str, **arguments: str):
        return {0: DeltaToolCall(name=name, json_args=json.dumps(arguments), tool_call_id=call_id)}

    state: dict[str, object] = {}

    async def resolve(self, context, model_id):
        async def model(messages, info):
            scenario = state["scenario"]
            assert {item.name for item in info.output_tools} == {"finish_silently"}
            if context.deps.thread_id != state["lead_id"]:
                yield blocker if scenario == "blocker" else "Tests passed."
                return
            state["lead_calls"] = int(state["lead_calls"]) + 1  # type: ignore[arg-type]
            lead_calls = state["lead_calls"]
            latest = str(messages[-1])
            if lead_calls == 1:
                assert "Tests passed; here is my report." in latest
                assert "Host notification:" not in latest
                yield prior_reply
            elif lead_calls == 2:
                assert "Host notification:" in latest and "call finish_silently" in latest
                if scenario == "intermediate_text":
                    yield intermediate
                yield tool("get_thread", "inspect-first", thread_id=str(state["worker_id"]))
            elif lead_calls == 3:
                assert "get_thread" in latest
                assert (blocker if scenario == "blocker" else "Tests passed.") in latest
                state["finishing"].set()  # type: ignore[attr-defined]
                if scenario == "blocker":
                    yield blocker
                elif scenario == "interrupted_text":
                    yield intermediate[:11]
                    yield intermediate[11:]
                    raise httpx2.ReadError("recoverable provider interruption")
                else:
                    if scenario in {"steering", "second_worker"}:
                        await state["release"].wait()  # type: ignore[attr-defined]
                    yield tool("finish_silently", "finish-first")
            elif lead_calls == 4 and scenario == "interrupted_text":
                yield tool("finish_silently", "finish-first")
            elif lead_calls == 4:
                assert any(
                    isinstance(part, ToolReturnPart)
                    and part.tool_name == "finish_silently"
                    and part.tool_call_id == "finish-first"
                    and part.outcome == "retried"
                    for part in messages[-1].parts
                )
                if scenario == "steering":
                    assert "What changed?" in latest
                    yield answer
                else:
                    assert (
                        scenario == "second_worker"
                        and str(state["second_id"]) in latest
                        and "Host notification:" in latest
                    )
                    yield tool("get_thread", "inspect-second", thread_id=str(state["second_id"]))
            else:
                assert lead_calls == 5 and scenario == "second_worker" and "Tests passed." in latest
                yield tool("finish_silently", "finish-both")

        return FunctionModel(stream_function=model)

    monkeypatch.setattr(HarnessUiSummaryHub, "publish", observe_publish)
    monkeypatch.setattr(WebPush, "enqueue", observe_enqueue)
    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    settings = _settings(tmp_path / "data").model_copy(update={"pricing_auto_update": False})
    async with open_harness_ui_app(settings, configuration_path=root, host_mode="webui", instrumentation=None) as app:
        original_settled = app._root_runs._on_settled
        assert original_settled is not None
        for scenario in ("quiet", "steering", "second_worker", "blocker", "intermediate_text", "interrupted_text"):
            notices.clear()
            pushed.clear()
            finishing, release, second_settled = Event(), Event(), Event()
            expected_text = {
                "steering": answer,
                "blocker": blocker,
                "intermediate_text": intermediate,
                "interrupted_text": intermediate,
            }.get(scenario)
            output_expected = expected_text if scenario in {"steering", "blocker"} else None
            lead_id = (await create_coordinator(app, "project-main")).thread_id
            defaults = NewThreadDefaults(project_id="project-main")
            worker_id = (await app.create_thread(defaults=defaults, coordinator_thread_id=lead_id)).thread_id
            second_id = ""
            if scenario == "second_worker":
                second_id = (await app.create_thread(defaults=defaults, coordinator_thread_id=lead_id)).thread_id

                async def observe_settled(project_id, operation, _second_id=second_id, _second_settled=second_settled):
                    await original_settled(project_id, operation)
                    if operation.receipt.thread_id == _second_id:
                        _second_settled.set()

                app._root_runs._on_settled = observe_settled
            else:
                app._root_runs._on_settled = original_settled
            state.update(
                scenario=scenario,
                lead_id=lead_id,
                worker_id=worker_id,
                second_id=second_id,
                lead_calls=0,
                finishing=finishing,
                release=release,
            )

            with fail_after(15):
                report = await controller(app).send_thread_message(
                    source_thread_id=worker_id, thread_id=lead_id, message="Tests passed; here is my report."
                )
                initial = await app.wait_root_operation(report["receipt"]["receipt_id"])
                assert initial.status is RootOperationStatus.completed
                before = (await app.get_thread(lead_id)).thread
                assert before.unread and before.completion is not None
                await app.acknowledge_threads_read(
                    ThreadReadAcknowledgement(
                        threads=(
                            ThreadReadReceipt(
                                thread_id=lead_id,
                                completion_version=before.completion.version,
                                read_state_version=before.read_state_version,
                            ),
                        )
                    )
                )
                first_receipt = await app._root_runs.submit_prompt(thread_id=worker_id, prompt="Finish work")
                assert (await app.wait_root_operation(first_receipt.receipt_id)).status is RootOperationStatus.completed
                await finishing.wait()
                target = await app._root_runs.active(lead_id) or await app._root_runs.latest(lead_id)
                assert target is not None and target.receipt.receipt_id != initial.receipt.receipt_id
                try:
                    if scenario == "steering":
                        delivery = await app._root_runs.steer(
                            receipt_id=target.receipt.receipt_id, message="What changed?"
                        )
                        assert delivery.accepted
                    elif scenario == "second_worker":
                        second_receipt = await app._root_runs.submit_prompt(
                            thread_id=second_id, prompt="Finish concurrently"
                        )
                        assert (
                            await app.wait_root_operation(second_receipt.receipt_id)
                        ).status is RootOperationStatus.completed
                        await second_settled.wait()
                finally:
                    release.set()
                settled = await app.wait_root_operation(target.receipt.receipt_id)

            assert settled.status is RootOperationStatus.completed
            assert settled.outcome is not None and settled.outcome.execution.output == output_expected
            assert state["lead_calls"] == {"steering": 4, "second_worker": 5, "interrupted_text": 4}.get(scenario, 3)
            after = (await app.get_thread(lead_id)).thread
            assert after.unread == (expected_text is not None)
            assert after.completion is not None
            assert after.completion.version == before.completion.version + int(expected_text is not None)
            terminal_notices = [notice for notice in notices if notice.receipt_id == settled.receipt.receipt_id]
            assert terminal_notices == [notice for notice in pushed if notice.receipt_id == settled.receipt.receipt_id]
            assert [notice.brief for notice in terminal_notices] == ([expected_text] if expected_text else [])
            history = await app.get_thread_transcript(thread_id=lead_id)
            parts = [part for entry in history.entries for part in entry.parts]
            assert [part.text for part in parts if part.kind == "assistant"] == [prior_reply] + (
                [expected_text] if expected_text else []
            )
            if scenario in {"quiet", "second_worker", "intermediate_text", "interrupted_text"}:
                quiet_id = "finish-both" if scenario == "second_worker" else "finish-first"
                assert [part.kind for part in parts if part.tool_call_id == quiet_id] == ["tool_call", "tool_result"]


async def test_restarted_worker_keeps_owner_and_rejects_configuration_move(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = coordinator_configuration(tmp_path)
    # Exercise successful recovery, not the shared test helper's one-second drain budget.
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    started, release, notified = Event(), Event(), Event()
    worker_id = ""
    calls = []
    notified_threads = []

    async def resolve(self, context, model_id):
        async def model(messages, info):
            calls.append(context.deps.thread_id)
            if context.deps.thread_id != worker_id:
                notified_threads.append(context.deps.thread_id)
                notified.set()
                yield "Checked the saved outcome."
            elif calls.count(worker_id) == 1:
                started.set()
                await release.wait()
                yield {
                    0: DeltaToolCall(
                        name="store",
                        tool_call_id="save-before-restart",
                        json_args='{"key":"result","value":"Saved work"}',
                    )
                }
            else:
                yield "Finished after restart."

        return FunctionModel(stream_function=model)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    async with (
        create_task_group() as group,
        open_harness_ui_app(settings, configuration_path=root, host_mode="webui", instrumentation=None) as app,
    ):
        lead = await create_coordinator(app, "project-main")
        other = await create_coordinator(app, "project-other")
        worker = await app.create_thread(
            defaults=NewThreadDefaults(project_id="project-main"), coordinator_thread_id=lead.thread_id
        )
        worker_id = worker.thread_id
        await app._root_runs.submit_prompt(thread_id=worker_id, prompt="Work across restart")
        with fail_after(15):
            await started.wait()
        with pytest.raises(StoreConflictError, match="cannot move"):
            await app.update_thread_configuration(
                thread_id=worker_id,
                mutation=ThreadConfigurationMutation.model_validate(
                    {"expected_version": worker.configuration.version, "patch": {"project_id": "project-other"}}
                ),
            )
        group.start_soon(release_during_shutdown, app, release)
    assert not notified_threads
    async with open_local_store(settings.storage) as store:
        batch = await store.restarts.get()
        assert batch is not None and batch.state == "ready", batch
        assert [item.thread_id for item in batch.items] == [worker_id]
    async with open_harness_ui_app(settings, configuration_path=root, host_mode="webui", instrumentation=None) as app:
        with fail_after(15):
            await notified.wait()
            target = await app._root_runs.active(lead.thread_id) or await app._root_runs.latest(lead.thread_id)
            assert target is not None
            assert (await app.wait_root_operation(target.receipt.receipt_id)).status is RootOperationStatus.completed
        assert notified_threads == [lead.thread_id]
        assert await app._root_runs.latest(other.thread_id) is None
        assert calls.count(worker_id) == 2


@pytest.mark.parametrize("delivery", ["accepted", "error"])
async def test_direct_human_work_notifies_owner_without_changing_admission(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, delivery: str
) -> None:
    from a13n_harness_ui.thread_capability import ThreadToolController

    from .test_app import _CompletedReconstructor

    root = coordinator_configuration(tmp_path)
    notices = []

    async def deliver(self, *, thread_id, prompt, lifecycle_notice, worker_settlement_id):
        assert lifecycle_notice is not None
        notices.append((thread_id, str(prompt)))
        if delivery == "error":
            raise RuntimeError("Notification unavailable")
        return {"ok": delivery != "rejected"}

    monkeypatch.setattr(ThreadToolController, "_run_or_steer", deliver)
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=root, host_mode="webui") as app:
        app._root_runs._executor._agents = _CompletedReconstructor()
        owner = await create_coordinator(app)
        await app.set_auto_followup(owner.thread_id, delivery != "paused")
        worker = await app.create_thread(coordinator_thread_id=owner.thread_id)
        assert notices == []  # Empty creation does not wake a Coordinator.
        observed = Event()
        original = app._root_runs._on_human_admitted
        assert original is not None

        async def observe(admission, operation):
            try:
                await original(admission, operation)
            finally:
                observed.set()

        app._root_runs._on_human_admitted = observe
        with fail_after(15):
            receipt = await app.submit_thread(thread_id=worker.thread_id, prompt="User's direct task")
            await observed.wait()
            assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.completed
        started = [notice for notice in notices if "directly started work" in notice[1]]
        assert len(started) == (0 if delivery == "paused" else 1)
        if started:
            assert started[0][0] == owner.thread_id
            assert worker.thread_id in started[0][1] and receipt.receipt_id in started[0][1]
            assert "do not recreate or redispatch" in started[0][1]
        transcript = await app.get_thread_transcript(thread_id=worker.thread_id)
        parts = [part for entry in transcript.entries for part in entry.parts if part.text == "User's direct task"]
        assert parts and all("thread_message" not in part.metadata.model_dump().get("harness_ui", {}) for part in parts)
        observed = Event()
        receipt = await app.submit_thread(thread_id=worker.thread_id, prompt="A follow-up")
        with fail_after(15):
            await observed.wait()
            await app.wait_root_operation(receipt.receipt_id)
        assert len([notice for notice in notices if "directly started work" in notice[1]]) == len(started)


@pytest.mark.parametrize("outcome", ["completed", "cancelled", "waiting-goal"])
async def test_busy_non_steering_coordinator_receives_one_consolidated_followup_after_completion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, outcome: str
) -> None:
    from a13n_harness_ui.surfaces import RootControlResult

    root = coordinator_configuration(tmp_path)
    lead_id = ""
    started, release, followup_done, workers_ready, release_workers, workers_settled = (Event() for _ in range(6))
    worker_starts = 0
    worker_settlements = 0
    seen_notices: list[str] = []

    async def resolve(self, context, model_id):
        async def model(messages, info):
            nonlocal worker_starts
            if context.deps.thread_id == lead_id:
                text = str(messages)
                if "Host notification:" in text:
                    seen_notices.append(text)
                    followup_done.set()
                    yield "Reconciled workers."
                    if outcome == "waiting-goal":
                        yield "\n[GOAL_COMPLETE]" if "<goal-check>" in text else ""
                else:
                    started.set()
                    await release.wait()
                    yield "Finished initial turn."
            else:
                worker_starts += 1
                if worker_starts == 2:
                    workers_ready.set()
                await release_workers.wait()
                yield "Worker done."

        return FunctionModel(stream_function=model)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    settings = _settings(tmp_path / "data").model_copy(update={"pricing_auto_update": False})
    async with open_harness_ui_app(settings, configuration_path=root, host_mode="webui", instrumentation=None) as app:
        lead = await create_coordinator(app, "project-main")
        lead_id = lead.thread_id
        first_worker = await app.create_thread(
            defaults=NewThreadDefaults(project_id="project-main"), coordinator_thread_id=lead_id
        )
        second_worker = await app.create_thread(
            defaults=NewThreadDefaults(project_id="project-main"), coordinator_thread_id=lead_id
        )

        async def reject_steer(*, receipt_id: str, message, **kwargs):
            return RootControlResult(receipt_id=receipt_id, accepted=False)

        monkeypatch.setattr(app._root_runs, "steer", reject_steer)
        lead_settled = Event()
        original_settled = app._root_runs._on_settled
        assert original_settled is not None

        async def observe_settled(project_id, operation):
            nonlocal worker_settlements
            await original_settled(project_id, operation)
            if operation.receipt.thread_id in {first_worker.thread_id, second_worker.thread_id}:
                worker_settlements += 1
                if worker_settlements == 2:
                    workers_settled.set()
            if operation.receipt.thread_id == lead_id and operation.receipt.receipt_id == initial.receipt_id:
                lead_settled.set()

        app._root_runs._on_settled = observe_settled
        with fail_after(15):
            initial = await app.submit_thread(
                thread_id=lead_id,
                prompt="Coordinate non-steering",
                mode="goal" if outcome == "waiting-goal" else "normal",
            )
            await started.wait()
            w1 = await app._root_runs.submit_prompt(thread_id=first_worker.thread_id, prompt="Task 1")
            w2 = await app._root_runs.submit_prompt(thread_id=second_worker.thread_id, prompt="Task 2")
            await workers_ready.wait()
            release_workers.set()
            await workers_settled.wait()
            assert (await app.wait_root_operation(w1.receipt_id)).status is RootOperationStatus.completed
            assert (await app.wait_root_operation(w2.receipt_id)).status is RootOperationStatus.completed
            pending = app._thread_tools._pending_followups
            buffer = pending[lead_id].buffers[initial.receipt_id]
            assert buffer.lifecycle_notice is not None
            assert "Multiple managed worker operations updated" in buffer.lifecycle_notice.text
            assert not buffer.messages
            assert list(pending) == [lead_id]
            assert list(pending[lead_id].buffers) == [initial.receipt_id]
            if outcome == "cancelled":
                await app.cancel_root_operation(initial.receipt_id)
                assert (await app.wait_root_operation(initial.receipt_id)).status is RootOperationStatus.cancelled
                await lead_settled.wait()
                assert lead_id not in pending
                assert await app._root_runs.active(lead_id) is None
                assert seen_notices == []
            else:
                release.set()
                parked = await app.wait_root_operation(initial.receipt_id)
                assert parked.status is RootOperationStatus.completed
                if outcome == "waiting-goal":
                    assert parked.goal.status == "waiting"
                    assert parked.goal.iteration == 0
                await followup_done.wait()
                followup = await app._root_runs.active(lead_id) or await app._root_runs.latest(lead_id)
                assert followup is not None
                finished = await app.wait_root_operation(followup.receipt.receipt_id)
                if outcome == "waiting-goal":
                    assert finished.goal.status == "verified" and finished.goal.iteration == 1
                assert len(seen_notices) == (2 if outcome == "waiting-goal" else 1)
                assert "Multiple managed worker operations updated" in seen_notices[0]


async def test_deferred_coordinator_notice_binds_exact_receipt_across_interleaved_turns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from a13n_harness_ui.surfaces import RootOperationView, RootRunReceipt
    from a13n_harness_ui.thread_capability import _LifecycleNotice

    from .test_app import _CompletedReconstructor

    root = coordinator_configuration(tmp_path)
    settings = _settings(tmp_path / "data").model_copy(update={"pricing_auto_update": False})
    async with open_harness_ui_app(settings, configuration_path=root, host_mode="webui", instrumentation=None) as app:
        app._root_runs._executor._agents = _CompletedReconstructor()
        lead = await create_coordinator(app, "project-main")
        worker = await app.create_thread(
            defaults=NewThreadDefaults(project_id="project-main"), coordinator_thread_id=lead.thread_id
        )

        # 1. Old cancelled receipt settling after a successor receipt took over must not clear the successor's notice.
        tools = app._thread_tools
        notice = _LifecycleNotice(text="Successor notice", consolidated_text="Consolidated successor notice")
        tools._buffer_followup(lead.thread_id, "receipt-new", (notice.content(),), notice)
        successor = tools._pending_followups[lead.thread_id].buffers["receipt-new"]
        stale_cancelled = RootOperationView(
            receipt=RootRunReceipt(
                receipt_id="receipt-old",
                thread_id=lead.thread_id,
                submitted_at=lead.created_at,
            ),
            status=RootOperationStatus.cancelled,
        )
        await tools._flush_pending_followups(stale_cancelled)
        assert tools._pending_followups[lead.thread_id].buffers == {"receipt-new": successor}
        assert successor.lifecycle_notice == notice
        tools._pending_followups.clear()

        # 2. A rejected steer returning after its target receipt already cancelled must not resurrect a notice.
        cancelled_run = await app.submit_thread(thread_id=lead.thread_id, prompt="Quick run")
        await app.wait_root_operation(cancelled_run.receipt_id)
        app._root_runs._operations[cancelled_run.receipt_id].status = RootOperationStatus.cancelled

        async def previous_active(thread_id: str):
            assert thread_id == lead.thread_id
            return await app.get_root_operation(cancelled_run.receipt_id)

        monkeypatch.setattr(app._root_runs, "active", previous_active)
        worker_done = RootOperationView(
            receipt=RootRunReceipt(
                receipt_id="receipt-worker",
                thread_id=worker.thread_id,
                submitted_at=worker.created_at,
            ),
            status=RootOperationStatus.completed,
        )
        await app._thread_tools.notify_coordinator("project-main", worker_done)
        assert lead.thread_id not in tools._pending_followups
