"""Durable display prefixes, independent of native execution snapshots."""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from functools import partial
from hashlib import sha256
from itertools import groupby

from a13n_stream_protocol.display import Item
from anyio import to_thread
from pydantic import BaseModel, ConfigDict, Field

from a13n_harness_ui.display_history import DisplayHistory, display_turn_key, ordinary_input

from .display_directory import DirectoryRef, DisplayDirectory, append_directory
from .display_pages import DisplaySpan, DisplayTurn, read_page, read_span, restore_turn_overlays, write_span
from .objects import ImmutableObjectStore, ObjectKind, ObjectRef


class DisplayArchive(BaseModel):
    """A sealed prefix plus the revisable final turn, selected with native state."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    prefix: ObjectRef | None = None
    entry_offset: int = Field(default=0, ge=0)
    turn_offset: int = Field(default=0, ge=0)
    tail: DisplayHistory
    directory: tuple[DirectoryRef, ...] = Field(default=(), exclude=True)
    directory_anchor: str | None = Field(default=None, exclude=True)
    # Legacy spans and newly sealed cuts are packed once before producer startup.
    seals: tuple[DisplaySpan, ...] = Field(default=(), exclude=True)
    sealed_prefixes: dict[str, int] = Field(default_factory=dict, exclude=True)

    @property
    def prefix_digest(self) -> str | None:
        if self.prefix is not None:
            return self.prefix.logical_digest
        if not self.seals and not self.directory:
            return None
        if self.directory and not self.seals and self.sealed_prefixes:
            return next(reversed(self.sealed_prefixes))
        digest = "".join(block.ref.logical_digest for block in self.directory)
        digest += "".join(page.ref.logical_digest for span in self.seals for page in span.chunks)
        return sha256(digest.encode()).hexdigest()

    @property
    def next_ordinal(self) -> int:
        if self.seals:
            return self.seals[-1].chunks[-1].last_ordinal + 1
        return next((block.last_ordinal + 1 for block in reversed(self.directory) if block.last_ordinal), 1)

    @property
    def anchor(self) -> str | None:
        return self.seals[-1].last_anchor if self.seals else self.directory_anchor

    async def packed(self, objects: ImmutableObjectStore) -> DisplayArchive:
        if not self.seals:
            return self
        blocks = await append_directory(
            objects,
            self.directory,
            self.seals,
            self.entry_offset - sum(s.entry_count for s in self.seals),
            self.turn_offset - sum(s.turn_count for s in self.seals),
        )
        return self.model_copy(update={"directory": blocks, "directory_anchor": self.anchor, "seals": ()})

    def view(self, objects: ImmutableObjectStore) -> DisplayDirectory:
        return DisplayDirectory(
            objects,
            self.directory,
            self.seals,
            row=self.entry_offset - sum(s.entry_count for s in self.seals),
            turn=self.turn_offset - sum(s.turn_count for s in self.seals),
        )


class DisplaySegment(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    previous: ObjectRef | None = None
    display: DisplayHistory


def _split(archive: DisplayArchive) -> tuple[DisplayHistory, DisplayHistory] | None:

    items = archive.tail.items
    # Keep every part of the final input group and its response in the revisable
    # suffix. A deferred/input-free resume therefore retains its existing row.
    groups: dict[str, int] = {}
    for index, item in enumerate(items):
        if ordinary_input(item):
            groups.setdefault(str(item.content.get("input_group") or item.id), index)
    if len(groups) < 2:
        return None
    boundary = _input_start(items, next(reversed(groups.values())))
    if archive.prefix is None:
        prefix_items = items[:boundary]
        parser = archive.tail.continuation
        open_items = (
            {
                item
                for scopes in (parser.open_request_items, parser.open_request_tools)
                for members in scopes.values()
                for item in members
            }
            if parser
            else set()
        )
        if any(
            item.state in {"in_progress", "waiting"}
            or item.id in open_items
            or item.content.get("response_state") == "suspended"
            or item.id == archive.tail.pending_response
            or (
                archive.tail.pending_response is not None
                and item.content.get("responseGroup") == archive.tail.pending_response
            )
            for item in prefix_items
        ):
            return None
    prefix_ids = {item.id for item in items[:boundary]}
    prefix = archive.tail.model_copy(
        update={
            "items": items[:boundary],
            "completed": tuple(key for key in archive.tail.completed if key in prefix_ids),
            "continuation": None,
            "pending_response": None,
        }
    )
    tail = archive.tail.model_copy(
        update={
            "items": items[boundary:],
            "completed": tuple(key for key in archive.tail.completed if key not in prefix_ids),
        }
    )
    return prefix, tail


def display_counts(history: DisplayHistory) -> tuple[int, int]:
    from a13n_harness_ui.display_projection import _rows, display_turns

    rows = _rows(history)
    return len(rows), len(display_turns(history, rows=rows))


async def seal_display(objects: ImmutableObjectStore, archive: DisplayArchive) -> DisplayArchive:
    """Publish reusable prefix chunks without changing any selected checkpoint.

    Called before a collector starts, never concurrently with its producer. A
    failed publication leaves the old head usable; orphan chunks are harmless.
    """
    split = await to_thread.run_sync(_split, archive)
    if split is None:
        return archive
    prefix, tail = split
    entries, turns = await to_thread.run_sync(display_counts, prefix)
    reference = archive.prefix
    completed = set(prefix.completed)
    for start in range(0, len(prefix.items), 256):
        items = prefix.items[start : start + 256]
        segment = DisplaySegment(
            previous=reference,
            display=prefix.model_copy(
                update={
                    "items": items,
                    "completed": tuple(item.id for item in items if item.id in completed),
                }
            ),
        )
        reference = (await objects.publish_model(object_kind=ObjectKind.display_segment, value=segment)).ref
    assert reference is not None
    prefixes = {**archive.sealed_prefixes, reference.logical_digest: archive.entry_offset + entries}
    return DisplayArchive(
        prefix=reference,
        entry_offset=archive.entry_offset + entries,
        turn_offset=archive.turn_offset + turns,
        tail=tail,
        sealed_prefixes=dict(list(prefixes.items())[-4:]),
    )


def _join_display(segments: Sequence[DisplayHistory]) -> DisplayHistory:
    return segments[-1].model_copy(
        update={
            "items": tuple(item for segment in segments for item in segment.items),
            "completed": tuple(key for segment in segments for key in segment.completed),
        }
    )


async def read_display_windows(objects: ImmutableObjectStore, archive: DisplayArchive) -> list[DisplayHistory]:
    """Restore each seal as projected when its absolute offsets were recorded."""
    if archive.directory or archive.seals:
        return [*[await read_span(objects, span) async for span in archive.view(objects).seals()], archive.tail]
    segments: list[DisplayHistory] = []
    reference = archive.prefix
    while reference is not None:
        if reference.object_kind is not ObjectKind.display_segment:
            raise ValueError("Display prefix must reference a display segment")
        segment = await objects.read_model(reference, DisplaySegment)
        segments.append(segment.display)
        reference = segment.previous
    segments.reverse()
    # Segments split at 256 items share the producer cut that sealed them.
    windows = [_join_display(list(group)) for _, group in groupby(segments, key=lambda d: (d.run_id, d.position))]
    return [*windows, archive.tail]


async def read_display(objects: ImmutableObjectStore, archive: DisplayArchive) -> DisplayHistory:
    return _join_display(await read_display_windows(objects, archive))


class _SegmentLink(BaseModel):
    previous: ObjectRef | None = None


class _SegmentEnvelope(BaseModel):
    payload: _SegmentLink


async def _legacy_seals(objects: ImmutableObjectStore, tip: ObjectRef) -> AsyncIterator[DisplayHistory]:
    # Discovery needs only the reverse links. Verify every object and its
    # actual predecessor in forward order before trusting the discovered path.
    directory: dict[ObjectRef, None] = {}
    reference: ObjectRef | None = tip
    while reference is not None:
        if reference.object_kind != ObjectKind.display_segment or reference in directory:
            raise ValueError("Invalid legacy display prefix")
        directory[reference] = None
        reference = (await objects.read_unverified_projection(reference, _SegmentEnvelope)).payload.previous
    histories: list[DisplayHistory] = []
    previous = None
    for ref in reversed(directory):
        segment = await objects.read_model(ref, DisplaySegment)
        if segment.previous != previous:
            raise ValueError("Inconsistent legacy display prefix")
        previous = ref
        display = segment.display
        if histories and (display.run_id, display.position) != (histories[-1].run_id, histories[-1].position):
            yield _join_display(histories)
            histories.clear()
        histories.append(display)
    if histories:
        yield _join_display(histories)


async def _write_seal(
    objects: ImmutableObjectStore, archive: DisplayArchive, history: DisplayHistory
) -> DisplayArchive:

    if not history.items:
        return archive
    span = await write_span(
        objects, history, first_ordinal=archive.next_ordinal, anchor=archive.anchor, row_offset=archive.entry_offset
    )
    span = await to_thread.run_sync(index_inputs, history, span)
    result = archive.model_copy(
        update={
            "seals": (*archive.seals, span),
            "entry_offset": archive.entry_offset + span.entry_count,
            "turn_offset": archive.turn_offset + span.turn_count,
        }
    )
    digest = result.prefix_digest
    assert digest is not None
    candidates = {**archive.sealed_prefixes, digest: result.entry_offset}
    return result.model_copy(update={"sealed_prefixes": dict(list(candidates.items())[-4:])})


async def migrate_display(objects: ImmutableObjectStore, archive: DisplayArchive) -> DisplayArchive:
    if archive.prefix is None:
        return archive
    upgraded = DisplayArchive(tail=archive.tail)
    async for history in _legacy_seals(objects, archive.prefix):
        upgraded = await _write_seal(objects, upgraded, history)
    return upgraded


async def prepare_display(objects: ImmutableObjectStore, archive: DisplayArchive) -> DisplayArchive:
    """Retire a finalized prefix of an already-selected display before starting a producer."""
    archive = await migrate_display(objects, archive)
    split = await to_thread.run_sync(_split, archive)
    if split is not None:
        prefix, tail = split
        archive = await _write_seal(objects, archive.model_copy(update={"tail": tail}), prefix)
    return await archive.packed(objects)


def _display_input_key(item: Item) -> str:
    imported = item.content.get("turn")
    if not isinstance(imported, dict):
        return str(item.content.get("input_group") or item.id)
    key = str(imported["turn_id"])
    if key.startswith("entry:") and imported.get("timestamp") is not None:
        return f"{key}@{imported['timestamp']}"
    return key


def _display_input_aliases(item: Item) -> tuple[str, str | None]:
    metadata = item.content.get("metadata")
    source = metadata.get("source_id") if isinstance(metadata, dict) else None
    return _display_input_key(item), source if isinstance(source, str) else None


def _display_input_boundaries(display: DisplayHistory) -> dict[str, int]:
    """Match archived input-group identities and their authored source aliases."""
    keys: dict[str, int] = {}
    ambiguous: set[str] = set()
    groups: dict[str, int] = {}
    for index, item in enumerate(display.items):
        if not ordinary_input(item):
            continue
        group = str(item.content.get("input_group") or item.id)
        group_start = groups.setdefault(group, index)
        for alias in _display_input_aliases(item):
            if isinstance(alias, str) and keys.setdefault(alias, group_start) != group_start:
                ambiguous.add(alias)
    return {key: index for key, index in keys.items() if key not in ambiguous}


def index_inputs[T: DisplaySpan](history: DisplayHistory, span: T) -> T:
    keys = _display_input_boundaries(history)
    if not keys:
        return span
    ordinals = {turn.turn_id: turn.input_ordinal for turn in span.turns}
    ids = [display_turn_key(history.items[index]) for index in keys.values()]
    positions = ()
    if len(ordinals) == len(span.turns) and all(key in ordinals for key in ids):
        positions = tuple(ordinals[key] for key in ids)
    return span.model_copy(update={"input_keys": tuple(keys), "input_ordinals": positions})


async def resolve_turn(view: DisplayDirectory, key: str) -> tuple[int, DisplayTurn] | None:
    """Prefer an exact turn ID. An authored alias must identify one input across all cuts."""
    aliases = []
    async for part in view.matching(key):
        for turn in part.turns:
            if turn.turn_id == key:
                return part.cut, turn
        if key in part.input_keys:
            aliases.append(part)
    if not aliases:
        # An early tail can lack both the overlay and its keys. Imported
        # aliases can also include a timestamp absent from the canonical ID.
        matches = []
        async for _, part in view.preview_parts(0):
            if part.missing_overlays and (
                not part.input_keys
                or (key.startswith("entry:") and any(alias.startswith(f"{key}@") for alias in part.input_keys))
            ):
                span = await anext(view.cuts(cut=part.cut))
                matches.extend(
                    (span.cut, t) for t in await restore_turn_overlays(view.objects, span) if t.turn_id == key
                )
        return matches[0] if len(matches) == 1 else None
    if len(aliases) != 1:
        return None
    part = aliases[0]
    if part.input_ordinals:
        ordinal = part.input_ordinals[part.input_keys.index(key)]
        if part.missing_overlays:
            span = await anext(view.cuts(cut=part.cut))
            turns = tuple(t for t in await restore_turn_overlays(view.objects, span) if t.input_ordinal == ordinal)
        else:
            turns = await view.overlays(ordinal, ordinal)
        return (part.cut, turns[0]) if turns else None
    # v2 stored the set of unambiguous aliases, without their coordinates.
    span = await anext(view.cuts(cut=part.cut))
    history = await read_span(view.objects, span)
    boundary = _display_input_boundaries(history).get(key)
    if boundary is None:
        return None
    turn_id = display_turn_key(history.items[boundary])
    overlays = await restore_turn_overlays(view.objects, span) if span.missing_overlays else span.turns
    return next(((span.cut, t) for t in overlays if t.turn_id == turn_id), None)


def _input_start(items: Sequence[Item], boundary: int) -> int:
    group = items[boundary].content.get("input_group")
    # The composer can emit hidden parts before its first visible part. Keep
    # the Run header with those parts, but never cross the prior Run's end.
    for index in range(boundary - 1, -1, -1):
        item = items[index]
        if item.content.get("type") == "RUN_STARTED":
            boundary = index
            break
        if (group is not None and item.content.get("input_group") == group) or (
            item.kind == "observation"
            and "entry" not in item.content
            and item.content.get("type") not in {"RUN_FINISHED", "RUN_ERROR"}
        ):
            boundary = index
            continue
        break
    return boundary


def _before_display_input(display: DisplayHistory, start: int) -> DisplayHistory:
    items = display.items[:start]
    ids = {item.id for item in items}
    return DisplayHistory(
        items=items,
        position=display.position,
        completed=tuple(key for key in display.completed if key in ids),
    )


async def crop_display_archive(
    objects: ImmutableObjectStore, archive: DisplayArchive, turn_key: str
) -> DisplayArchive | None:
    """Crop before a selected native input, reusing sealed turns on tail edits."""

    def crop(display: DisplayHistory, *, sealed: bool) -> DisplayHistory | None:
        boundary = _display_input_boundaries(display).get(turn_key)
        if boundary is None:
            return None
        start = _input_start(display.items, boundary)
        if sealed:
            # An authored alias can occur in an earlier sealed turn. Older
            # archives may also have sealed hidden parts before the Run input.
            first = display.items[start].content
            if _display_input_key(display.items[boundary]) != turn_key or (
                start == 0 and "entry" not in first and first.get("type") != "RUN_STARTED"
            ):
                return None
        return _before_display_input(display, start)

    tail = await to_thread.run_sync(lambda: crop(archive.tail, sealed=archive.prefix_digest is not None))
    if tail is not None:
        return archive.model_copy(update={"tail": tail})
    if archive.directory or archive.seals:
        view = archive.view(objects)
        candidates = {part.cut async for part in view.matching(turn_key) if turn_key in part.input_keys}
        if len(candidates) != 1 or await to_thread.run_sync(
            lambda: any(
                ordinary_input(item) and turn_key in _display_input_aliases(item) for item in archive.tail.items
            )
        ):
            return None
        cut = candidates.pop()
        span = await anext(view.cuts(cut=cut))
        history = await read_span(objects, span)
        prefix = await to_thread.run_sync(partial(crop, history, sealed=False))
        if prefix is None:
            return None
        # Retain whole blocks. Repack only the mixed block at the cut.
        kept = tuple(b for b in archive.directory if b.last_cut < cut)
        if len(kept) < len(archive.directory):
            partial_block = await view.load(archive.directory[len(kept)])
            before = tuple(p for p in partial_block if p.cut < cut)
            if before:
                kept += await append_directory(objects, (), before)
        seals = tuple(s for s in archive.seals if s.chunks[0].first_ordinal < cut)
        anchor = None
        if kept:
            # The first item following the retained prefix names its previous work anchor.
            first = (await read_page(objects, span.chunks[0])).items[0]
            metadata = first.content.get("metadata")
            if isinstance(metadata, dict) and isinstance(work_id := metadata.get("a13n.work_id"), str):
                anchor = work_id
        return DisplayArchive(
            directory=kept,
            directory_anchor=anchor,
            seals=seals,
            tail=prefix,
            entry_offset=span.row_offset,
            turn_offset=span.turn_offset,
        )
    if archive.prefix is None:
        return None
    display = await read_display(objects, archive)
    prefix = await to_thread.run_sync(lambda: crop(display, sealed=False))
    return None if prefix is None else DisplayArchive(tail=prefix)
