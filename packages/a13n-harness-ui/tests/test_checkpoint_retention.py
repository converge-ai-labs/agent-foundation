"""Run-local replacement retains final history and coordinates selected readers."""

from __future__ import annotations

import gc
import weakref
from contextvars import ContextVar
from importlib import import_module

import pytest
from a13n_harness import HarnessState
from a13n_harness_ui.app import open_harness_ui_app
from a13n_harness_ui.errors import StoreConflictError, ThreadError
from a13n_harness_ui.model_runtime import HarnessUiModelResolver
from a13n_harness_ui.storage import open_local_store
from a13n_harness_ui.storage.checkpoint_lock import checkpoint_lock
from a13n_harness_ui.storage.continuations import read_continuation
from a13n_harness_ui.storage.database import transaction
from a13n_harness_ui.storage.models import ThreadRecord
from a13n_harness_ui.storage.objects import ObjectKind
from a13n_harness_ui.surfaces import BranchRequest, RootOperationStatus
from anyio import CancelScope, Event, create_task_group, fail_after, sleep, wait_all_tasks_blocked
from pydantic_ai.models.function import FunctionModel

from .test_app import _settings, _write_configuration

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("migrated_databases")]


@pytest.mark.parametrize("ending", ["completed", "failed", "cancelled"])
async def test_each_run_retains_only_its_last_checkpoint_and_preserves_previous_runs(tmp_path, monkeypatch, ending):
    started, release = Event(), Event()
    calls = 0

    async def model(messages, info):
        nonlocal calls
        calls += 1
        if calls == 2:
            started.set()
            await release.wait()
            if ending == "failed":
                raise RuntimeError("Model failed after saving input")
        yield f"Answer {calls}"

    async def resolve(self, context, model_id):
        return FunctionModel(stream_function=model)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    settings = _settings(tmp_path / "state")
    async with open_harness_ui_app(settings, configuration_path=_write_configuration(tmp_path)) as app:
        thread = await app.create_thread()
        first = await app.submit_thread(thread_id=thread.thread_id, prompt="First")
        assert (await app.wait_root_operation(first.receipt_id)).status is RootOperationStatus.completed
        before = await app._store.threads.get(thread.thread_id)
        assert before is not None and before.continuation is not None
        frozen = await read_continuation(app._store.objects, before.continuation, include_display=True)
        second = await app.submit_thread(thread_id=thread.thread_id, prompt="Second")
        with fail_after(10):
            await started.wait()
        during = await app._store.threads.get(thread.thread_id)
        assert during is not None and during.continuation != before.continuation
        assert {ref for ref in await app._store.objects.references() if ref.object_kind == ObjectKind.continuation} == {
            before.continuation,
            during.continuation,
        }
        if ending == "cancelled":
            assert (await app.cancel_root_operation(second.receipt_id)).accepted
        else:
            release.set()
        assert (await app.wait_root_operation(second.receipt_id)).status.value == ending
        after = await app._store.threads.get(thread.thread_id)
        assert after is not None and after.continuation is not None
        assert {ref for ref in await app._store.objects.references() if ref.object_kind == ObjectKind.continuation} == {
            before.continuation,
            after.continuation,
        }
        assert await read_continuation(app._store.objects, before.continuation, include_display=True) == frozen
        saved = await read_continuation(app._store.objects, after.continuation, include_display=True)
        refs = await app._store.objects.references()
        assert sum(ref.object_kind is ObjectKind.continuation_state for ref in refs) == 2
        assert sum(ref.object_kind is ObjectKind.continuation_display for ref in refs) == 2
        if ending != "completed":
            assert after.completion == before.completion
        if ending in {"cancelled", "failed"}:
            points = await app.branch_points(thread.thread_id)
            earlier, stopped = (await app.get_thread_transcript(thread_id=thread.thread_id)).turns
            assert points.points[earlier.turn_id].edit and points.points[earlier.turn_id].branch
            assert points.points[stopped.turn_id].branch
            copied = await app.branch_thread(
                thread.thread_id,
                BranchRequest(turn_key=stopped.turn_id, side="after", expected_continuation_id=points.source),
            )
            assert copied.thread_id != thread.thread_id
        async with open_local_store(settings.storage) as other:
            with pytest.raises(StoreConflictError) as stale:
                await other.read_continuation(thread.thread_id, during.continuation)
            assert stale.value.code == "thread_continuation_conflict"
            assert await other.read_continuation(thread.thread_id, after.continuation, include_display=True) == saved


async def test_selected_reader_in_another_store_waits_for_replacement_lock(tmp_path, monkeypatch):
    async def model(messages, info):
        yield "Saved"

    async def resolve(self, context, model_id):
        return FunctionModel(stream_function=model)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    settings = _settings(tmp_path / "state")
    async with open_harness_ui_app(settings, configuration_path=_write_configuration(tmp_path)) as app:
        thread = await app.create_thread()
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="First")
        await app.wait_root_operation(receipt.receipt_id)
        head = await app._store.threads.get(thread.thread_id)
        assert head is not None and head.continuation is not None
        done = Event()
        async with open_local_store(settings.storage) as other:

            async def read():
                await other.read_continuation(thread.thread_id, head.continuation)
                done.set()

            async with create_task_group() as group:
                async with checkpoint_lock(settings.storage.data_root, thread.thread_id):
                    group.start_soon(read)
                    await wait_all_tasks_blocked()
                    assert not done.is_set()
                with fail_after(5):
                    await done.wait()


@pytest.mark.parametrize("reader", ["selected", "metadata", "fork", "branch"])
async def test_reader_reports_selection_conflict_on_cross_app_replacement(tmp_path, monkeypatch, reader):
    async def model(messages, info):
        yield "Saved"

    async def resolve(self, context, model_id):
        return FunctionModel(stream_function=model)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    settings = _settings(tmp_path / "state")
    async with open_harness_ui_app(settings, configuration_path=_write_configuration(tmp_path)) as app:
        thread_id = (await app.create_thread()).thread_id
        receipt = await app.submit_thread(thread_id=thread_id, prompt="First")
        await app.wait_root_operation(receipt.receipt_id)
        head = await app._store.threads.get(thread_id)
        assert head is not None and head.continuation is not None

        async def reclaim(objects, reference):
            # Simulate a selected-row change and file reclamation by an independent process.
            async with transaction(app._store.database.sessions) as session:
                row = await session.get(ThreadRecord, thread_id)
                row.continuation_digest = row.continuation_schema_version = None
            assert await objects.remove(reference)

        async def replaced(objects, reference, **kwargs):
            await reclaim(objects, reference)
            return await read_continuation(objects, reference, **kwargs)

        if reader == "metadata":
            read_model = app._store.objects.read_model

            async def replaced_manifest(reference, model):
                await reclaim(app._store.objects, reference)
                return await read_model(reference, model)

            monkeypatch.setattr(app._store.objects, "read_model", replaced_manifest)
            with pytest.raises(StoreConflictError) as raised:
                await app._store.read_continuation_metadata(thread_id, head.continuation)
            assert raised.value.code == "thread_continuation_conflict"
        elif reader == "selected":
            module = import_module("a13n_harness_ui.storage.runtime")
            monkeypatch.setattr(module, "read_continuation", replaced)
            with pytest.raises(StoreConflictError) as raised:
                await app._store.read_continuation(thread_id, head.continuation)
            assert raised.value.code == "thread_continuation_conflict"
        else:
            module = import_module("a13n_harness_ui.thread_service")
            monkeypatch.setattr(module, "read_continuation", replaced)
            with pytest.raises(ThreadError) as raised:
                await (app.fork_thread(thread_id) if reader == "fork" else app.branch_points(thread_id))
            assert raised.value.code == "thread_branch_stale"


async def test_uncontended_checkpoint_lock_does_not_retain_callers_context(tmp_path):
    current: ContextVar[HarnessState] = ContextVar("checkpoint-caller")
    state = HarnessState.new()
    reference = weakref.ref(state)
    token = current.set(state)
    try:
        async with checkpoint_lock(tmp_path, "thread-context"):
            assert current.get() is state
    finally:
        current.reset(token)
        del state
    gc.collect()
    assert reference() is None


async def test_checkpoint_lock_cancellation_releases_acquired_lock(tmp_path):
    with CancelScope() as scope:
        async with checkpoint_lock(tmp_path, "thread-cancel"):
            scope.cancel()
            await sleep(0)
    with fail_after(2):
        async with checkpoint_lock(tmp_path, "thread-cancel"):
            pass


async def test_checkpoint_payload_publication_does_not_hold_selected_head_gate(tmp_path, monkeypatch):
    module = import_module("a13n_harness_ui.root_execution")
    publish = module.publish_continuation
    publishing, release = Event(), Event()

    async def resolve(self, model_id, *, thread_id):
        async def model(messages, info):
            yield "Saved response"

        return FunctionModel(stream_function=model)

    monkeypatch.setattr(HarnessUiModelResolver, "resolve", resolve)
    settings = _settings(tmp_path / "state")
    async with open_harness_ui_app(settings, configuration_path=_write_configuration(tmp_path)) as app:
        thread = await app.create_thread()
        first = await app.submit_thread(thread_id=thread.thread_id, prompt="First")
        await app.wait_root_operation(first.receipt_id)
        before = await app._store.threads.get(thread.thread_id)

        async def slow_publication(*args, **kwargs):
            publishing.set()
            await release.wait()
            return await publish(*args, **kwargs)

        monkeypatch.setattr(module, "publish_continuation", slow_publication)
        second = await app.submit_thread(thread_id=thread.thread_id, prompt="Second")
        try:
            with fail_after(5):
                await publishing.wait()
            with fail_after(2):
                async with checkpoint_lock(settings.storage.data_root, thread.thread_id):
                    selected = await app._store.threads.get(thread.thread_id)
                    assert selected.continuation == before.continuation
                await app._store.read_continuation(thread.thread_id, before.continuation)
        finally:
            release.set()
        assert (await app.wait_root_operation(second.receipt_id)).status is RootOperationStatus.completed


async def test_compaction_consumer_departure_does_not_wait_for_checkpoint_gate(tmp_path):
    from a13n_harness_ui.compaction import BackgroundCompaction

    settings = _settings(tmp_path / "state")
    async with open_local_store(settings.storage) as store:
        owner = BackgroundCompaction(store.compactions, store.layout.root)
        consumer = owner.use("thread-departure")
        await consumer.__aenter__()
        async with checkpoint_lock(store.layout.root, "thread-departure"):
            with fail_after(2):
                await consumer.__aexit__(None, None, None)
        await owner.close()
