"""Verified sweep behavior at filesystem, SQLite, and native process boundaries."""

import asyncio
import os
from datetime import UTC, datetime
from pathlib import Path
from threading import Event
from time import time

import pytest
from a13n_harness import HarnessState
from a13n_harness_ui.acp_saved_selection import saved_acp_selection_matches
from a13n_harness_ui.acp_sessions import AcpSessionState, acp_options_scope, acp_session_digest
from a13n_harness_ui.app import HarnessUiApp, open_harness_ui_app
from a13n_harness_ui.composition.models import ResolvedAcpNode, ResolvedRunComposition
from a13n_harness_ui.configuration.models import AcpAgentResource
from a13n_harness_ui.display_history import DisplayHistory
from a13n_harness_ui.errors import StoreConflictError
from a13n_harness_ui.saved_output_models import ChildOutputLocation, SavedOutputTarget
from a13n_harness_ui.storage import open_local_store
from a13n_harness_ui.storage.continuations import publish_continuation
from a13n_harness_ui.storage.contracts import (
    CompactChildDisplay,
    ReferencedContinuation,
    StoredChildCheckpoint,
    StoredThreadInitialState,
    ThreadReadModel,
)
from a13n_harness_ui.storage.database import short_session
from a13n_harness_ui.storage.display import DisplaySegment
from a13n_harness_ui.storage.models import ObjectEdgeRecord
from a13n_harness_ui.storage.object_inventory import OBJECT_GRACE_SECONDS, ObjectFile, ObjectMark
from a13n_harness_ui.storage.objects import ObjectKind
from sqlalchemy import select

from .app_test_support import _settings, _write_configuration
from .object_store_test_support import unlink_permission_error
from .test_checkpoint_pruning import age_objects, delete_owner
from .test_object_inventory import peer, prepare

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("migrated_databases")]


@pytest.fixture
async def gc_app(tmp_path, monkeypatch):
    async def manual_only(self):
        pass

    monkeypatch.setattr(HarnessUiApp, "_prune_storage_periodically", manual_only)
    async with open_harness_ui_app(
        _settings(tmp_path / "state"), configuration_path=_write_configuration(tmp_path)
    ) as app:
        yield app


async def test_root_committed_by_peer_after_mark_aborts_before_unlink(gc_app, monkeypatch):
    store, thread_id, prefix, value = await prepare(gc_app)
    root = await publish_continuation(store.objects, value)
    age_objects(store, await store.objects.references())
    before = set(await store.objects.references())
    async with peer(store, "select", root, thread_id) as (writer, ready):
        assert ready.strip() == b"waiting"
        mark = store.checkpoints._inventory.mark_for_sweep

        async def mark_then_select(**kwargs):
            snapshot = await mark(**kwargs)
            assert isinstance(snapshot, ObjectMark)
            assert root in snapshot.candidates and prefix in snapshot.candidates
            assert writer.stdin is not None
            writer.stdin.write(b"commit\n")
            await writer.stdin.drain()
            assert await asyncio.wait_for(writer.wait(), 20) == 0
            return snapshot

        with monkeypatch.context() as patch:
            patch.setattr(store.checkpoints._inventory, "mark_for_sweep", mark_then_select)
            result = await store.checkpoints.sweep()
    assert result.status == "roots_changed" and result.reclaimed.objects == 0
    assert set(await store.objects.references()) == before
    assert await store.read_continuation(thread_id, root, include_display=True) == value
    assert await store.checkpoints.prune() == 0


@pytest.mark.parametrize("cancel_worker_tasks", [False, True], ids=["sweep-task", "loop-teardown"])
async def test_native_cancel_joins_unlink_before_peer_enters_gate(gc_app, monkeypatch, cancel_worker_tasks):
    store, _, orphan, _ = await prepare(gc_app)
    loop = asyncio.get_running_loop()
    restatted = asyncio.Event()
    allow_unlink = Event()
    restat = ObjectFile.restat

    def paused(item):
        current = restat(item)
        if item.ref == orphan:
            loop.call_soon_threadsafe(restatted.set)
            assert allow_unlink.wait(20)
        return current

    monkeypatch.setattr(ObjectFile, "restat", paused)
    existing_tasks = asyncio.all_tasks()
    sweep = asyncio.create_task(store.checkpoints.sweep())
    try:
        await asyncio.wait_for(restatted.wait(), 10)
        for _ in range(2):
            # Loop teardown cancels every Task, including any spawned by the sweep.
            cancelled = asyncio.all_tasks() - existing_tasks if cancel_worker_tasks else {sweep}
            for task in cancelled:
                task.cancel()
            await asyncio.sleep(0)  # Deliver each native cancellation before probing the gate.
        async with peer(store, "shared_probe", orphan) as (writer, ready):
            assert ready.strip() == b"busy"
            assert not sweep.done()
            assert store.objects._path_for(orphan).is_file()
            allow_unlink.set()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(sweep, 10)
            assert writer.stdout is not None
            assert (await asyncio.wait_for(writer.stdout.readline(), 10)).strip() == b"acquired"
            assert await asyncio.wait_for(writer.wait(), 10) == 0
    finally:
        allow_unlink.set()
        if not sweep.done():
            await asyncio.gather(sweep, return_exceptions=True)
    assert not store.objects._path_for(orphan).exists()

    # A later pass can remove the abandoned cache row even with no aged files.
    async with short_session(store.database.sessions) as session:
        assert await session.get(ObjectEdgeRecord, (orphan.object_kind, orphan.logical_digest)) is not None
    assert await store.checkpoints.prune() == 0
    async with short_session(store.database.sessions) as session:
        assert await session.get(ObjectEdgeRecord, (orphan.object_kind, orphan.logical_digest)) is None


async def test_young_objects_do_not_require_immutable_reads_for_maintenance(gc_app, monkeypatch):
    store, thread_id, prefix, value = await prepare(gc_app)
    age_objects(store, (prefix,), timestamp=time())
    root = await publish_continuation(store.objects, value)
    await store.threads.select_continuation(
        thread_id=thread_id, expected=None, replacement=root, read_model=ThreadReadModel()
    )

    async def forbidden(*args, **kwargs):
        pytest.fail("Maintenance must skip immutable reads when no checkpoint is old enough to collect")

    with monkeypatch.context() as patch:
        patch.setattr(store.objects, "read_model", forbidden)
        patch.setattr(store.objects, "read", forbidden)
        result = await store.checkpoints.sweep()
        assert result.status == "complete" and result.reclaimed.objects == 0
    assert (await store.object_inventory().run()).by_kind["continuation"].reachable.objects == 1


async def test_legacy_acp_selection_rejects_a_superseded_manifest(gc_app, tmp_path):
    store, thread_id, _, value = await prepare(gc_app)
    recipe = await store.objects.read_model(value.run_composition, ResolvedRunComposition)
    resource = AcpAgentResource(schema_version="1", kind="acp_agent", id="acp-test", name="Test", command="peer")
    node = ResolvedAcpNode(source_id=resource.id, roster_name=resource.name, resource=resource)
    cwd = str(tmp_path)
    recipe = recipe.model_copy(update={"root": node, "project_roots": (cwd,)})
    composition = await store.objects.publish_model(object_kind=ObjectKind.run_composition, value=recipe)
    original = await publish_continuation(store.objects, value.model_copy(update={"run_composition": composition.ref}))
    await store.threads.select_continuation(
        thread_id=thread_id, expected=None, replacement=original, read_model=ThreadReadModel()
    )
    thread = await store.threads.get(thread_id)
    assert thread is not None
    scope = acp_options_scope(resource, cwd)
    saved = AcpSessionState(digest=acp_session_digest(node, cwd, (), None, recipe.role, recipe), session_id="peer")
    assert await saved_acp_selection_matches(store, None, thread, saved, scope)

    replacement = await publish_continuation(store.objects, value)
    await store.threads.select_continuation(
        thread_id=thread_id, expected=original, replacement=replacement, read_model=ThreadReadModel()
    )
    assert await store.objects.read(original)  # The old capture still exists but is no longer authority.
    assert not await saved_acp_selection_matches(store, None, thread, saved, scope)


async def test_process_crash_preserves_payload_order_and_restart_resumes(gc_app):
    store, _, older, value = await prepare(gc_app)
    newer = (
        await store.objects.publish_model(
            object_kind=ObjectKind.display_segment, value=DisplaySegment(previous=older, display=DisplayHistory())
        )
    ).ref
    archive = value.display.model_copy(update={"prefix": newer})
    root = await publish_continuation(store.objects, value.model_copy(update={"display": archive}))
    manifest = await store.objects.read_model(root, ReferencedContinuation)
    age_objects(store, await store.objects.references())
    async with peer(store, "crash_sweep", root) as (collector, ready):
        assert ready.strip() == b"unlinked"
        assert await asyncio.wait_for(collector.wait(), 20) == 77
    before = set(await store.objects.references())
    assert root not in before
    assert {manifest.native_state, manifest.display, newer, older} <= before
    async with short_session(store.database.sessions) as session:
        assert await session.get(ObjectEdgeRecord, (ObjectKind.continuation, root.logical_digest)) is not None
    for ref in (manifest.native_state, manifest.display, newer, older):
        result = await store.checkpoints.sweep(limit=1)
        assert result.reclaimed.objects == 1
        before.remove(ref)
        assert set(await store.objects.references()) == before
    assert await store.checkpoints.prune() == 0
    async with short_session(store.database.sessions) as session:
        assert set(await session.scalars(select(ObjectEdgeRecord.parent_kind))) == {
            ObjectKind.run_composition,
            ObjectKind.thread_initial_state,
        }


@pytest.mark.parametrize("winerror", [5, 32])
async def test_windows_unlink_contention_protects_descendants_and_allows_retry(gc_app, monkeypatch, winerror):
    store, _, prefix, value = await prepare(gc_app)
    root = await publish_continuation(store.objects, value)
    age_objects(store, await store.objects.references())
    before = set(await store.objects.references())
    root_path = store.objects._path_for(root)
    unlink = Path.unlink

    def blocked(path, *, missing_ok=False):
        if path == root_path:
            raise unlink_permission_error(path, "Sharing violation", winerror=winerror)
        return unlink(path, missing_ok=missing_ok)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "unlink", blocked)
        assert await store.checkpoints.prune() == 0
        assert set(await store.objects.references()) == before
    assert await store.checkpoints.prune() == 4
    assert not {root, prefix} & set(await store.objects.references())


async def test_grace_cutoff_and_restat_are_enforced(gc_app, monkeypatch):
    store, _, _, value = await prepare(gc_app)
    root = await publish_continuation(store.objects, value)
    now = int(time())
    age_objects(store, await store.objects.references(), timestamp=now - OBJECT_GRACE_SECONDS - 1)
    root_path = store.objects._path_for(root)
    cutoff = now - OBJECT_GRACE_SECONDS
    os.utime(root_path, (cutoff, cutoff))
    monkeypatch.setattr("a13n_harness_ui.storage.object_gc.time", lambda: now)
    assert await store.checkpoints.prune() == 0  # The exact cutoff is still protected.
    os.utime(root_path, (cutoff - 1, cutoff - 1))
    mark = store.checkpoints._inventory.mark_for_sweep

    async def mark_then_touch(**kwargs):
        snapshot = await mark(**kwargs)
        assert isinstance(snapshot, ObjectMark)
        assert root in snapshot.candidates
        os.utime(root_path, (now, now))
        return snapshot

    monkeypatch.setattr(store.checkpoints._inventory, "mark_for_sweep", mark_then_touch)
    assert await store.checkpoints.prune() == 0
    assert root in await store.objects.references()


async def test_incomplete_scan_never_sweeps_other_kinds(gc_app, monkeypatch):
    store, _, _, value = await prepare(gc_app)
    await publish_continuation(store.objects, value)
    age_objects(store, await store.objects.references())
    before = set(await store.objects.references())
    scandir = os.scandir

    def unavailable(path):
        if path == store.layout.objects / ObjectKind.display_segment:
            raise PermissionError("Object directory unavailable")
        return scandir(path)

    with monkeypatch.context() as patch:
        patch.setattr(os, "scandir", unavailable)
        result = await store.checkpoints.sweep()
    assert result.status == "incomplete" and result.reclaimed.objects == 0
    assert set(await store.objects.references()) == before
    assert await store.checkpoints.prune() == 4


async def test_saved_child_output_reports_stale_if_swept_after_source_resolution(gc_app, monkeypatch):
    store, parent_id, _, continuation = await prepare(gc_app)
    parent = await store.threads.get(parent_id)
    assert parent is not None
    state = HarnessState.new()
    now = datetime.now(UTC)
    initial = await store.objects.publish_model(
        object_kind=ObjectKind.thread_initial_state,
        value=StoredThreadInitialState(harness_state=state, created_at=now),
    )
    await store.threads.create(
        thread_id=state.thread_id,
        parent_thread_id=parent_id,
        configuration=parent.configuration.model_copy(update={"working_directory_mode": "custom"}),
        initial_state=initial.ref,
    )
    execution_id, run_id = "execution-child", "run-child"
    await store.child_executions.create(
        execution_id=execution_id,
        child_thread_id=state.thread_id,
        parent_thread_id=parent_id,
        child_run_id=run_id,
        run_composition=continuation.run_composition,
    )
    checkpoint = await store.objects.publish_model(
        object_kind=ObjectKind.child_checkpoint,
        value=StoredChildCheckpoint(
            harness_release="test",
            execution_id=execution_id,
            child_thread_id=state.thread_id,
            child_run_id=run_id,
            segment_index=0,
            run_composition=continuation.run_composition,
            harness_state=state,
            display=CompactChildDisplay(final_answer="Saved child answer"),
            terminal=True,
            created_at=now,
        ),
    )
    await store.child_executions.finish(
        execution_id=execution_id, status="succeeded", expected_checkpoint=None, checkpoint=checkpoint.ref
    )
    age_objects(store, (checkpoint.ref,))
    outputs = gc_app._saved_outputs
    target = SavedOutputTarget(
        producing_thread_id=state.thread_id,
        source_id=checkpoint.ref.logical_digest,
        location=ChildOutputLocation(execution_id=execution_id),
    )
    await store.checkpoints.prune()
    assert (await outputs.output(parent_id, target)).text == "Saved child answer"
    read_text = outputs._text

    async def delete_before_open(*args):
        async with open_local_store(store.settings) as peer_store:
            await delete_owner(peer_store, parent_id)
            assert await peer_store.checkpoints.prune() == 1
        return await read_text(*args)

    monkeypatch.setattr(outputs, "_text", delete_before_open)
    with pytest.raises(StoreConflictError) as stale:
        await outputs.output(parent_id, target)
    assert stale.value.code == "saved_output_target_stale"
