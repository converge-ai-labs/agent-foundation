"""Exact display coordinates while a legacy root is being materialized."""

from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
from itertools import groupby

from a13n_stream_protocol.display import Item
from anyio import Lock, to_thread

from a13n_harness_ui.display_history import DisplayHistory, display_turn_key, ordinary_input

from .display import DisplayArchive, DisplaySegment, _join_display
from .display_pages import (
    PAGE_ITEMS,
    DisplayField,
    DisplayPage,
    DisplayTurn,
    _externalize,
    _prepare,
    _project_span,
    project_range,
    projected_extent,
)
from .objects import ImmutableObjectStore, ObjectKind, ObjectRef


@dataclass(frozen=True, slots=True)
class _Cut:
    refs: tuple[ObjectRef, ...]
    first: int
    end: int
    anchor: str | None

    turn_keys: frozenset[str]


def _coordinates(history: DisplayHistory) -> tuple[int, str | None, frozenset[str]]:
    size, anchor = projected_extent(history)
    # A grouped input can start with a non-ordinary user fragment. These are
    # candidate keys; the cut's turn projection still verifies the exact ID.
    keys = frozenset(
        display_turn_key(item)
        for item in history.items
        if ordinary_input(item) or (item.kind == "text_message" and item.content.get("role") == "user")
    )
    return size, anchor, keys


def _directory(objects: ImmutableObjectStore, tip: ObjectRef) -> tuple[tuple[_Cut, ...], str | None]:
    # V1 records row offsets, not item ordinals. Imports can expand into
    # multiple parts. Retain only coordinates and references, never old bodies.
    segments = []
    ref: ObjectRef | None = tip
    while ref is not None:
        if ref.object_kind != ObjectKind.display_segment:
            raise ValueError("Invalid legacy display prefix")
        segment = objects._read_model(ref, DisplaySegment, None)
        history = segment.display
        segments.append(((history.run_id, history.position), ref, _coordinates(history)))
        ref = segment.previous
    cuts = []
    ordinal = 1
    anchor = None
    for _, group in groupby(reversed(segments), key=lambda row: row[0]):
        first, inherited = ordinal, anchor
        refs = []
        keys: set[str] = set()
        for _, reference, (size, last_anchor, turn_keys) in group:
            refs.append(reference)
            keys.update(turn_keys)
            ordinal += size
            if last_anchor is not None:
                anchor = last_anchor
        cuts.append(_Cut(tuple(refs), first, ordinal, inherited, frozenset(keys)))
    return tuple(cuts), anchor


@dataclass(frozen=True, slots=True)
class LegacyWindow:
    cuts: tuple[_Cut, ...]
    tail: DisplayHistory
    next_ordinal: int

    def read(self, objects: ImmutableObjectStore, first: int, last: int) -> tuple[list[DisplayPage], list[DisplayTurn]]:
        pages = []
        turns = []
        for cut in self.cuts:
            if cut.first > last or cut.end <= first or cut.first == cut.end:
                continue
            cut_pages, cut_turns = self._read_cut(objects, cut, first, last)
            pages.extend(cut_pages)
            turns.extend(cut_turns)
        return pages, turns

    def page_bounds(self, ordinal: int) -> tuple[int, int]:
        """Cut-relative pages are stable whether traversed forward, backward, or from a jump."""
        cut = self.cuts[bisect_right(self.cuts, ordinal, key=lambda value: value.end)]
        first = ordinal - (ordinal - cut.first) % PAGE_ITEMS
        return first, min(cut.end - 1, first + PAGE_ITEMS - 1)

    async def find_turn(self, objects: ImmutableObjectStore, turn_id: str) -> DisplayTurn | None:
        for cut in reversed(self.cuts):
            if turn_id not in cut.turn_keys or cut.first == cut.end:
                continue
            _, turns = await to_thread.run_sync(self._read_cut, objects, cut, cut.first, cut.first - 1)
            if (target := next((turn for turn in turns if turn.turn_id == turn_id), None)) is not None:
                return target
        return None

    def _read_cut(
        self, objects: ImmutableObjectStore, cut: _Cut, first: int, last: int
    ) -> tuple[list[DisplayPage], tuple[DisplayTurn, ...]]:
        return project_range(objects, self._history(objects, cut), cut.first, cut.anchor, first, last)

    def _history(self, objects: ImmutableObjectStore, cut: _Cut) -> DisplayHistory:
        if not cut.refs:
            return self.tail
        return _join_display([objects._read_model(ref, DisplaySegment, None).display for ref in cut.refs])


@dataclass(frozen=True, slots=True)
class _ConversationCut:
    items: list[Item]
    turns: tuple[DisplayTurn, ...]
    page_heads: tuple[tuple[str | None, str | None], ...]


class LegacyConversationPages:
    """Reuse projected cuts on the two sides of one bounded conversation scan."""

    def __init__(self, objects: ImmutableObjectStore, window: LegacyWindow) -> None:
        self._objects, self._window = objects, window
        self._cuts: dict[int, _ConversationCut] = {}

    async def read(self, first: int, last: int) -> tuple[DisplayPage, tuple[DisplayTurn, ...]]:
        return await to_thread.run_sync(self._read, first, last)

    def _read(self, first: int, last: int) -> tuple[DisplayPage, tuple[DisplayTurn, ...]]:
        window = self._window
        cut = window.cuts[bisect_right(window.cuts, first, key=lambda value: value.end)]
        projected = self._cuts.pop(cut.first, None)
        if projected is None:
            items, turns, _, _ = _project_span(window._history(self._objects, cut), cut.first, 0)
            heads = []
            anchor, run_id = cut.anchor, None
            for offset, item in enumerate(items):
                if offset % PAGE_ITEMS == 0:
                    heads.append((anchor, run_id))
                _, anchor, run_id = _prepare(item, cut.first + offset, anchor, run_id)
            projected = _ConversationCut(items, turns, tuple(heads))
            if len(self._cuts) == 2:
                del self._cuts[next(iter(self._cuts))]
        self._cuts[cut.first] = projected

        items = []
        fields: dict[str, tuple[DisplayField, ...]] = {}
        offset = first - cut.first
        anchor, run_id = projected.page_heads[offset // PAGE_ITEMS]
        for ordinal, raw in enumerate(projected.items[offset : last - cut.first + 1], first):
            prepared, anchor, run_id = _prepare(raw, ordinal, anchor, run_id)
            item, edges = _externalize(self._objects, prepared)
            items.append(item)
            if edges:
                fields[item.id] = edges
        return DisplayPage(items=tuple(items), fields=fields), projected.turns


class LegacyWindows:
    """Coalesce simultaneous opens and reuse the scan for scrolling and hydration."""

    def __init__(self, objects: ImmutableObjectStore) -> None:
        self._objects = objects
        self._directories: dict[ObjectRef, tuple[tuple[_Cut, ...], str | None]] = {}
        self._locks: dict[ObjectRef, Lock] = {}

    async def open(self, archive: DisplayArchive) -> LegacyWindow:
        tip = archive.prefix
        cuts: tuple[_Cut, ...] = ()
        anchor = None
        if tip is not None:
            lock = self._locks.setdefault(tip, Lock())
            async with lock:
                try:
                    if tip not in self._directories:
                        self._directories[tip] = await to_thread.run_sync(_directory, self._objects, tip)
                        if len(self._directories) > 8:
                            self._directories.pop(next(iter(self._directories)))
                    cuts, anchor = self._directories[tip]
                finally:
                    self._locks.pop(tip, None)
        start = cuts[-1].end if cuts else 1
        size, _, keys = await to_thread.run_sync(_coordinates, archive.tail)
        end = start + size
        return LegacyWindow((*cuts, _Cut((), start, end, anchor, keys)), archive.tail, end)
