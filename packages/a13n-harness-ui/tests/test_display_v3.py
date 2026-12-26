"""Storage compatibility, access costs and integrity of paged display directories."""

from time import time

import pytest
from a13n_harness_ui.display_reader import DisplayAccess
from a13n_harness_ui.errors import ObjectIntegrityError, ThreadError
from a13n_harness_ui.saved_output_models import RootOutputLocation, SavedOutputTarget
from a13n_harness_ui.saved_outputs import SavedOutputs
from a13n_harness_ui.settings import StorageSettings
from a13n_harness_ui.storage import display_directory, display_index, open_local_store
from a13n_harness_ui.storage.continuations import (
    ContinuationDisplayV2,
    ContinuationDisplayV3,
    publish_continuation,
    read_display_payload,
    remove_continuation,
    restore_archive,
    upgrade_display,
    write_display_payload,
)
from a13n_harness_ui.storage.contracts import ReferencedContinuation, ThreadReadModel
from a13n_harness_ui.storage.display import (
    DisplayArchive,
    crop_display_archive,
    prepare_display,
    read_display,
    read_display_windows,
)
from a13n_harness_ui.storage.display_directory import DirectoryPage
from a13n_harness_ui.storage.display_index import DisplayHeader
from a13n_harness_ui.storage.display_pages import PAGE_BYTES, write_span, write_tail
from a13n_harness_ui.storage.object_gc import CheckpointPruner
from a13n_harness_ui.storage.objects import ObjectKind

from .test_checkpoint_pruning import age_objects
from .test_display_archive import history
from .test_display_v2 import allowed, selected

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("migrated_databases")]


def record_reads(monkeypatch, objects):
    reads = []
    read = objects.read_model

    async def observe(ref, model):
        reads.append(ref)
        return await read(ref, model)

    monkeypatch.setattr(objects, "read_model", observe)
    return reads


async def test_large_seal_windows_preview_lookahead_and_rewind_are_local(tmp_path, monkeypatch):
    original = history(670)
    for index, item in enumerate(original.items[::2]):
        if 100 <= index < 512:
            item.content["entry"]["parts"][0]["metadata"] = {
                "harness_ui": {"thread_message": {"source_thread_id": "worker"}}
            }
        if index in (1, 513, 550):
            item.content["metadata"] = {"source_id": "target" if index == 550 else "repeated"}
    async with selected(tmp_path, monkeypatch, original) as (app, store, tid, ref, value):
        source = ref.logical_digest
        reader = store.display_reader
        objects = store.objects
        archive = value.display
        assert not archive.seals and len(archive.directory) == 6
        assert await read_display_windows(objects, archive) == [
            original.model_copy(update={"items": original.items[:-2], "completed": (), "pending_response": None}),
            archive.tail,
        ]
        blocks = [b.ref for b in archive.directory]
        reads = record_reads(monkeypatch, objects)
        owner = DisplayAccess(allowed)
        newest = await reader.read_window(owner, tid, source, limit=64)
        assert [r for r in reads if r in blocks] == blocks[-2:]
        assert newest.items[-1].ordinal == 1340
        earlier = await reader.read_window(owner, tid, source, cursor=newest.earlier_cursor, limit=64)
        assert earlier.items[-1].ordinal + 1 == newest.items[0].ordinal
        reads.clear()
        previews = await app.get_thread_input_previews(thread_id=tid, limit=100)
        assert len(previews.turns) == 100 and previews.next_cursor
        assert [r for r in reads if r in blocks] == [blocks[0], blocks[4]]
        assert all(r.object_kind != ObjectKind.display_page for r in reads)
        reads.clear()
        second = await app.get_thread_input_previews(thread_id=tid, cursor=previews.next_cursor)
        assert second.turns[0].preview == "input 512"
        assert [r for r in reads if r in blocks] == [blocks[4]]
        target = second.turns[38].turn_id
        alias = await reader.read_window(owner, tid, source, turn_id="target", limit=1)
        assert alias.turns[0].turn_id == target
        with pytest.raises(ThreadError, match="unavailable"):
            await reader.read_window(owner, tid, source, turn_id="repeated", limit=1)
        for mode in ("raw", "conversation"):
            reads.clear()
            window = await reader.read_window(
                DisplayAccess(allowed, guest=True), tid, source, turn_id=target, window=mode
            )
            assert any(t.turn_id == target for t in window.turns)
            assert all(not t.preview and t.output_preview is None for t in window.turns)
            assert not set(reads).intersection(blocks[:2])
        reads.clear()
        transcript = await app.get_thread_transcript(thread_id=tid, turn_id=target, limit=4)
        assert transcript.total == 1340 and transcript.turns[-1].input_position == 1100
        assert [r for r in reads if r in blocks] == [blocks[4]]
        reads.clear()
        reopened = await store.read_continuation(tid, ref, include_display=True, for_publication=True)
        fork = await publish_continuation(
            objects, reopened.model_copy(update={"harness_state": reopened.harness_state.fork()})
        )
        assert not set(reads).intersection(blocks)
        assert (
            await read_display_payload(objects, await objects.read_model(fork, ReferencedContinuation))
        ).directory == archive.directory
        assert await crop_display_archive(objects, reopened.display, "repeated") is None
        reads.clear()
        cut = await crop_display_archive(objects, reopened.display, "target")
        assert cut is not None and cut.directory == archive.directory[:4]
        assert [r for r in reads if r in blocks] == [blocks[4]]
        assert (await read_display(objects, cut)).items == original.items[:1100]
        _, cropped = await write_display_payload(objects, cut, checkpoint_id="rewound")
        assert cropped.next_ordinal == 1101 and cropped.turn_offset == 512
        assert cropped.anchor == original.items[1023].id


async def test_tail_directory_splits_on_encoded_bytes_and_roundtrips(tmp_path):
    original = history(120)
    for item in original.items[::2]:
        item.content["turn"]["preview"] = "\x01" * 512
    async with open_local_store(StorageSettings(data_root=tmp_path)) as store:
        objects = store.objects
        _, display = await write_display_payload(objects, DisplayArchive(tail=original), checkpoint_id="tail")
        assert not display.tail.chunks and not display.tail.turns and len(display.tail_directory) > 1
        for block in display.tail_directory:
            page = await objects.read_model(block.ref, DirectoryPage)
            assert len(page.model_dump_json().encode()) <= PAGE_BYTES
            assert sum(len(p.turns) for p in page.parts) <= 128
        assert (await restore_archive(objects, display)).tail == original
        assert [t.preview for t in await display.view(objects).overlays(1, 240)] == ["\x01" * 512] * 120


async def test_small_seals_pack_together_and_preserve_projection_boundaries(tmp_path):
    original = history(142)
    async with open_local_store(StorageSettings(data_root=tmp_path)) as store:
        objects = store.objects
        spans = []
        for index in range(140):
            start = index * 2
            history_slice = original.model_copy(update={"items": original.items[start : start + 2]})
            spans.append(
                await write_span(
                    objects,
                    history_slice,
                    first_ordinal=start + 1,
                    row_offset=start,
                    anchor=None,
                    input_keys=(str(index),),
                )
            )
        tail = original.model_copy(update={"items": original.items[280:]})
        archive = DisplayArchive(seals=tuple(spans), entry_offset=280, turn_offset=140, tail=tail)
        packed = await archive.packed(objects)
        assert [b.turns for b in packed.directory] == [128, 12]
        assert [s.chunks async for s in packed.view(objects).seals()] == [s.chunks for s in spans]
        more = await prepare_display(objects, packed)
        assert [b.turns for b in more.directory] == [128, 13]
        assert packed.directory[0] == more.directory[0] and packed.directory[-1] != more.directory[-1]
        assert (await read_display(objects, more)).items == original.items


@pytest.mark.parametrize("sidecar", [False, True])
async def test_upgrade_v2_reuses_bodies_and_adopts_once(tmp_path, monkeypatch, sidecar):
    original = history(285)
    async with selected(tmp_path, monkeypatch, original, legacy=sidecar) as (_, store, tid, ref, _):
        objects = store.objects
        manifest = await objects.read_model(ref, ReferencedContinuation)
        span = await write_span(
            objects, original.model_copy(update={"items": original.items[:-2]}), first_ordinal=1, anchor=None
        )
        tail = await write_tail(
            objects,
            original.model_copy(update={"items": original.items[-2:]}),
            first_ordinal=569,
            anchor=span.last_anchor,
            row_offset=568,
        )
        v2 = ContinuationDisplayV2(
            checkpoint_id=ref.logical_digest if sidecar else manifest.checkpoint_id,
            seals=(span,),
            tail=tail,
            next_ordinal=571,
        )
        old = (await objects.publish_model(object_kind=ObjectKind.continuation_display, value=v2)).ref
        if not sidecar:
            manifest = manifest.model_copy(update={"display": old})
            selected_ref = (await objects.publish_model(object_kind=ObjectKind.continuation, value=manifest)).ref
            await store.threads.select_continuation(
                thread_id=tid, expected=ref, replacement=selected_ref, read_model=ThreadReadModel()
            )
            ref = selected_ref
        source = ref.logical_digest
        with monkeypatch.context() as before:
            before.setattr(display_index, "PROJECTION_VERSION", 2)
            assert await store.display_index.select(
                tid, source, DisplayHeader(materialization_checked=True), old if sidecar else None
            )
        assert (tid, source) in await store.display_index.newest_missing()
        owner = DisplayAccess(allowed)
        reader = store.display_reader
        prior = await reader.read_window(owner, tid, source)
        assert (await store.read_continuation(tid, ref, include_display=True)).display.seals == (span,)
        bodies = {p.ref for p in v2.pages()}
        reads = record_reads(monkeypatch, objects)
        assert await reader.migrate_next()
        assert not bodies.intersection(reads)
        materialized = await store.display_index.sidecar(tid, source)
        assert materialized and materialized != old
        v3 = await reader._read_owned_display(materialized, source)
        assert isinstance(v3, ContinuationDisplayV3)
        assert tuple([p async for p in v3.view(objects).pages()]) == v2.pages()
        assert await reader.read_window(owner, tid, source) == prior
        assert not await store.display_index.newest_missing()
        reads.clear()
        adopted = await store.read_continuation(tid, ref, include_display=True, for_publication=True)
        assert old not in reads and bodies <= set(reads)
        reads.clear()
        replacement = await publish_continuation(objects, adopted)
        assert not bodies.intersection(reads)
        fresh = await read_display_payload(objects, await objects.read_model(replacement, ReferencedContinuation))
        assert fresh.directory == v3.directory
        objects._path_for(v3.directory[0].ref).unlink()
        fallback = await store.read_continuation(tid, ref, include_display=True, for_publication=True)
        assert await store.display_index.sidecar(tid, source) is None
        assert (await read_display(objects, fallback.display)).items == original.items


async def test_gc_reuse_and_corrupt_directory_fail_closed(tmp_path, monkeypatch):
    async with selected(tmp_path, monkeypatch, history(150)) as (_, store, tid, ref, value):
        objects = store.objects
        first = value.display.directory[0].ref
        page = await objects.read_model(first, DirectoryPage)
        replacement = await publish_continuation(objects, value)
        await store.threads.select_continuation(
            thread_id=tid, expected=ref, replacement=replacement, read_model=ThreadReadModel()
        )
        await remove_continuation(objects, ref)
        assert await objects.read_model(first, DirectoryPage) == page
        orphan = (
            await objects.publish_model(
                object_kind=ObjectKind.display_directory,
                value=page.model_copy(update={"parts": (page.parts[0].model_copy(update={"run_id": "orphan"}),)}),
            )
        ).ref
        age_objects(store, await objects.references())
        now = time()
        collector = CheckpointPruner(store.database.sessions, objects, store.layout.root, clock=lambda: now)
        assert (await collector.sweep()).candidates == 1
        previous = objects._path_for(first).stat().st_mtime
        assert (await objects.publish_model(object_kind=ObjectKind.display_directory, value=page)).ref == first
        assert objects._path_for(first).stat().st_mtime > previous
        now += 3600
        objects._path_for(first).write_bytes(b"broken")
        result = await collector.sweep()
        assert result.status == "incomplete" and not result.reclaimed and objects._path_for(orphan).exists()
        with pytest.raises(ObjectIntegrityError):
            await store.display_reader.read_window(
                DisplayAccess(allowed), tid, replacement.logical_digest, item=("import:0", 1)
            )


async def test_upgrade_legacy_tail_with_missing_counts_preserves_row_pagination(tmp_path, monkeypatch):
    original = history(140)
    async with selected(tmp_path, monkeypatch, original) as (app, store, tid, ref, _):
        objects = store.objects
        tail = await write_tail(objects, original, first_ordinal=1, row_offset=0, anchor=None)
        v2 = ContinuationDisplayV2(
            checkpoint_id="old", tail=tail.model_copy(update={"entry_count": 0, "turn_count": 0}), next_ordinal=281
        )
        sidecar, display = await upgrade_display(objects, v2, ref.logical_digest)
        assert display.tail_directory and not display.tail.chunks
        assert await store.display_index.select(
            tid, ref.logical_digest, DisplayHeader(materialization_checked=True), sidecar
        )
        outputs = SavedOutputs(store)
        for row in (1, 279):
            target = SavedOutputTarget(
                producing_thread_id=tid, source_id=ref.logical_digest, location=RootOutputLocation(message=row, part=0)
            )
            assert (await outputs.output(tid, target)).text == f"answer {row // 2}"
            pointer = next(p for p in tail.chunks if p.first_row <= row <= p.last_row)
            assert pointer in [p async for p in display.view(objects).pages(row=row)]
        assert (display.tail.entry_count, display.tail.turn_count) == (280, 140)
        assert [(b.first_row, b.row_end, b.turns) for b in display.tail_directory] == [(0, 256, 128), (256, 280, 12)]
        page = await app.get_thread_transcript(thread_id=tid, limit=2)
        assert page.total == 280 and page.entries[0].position == 278
        previews = await app.get_thread_input_previews(thread_id=tid, limit=100)
        assert previews.next_cursor
        page2 = await app.get_thread_input_previews(thread_id=tid, cursor=previews.next_cursor)
        assert len(page2.turns) == 40 and page2.turns[-1].preview == "input 139"


async def test_adoption_verifies_metadata_only_directory_pages(tmp_path, monkeypatch):
    original = history(130)
    for item in original.items[::2]:
        item.content["entry"]["parts"][0]["text"] = "q" * 1000
    async with selected(tmp_path, monkeypatch, original, legacy=True) as (_, store, tid, ref, _):
        source = ref.logical_digest
        await store.display_reader.materialize(tid, source)
        pointer = await store.display_index.sidecar(tid, source)
        display = await store.display_reader._read_owned_display(pointer, source)
        overlay_only = next(b for b in display.directory if not b.last_ordinal)
        store.objects._path_for(overlay_only.ref).unlink()
        restored = await store.read_continuation(tid, ref, include_display=True, for_publication=True)
        assert restored.display.prefix and not await store.display_index.sidecar(tid, source)


async def test_one_turn_split_across_directory_pages_has_one_preview(tmp_path, monkeypatch):
    async with open_local_store(StorageSettings(data_root=tmp_path)) as store:
        original = history(1)
        tail = await write_tail(store.objects, original, first_ordinal=1, row_offset=0, anchor=None)
        chunk = tail.chunks[0]
        chunks = tuple(
            chunk.model_copy(update={"first_ordinal": 2 * i + 1, "last_ordinal": 2 * i + 2}) for i in range(12)
        )
        tail = tail.model_copy(update={"chunks": chunks})
        monkeypatch.setattr(display_directory, "PAGE_BYTES", 2300)
        blocks = await display_directory.append_directory(store.objects, (), (tail,))
        assert len(blocks) > 1 and sum(b.turns for b in blocks) == 1
        parts = [part async for _, part in display_directory.DisplayDirectory(store.objects, blocks).preview_parts(0)]
        assert len(parts) == 1 and not parts[0].missing_overlays and parts[0].turns == tail.turns
