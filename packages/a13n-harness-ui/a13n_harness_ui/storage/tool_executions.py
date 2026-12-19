"""Durable retained calls and completion input, separate from Thread continuation heads."""

from __future__ import annotations

from collections.abc import Callable, Generator, Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from functools import partial
from itertools import islice
from pathlib import Path
from typing import Literal
from uuid import uuid4

from a13n_harness import HarnessState, validate_external_result
from a13n_harness._json import dump_json_bytes
from a13n_harness.content import request_input_content
from a13n_harness.environment.process_recovery import ShellExecutionState
from a13n_harness.mcp_task_state import McpTaskExecutionState
from a13n_harness.tool_execution import (
    StoredToolExecution,
    ToolExecutionAdmissionRejected,
    ToolExecutionRecord,
    ToolExecutionTerminalSaveUnavailable,
)
from a13n_harness.tool_execution_payload import ToolExecutionPayload
from a13n_logging import get_logger
from anyio import Lock, to_thread
from pydantic import BaseModel, JsonValue
from pydantic_ai.messages import ModelMessage, ModelRequest
from sqlalchemy import and_, case, delete, func, or_, select, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from a13n_harness_ui.background_input import completion_input_ids
from a13n_harness_ui.errors import ObjectIntegrityError, ThreadError

from .checkpoint_lock import checkpoint_lock
from .database import DatabaseSessions, is_sqlite_busy, short_session, write_transaction
from .models import DeletedThreadRecord, ThreadRecord, ToolExecutionHeadRecord
from .objects import ImmutableObjectStore, ObjectKind, ObjectRef
from .ownership import OwnershipLocks

RESULT_RETENTION = timedelta(hours=1)
MAX_RESULT_RETENTION = timedelta(days=1)
MAX_OPEN_EXTERNAL = 8
_EXTERNAL_KIND = func.json_extract(ToolExecutionHeadRecord.record_json, "$.external_kind")

_COMPOSITION: ContextVar[ObjectRef | None] = ContextVar("ui_tool_execution_composition", default=None)


@contextmanager
def execution_composition(reference: ObjectRef) -> Iterator[None]:
    """Capture the original Run selection in every admitted tool task."""
    token = _COMPOSITION.set(reference)
    try:
        yield
    finally:
        _COMPOSITION.reset(token)


class ExecutionPayload(BaseModel):
    execution_id: str
    thread_id: str
    result: ToolExecutionPayload
    shell: ShellExecutionState | None = None
    mcp_task: McpTaskExecutionState | None = None
    publication_id: str | None = None


def observation(row: ToolExecutionHeadRecord) -> ToolExecutionRecord:
    record = ToolExecutionRecord.model_validate_json(row.record_json)
    return record.model_copy(
        update={
            "foreground_released": row.foreground_released,
            "delivery_acknowledged": row.delivery_acknowledged,
            "result_available": record.result_available
            and row.payload_digest is not None
            and (row.expires_at is None or row.expires_at > datetime.now(UTC)),
        }
    )


def payload_ref(row: ToolExecutionHeadRecord) -> ObjectRef:
    assert row.payload_digest is not None
    return ObjectRef(
        object_kind=ObjectKind.tool_execution, object_schema_version="1", logical_digest=row.payload_digest
    )


def consumed(row: ToolExecutionHeadRecord, at: datetime) -> None:
    row.completion_state = "consumed"
    if row.consumed_at is None:
        row.consumed_at = at
        if row.expires_at is not None:
            row.expires_at = min(row.expires_at, at + RESULT_RETENTION)


def notify(row: ToolExecutionHeadRecord) -> None:
    if row.terminal and row.foreground_released and row.completion_state == "waiting":
        row.completion_state = "pending"
    if row.delivery_acknowledged:
        consumed(row, datetime.now(UTC))


def state_completion_ids(state: HarnessState) -> tuple[str, ...]:
    raw = state.message_history_json
    if isinstance(raw, bytes) and b"tool_execution.completion" not in raw:
        return ()
    return completion_ids(state.message_history)


def completion_ids(messages: Sequence[ModelMessage]) -> tuple[str, ...]:
    """Read Host-authored completion identities actually incorporated in history."""
    return tuple(
        sorted(
            completion_input_ids(
                item
                for message in messages
                if isinstance(message, ModelRequest)
                for item in request_input_content(message)
            )
        )
    )


def consume_completions(session: Session, thread_id: str, execution_ids: Sequence[str]) -> None:
    """Join the checkpoint transaction that incorporates completion input."""
    if execution_ids:
        rows = session.execute(
            select(ToolExecutionHeadRecord, _EXTERNAL_KIND.is_not(None)).where(
                ToolExecutionHeadRecord.thread_id == thread_id,
                ToolExecutionHeadRecord.execution_id.in_(execution_ids),
                ToolExecutionHeadRecord.completion_state.in_(("pending", "uncertain")),
            )
        )
        at = datetime.now(UTC)
        for row, external in rows:
            if external:
                # External notices carry the result inline; ordinary notices carry only a reference.
                row.delivery_acknowledged = True
            consumed(row, at)


def supersede_external(session: Session, thread_id: str) -> None:
    """Invalidate requests and undelivered responses in the context-selection transaction."""
    rows = session.scalars(
        select(ToolExecutionHeadRecord).where(
            ToolExecutionHeadRecord.thread_id == thread_id,
            _EXTERNAL_KIND.is_not(None),
            ToolExecutionHeadRecord.completion_state.in_(("waiting", "pending", "uncertain")),
        )
    )
    now = datetime.now(UTC)
    for row in rows:
        row.completion_state = "superseded"
        if not row.terminal:
            row.record_json = (
                observation(row)
                .model_copy(update={"status": "cancelled", "completed_at": now, "cancel_requested": True})
                .model_dump_json()
            )
            row.terminal = True
            row.payload_digest = None
            row.expires_at = now + MAX_RESULT_RETENTION


class ToolExecutionRepository:
    """Publish native payload before selecting its head and completion intent atomically."""

    def __init__(
        self,
        sessions: DatabaseSessions,
        objects: ImmutableObjectStore,
        root: Path,
        *,
        orphan_grace_seconds: float = 600,
    ) -> None:
        self.sessions, self.objects = sessions, objects
        self._orphan_grace_seconds = orphan_grace_seconds
        self.owners = OwnershipLocks(root / "execution-locks")
        self.completion_owners = OwnershipLocks(root / "completion-locks")
        self._root = root / "tool-execution-files"
        self._prune_lock = Lock()
        self._prune_scan: Generator[ObjectRef | None] | None = None
        self.external_admitted: Callable[[str], None] | None = None

    async def save(self, execution: StoredToolExecution) -> None:
        record = execution.record
        if execution.external is not None and record.status == "running" and execution.external.awaiting_response:
            async with checkpoint_lock(self._root, record.execution_id):
                try:
                    created = await self._admit_external(execution)
                except OperationalError as exc:
                    if not is_sqlite_busy(exc):
                        raise
                    raise ToolExecutionAdmissionRejected(
                        "Tool request could not be admitted while storage is busy."
                    ) from exc
            if created and self.external_admitted is not None:
                self.external_admitted(record.thread_id)
            return
        if not await self.owners.acquire(record.execution_id):
            raise RuntimeError("Another App owns this tool execution")
        async with checkpoint_lock(self._root, record.execution_id):
            try:
                terminal = await self._save(execution)
            except OperationalError as exc:
                if not record.terminal or not is_sqlite_busy(exc):
                    raise
                # Retry selection of this exact result once, not the tool invocation.
                try:
                    terminal = await self._save(execution)
                except OperationalError as retry_error:
                    if not is_sqlite_busy(retry_error):
                        raise
                    raise ToolExecutionTerminalSaveUnavailable(
                        partial(self.owners.release, record.execution_id)
                    ) from retry_error
        if terminal:
            await self.owners.release(record.execution_id)

    async def _publish(self, execution: StoredToolExecution) -> ObjectRef:
        payload = ExecutionPayload(
            execution_id=execution.record.execution_id,
            thread_id=execution.record.thread_id,
            result=ToolExecutionPayload.from_execution(execution),
            shell=execution.shell,
            mcp_task=execution.mcp_task,
            # Never reselect a digest that a separate App could be collecting as an orphan.
            publication_id=uuid4().hex,
        )
        return (await self.objects.publish_model(object_kind=ObjectKind.tool_execution, value=payload)).ref

    async def _admit_external(self, execution: StoredToolExecution) -> bool:
        record = execution.record
        async with short_session(self.sessions) as session:
            if await session.get(ToolExecutionHeadRecord, record.execution_id) is not None:
                return False
        if record.created_at + MAX_RESULT_RETENTION <= datetime.now(UTC):
            raise ToolExecutionAdmissionRejected("This external tool request is too old to admit.")
        reference = await self._publish(execution)

        def persist(session: Session) -> bool:
            if session.get(ToolExecutionHeadRecord, record.execution_id) is not None:
                return False
            thread = session.get(ThreadRecord, record.thread_id)
            if thread is None or thread.archived:
                raise ToolExecutionAdmissionRejected("This Thread cannot accept external tool requests.")
            count = session.scalar(
                select(func.count())
                .select_from(ToolExecutionHeadRecord)
                .where(
                    ToolExecutionHeadRecord.thread_id == record.thread_id,
                    ToolExecutionHeadRecord.terminal.is_(False),
                    _EXTERNAL_KIND.is_not(None),
                )
            )
            if count is not None and count >= MAX_OPEN_EXTERNAL:
                raise ToolExecutionAdmissionRejected(
                    f"This Thread already has {MAX_OPEN_EXTERNAL} open external tool requests. Answer or dismiss one first."
                )
            session.add(
                ToolExecutionHeadRecord(
                    execution_id=record.execution_id,
                    thread_id=record.thread_id,
                    record_json=record.model_dump_json(),
                    payload_digest=reference.logical_digest,
                    terminal=False,
                    created_at=record.created_at,
                    foreground_released=True,
                    delivery_acknowledged=False,
                    completion_state="waiting",
                )
            )
            return True

        return await write_transaction(self.sessions, persist)

    async def settle_external(
        self,
        thread_id: str,
        execution_id: str,
        *,
        status: Literal["succeeded", "failed", "cancelled"],
        value: JsonValue = None,
        error: str | None = None,
    ) -> StoredToolExecution:
        conflict = "This external tool request already has a different outcome or was superseded."
        async with checkpoint_lock(self._root, execution_id):
            while True:
                async with short_session(self.sessions) as session:
                    row = await session.get(ToolExecutionHeadRecord, execution_id)
                    if row is None or row.thread_id != thread_id or observation(row).external_kind is None:
                        raise ThreadError("External tool request not found.", code="tool_execution_unavailable")
                    completion_state = row.completion_state
                execution = await self._get(thread_id, execution_id)
                if execution is None:
                    raise ThreadError(conflict, code="external_execution_conflict")
                external = execution.external
                if (
                    external is None
                    or completion_state == "superseded"
                    or (execution.record.terminal and execution.record.status != status)
                ):
                    raise ThreadError(conflict, code="external_execution_conflict")
                if status == "succeeded":
                    try:
                        value = validate_external_result(external, value)
                    except ValueError as exc:
                        raise ThreadError(
                            "The response does not match this external request.", code="external_response_invalid"
                        ) from exc
                if execution.record.terminal:
                    if execution.record.error != error or (
                        status == "succeeded"
                        and dump_json_bytes(execution.result, sort_keys=True) != dump_json_bytes(value, sort_keys=True)
                    ):
                        raise ThreadError(conflict, code="external_execution_conflict")

                    def check_existing(session: Session) -> None:
                        self._require_external_thread(session, thread_id, status)
                        row = session.get(ToolExecutionHeadRecord, execution_id)
                        if row is None or row.completion_state == "superseded":
                            raise ThreadError(conflict, code="external_execution_conflict")

                    await write_transaction(self.sessions, check_existing)
                    return execution
                if not external.awaiting_response or execution.record.status != "running":
                    raise ThreadError(conflict, code="external_execution_conflict")
                now = datetime.now(UTC)
                record = execution.record.model_copy(
                    update={
                        "status": status,
                        "error": error,
                        "completed_at": now,
                        "result_available": status == "succeeded",
                        "cancel_requested": status == "cancelled",
                    }
                )
                settled = replace(
                    execution,
                    record=record,
                    result=value,
                    external=external.model_copy(update={"awaiting_response": False}),
                )
                reference = await self._publish(settled)

                def persist(
                    session: Session,
                    record: ToolExecutionRecord = record,
                    reference: ObjectRef = reference,
                    now: datetime = now,
                ) -> bool:
                    self._require_external_thread(session, thread_id, status)
                    row = session.get(ToolExecutionHeadRecord, execution_id)
                    if row is None or row.thread_id != thread_id or row.completion_state == "superseded":
                        raise ThreadError(conflict, code="external_execution_conflict")
                    if row.terminal:
                        return False
                    row.record_json = record.model_dump_json()
                    row.payload_digest = reference.logical_digest
                    row.terminal = True
                    row.completion_state = "consumed" if status == "cancelled" else "pending"
                    row.expires_at = now + MAX_RESULT_RETENTION
                    return True

                if await write_transaction(self.sessions, persist):
                    return settled
                # Another App settled first. Verify the exact retry against its selected result.

    @staticmethod
    def _require_external_thread(session: Session, thread_id: str, status: str) -> None:
        thread = session.get(ThreadRecord, thread_id)
        if thread is None:
            raise ThreadError("Thread not found.", code="thread_missing")
        if thread.archived and status != "cancelled":
            raise ThreadError("Unarchive this Thread before answering the request.", code="thread_archived")

    async def mark_uncertain(self, thread_id: str, execution_ids: Sequence[str]) -> None:
        await self._change_offer(thread_id, execution_ids, "pending", "uncertain")

    async def restore_unoffered(self, thread_id: str, execution_ids: Sequence[str]) -> None:
        await self._change_offer(thread_id, execution_ids, "uncertain", "pending")

    async def _change_offer(self, thread_id: str, execution_ids: Sequence[str], previous: str, next_state: str) -> None:
        def persist(session: Session) -> None:
            session.execute(
                update(ToolExecutionHeadRecord)
                .where(
                    ToolExecutionHeadRecord.thread_id == thread_id,
                    ToolExecutionHeadRecord.execution_id.in_(execution_ids),
                    ToolExecutionHeadRecord.completion_state == previous,
                )
                .values(completion_state=next_state)
            )

        await write_transaction(self.sessions, persist)

    async def _save(self, execution: StoredToolExecution) -> bool:
        record = execution.record
        terminal_fast_path = False
        async with short_session(self.sessions) as session:
            if await session.get(DeletedThreadRecord, record.thread_id) is not None:
                raise ValueError("Execution belongs to a deleted Thread")
            row = await session.get(ToolExecutionHeadRecord, record.execution_id)
            if row is None and record.created_at + MAX_RESULT_RETENTION <= datetime.now(UTC):
                # Only fresh admissions create heads. Old owners cannot recreate
                # a collected execution after its bounded tombstone window.
                return True
            if row is not None and row.thread_id != record.thread_id:
                raise ValueError("Execution belongs to another Thread")
            if row is not None and row.terminal:
                terminal_fast_path = True
        if terminal_fast_path:

            def persist_terminal(session: Session) -> bool:
                if session.get(DeletedThreadRecord, record.thread_id) is not None:
                    raise ValueError("Execution belongs to a deleted Thread")
                row = session.get(ToolExecutionHeadRecord, record.execution_id)
                if row is not None:
                    if row.thread_id != record.thread_id:
                        raise ValueError("Execution belongs to another Thread")
                    if row.terminal:
                        row.foreground_released |= record.foreground_released
                        row.delivery_acknowledged |= record.delivery_acknowledged
                        notify(row)
                        return True
                return False

            if await write_transaction(self.sessions, persist_terminal):
                return True
        reference = await self._publish(execution)

        def persist(session: Session) -> bool:
            record = execution.record
            if session.get(DeletedThreadRecord, record.thread_id) is not None:
                raise ValueError("Execution belongs to a deleted Thread")
            row = session.get(ToolExecutionHeadRecord, record.execution_id)
            if row is None:
                composition = _COMPOSITION.get()
                row = ToolExecutionHeadRecord(
                    execution_id=record.execution_id,
                    thread_id=record.thread_id,
                    record_json=record.model_dump_json(),
                    payload_digest=reference.logical_digest,
                    composition_json=composition.model_dump_json() if composition is not None else None,
                    terminal=record.terminal,
                    created_at=record.created_at,
                    foreground_released=record.foreground_released,
                    delivery_acknowledged=record.delivery_acknowledged,
                    completion_state="waiting",
                    expires_at=(record.completed_at or datetime.now(UTC)) + MAX_RESULT_RETENTION
                    if record.terminal
                    else None,
                )
                session.add(row)
            else:
                if row.thread_id != record.thread_id:
                    raise ValueError("Execution belongs to another Thread")
                # Final result is immutable. Receipt and consumption can advance
                # independently while a native payload is being published.
                if not row.terminal:
                    record = record.model_copy(
                        update={"cancel_requested": record.cancel_requested or observation(row).cancel_requested}
                    )
                    row.record_json = record.model_dump_json()
                    row.payload_digest = reference.logical_digest
                    row.terminal = record.terminal
                    if record.terminal:
                        row.expires_at = (record.completed_at or datetime.now(UTC)) + MAX_RESULT_RETENTION
                row.foreground_released |= record.foreground_released
                row.delivery_acknowledged |= record.delivery_acknowledged
            notify(row)
            return record.terminal

        return await write_transaction(self.sessions, persist)

    async def get(self, thread_id: str, execution_id: str) -> StoredToolExecution | None:
        async with checkpoint_lock(self._root, execution_id):
            return await self._get(thread_id, execution_id)

    async def _selected_payload(
        self, thread_id: str, execution_id: str
    ) -> tuple[ToolExecutionRecord, ObjectRef | None] | None:
        async with short_session(self.sessions) as session:
            row = await session.get(ToolExecutionHeadRecord, execution_id)
            if row is None or row.thread_id != thread_id:
                return None
            expired = row.expires_at is not None and row.expires_at <= datetime.now(UTC)
            return observation(row), payload_ref(row) if row.payload_digest is not None and not expired else None

    async def _get(self, thread_id: str, execution_id: str) -> StoredToolExecution | None:
        selected = await self._selected_payload(thread_id, execution_id)
        if selected is None:
            return None
        record, reference = selected
        if reference is None:
            return StoredToolExecution(record)
        try:
            payload = await self.objects.read_model(reference, ExecutionPayload)
        except ObjectIntegrityError:
            # Another App may have expired or replaced the payload during file I/O.
            current = await self._selected_payload(thread_id, execution_id)
            if current is None:
                return None
            record, current_ref = current
            if current_ref is None:
                return StoredToolExecution(record)
            if current_ref == reference:
                raise
            payload = await self.objects.read_model(current_ref, ExecutionPayload)
        return replace(payload.result.execution(record), shell=payload.shell, mcp_task=payload.mcp_task)

    async def output_expired(self, thread_id: str, execution_id: str) -> bool:
        """Report the existing retention boundary without consuming or extending it."""
        async with short_session(self.sessions) as session:
            row = await session.get(ToolExecutionHeadRecord, execution_id)
            return bool(
                row is not None
                and row.thread_id == thread_id
                and row.expires_at is not None
                and row.expires_at <= datetime.now(UTC)
            )

    async def prune(self, *, limit: int = 100) -> int:
        """Collect indexed expiry and reconcile a bounded window of file orphans."""
        async with self._prune_lock:
            now = datetime.now(UTC)
            orphan_cutoff = now.timestamp() - self._orphan_grace_seconds
            head = ToolExecutionHeadRecord
            async with short_session(self.sessions) as session:
                expired = (
                    await session.scalars(
                        select(head)
                        .where(head.expires_at <= now, head.payload_digest.is_not(None))
                        .order_by(head.expires_at, head.execution_id)
                        .limit(limit)
                    )
                ).all()
                candidates = [(row.execution_id, payload_ref(row)) for row in expired]
            removed: set[ObjectRef] = set()
            for execution_id, reference in candidates:
                if await self._collect(execution_id, reference, expires_by=now):
                    removed.add(reference)

            def persist(session: Session) -> None:
                expired_heads = (
                    select(head.execution_id)
                    .where(head.expires_at <= now - MAX_RESULT_RETENTION, head.payload_digest.is_(None))
                    .order_by(head.expires_at, head.execution_id)
                    .limit(limit)
                )
                session.execute(delete(head).where(head.execution_id.in_(expired_heads)))

            await write_transaction(self.sessions, persist)
            if self._prune_scan is None:
                self._prune_scan = self.objects.reference_entries(ObjectKind.tool_execution)
            scan = self._prune_scan
            entries = await to_thread.run_sync(lambda: list(islice(scan, limit)))
            if len(entries) < limit:
                self._prune_scan = None
            candidates_refs = [ref for ref in entries if ref is not None and ref not in removed]
            if candidates_refs:
                async with short_session(self.sessions) as session:
                    live_digests = set(
                        await session.scalars(
                            select(head.payload_digest).where(
                                head.payload_digest.in_([ref.logical_digest for ref in candidates_refs])
                            )
                        )
                    )
            else:
                live_digests = set()
            for reference in candidates_refs:
                if reference.logical_digest in live_digests:
                    continue
                try:
                    if not await self.objects.older_than(reference, orphan_cutoff):
                        continue
                    # Resolve ownership from the verified payload before checking its head.
                    payload = await self.objects.read_model(reference, ExecutionPayload)
                    if await self._collect(payload.execution_id, reference, orphan_cutoff=orphan_cutoff):
                        removed.add(reference)
                except (OSError, ObjectIntegrityError) as exc:
                    get_logger(__name__).warning(
                        "Could not prune tool payload", extra={"error_type": type(exc).__name__}
                    )
            return len(removed)

    async def close(self) -> None:
        async with self._prune_lock:
            if self._prune_scan is not None:
                await to_thread.run_sync(self._prune_scan.close)
                self._prune_scan = None
        await self.owners.close()
        await self.completion_owners.close()

    async def _collect(
        self,
        execution_id: str,
        reference: ObjectRef,
        *,
        expires_by: datetime | None = None,
        orphan_cutoff: float = 0,
    ) -> bool:
        async with checkpoint_lock(self._root, execution_id):
            # A matching live head rules out an orphan without taking the writer.
            if expires_by is None:
                async with short_session(self.sessions) as session:
                    row = await session.get(ToolExecutionHeadRecord, execution_id)
                    if row is not None and row.payload_digest == reference.logical_digest:
                        return False
            else:

                def release_payload(session: Session) -> bool:
                    row = session.get(ToolExecutionHeadRecord, execution_id)
                    if row is not None and row.payload_digest == reference.logical_digest:
                        if row.expires_at is None or row.expires_at > expires_by:
                            return False
                        row.payload_digest = None
                        row.composition_json = None
                        if row.completion_state in {"waiting", "pending"}:
                            row.completion_state = "expired"
                    return True

                if not await write_transaction(self.sessions, release_payload):
                    return False
            # The released reference commits before deletion. A later sweep can repair unlink failure.
            try:
                return await self.objects.remove(reference, mtime_before=orphan_cutoff if expires_by is None else None)
            except OSError as exc:
                get_logger(__name__).warning("Could not prune tool payload", extra={"error_type": type(exc).__name__})
                return False

    async def composition(self, thread_id: str, execution_id: str) -> ObjectRef | None:
        async with short_session(self.sessions) as session:
            row = await session.get(ToolExecutionHeadRecord, execution_id)
            if row is None or row.thread_id != thread_id or row.composition_json is None:
                return None
            return ObjectRef.model_validate_json(row.composition_json)

    async def list(
        self, thread_id: str, *, offset: int, limit: int, active: bool | None = None, external: bool = False
    ) -> tuple[ToolExecutionRecord, ...]:
        priority = case(
            (ToolExecutionHeadRecord.terminal.is_(False), 0),
            (
                and_(
                    ToolExecutionHeadRecord.delivery_acknowledged.is_(False),
                    ToolExecutionHeadRecord.payload_digest.is_not(None),
                    or_(
                        ToolExecutionHeadRecord.expires_at.is_(None),
                        ToolExecutionHeadRecord.expires_at > datetime.now(UTC),
                    ),
                    func.json_extract(ToolExecutionHeadRecord.record_json, "$.result_available") == 1,
                ),
                1,
            ),
            (
                func.json_extract(ToolExecutionHeadRecord.record_json, "$.status").in_(("failed", "cancelled", "lost")),
                2,
            ),
            else_=3,
        )
        filters = [ToolExecutionHeadRecord.thread_id == thread_id]
        if active is not None:
            filters.append(ToolExecutionHeadRecord.terminal.is_(not active))
        if external:
            filters.append(_EXTERNAL_KIND.is_not(None))
        async with short_session(self.sessions) as session:
            rows = await session.scalars(
                select(ToolExecutionHeadRecord)
                .where(*filters)
                .order_by(priority, ToolExecutionHeadRecord.created_at.desc(), ToolExecutionHeadRecord.execution_id)
                .offset(offset)
                .limit(limit)
            )
            return tuple(observation(row) for row in rows)

    async def active(self, *, after: str = "", limit: int = 100) -> tuple[ToolExecutionRecord, ...]:
        async with short_session(self.sessions) as session:
            rows = await session.scalars(
                select(ToolExecutionHeadRecord)
                .where(
                    ToolExecutionHeadRecord.terminal.is_(False),
                    _EXTERNAL_KIND.is_(None),
                    ToolExecutionHeadRecord.execution_id > after,
                )
                .order_by(ToolExecutionHeadRecord.execution_id)
                .limit(limit)
            )
            return tuple(observation(row) for row in rows)

    async def release_foreground(self, thread_id: str, execution_id: str) -> None:
        def persist(session: Session) -> None:
            row = session.get(ToolExecutionHeadRecord, execution_id)
            if row is not None and row.thread_id == thread_id:
                row.foreground_released = True
                notify(row)

        await write_transaction(self.sessions, persist)

    async def request_cancellation(self, thread_id: str, execution_id: str) -> None:
        def persist(session: Session) -> None:
            row = session.get(ToolExecutionHeadRecord, execution_id)
            if row is not None and row.thread_id == thread_id and not row.terminal:
                row.record_json = observation(row).model_copy(update={"cancel_requested": True}).model_dump_json()

        await write_transaction(self.sessions, persist)

    async def acknowledge_delivery(self, thread_id: str, execution_id: str) -> None:
        def persist(session: Session) -> None:
            row = session.get(ToolExecutionHeadRecord, execution_id)
            if row is not None and row.thread_id == thread_id and observation(row).result_available:
                row.delivery_acknowledged = True
                consumed(row, datetime.now(UTC))

        await write_transaction(self.sessions, persist)

    async def pending(
        self,
        thread_id: str,
        *,
        include: Sequence[str] | None = None,
        exclude: Sequence[str] = (),
        limit: int = 256,
    ) -> tuple[ToolExecutionRecord, ...]:
        query = select(ToolExecutionHeadRecord).where(
            ToolExecutionHeadRecord.thread_id == thread_id,
            ToolExecutionHeadRecord.completion_state == "pending",
            ToolExecutionHeadRecord.expires_at > datetime.now(UTC),
            ToolExecutionHeadRecord.execution_id.not_in(exclude),
        )
        if include is not None:
            query = query.where(ToolExecutionHeadRecord.execution_id.in_(include))
        async with short_session(self.sessions) as session:
            rows = await session.scalars(query.order_by(ToolExecutionHeadRecord.execution_id).limit(limit))
            return tuple(observation(row) for row in rows)

    async def pending_threads(self, *, after: str = "", limit: int = 100) -> tuple[str, ...]:
        async with short_session(self.sessions) as session:
            return tuple(
                await session.scalars(
                    select(ToolExecutionHeadRecord.thread_id)
                    .where(
                        ToolExecutionHeadRecord.completion_state == "pending",
                        ToolExecutionHeadRecord.expires_at > datetime.now(UTC),
                        ToolExecutionHeadRecord.thread_id > after,
                    )
                    .distinct()
                    .order_by(ToolExecutionHeadRecord.thread_id)
                    .limit(limit)
                )
            )
