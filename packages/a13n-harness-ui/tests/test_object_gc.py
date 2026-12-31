"""Checkpoint GC follows durable reachability and never decodes dead objects."""

import asyncio
import sys
from contextlib import suppress
from threading import Event
from time import time

import pytest
from a13n_harness_ui.settings import StorageSettings
from a13n_harness_ui.storage import object_gc, open_local_store
from a13n_harness_ui.storage.continuations import publish_continuation, remove_continuation
from a13n_harness_ui.storage.contracts import ReferencedContinuation, ThreadReadModel
from a13n_harness_ui.storage.database import transaction, write_transaction
from a13n_harness_ui.storage.display import seal_display
from a13n_harness_ui.storage.object_gc import CheckpointPruner
from a13n_harness_ui.storage.objects import OBJECT_GRACE_SECONDS, ObjectKind
from anyio import to_thread
from sqlalchemy import text

from .object_store_test_support import publish_v1_display
from .test_checkpoint_pruning import age_objects, create_owner
from .test_continuation_objects import checkpoint

pytestmark = pytest.mark.anyio


async def segment(store, label):
    return (
        await store.objects.publish(object_kind=ObjectKind.display_segment, object_schema_version="1", payload=label)
    ).ref


async def select(store, value, *, legacy=False):
    await create_owner(store, value)
    composition = await store.objects.publish(
        object_kind=ObjectKind.run_composition, object_schema_version="1", payload={"fixture": "leaf"}
    )
    value = value.model_copy(
        update={"display": await seal_display(store.objects, value.display), "run_composition": composition.ref}
    )
    publish = publish_v1_display if legacy else publish_continuation
    root = await publish(store.objects, value)
    await store.threads.select_continuation(
        thread_id=value.harness_state.thread_id, expected=None, replacement=root, read_model=ThreadReadModel()
    )
    return root


async def test_mark_reads_only_reachable_parents_and_reuses_edges(tmp_path, monkeypatch):
    async with open_local_store(StorageSettings(data_root=tmp_path)) as store:
        root = await select(store, checkpoint(), legacy=True)
        dead = await segment(store, "orphan")
        age_objects(store, await store.objects.references())
        path = store.objects._path_for(dead)
        path.write_bytes(b"malformed but unreachable")
        age_objects(store, [dead])
        reads = []
        read = store.objects._read_ref

        def inspect(ref):
            reads.append(ref.object_kind)
            return read(ref)

        monkeypatch.setattr(store.objects, "_read_ref", inspect)
        cold = await store.checkpoints.sweep(dry_run=True)
        assert cold.status == "complete" and cold.candidates == 1
        assert set(reads) == {ObjectKind.continuation, ObjectKind.continuation_display, ObjectKind.display_segment}
        assert cold.verified_reads == len(reads)
        warm = await store.checkpoints.sweep(dry_run=True)
        assert warm.verified_reads == 0 and warm.cache_hits == cold.verified_reads
        assert len(reads) == cold.verified_reads
        assert store.objects._path_for(root).exists() and path.exists()


@pytest.mark.parametrize("cleanup", ["removed", "retained", "broken_successor", "continuous"])
async def test_replacement_during_mark_does_not_starve_unrelated_collection(tmp_path, monkeypatch, cleanup):
    async with open_local_store(StorageSettings(data_root=tmp_path)) as store:
        value = checkpoint()
        previous = await select(store, value)
        manifest = await store.objects.read_model(previous, ReferencedContinuation)
        value = value.model_copy(update={"run_composition": manifest.run_composition})
        dead = await segment(store, "unrelated orphan")
        age_objects(store, [dead])
        now = time()
        gc = CheckpointPruner(store.database.sessions, store.objects, tmp_path, clock=lambda: now)
        assert (await gc.sweep()).candidates == 1
        now += 3600
        roots = gc._roots
        replacements = []
        if cleanup == "continuous":
            monkeypatch.setattr(object_gc, "monotonic", lambda: len(replacements) * 10)

        async def racing_snapshot():
            nonlocal previous
            snapshot = await roots()
            if len(replacements) < 2 or cleanup == "continuous":
                current = await publish_continuation(store.objects, value)
                await store.threads.select_continuation(
                    thread_id=value.harness_state.thread_id,
                    expected=previous,
                    replacement=current,
                    read_model=ThreadReadModel(),
                )
                if cleanup != "retained":
                    await remove_continuation(store.objects, previous)
                replacements.append(current)
                previous = current
                if cleanup == "broken_successor" and len(replacements) == 2:
                    successor = await store.objects.read_model(current, ReferencedContinuation)
                    store.objects._path_for(successor.native_state).unlink()
            return snapshot

        monkeypatch.setattr(gc, "_roots", racing_snapshot)
        result = await gc.sweep()
        if cleanup == "continuous":
            assert result.status == "bounded" and result.reclaimed == 0
            monkeypatch.setattr(gc, "_roots", roots)
            assert await gc.prune() == 1  # The unrelated file keeps its first observation.
        elif cleanup == "broken_successor":
            assert len(replacements) == 2
            assert result.status == "incomplete" and result.reclaimed == 0
            assert store.objects._path_for(dead).exists()
        else:
            assert result.status == "complete" and result.reclaimed == 1
            assert not store.objects._path_for(dead).exists()
            assert store.objects._path_for(replacements[-1]).exists()


@pytest.mark.parametrize("damage", ["corrupt_parent", "missing_leaf"])
async def test_incomplete_graph_suppresses_all_deletion(tmp_path, damage):
    async with open_local_store(StorageSettings(data_root=tmp_path)) as store:
        root = await select(store, checkpoint())
        dead = await segment(store, "old dead")
        age_objects(store, await store.objects.references())
        gc = CheckpointPruner(store.database.sessions, store.objects, tmp_path, unreferenced_grace_seconds=0)
        assert await gc.prune() == 0
        manifest = await store.objects.read_model(root, ReferencedContinuation)
        if damage == "corrupt_parent":
            store.objects._path_for(root).write_bytes(b"not an object")
        else:
            store.objects._path_for(manifest.native_state).unlink()
        result = await gc.sweep()
        assert result.status == "incomplete" and result.reclaimed == 0
        assert result.failure and "stage=mark" in result.failure and "root=continuation" in result.failure
        assert root.logical_digest not in result.failure and str(tmp_path) not in result.failure
        if damage == "missing_leaf":
            assert "object=continuation-state" in result.failure and "FileNotFoundError" in result.failure
        else:
            assert "ObjectIntegrityError" in result.failure and "code=object_" in result.failure
        assert store.objects._path_for(dead).is_file()


async def test_two_observations_and_reuse_reset_survive_reopen(tmp_path):
    now = time()
    settings = StorageSettings(data_root=tmp_path)
    async with open_local_store(settings) as store:
        orphan = await segment(store, "old orphan")
        age_objects(store, [orphan])
        gc = CheckpointPruner(store.database.sessions, store.objects, tmp_path, clock=lambda: now)
        assert (await gc.sweep()).candidates == 1
        assert await gc.prune() == 0
        assert await segment(store, "old orphan") == orphan
        assert store.objects._path_for(orphan).stat().st_mtime >= now
    now += OBJECT_GRACE_SECONDS + 10
    async with open_local_store(settings) as store:
        gc = CheckpointPruner(store.database.sessions, store.objects, tmp_path, clock=lambda: now)
        assert (await gc.sweep()).reclaimed == 0  # Fresh observation of the reused file.
        now += 3599
        assert await gc.prune() == 0
        now += 1
        assert await gc.prune() == 1
        assert not store.objects._path_for(orphan).exists()


@pytest.mark.parametrize("elapsed", [60, 3600])
async def test_root_change_resets_only_the_referenced_checkpoint_and_its_dependencies(tmp_path, monkeypatch, elapsed):
    async with open_local_store(StorageSettings(data_root=tmp_path)) as store:
        sessions = store.database.sessions
        root = await select(store, checkpoint())
        manifest = await store.objects.read_model(root, ReferencedContinuation)
        dead = await segment(store, "unrelated orphan")
        age_objects(store, [root, manifest.native_state, dead])
        async with transaction(sessions) as session:
            await session.execute(
                text("UPDATE thread SET continuation_digest = NULL, continuation_schema_version = NULL")
            )
        now = time()
        gc = CheckpointPruner(sessions, store.objects, tmp_path, clock=lambda: now)
        assert (await gc.sweep()).candidates == 3
        now += elapsed
        original = gc._roots
        checks = 0

        async def roots():
            nonlocal checks
            checks += 1
            if checks == 2:
                async with transaction(sessions) as session:
                    await session.execute(
                        text("UPDATE thread SET completion_digest = :digest"), {"digest": root.logical_digest}
                    )
            return await original()

        monkeypatch.setattr(gc, "_roots", roots)
        result = await gc.sweep()
        assert result.status == "complete" and result.reclaimed == int(elapsed >= 3600)
        assert store.objects._path_for(root).exists() and store.objects._path_for(manifest.native_state).exists()
        async with transaction(sessions) as session:
            await session.execute(text("UPDATE thread SET completion_digest = NULL"))
        now += 3600
        assert await gc.prune() == int(elapsed < 3600)
        assert not store.objects._path_for(dead).exists()
        now += 3600
        assert await gc.prune() == 2


@pytest.mark.parametrize("writer", ["pooled", "peer", "broken_root"])
async def test_batch_rechecks_roots_after_local_or_peer_write(tmp_path, monkeypatch, writer):
    async with open_local_store(StorageSettings(data_root=tmp_path)) as store:
        root = await select(store, checkpoint())
        dead = [await segment(store, f"dead {index}") for index in range(129)]
        age_objects(store, dead)
        sessions = store.database.sessions
        gc = CheckpointPruner(sessions, store.objects, tmp_path, unreferenced_grace_seconds=0)
        assert await gc.prune() == 0
        original = gc._changed_snapshot
        roots = gc._roots
        reads = batches = 0

        async def counted_roots():
            nonlocal reads
            reads += 1
            return await roots()

        async def before_batch(snapshot, checked):
            nonlocal batches
            batches += 1
            if batches == 3:
                # The next batch must see a root committed between file operations.
                digest = "a" * 64 if writer == "broken_root" else root.logical_digest
                change = text("UPDATE thread SET completion_digest = :digest").bindparams(digest=digest)
                if writer == "pooled":
                    async with transaction(sessions) as session:
                        await session.execute(change)
                else:
                    await write_transaction(sessions, lambda session: session.execute(change))
            return await original(snapshot, checked)

        monkeypatch.setattr(gc, "_roots", counted_roots)
        monkeypatch.setattr(gc, "_changed_snapshot", before_batch)
        result = await gc.sweep()
        if writer == "broken_root":
            assert result.status == "incomplete" and result.reclaimed == 128
            assert sum(store.objects._path_for(ref).exists() for ref in dead) == 1
        else:
            assert result.status == "complete" and result.reclaimed == 129
            assert not any(store.objects._path_for(ref).exists() for ref in dead)
        # Initial mark, first batch and changed third batch.
        assert reads == 3


async def test_old_reuse_waits_on_peer_unlink_but_young_reuse_does_not(tmp_path):
    async with open_local_store(StorageSettings(data_root=tmp_path)) as store:
        old = await segment(store, "old file")
        age_objects(store, [old])
        young = await segment(store, "young file")
        lock = tmp_path / "objects.gc.lock"
        script = """
from pathlib import Path
import sys
from filelock import FileLock

with FileLock(sys.argv[1]):
    print('locked', flush=True)
    if sys.stdin.buffer.readline() == b'release\\n':
        Path(sys.argv[2]).unlink()
"""
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-u",
            "-c",
            script,
            str(lock),
            str(store.objects._path_for(old)),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
        )
        assert process.stdin is not None and process.stdout is not None
        try:
            assert await asyncio.wait_for(process.stdout.readline(), 20) in (b"locked\n", b"locked\r\n")
            assert await asyncio.wait_for(segment(store, "young file"), 5) == young
            pending = asyncio.create_task(segment(store, "old file"))
            done, _ = await asyncio.wait({pending}, timeout=0.1)
            assert not done
            process.stdin.write(b"release\n")
            await process.stdin.drain()
            assert await asyncio.wait_for(pending, 5) == old
        finally:
            # EOF lets the peer itself exit even if a venv launcher owns its PID.
            try:
                await asyncio.wait_for(process.communicate(), 5)
            except TimeoutError:
                if process.returncode is None:
                    with suppress(ProcessLookupError):
                        process.kill()
                await process.communicate()
                raise
            finally:
                with suppress(ConnectionError):
                    await process.stdin.wait_closed()
        assert process.returncode == 0
        assert await store.objects.read(old)


async def test_cancelled_ledger_update_keeps_collector_lock(tmp_path, monkeypatch):
    async with open_local_store(StorageSettings(data_root=tmp_path)) as store:
        orphan = await segment(store, "old orphan")
        age_objects(store, [orphan])
        gc = store.checkpoints
        original, entered, release = gc._observe, Event(), Event()

        def pause(*args):
            entered.set()
            if not release.wait(10):
                raise RuntimeError("test did not release candidate ledger")
            return original(*args)

        monkeypatch.setattr(gc, "_observe", pause)
        task = asyncio.create_task(gc.sweep())
        try:
            assert await to_thread.run_sync(entered.wait, 5)
            task.cancel()
            await asyncio.sleep(0)
            assert (await gc.sweep()).status == "busy"
        finally:
            release.set()
            with pytest.raises(asyncio.CancelledError):
                await task


async def test_parallel_unlinks_hold_reuse_lock_until_both_lanes_settle(tmp_path, monkeypatch):
    from filelock import FileLock, Timeout

    async with open_local_store(StorageSettings(data_root=tmp_path)) as store:
        objects = store.objects
        dead = [
            (await objects.publish(object_kind=ObjectKind.continuation_state, object_schema_version="1", payload=i)).ref
            for i in range(2)
        ]
        age_objects(store, dead)
        gc = CheckpointPruner(store.database.sessions, objects, tmp_path, unreferenced_grace_seconds=0)
        assert await gc.prune() == 0
        objects.take_count_delta()
        entered, release, finished = Event(), Event(), Event()
        unlink = objects._unlink_gc_files

        def pause(items, cutoff):
            if items[0][0] == dead[0]:
                entered.set()
                assert release.wait(10)
            removed = unlink(items, cutoff)
            finished.set()
            return removed

        monkeypatch.setattr(objects, "_unlink_gc_files", pause)
        task = asyncio.create_task(gc.sweep())
        try:
            assert await to_thread.run_sync(entered.wait, 5)
            assert await to_thread.run_sync(finished.wait, 5)
            task.cancel()
            await asyncio.sleep(0)
            with pytest.raises(Timeout), FileLock(objects._gc_lock, timeout=0):
                pytest.fail("old-object reuse raced a pending unlink")
            assert (await gc.sweep()).status == "busy"
        finally:
            release.set()
            with pytest.raises(asyncio.CancelledError):
                await task
        assert objects.take_count_delta() == -2
        assert not any(objects._path_for(ref).exists() for ref in dead)


async def test_fresh_store_prune_does_not_read_checkpoint_objects(tmp_path, monkeypatch):
    async with open_local_store(StorageSettings(data_root=tmp_path)) as store:
        await select(store, checkpoint())

        def unexpected_read(_ref):
            pytest.fail("fresh-only startup sweep decoded an object")

        monkeypatch.setattr(store.objects, "_read_ref", unexpected_read)
        assert await store.checkpoints.prune() == 0


async def test_sweep_budget_and_windows_sharing_retry(tmp_path, monkeypatch):
    async with open_local_store(StorageSettings(data_root=tmp_path)) as store:
        first = await segment(store, "open in a peer")
        second = await segment(store, "other orphan")
        age_objects(store, (first, second))
        gc = CheckpointPruner(store.database.sessions, store.objects, tmp_path, unreferenced_grace_seconds=0)
        assert await gc.prune() == 0
        from pathlib import Path

        unlink = Path.unlink
        shared = store.objects._path_for(first)

        def busy(path, *args, **kwargs):
            if path == shared:
                exc = PermissionError("sharing violation")
                exc.winerror = 32
                raise exc
            return unlink(path, *args, **kwargs)

        with monkeypatch.context() as patch:
            patch.setattr(Path, "unlink", busy)
            result = await gc.sweep(limit=1)
            assert result.status == "bounded" and result.reclaimed <= 1
            assert shared.exists()
        assert await gc.prune() == 2 - result.reclaimed
        assert not shared.exists() and not store.objects._path_for(second).exists()


async def test_verified_edge_cache_evicts_and_reverifies(tmp_path, monkeypatch):
    from a13n_harness_ui.storage import object_gc

    async with open_local_store(StorageSettings(data_root=tmp_path)) as store:
        await select(store, checkpoint(), legacy=True)
        monkeypatch.setattr(object_gc, "_EDGE_CACHE_SIZE", 1)
        cold = await store.checkpoints.sweep(dry_run=True)
        assert cold.status == "complete" and cold.verified_reads > 1
        assert len(store.checkpoints._edges) == 1
        warm = await store.checkpoints.sweep(dry_run=True)
        assert warm.status == "complete" and warm.verified_reads == cold.verified_reads - 1
        assert warm.reachable == cold.reachable
        assert len(store.checkpoints._edges) == 1
