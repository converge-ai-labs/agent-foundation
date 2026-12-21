"""Durable successful results, independent of receipts and browser observation."""

from contextlib import asynccontextmanager

import pytest
from a13n_harness_ui.app import open_harness_ui_app
from a13n_harness_ui.composition import AgentReconstructor
from a13n_harness_ui.errors import StoreConflictError
from a13n_harness_ui.model_runtime import HarnessUiModelResolver
from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
from a13n_harness_ui.storage import ObjectKind, ObjectRef
from a13n_harness_ui.storage.contracts import ThreadReadModel
from a13n_harness_ui.surfaces import RootOperationStatus, ThreadMetadataMutation, ThreadMetadataPatch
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
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="Fail")
        operation = await app.wait_root_operation(receipt.receipt_id, timeout_seconds=10)
        assert operation.status is RootOperationStatus.failed
        detail = await app.get_thread(thread.thread_id)
        saved = detail.thread.last_execution
        assert saved.status == "failed"
        assert saved.execution_id == receipt.receipt_id
        assert saved.completed_at is not None
        assert saved.error_message
        assert saved.run_id == operation.run_id
        if preparation:
            assert saved.run_id is None
            assert detail.continuation_id is None
        # Rejected input does not overwrite the last admitted execution.
        with pytest.raises(RunCoordinationError, match="must not be blank"):
            await app.submit_thread(thread_id=thread.thread_id, prompt="  ")
        assert (await app.get_thread(thread.thread_id)).thread.last_execution == saved
    async with open_harness_ui_app(settings, configuration_path=configuration) as app:
        detail = await app.get_thread(thread.thread_id)
        assert detail.thread.last_execution == saved
        assert detail.thread.root_activity.state == "inactive"
        assert await app.active_root_operation(thread.thread_id) is None
        assert (await app.lookup_threads(thread_ids=(thread.thread_id,))).threads[0].last_execution == saved


async def test_foreign_active_execution_is_unknown_without_rewriting_shared_state(tmp_path, monkeypatch):
    configuration = _write_configuration(tmp_path)
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    started = Event()

    async def stream(messages, info):
        started.set()
        await sleep_forever()
        yield "unreachable"

    monkeypatch.setattr(
        AgentReconstructor,
        "reconstruct",
        lambda self, composition, root_capabilities=(), **kwargs: _reconstructed(stream, root_capabilities),
    )
    async with open_harness_ui_app(settings, configuration_path=configuration) as owner:
        thread = await owner.create_thread()
        receipt = await owner.submit_thread(thread_id=thread.thread_id, prompt="Wait")
        with fail_after(10):
            await started.wait()
        assert (await owner.get_thread(thread.thread_id)).thread.last_execution.status == "running"
        async with open_harness_ui_app(settings, configuration_path=configuration) as observer:
            detail = await observer.get_thread(thread.thread_id)
            assert detail.thread.last_execution.status == "unknown"
            assert detail.thread.last_execution.completed_at is None
            assert detail.thread.root_activity.available_actions == ()
            assert (await observer._store.threads.get(thread.thread_id)).last_execution.status == "running"
        await owner.cancel_root_operation(receipt.receipt_id)
        await owner.wait_root_operation(receipt.receipt_id, timeout_seconds=10)
        assert (await owner.get_thread(thread.thread_id)).thread.last_execution.status == "cancelled"
    async with open_harness_ui_app(settings, configuration_path=configuration) as app:
        assert (await app.get_thread(thread.thread_id)).thread.last_execution.status == "cancelled"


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
