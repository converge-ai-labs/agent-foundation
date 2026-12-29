"""Durable successful results, independent of receipts and browser observation."""

from contextlib import asynccontextmanager

import pytest
from a13n_harness_ui.app import open_harness_ui_app
from a13n_harness_ui.composition import AgentReconstructor
from a13n_harness_ui.errors import StoreConflictError
from a13n_harness_ui.goal import GoalCapability
from a13n_harness_ui.model_runtime import HarnessUiModelResolver
from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
from a13n_harness_ui.storage import ObjectKind, ObjectRef
from a13n_harness_ui.storage.contracts import ThreadReadModel
from a13n_harness_ui.surfaces import RootOperationStatus, ThreadMetadataMutation, ThreadMetadataPatch
from a13n_harness_ui.thread_files import ComposerInput
from anyio import Event, fail_after, sleep_forever
from pydantic_ai.exceptions import UnexpectedModelBehavior
from pydantic_ai.models.function import DeltaToolCall, FunctionModel

from .test_app import _reconstructed, _write_configuration

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("migrated_databases")]


async def test_success_survives_later_failure_cancellation_and_app_restart(tmp_path, monkeypatch):
    configuration = _write_configuration(tmp_path)
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    mode = "success"
    started = Event()

    async def stream(messages, info):
        if mode == "fail":
            yield "Partial output"
            raise UnexpectedModelBehavior("Expected test failure")
        if mode == "wait":
            started.set()
            await sleep_forever()
        yield "A saved result."

    def reconstruct(self, composition, *, root_capabilities=(), **kwargs):
        return _reconstructed(stream, root_capabilities)

    monkeypatch.setattr(AgentReconstructor, "reconstruct", reconstruct)
    async with open_harness_ui_app(settings, configuration_path=configuration) as app:
        thread = await app.create_thread()
        assert thread.completion is None
        for version in (1, 2):
            receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="Complete")
            outcome = await app.wait_root_operation(receipt.receipt_id, timeout_seconds=10)
            assert outcome.status is RootOperationStatus.completed
            detail = await app.get_thread(thread.thread_id)
            marker = detail.thread.completion
            assert marker is not None and marker.version == version
            assert marker.run_id == outcome.run_id
            assert marker.continuation_id == detail.continuation_id
            saved = await app.get_thread_transcript(thread_id=thread.thread_id)
            assert saved.completion_version == version
        mode = "fail"
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="Fail")
        assert (
            await app.wait_root_operation(receipt.receipt_id, timeout_seconds=10)
        ).status is RootOperationStatus.failed
        assert (await app.get_thread(thread.thread_id)).thread.completion == marker
        mode = "wait"
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="Wait")
        with fail_after(10):
            await started.wait()
        # A request checkpoint selects a different history but retains the last success.
        during = await app.get_thread_transcript(thread_id=thread.thread_id)
        assert during.completion_version == 2
        assert during.continuation_id != marker.continuation_id
        await app.cancel_root_operation(receipt.receipt_id)
        await app.wait_root_operation(receipt.receipt_id, timeout_seconds=10)
        detail = await app.get_thread(thread.thread_id)
        assert detail.thread.completion == marker
        await app.update_thread_metadata(
            thread_id=thread.thread_id,
            mutation=ThreadMetadataMutation(
                expected_version=detail.thread.metadata_version, patch=ThreadMetadataPatch(archived=True)
            ),
        )
    async with open_harness_ui_app(settings, configuration_path=configuration) as app:
        page = await app.lookup_threads(thread_ids=(thread.thread_id, thread.thread_id, "missing"))
        assert page.total == 1 and page.next_cursor is None
        assert page.threads[0].completion == marker
        assert page.threads[0].archived
        saved = await app.get_thread_transcript(thread_id=thread.thread_id)
        assert saved.completion_version == 2


async def test_selection_conflict_does_not_publish_completion_and_history_uses_its_snapshot(tmp_path, monkeypatch):
    configuration = _write_configuration(tmp_path)
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    async with open_harness_ui_app(settings, configuration_path=configuration) as app:
        thread = await app.create_thread()
        ref = ObjectRef(object_kind=ObjectKind.continuation, object_schema_version="1", logical_digest="a" * 64)
        reader = app._store.display_reader
        original = reader.selected

        @asynccontextmanager
        async def selected(thread_id, source):
            async with original(thread_id, source) as selection:
                # A new completion is published after history pinned the initial snapshot.
                await app._store.threads.select_continuation(
                    thread_id=thread_id,
                    expected=None,
                    replacement=ref,
                    read_model=ThreadReadModel(),
                    completed_run_id="run-test",
                )
                yield selection

        monkeypatch.setattr(reader, "selected", selected)
        saved = await app.get_thread_transcript(thread_id=thread.thread_id)
        assert saved.completion_version == 0
        assert saved.continuation_id.startswith("initial:")
        stored = await app._store.threads.get(thread.thread_id)
        assert stored.completion.version == 1
        with pytest.raises(StoreConflictError):
            await app._store.threads.select_continuation(
                thread_id=thread.thread_id,
                expected=None,
                replacement=ref,
                read_model=ThreadReadModel(),
                completed_run_id="run-other",
            )
        # An idempotent repeat of the same successful Run does not produce a second result.
        repeated = await app._store.threads.select_continuation(
            thread_id=thread.thread_id,
            expected=ref,
            replacement=ref,
            read_model=ThreadReadModel(),
            completed_run_id="run-test",
        )
        assert repeated.completion == stored.completion


@pytest.mark.parametrize("preparation", [False, True])
async def test_latest_failure_survives_restart_without_receipts(tmp_path, monkeypatch, preparation):
    from a13n_harness_ui.errors import RunCoordinationError, ThreadError

    configuration = _write_configuration(tmp_path)
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)

    async def stream(messages, info):
        yield "Partial output"
        raise UnexpectedModelBehavior("Expected test failure")

    def reconstruct(self, composition, *, root_capabilities=(), **kwargs):
        if preparation:
            raise ThreadError("Preparation failed", code="test_preparation_failed")
        return _reconstructed(stream, root_capabilities)

    monkeypatch.setattr(AgentReconstructor, "reconstruct", reconstruct)
    async with open_harness_ui_app(settings, configuration_path=configuration) as app:
        thread = await app.create_thread()
        receipt = await app.submit_thread(
            thread_id=thread.thread_id, prompt=ComposerInput(("Fail",)), input_surface="webui", ingress="owner_browser"
        )
        operation = await app.wait_root_operation(receipt.receipt_id, timeout_seconds=10)
        assert operation.status is RootOperationStatus.failed
        detail = await app.get_thread(thread.thread_id, pending_prompt_scope="owner")
        saved = detail.thread.last_execution
        assert saved.status == "failed"
        assert saved.execution_id == receipt.receipt_id
        assert saved.completed_at is not None
        assert saved.error_message
        assert saved.run_id == operation.run_id
        if preparation:
            assert saved.run_id is None
            assert detail.continuation_id is None
            assert detail.pending_prompt is not None and detail.pending_prompt.can_retry
            assert detail.pending_prompt.parts == ("Fail",)
        else:
            assert detail.pending_prompt is None
        # Rejected input does not overwrite the last admitted execution.
        with pytest.raises(RunCoordinationError, match="must not be blank"):
            await app.submit_thread(thread_id=thread.thread_id, prompt="  ")
        assert (await app.get_thread(thread.thread_id)).thread.last_execution == saved
    async with open_harness_ui_app(settings, configuration_path=configuration) as app:
        detail = await app.get_thread(thread.thread_id, pending_prompt_scope="owner")
        assert detail.thread.last_execution == saved
        assert detail.thread.root_activity.state == "inactive"
        assert await app.active_root_operation(thread.thread_id) is None
        assert (await app.lookup_threads(thread_ids=(thread.thread_id,))).threads[0].last_execution == saved


@pytest.mark.parametrize("before_checkpoint", [False, True])
async def test_foreign_active_execution_is_unknown_without_rewriting_shared_state(
    tmp_path, monkeypatch, before_checkpoint
):
    configuration = _write_configuration(tmp_path)
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    started = Event()

    requests = 0

    async def stream(messages, info):
        nonlocal requests
        requests += 1
        started.set()
        await sleep_forever()
        yield "unreachable"

    monkeypatch.setattr(
        AgentReconstructor,
        "reconstruct",
        lambda self, composition, root_capabilities=(), **kwargs: _reconstructed(stream, root_capabilities),
    )
    if before_checkpoint:
        original_publish = GoalCapability._publish

        async def before_graph(self, ctx):
            if not started.is_set():
                started.set()
                await sleep_forever()
            await original_publish(self, ctx)

        monkeypatch.setattr(GoalCapability, "_publish", before_graph)

    async with open_harness_ui_app(settings, configuration_path=configuration) as owner:
        thread = await owner.create_thread()
        receipt = await owner.submit_thread(
            thread_id=thread.thread_id,
            prompt=ComposerInput(("Wait",)),
            mode="goal" if before_checkpoint else "normal",
            input_surface="webui",
            ingress="owner_browser",
        )
        with fail_after(10):
            await started.wait()
        assert (await owner.get_thread(thread.thread_id)).thread.last_execution.status == "running"
        async with open_harness_ui_app(settings, configuration_path=configuration) as observer:
            detail = await observer.get_thread(thread.thread_id, pending_prompt_scope="owner")
            if before_checkpoint:
                assert detail.pending_prompt is not None and detail.pending_prompt.parts == ("Wait",)
                assert not detail.pending_prompt.can_retry
                assert await observer.active_root_operation(thread.thread_id) is None
                assert requests == 0
            else:
                assert detail.pending_prompt is None and requests == 1
            assert detail.thread.last_execution.status == "unknown"
            assert detail.thread.last_execution.completed_at is None
            assert detail.thread.root_activity.available_actions == ()
            assert (await observer._store.threads.get(thread.thread_id)).last_execution.status == "running"
        await owner.cancel_root_operation(receipt.receipt_id)
        await owner.wait_root_operation(receipt.receipt_id, timeout_seconds=10)
        assert (await owner.get_thread(thread.thread_id)).thread.last_execution.status == "cancelled"
    async with open_harness_ui_app(settings, configuration_path=configuration) as app:
        detail = await app.get_thread(thread.thread_id, pending_prompt_scope="owner")
        assert detail.thread.last_execution.status == "cancelled"
        if before_checkpoint:
            assert detail.pending_prompt is not None and detail.pending_prompt.can_retry
            row = await app._store.threads.get_pending_prompt(thread.thread_id)
            assert row is not None and row.payload.mode == "goal"
            stored = await app._threads.get(thread.thread_id)
            assert stored.continuation is not None
            selected = await app._store.read_continuation(thread.thread_id, stored.continuation)
            assert not selected.harness_state.message_history
            display = await app.get_thread_transcript(thread_id=thread.thread_id)
            assert not display.turns
            await app.clear_thread_context(thread_id=thread.thread_id, expected_continuation_id=detail.continuation_id)
            assert await app._store.threads.get_pending_prompt(thread.thread_id) is None


@pytest.mark.parametrize("surface", ["detail", "sidebar"])
async def test_thread_read_crossing_quiet_settlement_reports_completed(tmp_path, monkeypatch, surface):
    configuration = _write_configuration(tmp_path)
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    started, finish = Event(), Event()

    async def model(messages, info):
        started.set()
        await finish.wait()
        yield {0: DeltaToolCall(name="finish_silently", json_args="{}", tool_call_id="quiet")}

    async def resolve(self, context, model_id):
        return FunctionModel(stream_function=model)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    async with open_harness_ui_app(settings, configuration_path=configuration) as app:
        thread_id = (await app.create_thread()).thread_id
        receipt = await app.submit_thread(thread_id=thread_id, prompt="Finish quietly")
        with fail_after(10):
            await started.wait()

        async def settle_before_activity(ids):
            # The read already captured the running SQLite row. Complete this
            # execution before it samples in-memory activity.
            finish.set()
            operation = await app.wait_root_operation(receipt.receipt_id, timeout_seconds=10)
            assert operation.status is RootOperationStatus.completed
            assert operation.outcome is not None and operation.outcome.execution.output is None
            return await app._root_runs.activities(ids)

        async def single_activity(thread_id):
            return (await settle_before_activity((thread_id,)))[thread_id]

        detail = None
        if surface == "detail":
            monkeypatch.setattr(app._projections, "_root_activity", single_activity)
            detail = await app.get_thread(thread_id)
            summary = detail.thread
        else:
            monkeypatch.setattr(app._projections, "_root_activities", settle_before_activity)
            (row,) = await app.lookup_thread_activity(thread_ids=(thread_id,))
            summary = row.thread

        assert summary.root_activity.state == "inactive"
        assert summary.last_execution is not None
        assert summary.last_execution.execution_id == receipt.receipt_id
        assert summary.last_execution.status == "completed"
        assert summary.completion is None
        if detail is not None:
            assert detail.continuation_id is not None
            assert detail.continuation_id == (await app.get_thread(thread_id)).continuation_id


async def test_abandoned_attempt_is_unknown_and_late_terminal_cannot_replace_new_attempt(tmp_path):
    from datetime import UTC, datetime

    from a13n_harness_ui.storage.contracts import ThreadExecution

    configuration = _write_configuration(tmp_path)
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    async with open_harness_ui_app(settings, configuration_path=configuration) as app:
        thread = await app.create_thread()
        old = ThreadExecution(execution_id="receipt-old", status="preparing", submitted_at=datetime.now(UTC))
        assert await app._store.threads.save_execution(thread.thread_id, old)
    async with open_harness_ui_app(settings, configuration_path=configuration) as app:
        assert (await app.get_thread(thread.thread_id)).thread.last_execution.status == "unknown"
        new = old.model_copy(update={"execution_id": "receipt-new"})
        assert await app._store.threads.save_execution(thread.thread_id, new)
        late = old.model_copy(update={"status": "failed", "completed_at": datetime.now(UTC)})
        assert not await app._store.threads.save_execution(thread.thread_id, late)
        assert (await app._store.threads.get(thread.thread_id)).last_execution == new


async def test_retained_run_settles_even_after_another_admission_advances_the_thread(tmp_path):
    from datetime import UTC, datetime

    from a13n_harness_ui.storage.contracts import ThreadExecution, ThreadRunOutput

    configuration = _write_configuration(tmp_path)
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    async with open_harness_ui_app(settings, configuration_path=configuration) as app:
        thread = await app.create_thread()
        store = app._store.threads
        now = datetime.now(UTC)
        old = ThreadExecution(execution_id="receipt-old", status="preparing", submitted_at=now)
        assert await store.save_execution(thread.thread_id, old, retained=True)
        running = old.model_copy(update={"status": "running", "run_id": "run-old", "started_at": now})
        assert await store.save_execution(thread.thread_id, running, retained=True)
        new = old.model_copy(update={"execution_id": "receipt-new"})
        assert await store.save_execution(thread.thread_id, new)
        completed = running.model_copy(update={"status": "completed", "completed_at": now})
        output = ThreadRunOutput(output="first result")
        assert await store.save_execution(thread.thread_id, completed, retained=True, output=output)
        retained = await store.retained_run("run-old")
        assert retained is not None
        assert retained.execution == completed
        assert retained.output == output
        assert (await store.get(thread.thread_id)).last_execution == new


@pytest.mark.parametrize("typed", [True, False])
async def test_root_preparation_preserves_safe_harness_errors_only(tmp_path, monkeypatch, typed):
    from a13n_harness.errors import RunError
    from a13n_harness_ui import root_run

    configuration = _write_configuration(tmp_path)
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    safe_error = RunError(
        "MCP environment variable TEST_TOKEN is unavailable.",
        code="runtime_credential_missing",
        details={"environment_variable": "TEST_TOKEN"},
        retry_hint="dependency_change",
    )
    reports = []

    def reconstruct(self, composition, **kwargs):
        raise safe_error if typed else RuntimeError("private credential payload")

    def report(error, **kwargs):
        reports.append(error)
        return "Diagnostic report: test-report.json"

    monkeypatch.setattr(AgentReconstructor, "reconstruct", reconstruct)
    monkeypatch.setattr(root_run, "exception_feedback", report)
    async with open_harness_ui_app(settings, configuration_path=configuration) as app:
        thread = await app.create_thread()
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="Fail during preparation")
        operation = await app.wait_root_operation(receipt.receipt_id, timeout_seconds=10)
        assert operation.status is RootOperationStatus.failed
        if typed:
            assert operation.failure.code == safe_error.code
            assert operation.failure.message == f"{safe_error}\nDiagnostic report: test-report.json"
            assert operation.failure.details == safe_error.details
            assert operation.failure.retry_hint == "dependency_change"
            assert reports == [safe_error]
        else:
            assert operation.failure.code == "root_operation_failed"
            assert "Unexpected RuntimeError" in operation.failure.message
            assert "private credential payload" not in operation.failure.message
            assert len(reports) == 1
        saved = (await app.get_thread(thread.thread_id)).thread.last_execution
        assert saved.error_message == operation.failure.message


async def test_root_operation_settlement_emits_focused_lifecycle_event_after_durable_selection(tmp_path, monkeypatch):
    configuration = _write_configuration(tmp_path)
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)

    async def stream(messages, info):
        yield "Settled reply."

    def reconstruct(self, composition, *, root_capabilities=(), **kwargs):
        return _reconstructed(stream, root_capabilities)

    monkeypatch.setattr(AgentReconstructor, "reconstruct", reconstruct)
    async with open_harness_ui_app(settings, configuration_path=configuration) as app:
        thread = await app.create_thread()
        async with app.live_events(root_thread_id=thread.thread_id) as subscription:
            receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="Complete")
            settled_payload = None
            with fail_after(10):
                while settled_payload is None:
                    event = await subscription.__anext__()
                    if (
                        event.event_type == "CUSTOM"
                        and isinstance(event.payload, dict)
                        and event.payload.get("name") == "a13n.harness_ui.root_settled"
                    ):
                        settled_payload = event.payload.get("value")
                        # Durable Thread state and inactive root_activity must already be
                        # settled when a focused-only viewer receives root_settled.
                        detail = await app.get_thread(thread.thread_id)
                        assert detail.thread.root_activity.state == "inactive"
                        assert detail.thread.last_execution is not None
                        assert detail.thread.last_execution.execution_id == receipt.receipt_id
                        assert detail.thread.last_execution.status == "completed"
                        assert detail.continuation_id is not None
            assert isinstance(settled_payload, dict)
            assert settled_payload["receipt_id"] == receipt.receipt_id
            assert settled_payload["status"] == "completed"


async def test_nonhuman_run_supersedes_retry_without_overwriting_pending_prompt(tmp_path, monkeypatch):
    from datetime import UTC, datetime

    from a13n_harness_ui.pending_prompt import PendingPrompt, SubmittedPrompt
    from a13n_harness_ui.storage.contracts import ThreadExecution

    configuration = _write_configuration(tmp_path)
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)

    async def stream(messages, info):
        yield "Background work finished."

    monkeypatch.setattr(
        AgentReconstructor,
        "reconstruct",
        lambda self, composition, root_capabilities=(), **kwargs: _reconstructed(stream, root_capabilities),
    )
    async with open_harness_ui_app(settings, configuration_path=configuration) as app:
        thread_id = (await app.create_thread()).thread_id
        prompt = SubmittedPrompt.capture(
            ComposerInput(("Uncommitted human prompt",)),
            mode="normal",
            skill_references=(),
            author_scope="owner",
            had_app_context=False,
        )
        execution = ThreadExecution(execution_id="receipt-pending", status="failed", submitted_at=datetime.now(UTC))
        for flag in ("had_app_context", "had_deferred_decisions"):
            await app._store.threads.admit_pending_prompt(
                thread_id, execution, prompt.model_copy(update={flag: True}), context_id=None
            )
            detail = await app.get_thread(thread_id, pending_prompt_scope="owner")
            assert detail.pending_prompt is not None and not detail.pending_prompt.can_retry
        await app._store.threads.admit_pending_prompt(thread_id, execution, prompt, context_id=None)
        detail = await app.get_thread(thread_id, pending_prompt_scope="owner")
        assert detail.pending_prompt is not None and detail.pending_prompt.can_retry

        wake = await app._root_runs.submit_prompt(thread_id=thread_id, prompt="Background input")
        assert (await app.wait_root_operation(wake.receipt_id)).status is RootOperationStatus.completed
        detail = await app.get_thread(thread_id, pending_prompt_scope="owner")
        assert detail.pending_prompt is not None and detail.pending_prompt.execution_id == execution.execution_id
        assert detail.pending_prompt.parts == prompt.parts and not detail.pending_prompt.can_retry
        assert detail.continuation_id is not None
        assert await app._store.threads.get_pending_prompt(thread_id) == PendingPrompt(
            execution.execution_id, None, prompt
        )


async def test_transient_first_checkpoint_failure_retains_input_without_replaying_it(tmp_path, monkeypatch):
    from pydantic_ai.messages import ModelMessagesTypeAdapter

    from .test_sharing_webui import shared_server

    original = "An authored prompt must appear exactly once"
    model_counts = []

    async def stream(messages, info):
        model_counts.append(ModelMessagesTypeAdapter.dump_json(messages).count(original.encode()))
        yield "Continued"

    monkeypatch.setattr(
        AgentReconstructor,
        "reconstruct",
        lambda self, composition, root_capabilities=(), **kwargs: _reconstructed(stream, root_capabilities),
    )
    async with shared_server(tmp_path) as (_, app, client):
        thread_id = (await app.create_thread()).thread_id
        path = f"/api/threads/{thread_id}"
        headers = {"Authorization": "Bearer " + "owner-test-key"}
        publish = app._store.objects.publish_model
        failed_first = False

        async def fail_once(**kwargs):
            nonlocal failed_first
            if not failed_first and kwargs["object_kind"] == ObjectKind.continuation:
                failed_first = True
                raise OSError("Transient checkpoint write failure")
            return await publish(**kwargs)

        monkeypatch.setattr(app._store.objects, "publish_model", fail_once)
        response = await client.post(f"{path}/submit", headers=headers, json={"parts": [original]})
        assert response.status_code == 200, response.text
        receipt = response.json()["receipt_id"]
        failed = await app.wait_root_operation(receipt)
        assert failed_first and model_counts == []
        assert failed.status is RootOperationStatus.failed
        assert failed.outcome.continuation.status == "selected"
        assert failed.outcome.execution.failure.code == "checkpoint_save_failed"
        display = await app.get_thread_transcript(thread_id=thread_id)
        assert [turn.preview for turn in display.turns] == [original]
        detail = (await client.get(path, headers=headers)).json()
        assert "pending_prompt" not in detail

        retry = await client.post(f"{path}/submit", headers=headers, json={"retry_of": receipt})
        assert retry.status_code == 409, retry.text
        continuation = await client.post(
            f"{path}/submit", headers=headers, json={"parts": ["Continue completing the previous task."]}
        )
        assert continuation.status_code == 200, continuation.text
        assert (
            await app.wait_root_operation(continuation.json()["receipt_id"])
        ).status is RootOperationStatus.completed
        assert model_counts == [1]


async def test_native_prompt_recovery_ignores_reused_source_id_in_previous_run(tmp_path, monkeypatch):
    from a13n_harness.capabilities.input import InputCapability

    from .test_sharing_webui import shared_server

    original_wrap = InputCapability.wrap_run
    model_calls = 0
    fail_before_request = False

    async def stream(messages, info):
        nonlocal model_calls
        model_calls += 1
        yield "Completed"

    async def wrap_run(self, ctx, *, handler):
        async def fail():
            raise RuntimeError("Native run stopped after live input observation")

        return await original_wrap(self, ctx, handler=fail if fail_before_request else handler)

    monkeypatch.setattr(InputCapability, "wrap_run", wrap_run)
    monkeypatch.setattr(
        AgentReconstructor,
        "reconstruct",
        lambda self, composition, root_capabilities=(), **kwargs: _reconstructed(stream, root_capabilities),
    )
    async with shared_server(tmp_path) as (_, app, client):
        thread_id = (await app.create_thread()).thread_id
        path = f"/api/threads/{thread_id}"
        headers = {"Authorization": "Bearer owner-test-key"}
        source_id = "input-" + "a" * 32
        first = "Previously committed prompt"
        second = "Current prompt awaiting recovery"

        async def submit(text):
            response = await client.post(
                f"{path}/submit", headers=headers, json={"parts": [text], "source_id": source_id}
            )
            assert response.status_code == 200, response.text
            return await app.wait_root_operation(response.json()["receipt_id"])

        assert (await submit(first)).status is RootOperationStatus.completed
        committed = (await app.get_thread(thread_id)).continuation_id
        fail_before_request = True
        assert (await submit(second)).status is RootOperationStatus.failed

        assert model_calls == 1
        selected = (await app.get_thread(thread_id)).continuation_id
        assert selected is not None and selected != committed
        transcript = await app.get_thread_transcript(thread_id=thread_id)
        assert [turn.preview for turn in transcript.turns] == [first]
        response = await client.get(path, headers=headers)
        assert response.status_code == 200, response.text
        pending = response.json()["pending_prompt"]
        assert pending["parts"] == [second] and pending["can_retry"]
