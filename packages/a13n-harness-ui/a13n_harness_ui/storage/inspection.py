"""Indexed, replaceable inspection data; never a source for execution restore."""

from __future__ import annotations

import json
from collections.abc import Sequence
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from hashlib import blake2b

import zstandard
from anyio import move_on_after, to_thread
from sqlalchemy import delete, func, or_, select, text, update
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from a13n_harness_ui.errors import ThreadError

from .database import DatabaseSessions, short_session, try_write_transaction, write_transaction
from .models import (
    ThreadInspectionRecord,
    ThreadRecord,
    TranscriptEntryRecord,
    TranscriptToolCallRecord,
    TranscriptTurnRecord,
)
from .repositories import child_display_source, latest_child_checkpoint_query

INSPECTION_VERSION = 9
_DEFAULT_INSPECTION_CACHE_BYTES = 128 * 1024 * 1024
_DEFAULT_KEEP_RECENT = 64
_ACCESS_REFRESH_INTERVAL = timedelta(hours=1)


@dataclass(frozen=True)
class InspectionHeader:
    source_id: str
    message_count: int
    turn_count: int
    metadata_json: str


@dataclass(frozen=True)
class InspectionTurn:
    turn_id: str
    input_position: int
    end_position: int
    value_json: str


@dataclass(frozen=True)
class InspectionData:
    metadata_json: str
    entries: tuple[str, ...]
    turns: tuple[InspectionTurn, ...]
    entry_offset: int = 0
    turn_offset: int = 0
    sealed_prefix_digest: str | None = None


def _entry_flags(raw_json: str) -> tuple[bool, tuple[str, ...]]:
    try:
        parsed = json.loads(raw_json)
    except ValueError:
        return False, ()
    parts = parsed.get("parts") if isinstance(parsed, dict) else None
    if not isinstance(parts, list):
        return False, ()
    has_title = False
    tool_calls: list[str] = []
    seen_calls: set[str] = set()
    for part in parts:
        if not isinstance(part, dict):
            continue
        kind = part.get("kind")
        if kind == "tool_call":
            call_id = part.get("tool_call_id")
            if isinstance(call_id, str) and call_id and call_id not in seen_calls:
                seen_calls.add(call_id)
                tool_calls.append(call_id)
        if has_title:
            continue
        raw_metadata = part.get("metadata")
        metadata = raw_metadata if isinstance(raw_metadata, dict) else {}
        if metadata.get("a13n.context") in ("handoff", "compaction"):
            continue
        raw_hui = metadata.get("harness_ui")
        hui = raw_hui if isinstance(raw_hui, dict) else {}
        if hui.get("mcp_app_context") or hui.get("long_text_skipped"):
            continue
        text_value = part.get("text")
        has_text = isinstance(text_value, str) and text_value.strip(" \t\n\r") != ""
        if kind == "assistant" and has_text:
            has_title = True
        elif kind in ("user", "media") and metadata.get("a13n.steering-source", "user") == "user":
            display = metadata.get("display", 1)
            visible = display is not False and display != 0
            attachment = hui.get("attachment")
            has_attachment = isinstance(attachment, dict) and attachment.get("attachment_id") is not None
            skills = hui.get("selected_skills")
            has_skills = isinstance(skills, list) and len(skills) > 0
            if (visible and (has_text or kind == "media")) or has_attachment or has_skills:
                has_title = True
    return has_title, tuple(tool_calls)


def _decompress_entries(blobs: Sequence[bytes]) -> tuple[str, ...]:
    if not blobs:
        return ()
    decompressor = zstandard.ZstdDecompressor()
    return tuple(decompressor.decompress(blob).decode("utf-8") for blob in blobs)


def _selected_source(session: Session, thread: ThreadRecord) -> str:
    if thread.parent_thread_id is not None:
        selected = session.scalar(
            latest_child_checkpoint_query(thread.thread_id).with_only_columns(child_display_source())
        )
        return selected or f"initial:{thread.initial_state_digest}"
    return thread.continuation_digest or f"initial:{thread.initial_state_digest}"


def _header_key(record: ThreadInspectionRecord | None) -> tuple[str, int] | None:
    return (record.source_id, record.version) if record is not None else None


def _changed_rows(
    thread_id: str,
    data: InspectionData,
    existing_entries: Sequence[tuple[int, str, int]],
    turns: Sequence[tuple[int, str, int, int, str]],
) -> tuple[list[dict[str, object]], list[int], list[dict[str, object]], list[dict[str, object]], int]:
    old_entries = {position: (digest, size) for position, digest, size in existing_entries}
    tail_start = data.entry_offset + len(data.entries)
    byte_delta = -sum(size for position, _, size in existing_entries if position >= tail_start)
    old_turns = {position: InspectionTurn(turn_id, start, end, value) for position, turn_id, start, end, value in turns}
    compressor = zstandard.ZstdCompressor(level=1)
    changed_entries: list[dict[str, object]] = []
    changed_positions: list[int] = []
    changed_tool_calls: list[dict[str, object]] = []
    for position, value in enumerate(data.entries, data.entry_offset):
        raw = value.encode("utf-8")
        digest = blake2b(raw, digest_size=16).hexdigest()
        old_digest, old_size = old_entries.get(position, (None, 0))
        if old_digest == digest:
            continue
        compressed = compressor.compress(raw)
        byte_delta += len(compressed) - old_size
        has_title, tool_call_ids = _entry_flags(value)
        changed_entries.append(
            {
                "thread_id": thread_id,
                "position": position,
                "value_zstd": compressed,
                "value_digest": digest,
                "has_title_context": has_title,
            }
        )
        changed_positions.append(position)
        for call_id in tool_call_ids:
            changed_tool_calls.append({"thread_id": thread_id, "tool_call_id": call_id, "position": position})
    changed_turns: list[dict[str, object]] = [
        {
            "thread_id": thread_id,
            "position": position,
            "turn_id": turn.turn_id,
            "input_position": turn.input_position,
            "end_position": turn.end_position,
            "value_json": turn.value_json,
        }
        for position, turn in enumerate(data.turns, data.turn_offset)
        if old_turns.get(position) != turn
    ]
    return changed_entries, changed_positions, changed_tool_calls, changed_turns, byte_delta


class InspectionRepository:
    def __init__(self, sessions: DatabaseSessions) -> None:
        self._sessions = sessions

    async def sealed_prefix(self, thread_id: str) -> str | None:
        async with short_session(self._sessions) as session:
            return await session.scalar(
                select(ThreadInspectionRecord.sealed_prefix_digest).where(
                    ThreadInspectionRecord.thread_id == thread_id, ThreadInspectionRecord.version == INSPECTION_VERSION
                )
            )

    async def header(self, thread_id: str, source_id: str) -> InspectionHeader | None:
        async with short_session(self._sessions) as session:
            record = await session.get(ThreadInspectionRecord, thread_id)
            if record is None or record.source_id != source_id or record.version != INSPECTION_VERSION:
                return None
            header = InspectionHeader(record.source_id, record.message_count, record.turn_count, record.metadata_json)
            accessed_at = record.accessed_at
        now = datetime.now(UTC)
        cutoff = now - _ACCESS_REFRESH_INTERVAL
        if accessed_at is None or accessed_at < cutoff:
            table = ThreadInspectionRecord

            def touch(session: Session) -> None:
                session.execute(
                    update(table)
                    .where(
                        table.thread_id == thread_id,
                        table.source_id == source_id,
                        table.version == INSPECTION_VERSION,
                        or_(table.accessed_at.is_(None), table.accessed_at < cutoff),
                    )
                    .values(accessed_at=now)
                )

            # Cache recency is advisory: skip the write while the writer is busy.
            with suppress(SQLAlchemyError, TimeoutError), move_on_after(0.05):
                await try_write_transaction(self._sessions, touch)
        return header

    async def publish(
        self, thread_id: str, source_id: str, data: InspectionData, *, expected_source: str | None = None
    ) -> bool:
        """Prepare a compressed delta without the writer lock, then publish one atomic source."""
        target = (source_id, INSPECTION_VERSION)
        while True:
            async with short_session(self._sessions) as session:
                # SQLite's legacy transaction mode does not begin on SELECT.
                # Read the header and its digests from one coherent snapshot.
                await session.execute(text("BEGIN"))
                thread = await session.get(ThreadRecord, thread_id)
                if thread is None or await session.run_sync(_selected_source, thread) != source_id:
                    return False
                record = await session.get(ThreadInspectionRecord, thread_id)
                previous = _header_key(record)
                if previous == target:
                    return True
                same_version = record is not None and record.version == INSPECTION_VERSION
                if (data.entry_offset or data.turn_offset) and previous != (expected_source, INSPECTION_VERSION):
                    # Every checkpoint in the same Run can replace its entire revisable tail.
                    if not (
                        same_version
                        and record is not None
                        and data.sealed_prefix_digest is not None
                        and record.sealed_prefix_digest == data.sealed_prefix_digest
                        and record.message_count >= data.entry_offset
                        and record.turn_count >= data.turn_offset
                    ):
                        return False
                base_bytes = record.payload_bytes if same_version and record is not None else 0
                existing_entries = (
                    (
                        await session.execute(
                            select(
                                TranscriptEntryRecord.position,
                                TranscriptEntryRecord.value_digest,
                                func.length(TranscriptEntryRecord.value_zstd),
                            ).where(
                                TranscriptEntryRecord.thread_id == thread_id,
                                TranscriptEntryRecord.position >= data.entry_offset,
                            )
                        )
                    )
                    .tuples()
                    .all()
                    if same_version
                    else ()
                )
                turns = (
                    (
                        await session.execute(
                            select(
                                TranscriptTurnRecord.position,
                                TranscriptTurnRecord.turn_id,
                                TranscriptTurnRecord.input_position,
                                TranscriptTurnRecord.end_position,
                                TranscriptTurnRecord.value_json,
                            ).where(
                                TranscriptTurnRecord.thread_id == thread_id,
                                TranscriptTurnRecord.position >= data.turn_offset,
                            )
                        )
                    )
                    .tuples()
                    .all()
                    if same_version
                    else ()
                )
            (
                changed_entries,
                changed_positions,
                changed_tool_calls,
                changed_turns,
                byte_delta,
            ) = await to_thread.run_sync(_changed_rows, thread_id, data, existing_entries, turns)
            payload_bytes = base_bytes + byte_delta
            now = datetime.now(UTC)

            def persist(
                session: Session,
                *,
                attempt=(
                    previous,
                    now,
                    changed_entries,
                    changed_positions,
                    changed_tool_calls,
                    changed_turns,
                    payload_bytes,
                ),
            ) -> bool | None:
                previous, now, changed_entries, changed_positions, changed_tool_calls, changed_turns, payload_bytes = (
                    attempt
                )
                thread = session.get(ThreadRecord, thread_id)
                if thread is None or _selected_source(session, thread) != source_id:
                    return False
                current = _header_key(session.get(ThreadInspectionRecord, thread_id))
                if current == target:
                    return True
                if current != previous:
                    # Another process replaced the index while the delta was
                    # prepared. Release the writer before reading that new base.
                    return None
                header = insert(ThreadInspectionRecord).values(
                    thread_id=thread_id,
                    source_id=source_id,
                    version=INSPECTION_VERSION,
                    message_count=data.entry_offset + len(data.entries),
                    turn_count=data.turn_offset + len(data.turns),
                    metadata_json=data.metadata_json,
                    sealed_prefix_digest=data.sealed_prefix_digest,
                    payload_bytes=payload_bytes,
                    accessed_at=now,
                )
                session.execute(
                    header.on_conflict_do_update(
                        index_elements=[ThreadInspectionRecord.thread_id],
                        set_={
                            "source_id": header.excluded.source_id,
                            "version": header.excluded.version,
                            "message_count": header.excluded.message_count,
                            "turn_count": header.excluded.turn_count,
                            "metadata_json": header.excluded.metadata_json,
                            "sealed_prefix_digest": header.excluded.sealed_prefix_digest,
                            "accessed_at": header.excluded.accessed_at,
                            "payload_bytes": header.excluded.payload_bytes,
                        },
                    )
                )
                tail_start = data.entry_offset + len(data.entries)
                session.execute(
                    delete(TranscriptEntryRecord).where(
                        TranscriptEntryRecord.thread_id == thread_id,
                        TranscriptEntryRecord.position >= tail_start,
                    )
                )
                session.execute(
                    delete(TranscriptToolCallRecord).where(
                        TranscriptToolCallRecord.thread_id == thread_id,
                        TranscriptToolCallRecord.position >= tail_start,
                    )
                )
                for start in range(0, len(changed_positions), 200):
                    session.execute(
                        delete(TranscriptToolCallRecord).where(
                            TranscriptToolCallRecord.thread_id == thread_id,
                            TranscriptToolCallRecord.position.in_(changed_positions[start : start + 200]),
                        )
                    )
                session.execute(
                    delete(TranscriptTurnRecord).where(
                        TranscriptTurnRecord.thread_id == thread_id,
                        TranscriptTurnRecord.position >= data.turn_offset + len(data.turns),
                    )
                )
                entry = insert(TranscriptEntryRecord)
                entry = entry.on_conflict_do_update(
                    index_elements=[TranscriptEntryRecord.thread_id, TranscriptEntryRecord.position],
                    set_={
                        "value_zstd": entry.excluded.value_zstd,
                        "value_digest": entry.excluded.value_digest,
                        "has_title_context": entry.excluded.has_title_context,
                    },
                )
                tool_call = insert(TranscriptToolCallRecord).on_conflict_do_nothing(
                    index_elements=[
                        TranscriptToolCallRecord.thread_id,
                        TranscriptToolCallRecord.tool_call_id,
                        TranscriptToolCallRecord.position,
                    ]
                )
                turn = insert(TranscriptTurnRecord)
                turn = turn.on_conflict_do_update(
                    index_elements=[TranscriptTurnRecord.thread_id, TranscriptTurnRecord.position],
                    set_={
                        "turn_id": turn.excluded.turn_id,
                        "input_position": turn.excluded.input_position,
                        "end_position": turn.excluded.end_position,
                        "value_json": turn.excluded.value_json,
                    },
                )
                # Submit only changed rows, not a long unchanged prefix.
                # Batches stay bounded and no partially published index is visible.
                for start in range(0, len(changed_entries), 100):
                    session.execute(entry, changed_entries[start : start + 100])
                for start in range(0, len(changed_tool_calls), 200):
                    session.execute(tool_call, changed_tool_calls[start : start + 200])
                for start in range(0, len(changed_turns), 100):
                    session.execute(turn, changed_turns[start : start + 100])
                return True

            selected = await write_transaction(self._sessions, persist)
            if selected is not None:
                return selected

    async def entries(self, thread_id: str, source_id: str, positions: tuple[int, ...]) -> tuple[str, ...]:
        if not positions:
            return ()
        async with short_session(self._sessions) as session:
            blobs = tuple(
                await session.scalars(
                    select(TranscriptEntryRecord.value_zstd)
                    .join(ThreadInspectionRecord)
                    .where(
                        ThreadInspectionRecord.thread_id == thread_id,
                        ThreadInspectionRecord.source_id == source_id,
                        TranscriptEntryRecord.position.in_(positions),
                    )
                    .order_by(TranscriptEntryRecord.position)
                )
            )
        if len(blobs) != len(set(positions)):
            raise ThreadError("The selected history changed.", code="thread_history_continuation_changed")
        return await to_thread.run_sync(_decompress_entries, blobs)

    async def title_entries(
        self, thread_id: str, source_id: str, *, after_position: int | None = None
    ) -> tuple[str, ...]:
        """Read the conversation edges, or a leading page when scanning for anchors."""
        async with short_session(self._sessions) as session:
            position = TranscriptEntryRecord.position
            query = (
                select(position, TranscriptEntryRecord.value_zstd)
                .join(ThreadInspectionRecord)
                .where(
                    TranscriptEntryRecord.thread_id == thread_id,
                    ThreadInspectionRecord.source_id == source_id,
                    TranscriptEntryRecord.has_title_context.is_(True),
                )
            )
            if after_position is None:
                first = query.order_by(position).limit(2).subquery()
                last = query.order_by(position.desc()).limit(24).subquery()
                edges = select(first).union(select(last)).subquery()
                blobs = tuple(await session.scalars(select(edges.c.value_zstd).order_by(edges.c.position)))
            else:
                page = query.where(position > after_position).order_by(position).limit(16).subquery()
                blobs = tuple(await session.scalars(select(page.c.value_zstd).order_by(page.c.position)))
        return await to_thread.run_sync(_decompress_entries, blobs)

    async def matching_entries(self, thread_id: str, source_id: str, reference: str) -> tuple[str, ...]:
        """Bounded retained rows containing a tool-call reference."""
        async with short_session(self._sessions) as session:
            query = (
                select(TranscriptEntryRecord.value_zstd)
                .join(
                    ThreadInspectionRecord,
                    ThreadInspectionRecord.thread_id == TranscriptEntryRecord.thread_id,
                )
                .join(
                    TranscriptToolCallRecord,
                    (TranscriptToolCallRecord.thread_id == TranscriptEntryRecord.thread_id)
                    & (TranscriptToolCallRecord.position == TranscriptEntryRecord.position),
                )
                .where(
                    ThreadInspectionRecord.thread_id == thread_id,
                    ThreadInspectionRecord.source_id == source_id,
                    TranscriptToolCallRecord.tool_call_id == reference,
                )
            )
            blobs = tuple(await session.scalars(query.order_by(TranscriptEntryRecord.position.desc()).limit(20)))
        return await to_thread.run_sync(_decompress_entries, blobs)

    async def turns(
        self,
        thread_id: str,
        source_id: str,
        *,
        position: int = 0,
        limit: int = 100,
        lower: int | None = None,
        upper: int | None = None,
        turn_id: str | None = None,
    ) -> tuple[str, ...]:
        if lower is not None and upper is not None and position == 0 and turn_id is None:
            return await self._turn_window(thread_id, source_id, lower, upper, limit)
        statement = (
            select(TranscriptTurnRecord.value_json)
            .join(ThreadInspectionRecord)
            .where(ThreadInspectionRecord.thread_id == thread_id, ThreadInspectionRecord.source_id == source_id)
        )
        if lower is not None:
            statement = statement.where(TranscriptTurnRecord.end_position > lower)
        if upper is not None:
            statement = statement.where(TranscriptTurnRecord.input_position < upper)
        if turn_id is not None:
            statement = statement.where(TranscriptTurnRecord.turn_id == turn_id)
        statement = statement.where(TranscriptTurnRecord.position >= position)
        async with short_session(self._sessions) as session:
            values = tuple(await session.scalars(statement.order_by(TranscriptTurnRecord.position).limit(limit)))
            # Empty turns can mean an empty history, not necessarily a cutover.
            selected = await session.scalar(
                select(ThreadInspectionRecord.source_id).where(ThreadInspectionRecord.thread_id == thread_id)
            )
        if selected != source_id:
            raise ThreadError("The selected history changed.", code="thread_history_continuation_changed")
        return values

    async def _turn_window(self, thread_id: str, source_id: str, lower: int, upper: int, limit: int) -> tuple[str, ...]:
        # Turns have disjoint ranges. Only the nearest earlier input can cover
        # the page start; seek it separately so a late page never scans its prefix.
        turn = TranscriptTurnRecord
        async with short_session(self._sessions) as session:
            await session.execute(text("BEGIN"))
            selected = await session.scalar(
                select(ThreadInspectionRecord.source_id).where(ThreadInspectionRecord.thread_id == thread_id)
            )
            if selected != source_id:
                raise ThreadError("The selected history changed.", code="thread_history_continuation_changed")
            preceding = (
                await session.execute(
                    select(turn.value_json, turn.end_position)
                    .where(turn.thread_id == thread_id, turn.input_position < lower)
                    .order_by(turn.input_position.desc())
                    .limit(1)
                )
            ).one_or_none()
            prefix = (preceding.value_json,) if preceding is not None and preceding.end_position > lower else ()
            if limit <= len(prefix):
                return prefix[:limit]
            values = await session.scalars(
                select(turn.value_json)
                .where(turn.thread_id == thread_id, turn.input_position >= lower, turn.input_position < upper)
                .order_by(turn.input_position)
                .limit(limit - len(prefix))
            )
            return (*prefix, *values)

    async def prune(
        self,
        *,
        max_bytes: int = _DEFAULT_INSPECTION_CACHE_BYTES,
        keep_recent: int = _DEFAULT_KEEP_RECENT,
    ) -> int:
        """Evict oldest cold derived inspection caches when compressed bytes exceed the budget."""
        if max_bytes < 0 or keep_recent < 0:
            return 0
        scanned_at = datetime.now(UTC)
        async with short_session(self._sessions) as session:
            rows = (
                (
                    await session.execute(
                        select(
                            ThreadInspectionRecord.thread_id,
                            ThreadInspectionRecord.payload_bytes,
                        ).order_by(
                            ThreadInspectionRecord.accessed_at.desc().nulls_last(),
                            ThreadInspectionRecord.thread_id.desc(),
                        )
                    )
                )
                .tuples()
                .all()
            )
        total = sum(size for _, size in rows)
        if total <= max_bytes or len(rows) <= keep_recent:
            return 0
        evict: list[str] = []
        # Walk from oldest to newest beyond the protected recent window.
        for thread_id, size in reversed(rows[keep_recent:]):
            if total <= max_bytes:
                break
            evict.append(thread_id)
            total -= size
        if not evict:
            return 0
        removed = 0
        for start in range(0, len(evict), 50):
            batch = evict[start : start + 50]

            def evict_batch(session: Session, batch: list[str] = batch) -> int:
                result = session.scalars(
                    delete(ThreadInspectionRecord)
                    .where(
                        ThreadInspectionRecord.thread_id.in_(batch),
                        or_(
                            ThreadInspectionRecord.accessed_at.is_(None),
                            ThreadInspectionRecord.accessed_at <= scanned_at,
                        ),
                    )
                    .returning(ThreadInspectionRecord.thread_id)
                )
                return len(result.all())

            removed += await write_transaction(self._sessions, evict_batch)
        return removed
