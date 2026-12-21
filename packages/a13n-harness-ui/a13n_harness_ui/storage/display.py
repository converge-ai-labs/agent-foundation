"""Durable display prefixes, independent of native execution snapshots."""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from functools import partial
from hashlib import sha256
from itertools import groupby

from a13n_stream_protocol.display import Item
from anyio import to_thread
from pydantic import BaseModel, ConfigDict, Field

from a13n_harness_ui.display_history import DisplayHistory, ordinary_input

from .display_pages import DisplaySpan, read_span, write_span
from .objects import ImmutableObjectStore, ObjectKind, ObjectRef


class DisplayArchive(BaseModel):
    """A sealed prefix plus the revisable final turn, selected with native state."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    prefix: ObjectRef | None = None
    entry_offset: int = Field(default=0, ge=0)
    turn_offset: int = Field(default=0, ge=0)
    tail: DisplayHistory
    seals: tuple[DisplaySpan, ...] = Field(default=(), exclude=True)
    recent_prefix: str | None = Field(default=None, exclude=True)
    sealed_prefixes: dict[str, int] = Field(default_factory=dict, exclude=True)

    @property
    def prefix_digest(self) -> str | None:
        if self.prefix is not None:
            return self.prefix.logical_digest
        if not self.seals:
            return None
        return sha256(
            "".join(page.ref.logical_digest for span in self.seals for page in span.chunks).encode()
        ).hexdigest()

    @property
    def next_ordinal(self) -> int:
        return self.seals[-1].chunks[-1].last_ordinal + 1 if self.seals else 1

    @property
    def anchor(self) -> str | None:
        return self.seals[-1].last_anchor if self.seals else None


class DisplaySegment(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    previous: ObjectRef | None = None
    display: DisplayHistory


def _split(archive: DisplayArchive) -> tuple[DisplayHistory, DisplayHistory, int, int, str | None] | None:
    from a13n_harness_ui.display_projection import optional_conversation_window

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
    recent, entry_count, turn_count = optional_conversation_window(prefix, archive.entry_offset, archive.recent_prefix)
    return prefix, tail, entry_count, turn_count, recent.model_dump_json() if recent is not None else None


async def seal_display(objects: ImmutableObjectStore, archive: DisplayArchive) -> DisplayArchive:
    """Publish reusable prefix chunks without changing any selected checkpoint.

    Called before a collector starts, never concurrently with its producer. A
    failed publication leaves the old head usable; orphan chunks are harmless.
    """
    split = await to_thread.run_sync(_split, archive)
    if split is None:
        return archive
    prefix, tail, entries, turns, recent = split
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
        recent_prefix=recent,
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
    if archive.seals:
        return [*[await read_span(objects, span) for span in archive.seals], archive.tail]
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


async def _legacy_seals(objects: ImmutableObjectStore, tip: ObjectRef) -> AsyncIterator[DisplayHistory]:
    # Previous links point backwards. Keep only references during discovery,
    # then reconstruct one original projection cut at a time in forward order.
    directory: list[tuple[ObjectRef, str | None, str]] = []
    reference: ObjectRef | None = tip
    while reference is not None:
        if reference.object_kind != ObjectKind.display_segment:
            raise ValueError("Invalid legacy display prefix")
        segment = await objects.read_model(reference, DisplaySegment)
        directory.append((reference, segment.display.run_id, str(segment.display.position)))
        reference = segment.previous
    for _, group in groupby(reversed(directory), key=lambda row: row[1:]):
        histories = [(await objects.read_model(ref, DisplaySegment)).display for ref, _, _ in group]
        yield _join_display(histories)


async def _write_seal(
    objects: ImmutableObjectStore, archive: DisplayArchive, history: DisplayHistory
) -> DisplayArchive:
    from a13n_harness_ui.display_projection import optional_conversation_window

    if not history.items:
        return archive
    _, entries, turns = await to_thread.run_sync(optional_conversation_window, history, 0, None)
    keys = await to_thread.run_sync(_display_input_boundaries, history)
    span = await write_span(
        objects,
        history,
        first_ordinal=archive.next_ordinal,
        anchor=archive.anchor,
        entry_count=entries,
        turn_count=turns,
        input_keys=tuple(keys),
        row_offset=archive.entry_offset,
    )
    result = archive.model_copy(
        update={
            "seals": (*archive.seals, span),
            "entry_offset": archive.entry_offset + entries,
            "turn_offset": archive.turn_offset + turns,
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
    if split is None:
        return archive
    prefix, tail, _, _, _ = split
    return await _write_seal(objects, archive.model_copy(update={"tail": tail}), prefix)


async def recent_display_json(objects: ImmutableObjectStore, archive: DisplayArchive) -> str | None:
    """Rebuild the legacy sparse snapshot from the last compatible cuts, without storing it."""
    from a13n_harness_ui.display_projection import optional_conversation_window

    spans: list[DisplaySpan] = []
    turns = 0
    for span in reversed(archive.seals):
        spans.append(span)
        turns += span.turn_count
        if turns >= 8:
            break
    offset = archive.entry_offset - sum(span.entry_count for span in spans)
    previous = None
    for span in reversed(spans):
        history = await read_span(objects, span)
        page, _, _ = await to_thread.run_sync(optional_conversation_window, history, offset, previous)
        if page is not None:
            previous = page.model_dump_json()
        offset += span.entry_count
    page, _, _ = await to_thread.run_sync(optional_conversation_window, archive.tail, offset, previous)
    return (
        None if page is None else page.model_copy(update={"sealed_prefixes": archive.sealed_prefixes}).model_dump_json()
    )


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
    if archive.seals:
        # A historical edit only rebuilds the affected compatibility cut. Earlier
        # page references survive unchanged; the selected suffix is discarded.
        candidates = [(index, span) for index, span in enumerate(archive.seals) if turn_key in span.input_keys]
        if len(candidates) > 1:
            return None
        if candidates and await to_thread.run_sync(
            lambda: any(
                ordinary_input(item) and turn_key in _display_input_aliases(item) for item in archive.tail.items
            )
        ):
            # The tail rejected this alias; an older match cannot resolve it.
            return None
        for index, span in candidates:
            history = await read_span(objects, span)
            prefix = await to_thread.run_sync(partial(crop, history, sealed=False))
            if prefix is not None:
                seals = archive.seals[:index]
                return DisplayArchive(
                    seals=seals,
                    tail=prefix,
                    entry_offset=sum(cut.entry_count for cut in seals),
                    turn_offset=sum(cut.turn_count for cut in seals),
                )
        return None
    if archive.prefix is None:
        return None
    display = await read_display(objects, archive)
    prefix = await to_thread.run_sync(lambda: crop(display, sealed=False))
    return None if prefix is None else DisplayArchive(tail=prefix)
