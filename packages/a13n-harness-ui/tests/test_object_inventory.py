"""Real cross-process publication, source ownership, and diagnostic reachability."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from time import time

import pytest
from a13n_harness import HarnessState
from a13n_harness.providers.environment.direct_local.protected_files import is_protected_local_file
from a13n_harness_ui.app import open_harness_ui_app
from a13n_harness_ui.display_history import DisplayHistory
from a13n_harness_ui.errors import HarnessUiError
from a13n_harness_ui.host_files import FileReadRequest, HostFiles
from a13n_harness_ui.model_runtime import HarnessUiModelResolver
from a13n_harness_ui.restart_models import RestartBatch, RestartItem
from a13n_harness_ui.storage.continuations import ContinuationState, publish_continuation
from a13n_harness_ui.storage.contracts import Continuation, ReferencedContinuation, ThreadReadModel
from a13n_harness_ui.storage.database import write_transaction
from a13n_harness_ui.storage.display import DisplayArchive, DisplaySegment
from a13n_harness_ui.storage.models import ObjectEdgeRecord
from a13n_harness_ui.storage.objects import ObjectKind, ObjectRef
from a13n_harness_ui.surfaces import RootOperationStatus
from pydantic_ai.models.function import FunctionModel

from .app_test_support import _settings, _write_configuration

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("migrated_databases")]

_PEER = """
import asyncio
import os
import sys
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from a13n_harness import HarnessState
from a13n_harness_ui.settings import StorageSettings
from a13n_harness_ui.storage import open_local_store
from a13n_harness_ui.storage.continuations import ContinuationState, publish_continuation
from a13n_harness_ui.storage.contracts import Continuation, ThreadReadModel
from a13n_harness_ui.storage.display import DisplayArchive, DisplaySegment
from a13n_harness_ui.storage.objects import ObjectRef, ObjectKind
from a13n_harness_ui.storage.publish_gate import PublishGate

async def main():
    mode, path, supplied, thread_id, recipe = sys.argv[1:]
    ref = ObjectRef.model_validate_json(supplied)
    if mode == "exclusive":
        async with PublishGate(Path(path)).try_exclusive() as acquired:
            print("acquired" if acquired else "busy", flush=True)
        return
    if mode == "shared_probe":
        gate = PublishGate(Path(path))
        lock = gate._try_acquire(exclusive=False)
        if lock is not None:
            with closing(lock):
                print("acquired", flush=True)
            return
        print("busy", flush=True)
        async with gate.shared():
            print("acquired", flush=True)
        return
    async with open_local_store(StorageSettings(data_root=Path(path))) as store:
        if mode == "crash_sweep":
            unlink = Path.unlink
            target = store.objects._path_for(ref)
            def crash_after_unlink(path, *, missing_ok=False):
                assert path == target, f"wrong first unlink: {path}"
                unlink(path, missing_ok=missing_ok)
                print("unlinked", flush=True)
                os._exit(77)
            Path.unlink = crash_after_unlink
            await store.checkpoints.prune()
            raise AssertionError("collector did not unlink")
        if mode == "select":
            print("waiting", flush=True)
            await asyncio.to_thread(sys.stdin.readline)
            async with store.publish_gate.shared():
                await store.threads.select_continuation(
                    thread_id=thread_id, expected=None, replacement=ref, read_model=ThreadReadModel(),
                )
            return
        if mode == "pin":
            async with store.publish_gate.shared():
                pin = store.source_pins.hold((ref,))
                await pin.__aenter__()
            try:
                print("pinned", flush=True)
                await asyncio.to_thread(sys.stdin.readline)
            finally:
                await pin.__aexit__(None, None, None)
            return
        async with store.publish_gate.shared():
            previous = await store.objects.read_model(ref, DisplaySegment)
            reused = (await store.objects.publish_model(object_kind=ObjectKind.display_segment, value=previous)).ref
            assert reused == ref
            continuation = Continuation(
                harness_release="test", run_composition=ObjectRef.model_validate_json(recipe),
                harness_state=HarnessState.new(thread_id=thread_id), created_at=datetime.now(UTC),
                display=DisplayArchive(prefix=reused, tail=previous.display),
            )
            published = await publish_continuation(store.objects, continuation)
            print(published.model_dump_json(), flush=True)
            await asyncio.to_thread(sys.stdin.readline)
            await store.threads.select_continuation(
                thread_id=thread_id, expected=None, replacement=published, read_model=ThreadReadModel(),
            )

asyncio.run(main())
"""


@asynccontextmanager
async def peer(store, mode, ref, thread_id="", recipe=None):
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-c",
        _PEER,
        mode,
        str(store.layout.root),
        ref.model_dump_json(),
        thread_id,
        recipe.model_dump_json() if recipe is not None else "",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
    )
    try:
        assert process.stdout is not None
        ready = await asyncio.wait_for(process.stdout.readline(), 20)
        assert ready, f"peer exited before rendezvous ({process.returncode})"
        yield process, ready
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()


async def prepare(app):
    thread = await app.create_thread()
    admission = await app._root_runs._executor.capture(thread_id=thread.thread_id, prompt="Object inventory test")
    store = app._store
    segment = (
        await store.objects.publish_model(
            object_kind=ObjectKind.display_segment,
            value=DisplaySegment(display=DisplayHistory()),
        )
    ).ref
    path = store.objects._path_for(segment)
    old = time() - 2 * 86400
    os.utime(path, (old, old))
    continuation = Continuation(
        harness_release="test",
        run_composition=admission.published.reference,
        harness_state=HarnessState.new(thread_id=thread.thread_id),
        created_at=datetime.now(UTC),
        display=DisplayArchive(prefix=segment, tail=DisplayHistory()),
    )
    return store, thread.thread_id, segment, continuation


async def test_peer_publication_holds_gate_through_sqlite_selection_and_refreshes_reuse(tmp_path):
    async with open_harness_ui_app(
        _settings(tmp_path / "state"), configuration_path=_write_configuration(tmp_path)
    ) as app:
        store, thread_id, source, continuation = await prepare(app)
        path = store.objects._path_for(source)
        stale_mtime = path.stat().st_mtime
        orphan = (
            await store.objects.publish_model(
                object_kind=ObjectKind.display_segment,
                value=DisplaySegment(previous=source, display=DisplayHistory()),
            )
        ).ref
        os.utime(store.objects._path_for(orphan), (stale_mtime, stale_mtime))
        async with peer(store, "publish", source, thread_id, continuation.run_composition) as (writer, ready):
            reference = ObjectRef.model_validate_json(ready)
            assert path.stat().st_mtime > stale_mtime
            current = await store.threads.get(thread_id)
            assert current is not None and current.continuation is None
            async with asyncio.timeout(5):
                result = await store.checkpoints.sweep()
            assert result.status == "busy" and result.reclaimed.objects == 0
            assert await store.objects.read(orphan)
            async with store.publish_gate.shared():
                assert await store.objects.read(reference)
            assert writer.stdin is not None
            writer.stdin.write(b"commit\n")
            await writer.stdin.drain()
            assert await asyncio.wait_for(writer.wait(), 20) == 0
        async with store.publish_gate.try_exclusive() as acquired:
            assert acquired
        loaded = await store.read_continuation(thread_id, reference, include_display=True)
        assert loaded.display is not None and loaded.display.prefix == source
        assert await store.checkpoints.prune() == 1
        assert await store.objects.read(source)
        assert orphan not in await store.objects.references()


async def test_peer_pin_protects_graph_until_crash_and_reclaims_unlocked_record(tmp_path):
    async with open_harness_ui_app(
        _settings(tmp_path / "state"), configuration_path=_write_configuration(tmp_path)
    ) as app:
        store, _, segment, continuation = await prepare(app)
        root = await publish_continuation(store.objects, continuation)
        old = time() - 2 * 86400
        for ref in await store.objects.references():
            os.utime(store.objects._path_for(ref), (old, old))
        inventory = store.object_inventory()
        async with peer(store, "pin", root) as (writer, ready):
            assert ready.strip() == b"pinned"
            assert await store.source_pins.active() == {root}
            report = await inventory.run()
            assert report.graph_complete
            assert report.by_kind["display-segment"].reachable.objects == 1
            assert report.by_kind["display-segment"].candidate.objects == 0
            assert report.by_kind["continuation"].reachable.objects == 1
            assert await store.checkpoints.prune() == 0
            writer.kill()
            assert await asyncio.wait_for(writer.wait(), 20) != 0
        assert len(tuple((store.layout.root / "object-source-pins").glob("*.json"))) == 1
        report = await inventory.run()
        assert report.graph_complete
        assert report.by_kind["display-segment"].candidate.objects == 1
        assert report.by_kind["continuation"].candidate.objects == 1
        assert not list((store.layout.root / "object-source-pins").glob("*.json"))
        assert report.verified_reads == 0
        assert await store.checkpoints.prune() == 4
        assert not {root, segment} & set(await store.objects.references())


@pytest.mark.parametrize("failure", ["unreadable", "unsupported", "foreign_payload", "wrong_root_kind"])
async def test_consumed_restart_root_fails_closed_even_with_warm_cache(tmp_path, failure):
    async with open_harness_ui_app(
        _settings(tmp_path / "state"), configuration_path=_write_configuration(tmp_path)
    ) as app:
        store, thread_id, segment, continuation = await prepare(app)
        root = await publish_continuation(store.objects, continuation.model_copy(update={"display": None}))
        inventory = store.object_inventory()
        cold = await inventory.run()
        assert cold.graph_complete
        assert cold.by_kind["display-segment"].candidate.objects == 1
        await store.restarts.publish(
            RestartBatch(
                batch_id="restart_test",
                state="consumed",
                items=(
                    RestartItem(
                        thread_id=thread_id,
                        root_thread_id=thread_id,
                        run_id="run_test",
                        composition=continuation.run_composition,
                        checkpoint=root,
                    ),
                ),
            )
        )
        warm = await inventory.run()
        assert warm.by_kind["continuation"].reachable.objects == 1
        assert warm.verified_reads == 0
        if failure == "unreadable":
            store.objects._path_for(root).write_bytes(b"bad frame")
        else:
            if failure == "foreign_payload":
                manifest = await store.objects.read_model(root, ReferencedContinuation)
                state = await store.objects.read_model(manifest.native_state, ContinuationState)
                foreign = await store.objects.publish_model(
                    object_kind=ObjectKind.continuation_state,
                    value=state.model_copy(update={"checkpoint_id": "another-checkpoint"}),
                )
                root = (
                    await store.objects.publish_model(
                        object_kind=ObjectKind.continuation,
                        value=manifest.model_copy(update={"native_state": foreign.ref}),
                    )
                ).ref
            elif failure == "wrong_root_kind":
                root = segment
            else:
                root = (
                    await store.objects.publish(
                        object_kind=ObjectKind.continuation,
                        object_schema_version="1",
                        payload={"schema_version": "99", "children": []},
                    )
                ).ref
            await store.restarts.publish(
                RestartBatch(
                    batch_id="restart_bad",
                    state="consumed",
                    items=(
                        RestartItem(
                            thread_id=thread_id,
                            root_thread_id=thread_id,
                            run_id="run_bad",
                            composition=continuation.run_composition,
                            checkpoint=root,
                        ),
                    ),
                )
            )
        report = await inventory.run()
        assert not report.graph_complete
        assert report.unresolved_references == (0 if failure == "wrong_root_kind" else 1)
        assert report.by_kind["display-segment"].unknown.objects == 1
        assert all(kind.candidate.objects == 0 for kind in report.by_kind.values())
        before = set(await store.objects.references())
        result = await store.checkpoints.sweep()
        assert result.status == "incomplete" and result.reclaimed.objects == 0
        assert set(await store.objects.references()) == before
        assert (
            report.by_kind["display-segment"].unknown.apparent_bytes == store.objects._path_for(segment).stat().st_size
        )


async def test_restart_checkpoint_remains_readable_after_head_moves_before_handoff_commit(tmp_path):
    async with open_harness_ui_app(
        _settings(tmp_path / "state"), configuration_path=_write_configuration(tmp_path)
    ) as app:
        store, thread_id, _, value = await prepare(app)
        async with store.publish_gate.shared():
            previous = await publish_continuation(store.objects, value)
            await store.threads.select_continuation(
                thread_id=thread_id, expected=None, replacement=previous, read_model=ThreadReadModel()
            )
            watching = RestartBatch(
                batch_id="restart_watching",
                state="watching",
                items=(
                    RestartItem(
                        thread_id=thread_id,
                        root_thread_id=thread_id,
                        run_id="run_watch",
                        composition=value.run_composition,
                        checkpoint=previous,
                    ),
                ),
            )
            await store.restarts.publish(watching)
            updated = await publish_continuation(store.objects, value)
            await store.threads.select_continuation(
                thread_id=thread_id, expected=previous, replacement=updated, read_model=ThreadReadModel()
            )
            await app._root_runs._executor._remove_run_checkpoint(thread_id, previous)
        assert await store.objects.read(previous)
        batch = await store.restarts.claim()  # Crash-equivalent consumption of the prior marker.
        assert batch is not None and batch.state == "consumed"
        report = await store.object_inventory().run()
        assert report.graph_complete
        assert report.by_kind["continuation"].reachable.objects == 2


async def test_reuse_republishes_if_existing_target_vanishes_at_verification(tmp_path, monkeypatch):
    async with open_harness_ui_app(
        _settings(tmp_path / "state"), configuration_path=_write_configuration(tmp_path)
    ) as app:
        store, _, segment, _ = await prepare(app)
        objects = store.objects
        payload = await objects.read_model(segment, DisplaySegment)
        read = objects._read_ref
        path = objects._path_for(segment)

        def disappear(reference):
            path.unlink(missing_ok=True)
            return read(reference)

        async with store.publish_gate.shared():
            with monkeypatch.context() as patch:
                patch.setattr(objects, "_read_ref", disappear)
                assert (
                    await objects.publish_model(object_kind=ObjectKind.display_segment, value=payload)
                ).ref == segment
            assert await objects.read_model(segment, DisplaySegment) == payload


async def test_gate_releases_after_task_cancellation(tmp_path):
    async with open_harness_ui_app(
        _settings(tmp_path / "state"), configuration_path=_write_configuration(tmp_path)
    ) as app:
        gate = app._store.publish_gate
        entered = asyncio.Event()

        async def writer():
            async with gate.shared():
                entered.set()
                await asyncio.Future()

        task = asyncio.create_task(writer())
        await entered.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        async with gate.try_exclusive() as acquired:
            assert acquired


async def test_idle_publish_gate_blocks_host_file_reads_and_inode_aliases(tmp_path):
    host = HostFiles(enabled=True)
    settings = _settings(tmp_path / "state")
    async with open_harness_ui_app(settings, configuration_path=_write_configuration(tmp_path)) as app:
        store = app._store
        gate_path = store.layout.root / "objects.publish.lock"
        journal = gate_path.with_name(f"{gate_path.name}-journal")
        async with store.publish_gate.shared():
            pass
        alias = tmp_path / "gate-alias"
        os.link(gate_path, alias)
        assert is_protected_local_file(journal)
        for path in (gate_path, alias):
            with pytest.raises(HarnessUiError) as error:
                await host.open_stream(FileReadRequest(path=str(path)))
            assert error.value.code == "host_files_permission_denied"
    assert not is_protected_local_file(gate_path)
    assert not is_protected_local_file(alias)


@pytest.mark.parametrize("winerror", [5, 32])
async def test_pin_cleanup_defers_windows_sharing_violation(tmp_path, monkeypatch, winerror):
    async with open_harness_ui_app(
        _settings(tmp_path / "state"), configuration_path=_write_configuration(tmp_path)
    ) as app:
        store, _, segment, _ = await prepare(app)
        pins = store.source_pins
        unlink = Path.unlink
        pin: Path

        def deny_record_unlink(path, *args, **kwargs):
            if path == pin:
                error = PermissionError("file is open in an inventory reader")
                error.winerror = winerror
                raise error
            return unlink(path, *args, **kwargs)

        with monkeypatch.context() as patch:
            async with pins.hold((segment,)):
                (pin,) = (store.layout.root / "object-source-pins").glob("*.json")
                assert await pins.active() == {segment}
                patch.setattr(Path, "unlink", deny_record_unlink)
        assert pin.is_file()
        assert not await pins.active()
        assert not pin.exists()


@pytest.mark.parametrize("corruption", ["checksum", "strict_fields", "edge_shape"])
async def test_corrupted_warm_edges_are_reverified(tmp_path, corruption):
    async with open_harness_ui_app(
        _settings(tmp_path / "state"), configuration_path=_write_configuration(tmp_path)
    ) as app:
        store, thread_id, segment, continuation = await prepare(app)
        root = await publish_continuation(store.objects, continuation)
        await store.threads.select_continuation(
            thread_id=thread_id, expected=None, replacement=root, read_model=ThreadReadModel()
        )
        inventory = store.object_inventory()
        assert (await inventory.run()).graph_complete
        assert (await inventory.run()).verified_reads == 0

        def corrupt(session):
            row = session.get(ObjectEdgeRecord, (root.object_kind.value, root.logical_digest))
            assert row is not None
            if corruption == "checksum":
                # A well-formed legacy edge set is not a substitute for these verified edges.
                value = {"children": [continuation.run_composition.model_dump(mode="json")], "checkpoint_id": None}
            elif corruption == "strict_fields":
                value = {}
            else:
                value = {"children": [], "checkpoint_id": "saved-checkpoint"}
            payload = json.dumps(value)
            row.verified_edges_json = payload
            if corruption != "checksum":
                # Exercise schema and shape validation even when bytes match the recorded checksum.
                fingerprint, _ = row.fingerprint.rsplit(":", 1)
                row.fingerprint = f"{fingerprint}:{sha256(payload.encode()).hexdigest()}"

        await write_transaction(store.database.sessions, corrupt)
        repaired = await inventory.run()
        assert repaired.graph_complete
        assert repaired.verified_reads == 1
        assert repaired.by_kind[ObjectKind.display_segment].reachable.objects == 1
        assert repaired.by_kind[ObjectKind.display_segment].candidate.objects == 0
        assert await store.objects.read(segment)
        assert (await inventory.run()).verified_reads == 0


async def test_production_fork_excludes_peer_sweep_until_root_commit(tmp_path, monkeypatch):
    async with open_harness_ui_app(
        _settings(tmp_path / "state"), configuration_path=_write_configuration(tmp_path)
    ) as app:
        store, thread_id, _, _ = await prepare(app)
        published, commit = asyncio.Event(), asyncio.Event()
        initial = None
        original_fork = store.threads.fork

        async def pause_after_publication(**kwargs):
            nonlocal initial
            initial = kwargs["initial_state"]
            assert await store.objects.read(initial)
            published.set()
            await commit.wait()
            return await original_fork(**kwargs)

        monkeypatch.setattr(store.threads, "fork", pause_after_publication)
        async with asyncio.TaskGroup() as tasks:
            writer = tasks.create_task(app.fork_thread(thread_id=thread_id))
            try:
                await asyncio.wait_for(published.wait(), 10)
                assert initial is not None
                async with peer(store, "exclusive", initial) as (_, ready):
                    assert ready.strip() == b"busy"
            finally:
                commit.set()
        copied = await store.threads.get(writer.result().thread_id)
        assert copied is not None and copied.initial_state == initial
        async with store.publish_gate.try_exclusive() as acquired:
            assert acquired


async def test_active_branch_borrows_distinct_completion_pin_through_retirement(tmp_path, monkeypatch):
    running, release_model = asyncio.Event(), asyncio.Event()
    completed, release_retirement = asyncio.Event(), asyncio.Event()

    async def stream(_messages, _info):
        running.set()
        await release_model.wait()
        yield "Finished after the branch source was captured."

    async def resolve(_self, _context, _model_id):
        return FunctionModel(stream_function=stream)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    async with open_harness_ui_app(
        _settings(tmp_path / "state"), configuration_path=_write_configuration(tmp_path)
    ) as app:
        store, thread_id, _, continuation = await prepare(app)
        original = await publish_continuation(store.objects, continuation)
        await store.threads.select_continuation(
            thread_id=thread_id,
            expected=None,
            replacement=original,
            completed_run_id="run_previous",
            read_model=ThreadReadModel(),
        )
        head = await publish_continuation(
            store.objects, continuation.model_copy(update={"created_at": datetime.now(UTC)})
        )
        await store.threads.select_continuation(
            thread_id=thread_id, expected=original, replacement=head, read_model=ThreadReadModel()
        )
        assert original != head
        coordinator = app._root_runs
        persist = coordinator._persist_execution

        async def pause_retirement(operation, *args, **kwargs):
            if operation.status is RootOperationStatus.completed:
                completed.set()
                await release_retirement.wait()
            return await persist(operation, *args, **kwargs)

        monkeypatch.setattr(coordinator, "_persist_execution", pause_retirement)
        receipt = await app.submit_thread(thread_id=thread_id, prompt="Carry the frozen completion")
        try:
            await asyncio.wait_for(running.wait(), 10)
            assert {head, original} <= await store.source_pins.active()
            async with store.publish_gate.try_exclusive() as acquired:
                assert acquired  # Model wait is covered by the pin, not a gate hold.
            release_model.set()
            await asyncio.wait_for(completed.wait(), 10)
            assert {head, original} <= await store.source_pins.active()
            async with coordinator.message_branch_source(thread_id) as frozen:
                assert frozen is not None and frozen.thread.continuation == head
                assert frozen.thread.completion is not None
                assert frozen.thread.completion.continuation_id == original.logical_digest
                release_retirement.set()
                result = await app.wait_root_operation(receipt.receipt_id, timeout_seconds=10)
                assert result.status is RootOperationStatus.completed
                assert {head, original} <= await store.source_pins.active()
            assert not await store.source_pins.active()
        finally:
            release_model.set()
            release_retirement.set()
