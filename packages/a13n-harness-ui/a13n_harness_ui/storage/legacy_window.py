"""Exact display coordinates while a legacy root is being materialized."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from itertools import groupby

from anyio import Lock, to_thread

from a13n_harness_ui.display_history import DisplayHistory

from .display import DisplayArchive, DisplaySegment, _join_display
from .display_pages import DisplayPage, DisplayTurn, project_range, projected_extent
from .objects import ImmutableObjectStore, ObjectKind, ObjectRef


@dataclass(frozen=True, slots=True)
class _Cut:
    refs: tuple[ObjectRef, ...]
    first: int
    end: int
    anchor: str | None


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
        segments.append(((history.run_id, history.position), ref, projected_extent(history)))
        ref = segment.previous
    cuts = []
    ordinal = 1
    anchor = None
    for _, group in groupby(reversed(segments), key=lambda row: row[0]):
        first, inherited = ordinal, anchor
        refs = []
        for _, reference, (size, last_anchor) in group:
            refs.append(reference)
            ordinal += size
            if last_anchor is not None:
                anchor = last_anchor
        cuts.append(_Cut(tuple(refs), first, ordinal, inherited))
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

    async def tail_pages(
        self, objects: ImmutableObjectStore, first: int, limit: int
    ) -> AsyncIterator[tuple[DisplayPage, tuple[DisplayTurn, ...]]]:
        """Read at most `limit` intersecting legacy cuts, one at a time, newest first."""
        for cut in reversed(self.cuts):
            if cut.end <= first or not limit:
                break
            if cut.first < cut.end:
                pages, turns = await to_thread.run_sync(self._read_cut, objects, cut, first, cut.end - 1)
                for page in reversed(pages):
                    if not limit:
                        return
                    yield page, turns
                    limit -= 1

    def _read_cut(
        self, objects: ImmutableObjectStore, cut: _Cut, first: int, last: int
    ) -> tuple[list[DisplayPage], tuple[DisplayTurn, ...]]:
        history = self.tail
        if cut.refs:
            history = _join_display([objects._read_model(ref, DisplaySegment, None).display for ref in cut.refs])
        return project_range(objects, history, cut.first, cut.anchor, first, last)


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
        size, _ = await to_thread.run_sync(projected_extent, archive.tail)
        end = start + size
        return LegacyWindow((*cuts, _Cut((), start, end, anchor)), archive.tail, end)
