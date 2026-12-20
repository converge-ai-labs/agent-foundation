"""Real cross-process publication, source ownership, and diagnostic reachability."""

from __future__ import annotations

import asyncio
import os
import sys
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from time import time

import pytest
from a13n_harness import HarnessState
from a13n_harness_ui.app import open_harness_ui_app
from a13n_harness_ui.display_history import DisplayHistory
from a13n_harness_ui.restart_models import RestartBatch, RestartItem
from a13n_harness_ui.storage.continuations import ContinuationState, publish_continuation
from a13n_harness_ui.storage.contracts import Continuation, ReferencedContinuation, ThreadReadModel
from a13n_harness_ui.storage.display import DisplayArchive, DisplaySegment
from a13n_harness_ui.storage.objects import ObjectKind, ObjectRef

from .app_test_support import _settings, _write_configuration

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("migrated_databases")]

_PEER = """
import asyncio
import sys
from datetime import UTC, datetime
from pathlib import Path
from a13n_harness import HarnessState
from a13n_harness_ui.settings import StorageSettings
from a13n_harness_ui.storage import open_local_store
from a13n_harness_ui.storage.continuations import ContinuationState, publish_continuation
from a13n_harness_ui.storage.contracts import Continuation, ThreadReadModel
from a13n_harness_ui.storage.display import DisplayArchive, DisplaySegment
from a13n_harness_ui.storage.objects import ObjectRef, ObjectKind

async def main():
    mode, path, supplied, thread_id, recipe = sys.argv[1:]
    ref = ObjectRef.model_validate_json(supplied)
    async with open_local_store(StorageSettings(data_root=Path(path))) as store:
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
        async with peer(store, "publish", source, thread_id, continuation.run_composition) as (writer, ready):
            reference = ObjectRef.model_validate_json(ready)
            assert path.stat().st_mtime > stale_mtime
            current = await store.threads.get(thread_id)
            assert current is not None and current.continuation is None
            async with asyncio.timeout(1), store.publish_gate.try_exclusive() as acquired:
                assert not acquired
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
        assert await store.objects.read(source)


async def test_peer_pin_protects_graph_until_crash_and_reclaims_unlocked_record(tmp_path):
    async with open_harness_ui_app(
        _settings(tmp_path / "state"), configuration_path=_write_configuration(tmp_path)
    ) as app:
        store, _, segment, continuation = await prepare(app)
        root = await publish_continuation(store.objects, continuation)
        old = time() - 2 * 86400
        os.utime(store.objects._path_for(root), (old, old))
        inventory = store.object_inventory()
        async with peer(store, "pin", root) as (writer, ready):
            assert ready.strip() == b"pinned"
            assert await store.source_pins.active() == {root}
            report = await inventory.run()
            assert report.graph_complete
            assert report.by_kind["display-segment"].reachable.objects == 1
            assert report.by_kind["display-segment"].candidate.objects == 0
            assert report.by_kind["continuation"].reachable.objects == 1
            writer.kill()
            assert await asyncio.wait_for(writer.wait(), 20) != 0
        assert len(tuple((store.layout.root / "object-source-pins").glob("*.json"))) == 1
        report = await inventory.run()
        assert report.graph_complete
        assert report.by_kind["display-segment"].candidate.objects == 1
        assert report.by_kind["continuation"].candidate.objects == 1
        assert not list((store.layout.root / "object-source-pins").glob("*.json"))
        assert await store.objects.read(segment)
        assert report.verified_reads == 0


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
