"""Immutable display directory pages. A projection cut can cross physical pages in either direction."""

from __future__ import annotations

from base64 import b64encode
from bisect import bisect_left
from collections.abc import AsyncIterator, Iterator, Sequence
from hashlib import sha256
from itertools import chain, groupby, pairwise
from typing import Self

from anyio import to_thread
from pydantic import BaseModel, ConfigDict, Field, model_validator

from a13n_harness_ui.errors import ObjectIntegrityError

from .display_pages import PAGE_BYTES, DisplayPageRef, DisplaySpan, DisplayTurn
from .objects import ImmutableObjectStore, ObjectKind, ObjectRef

DIRECTORY_TURNS = 128


class Fragment(DisplaySpan):
    """Slices of one independently projectable cut within an original seal."""

    seal: int
    cut: int
    row_offset: int
    turn_offset: int

    # A partial legacy overlay is different from a physical slice with no turns.
    missing_overlays: bool = Field(default=False, exclude_if=lambda value: not value)

    @property
    def raw_count(self) -> int:
        if self.missing_overlays:
            return self.turn_count if self.chunks and self.chunks[0].first_ordinal == self.cut else 0
        return len(self.turns)


def fragments(spans: Sequence[DisplaySpan], row: int = 0, turn: int = 0) -> Iterator[Fragment]:
    for span in spans:
        if isinstance(span, Fragment):
            yield span
        elif span.chunks:
            yield Fragment(
                **{name: getattr(span, name) for name in DisplaySpan.model_fields},
                seal=span.chunks[0].first_ordinal,
                cut=span.chunks[0].first_ordinal,
                row_offset=row,
                turn_offset=turn,
                missing_overlays=len(span.turns) != span.turn_count,
            )
        row += span.entry_count
        turn += span.turn_count


def _fingerprint(key: str) -> str:
    # A negative index only: a hit always requires comparing the stored identifier.
    return b64encode(sha256(key.encode()).digest()[:3]).decode()


class DirectoryRef(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    ref: ObjectRef
    first_cut: int
    last_cut: int
    first_row: int
    row_end: int
    first_ordinal: int
    last_ordinal: int
    first_input: int
    input_end: int
    turns: int = Field(ge=0)
    has_inputs: bool
    keys: str

    @model_validator(mode="after")
    def check_kind(self) -> Self:
        if self.ref.object_kind != ObjectKind.display_directory:
            raise ValueError("Invalid display directory edge")
        return self


class DirectoryPage(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    parts: tuple[Fragment, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def check_bounds(self) -> Self:
        for part in self.parts:
            if part.input_ordinals and len(part.input_keys) != len(part.input_ordinals):
                raise ValueError("Incomplete display input coordinates")
        chunks = [chunk for part in self.parts for chunk in part.chunks]
        if any(a.last_ordinal + 1 != b.first_ordinal for a, b in pairwise(chunks)):
            raise ValueError("Non-contiguous display body pages")
        if sum(len(p.turns) for p in self.parts) > DIRECTORY_TURNS or len(self.model_dump_json().encode()) > PAGE_BYTES:
            raise ValueError("Oversize display directory page")
        return self

    def index(self, ref: ObjectRef) -> DirectoryRef:
        first, last = self.parts[0], self.parts[-1]
        turns = [turn for part in self.parts for turn in part.turns]
        chunks = [chunk for part in self.parts for chunk in part.chunks]
        keys = {key for part in self.parts for key in part.input_keys}
        keys.update(turn.turn_id for turn in turns)
        return DirectoryRef(
            ref=ref,
            first_cut=first.cut,
            last_cut=last.cut,
            first_row=first.row_offset,
            row_end=last.row_offset + last.entry_count,
            first_ordinal=chunks[0].first_ordinal if chunks else 0,
            last_ordinal=chunks[-1].last_ordinal if chunks else 0,
            first_input=turns[0].input_ordinal if turns else 0,
            input_end=turns[-1].end_ordinal if turns else 0,
            turns=sum(p.raw_count for p in self.parts),
            has_inputs=any(p.missing_overlays for p in self.parts)
            or any(t.schedule_origin is None and not t.thread_message for t in turns),
            keys="".join(sorted({_fingerprint(key) for key in keys})),
        )


def _split(part: Fragment) -> Iterator[tuple[Fragment, int]]:
    # A body page can cross an input boundary. Assign it once, to the block
    # containing its first item. Body and overlay ranges are indexed separately.
    arrays = (part.turns, part.chunks, part.input_keys, part.input_ordinals)
    size = max(map(len, arrays))
    if len(part.turns) <= DIRECTORY_TURNS:
        cost = len(part.model_dump_json().encode()) + 1
        if cost + 12 <= PAGE_BYTES:
            yield part, cost
            return
        if size <= 1:
            raise ValueError("Display directory entry exceeds the bounded page limit")
    count = len(part.turns)
    middle = min(DIRECTORY_TURNS, count // 2) if count > 1 else 0
    if count > DIRECTORY_TURNS:
        middle = ((count - 1) // (2 * DIRECTORY_TURNS) + 1) * DIRECTORY_TURNS
    ordinal = part.turns[middle].input_ordinal if middle else 0
    if middle:
        chunks = bisect_left(part.chunks, ordinal, key=lambda page: page.first_ordinal)
        keys = len(part.input_keys) * middle // count
    else:
        chunks = len(part.chunks) // 2
        keys = len(part.input_keys) // 2
    # One stored item per row proves that no row groups, imported parts or
    # timing observations straddle this boundary. Other cuts rejoin before
    # compatibility projection. Both kinds keep the original seal identity.
    independent = bool(
        middle
        and chunks
        and chunks < len(part.chunks)
        and part.chunks[chunks].first_ordinal == ordinal
        and part.chunks[0].first_ordinal == part.cut
        and part.entry_count == part.chunks[-1].last_ordinal - part.cut + 1
        and not part.missing_overlays
        and part.turn_count == count
        and (
            not part.input_keys
            or part.input_ordinals
            or (
                len(part.input_keys) == count
                and all(
                    k == t.turn_id or k.startswith(t.turn_id + "@")
                    for k, t in zip(part.input_keys, part.turns, strict=True)
                )
            )
        )
    )
    if independent and part.input_ordinals:
        keys = bisect_left(part.input_ordinals, ordinal)
    for offset in (0, 1):
        update: dict[str, object] = {
            name: values[:pos] if not offset else values[pos:]
            for name, values, pos in zip(
                ("turns", "chunks", "input_keys", "input_ordinals"), arrays, (middle, chunks, keys, keys), strict=True
            )
        }
        if independent:
            rows = ordinal - part.cut
            if offset:
                update.update(
                    cut=ordinal,
                    row_offset=part.row_offset + rows,
                    turn_offset=part.turn_offset + middle,
                    entry_count=part.entry_count - rows,
                    turn_count=count - middle,
                )
            else:
                update.update(entry_count=rows, turn_count=middle)
        yield from _split(part.model_copy(update=update))


async def append_directory(
    objects: ImmutableObjectStore,
    blocks: tuple[DirectoryRef, ...],
    spans: Sequence[DisplaySpan],
    row: int = 0,
    turn: int = 0,
) -> tuple[DirectoryRef, ...]:
    if not spans:
        return blocks
    pending: tuple[Fragment, ...] = ()
    if blocks and blocks[-1].turns < DIRECTORY_TURNS:
        pending = await read_directory(objects, blocks[-1])
        blocks = blocks[:-1]

    def publish() -> tuple[DirectoryRef, ...]:
        result = list(blocks)
        parts: list[Fragment] = []
        turns, size = 0, 12

        def flush() -> None:
            page = DirectoryPage(parts=tuple(parts))
            ref = objects.publish_model_sync(object_kind=ObjectKind.display_directory, value=page).ref
            result.append(page.index(ref))
            parts.clear()

        for span in chain(pending, fragments(spans, row, turn)):
            for part, cost in _split(span):
                if turns + len(part.turns) > DIRECTORY_TURNS or size + cost > PAGE_BYTES:
                    flush()
                    turns, size = 0, 12
                parts.append(part)
                size += cost
                turns += len(part.turns)
        if parts:
            flush()
        return tuple(result)

    return await to_thread.run_sync(publish)


async def read_directory(objects: ImmutableObjectStore, block: DirectoryRef) -> tuple[Fragment, ...]:
    page = await objects.read_model(block.ref, DirectoryPage)
    if page.index(block.ref) != block:
        raise ObjectIntegrityError("Invalid display directory range.", code="object_payload_incompatible")
    return page.parts


def join_cut(parts: Sequence[Fragment]) -> Fragment:
    if len(parts) == 1:
        return parts[0]
    return parts[0].model_copy(
        update={
            "chunks": tuple(chunk for part in parts for chunk in part.chunks),
            "turns": tuple(turn for part in parts for turn in part.turns),
            "input_keys": tuple(key for part in parts for key in part.input_keys),
            "input_ordinals": tuple(o for part in parts for o in part.input_ordinals),
            "entry_count": parts[-1].row_offset + parts[-1].entry_count - parts[0].row_offset,
            "turn_count": parts[-1].turn_offset + parts[-1].turn_count - parts[0].turn_offset,
        }
    )


class DisplayDirectory:
    """One request's view of immutable blocks and the small inline tail (or v2 spans)."""

    def __init__(
        self,
        objects: ImmutableObjectStore,
        blocks: tuple[DirectoryRef, ...],
        inline: Sequence[DisplaySpan] = (),
        *,
        row: int = 0,
        turn: int = 0,
    ):
        self.objects = objects
        self.blocks = blocks
        self.inline = tuple(fragments(inline, row, turn))
        self._cache: dict[ObjectRef, tuple[Fragment, ...]] = {}

    async def load(self, block: DirectoryRef) -> tuple[Fragment, ...]:
        if block.ref not in self._cache:
            self._cache[block.ref] = await read_directory(self.objects, block)
        return self._cache[block.ref]

    async def pages(
        self, first: int = 1, last: int | None = None, *, reverse: bool = False, row: int | None = None
    ) -> AsyncIterator[DisplayPageRef]:
        blocks = [
            b
            for b in self.blocks
            if b.last_ordinal >= first
            and (last is None or b.first_ordinal <= last)
            and (row is None or b.first_row <= row < b.row_end)
        ]
        ordered = [*blocks, None]
        for block in reversed(ordered) if reverse else ordered:
            parts = self.inline if block is None else await self.load(block)
            for part in reversed(parts) if reverse else parts:
                for chunk in reversed(part.chunks) if reverse else part.chunks:
                    if chunk.last_ordinal >= first and (last is None or chunk.first_ordinal <= last):
                        yield chunk

    async def overlays(self, first: int, last: int) -> tuple[DisplayTurn, ...]:
        parts = [
            part
            for block in self.blocks
            if block.input_end > first and block.first_input <= last
            for part in await self.load(block)
        ]
        return tuple(
            t
            for part in chain(parts, self.inline)
            for t in part.turns
            if t.input_ordinal <= last and t.end_ordinal > first
        )

    async def preview_parts(self, start: int, *, reverse: bool = False) -> AsyncIterator[tuple[int, Fragment]]:
        if reverse:
            position = sum(block.turns for block in self.blocks) + sum(part.raw_count for part in self.inline)
            for block in chain((None,), reversed(self.blocks)):
                if block is not None and (position - block.turns > start or not block.has_inputs):
                    position -= block.turns
                    continue
                for part in reversed(self.inline if block is None else await self.load(block)):
                    count = part.raw_count
                    position -= count
                    if count and position <= start:
                        yield position, part
            return
        position = 0
        for block in (*self.blocks, None):
            if block is not None and (position + block.turns <= start or not block.has_inputs):
                position += block.turns
                continue
            for part in self.inline if block is None else await self.load(block):
                if part.raw_count and position + part.raw_count > start:
                    yield position, part
                position += part.raw_count

    async def matching(self, key: str) -> AsyncIterator[Fragment]:
        fingerprint = _fingerprint(key)
        for block in self.blocks:
            if fingerprint in block.keys:
                for part in await self.load(block):
                    yield part
        for part in self.inline:
            yield part

    async def cuts(
        self, *, lower: int = 0, upper: int | None = None, cut: int | None = None, start_index: int = 0
    ) -> AsyncIterator[Fragment]:
        # A projection can span blocks. Start at the first block of the cut
        # containing the requested turn, including any preceding body refs.
        skip_before = 0
        if start_index:
            for block in self.blocks:
                skip_before = block.first_cut
                if start_index < block.turns:
                    break
                start_index -= block.turns
        pending: list[Fragment] = []
        for block in (*self.blocks, None):
            if block is not None and (
                block.last_cut < skip_before
                or (lower and block.row_end <= lower)
                or (upper is not None and block.first_row >= upper)
                or (cut is not None and not block.first_cut <= cut <= block.last_cut)
            ):
                continue
            if pending and (block is None or block.first_cut != pending[0].cut):
                yield join_cut(pending)
                pending.clear()
            parts = self.inline if block is None else await self.load(block)
            for key, group in groupby(parts, key=lambda part: part.cut):
                if cut is not None and key != cut:
                    continue
                if pending and pending[0].cut != key:
                    yield join_cut(pending)
                    pending.clear()
                pending.extend(group)
        if pending:
            yield join_cut(pending)

    async def seals(self) -> AsyncIterator[Fragment]:
        pending: list[Fragment] = []
        async for part in self.cuts():
            if pending and pending[0].seal != part.seal:
                yield join_cut(pending)
                pending.clear()
            pending.append(part)
        if pending:
            yield join_cut(pending)
