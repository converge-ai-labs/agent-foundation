"""Shared execution facts and results. Admission precedes effects; completion commits its outbox intent."""

from __future__ import annotations

import asyncio
import contextvars
import hashlib
import hmac
from dataclasses import asdict, replace
from datetime import datetime, timedelta

from a13n_harness.environment.process_recovery import ShellExecutionState
from a13n_harness.mcp_task_state import McpTaskExecutionState
from a13n_harness.tool_execution import (
    ExternalExecutionState,
    StoredToolExecution,
    ToolExecutionAdmissionRejected,
    ToolExecutionRecord,
)
from a13n_harness.tool_execution_payload import ToolExecutionPayload as Payload
from sqlalchemy import case, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from a13n_service.infra.crypto import secret_hash
from a13n_service.infra.db import after_commit, lock, now, short_session, transaction
from a13n_service.infra.objects.interface import ObjectRef, read
from a13n_service.infra.outbox import OutboxRow, enqueue
from a13n_service.infra.telemetry import meter
from a13n_service.resources.agents import stored
from a13n_service.runs.attempts import Lease, LeaseLost, lock_thread_lease
from a13n_service.runs.findings.tables import AnalysisRow
from a13n_service.runs.runtime import Runtime
from a13n_service.runs.schemas import EnvironmentMount, RunOptions
from a13n_service.runs.tables import RunRow, ThreadRow, ToolExecutionRow

DURATION = meter.create_histogram(
    "a13n.execution.duration",
    unit="s",
    description="Retained tool execution creation to first committed terminal result",
    explicit_bucket_boundaries_advisory=(0.01, 0.1, 1, 5, 30, 60, 300, 1800, 3600, 14400, 86400),
)


def ended(session: AsyncSession, row: ToolExecutionRow) -> None:
    assert row.completed_at is not None
    seconds = max(0, (row.completed_at - row.created_at).total_seconds())
    status = row.status

    async def recorded() -> None:
        DURATION.record(seconds, {"status": status})

    after_commit(session, recorded)


# Set by the worker's resource scope. The original Harness task inherits it; later readers need no origin.
ORIGIN: contextvars.ContextVar[Lease] = contextvars.ContextVar("service_tool_origin")
MOUNTS: contextvars.ContextVar[tuple[EnvironmentMount, ...] | None] = contextvars.ContextVar(
    "service_tool_mounts", default=None
)


async def managed_inline(session: AsyncSession, run: RunRow) -> bool:
    """Classify by accepted execution policy and persisted Analysis origin, never today's preset."""
    if not run.options.get("execution"):
        return False
    options = stored.require(RunOptions, run.options, kind="run", id=run.id)
    return (
        options.execution is not None
        and options.execution.tools is not None
        and options.execution.tools.mode == "inline"
        and await session.scalar(select(AnalysisRow.id).where(AnalysisRow.run_id == run.id)) is not None
    )


def available():
    return or_(ToolExecutionRow.expires_at.is_(None), ToolExecutionRow.expires_at > func.clock_timestamp())


def observation(row: ToolExecutionRow) -> ToolExecutionRecord:
    return ToolExecutionRecord.model_validate(row.record).model_copy(
        update={
            # The durable column also preserves ordering intent for records written before the JSON field existed.
            "sequential": row.sequential,
            "delivery_acknowledged": row.first_delivered_at is not None,
            "cancel_requested": row.cancel_requested_at is not None,
        }
    )


def external_state(row: ToolExecutionRow) -> ExternalExecutionState | None:
    return ExternalExecutionState.model_validate(row.external) if row.external is not None else None


async def notify(session: AsyncSession, row: ToolExecutionRow, *, notice: str | None = None) -> None:
    # Callers hold the execution row lock. Recovery and late foreground release
    # reuse the original intent without resetting a claimed or settled delivery.
    existing = await session.scalar(
        select(OutboxRow.id).where(OutboxRow.kind == "tool_result", OutboxRow.dedupe_key == row.id)
    )
    if existing is not None:
        return
    enqueue(
        session,
        organization_id=row.organization_id,
        workspace_id=row.workspace_id,
        kind="tool_result",
        dedupe_key=row.id,
        target={"thread_id": row.thread_id, "origin_run_id": row.run_id},
        payload={"execution_id": row.id} if notice is None else {"execution_id": row.id, "external_notice": notice},
    )


def settle_external(
    session: AsyncSession,
    row: ToolExecutionRow,
    record: ToolExecutionRecord,
    external: ExternalExecutionState,
    *,
    at: datetime,
    seconds: int,
    ref: ObjectRef | None = None,
) -> None:
    row.status = record.status
    row.record = record.model_copy(update={"completed_at": at}).model_dump(mode="json")
    row.external = external.model_dump(mode="json")
    row.completed_at = at
    row.expires_at = at + timedelta(seconds=seconds)
    row.result_ref = asdict(ref) if ref is not None else None
    ended(session, row)


async def cancel_row(session: AsyncSession, thread: ThreadRow, row: ToolExecutionRow, *, seconds: int) -> None:
    if row.completed_at is not None:
        return
    at = await now(session)
    row.cancel_requested_at = row.cancel_requested_at or at
    if (external := external_state(row)) is not None:
        settle_external(
            session,
            row,
            observation(row).model_copy(update={"status": "cancelled"}),
            external.model_copy(update={"awaiting_response": False}),
            at=at,
            seconds=seconds,
        )
        thread.version += 1


def delivered(row: ToolExecutionRow, at: datetime, seconds: int) -> None:
    if row.completed_at is not None and row.first_delivered_at is None:
        row.first_delivered_at = at
        assert row.expires_at is not None
        row.expires_at = min(row.expires_at, at + timedelta(seconds=seconds))


class Store:
    def __init__(self, runtime: Runtime) -> None:
        self.runtime = runtime

    async def save(self, execution: StoredToolExecution, *, poll_cancelled: bool | None = None) -> None:
        if execution.external is not None:
            assert execution.record.status == "running" and execution.external.awaiting_response
            await self._admit_external(execution.record, execution.external)
            return
        # Retry publication, never the operation. An uncertain commit is reconciled by stable identity.
        # Admission failures are returned immediately, before any effects can start.
        if not execution.record.terminal:
            await self._save(execution, poll_cancelled=poll_cancelled)
            return
        for attempt in range(3):
            try:
                await self._save(execution, poll_cancelled=poll_cancelled)
                return
            except LeaseLost:
                raise
            except Exception:
                if attempt == 2:
                    raise
                await asyncio.sleep(0.1 * (2**attempt))

    async def _admit_external(self, record: ToolExecutionRecord, external: ExternalExecutionState) -> None:
        lease = ORIGIN.get()
        try:
            async with transaction(self.runtime.storage) as session:
                if record.thread_id != lease.thread_id:
                    raise LeaseLost()
                thread, run, _, _ = await lock_thread_lease(session, lease)
                if thread.archived_at is not None or run.cancel_requested_at is not None:
                    raise LeaseLost()
                # The Thread lock serializes the cap with all admissions and settlements.
                if await session.get(ToolExecutionRow, record.execution_id) is not None:
                    return
                open_count = await session.scalar(
                    select(func.count())
                    .select_from(ToolExecutionRow)
                    .where(
                        ToolExecutionRow.thread_id == thread.id,
                        ToolExecutionRow.external.is_not(None),
                        ToolExecutionRow.completed_at.is_(None),
                    )
                )
                if open_count is not None and open_count >= 8:
                    raise ToolExecutionAdmissionRejected("This Thread already has eight open external requests.")
                created = await session.scalar(
                    insert(ToolExecutionRow)
                    .values(
                        id=record.execution_id,
                        organization_id=lease.organization_id,
                        workspace_id=lease.workspace_id,
                        thread_id=lease.thread_id,
                        run_id=lease.run_id,
                        attempt_id=lease.attempt_id,
                        status=record.status,
                        created_at=record.created_at,
                        record=record.model_dump(mode="json"),
                        external=external.model_dump(mode="json"),
                        environment_mounts=[],
                    )
                    .on_conflict_do_nothing(index_elements=[ToolExecutionRow.id])
                    .returning(ToolExecutionRow.id)
                )
                if created is not None:
                    thread.version += 1
        except LeaseLost:
            raise ToolExecutionAdmissionRejected(
                "Tool admission was rejected: its origin is no longer current."
            ) from None

    async def _save(self, execution: StoredToolExecution, *, poll_cancelled: bool | None = None) -> None:
        record, lease = execution.record, ORIGIN.get()
        if record.thread_id != lease.thread_id:
            raise LeaseLost()
        ref, key = None, None
        kept_ref = False
        try:
            if record.terminal and (record.result_available or execution.retry_prompt is not None):
                async with short_session(self.runtime.storage) as session:
                    row = await session.get(ToolExecutionRow, record.execution_id)
                    if (
                        row is None
                        or row.worker_id != lease.worker_id
                        or row.lease_token_hash is None
                        or not hmac.compare_digest(row.lease_token_hash, secret_hash(lease.token))
                    ):
                        raise LeaseLost()
                    upload = row.completed_at is None
                if upload:
                    data = Payload.encode(execution)
                    # Identical publication retries name identical immutable bytes.
                    key = (
                        f"tool-executions/{lease.workspace_id}/{record.execution_id}/{hashlib.sha256(data).hexdigest()}"
                    )
                    ref = await self.runtime.objects.put(key, data, content_type="application/json")
            kept_ref = await self._commit(record, lease, ref, execution.shell, execution.mcp_task, poll_cancelled)
        finally:
            if key is not None and not kept_ref:
                # Reconcile uncertain publication before removing bytes. A live owner may retry this key;
                # a terminal/expired identity can never publish a different result.
                async with short_session(self.runtime.storage) as session:
                    row = await session.get(ToolExecutionRow, record.execution_id)
                    discard = row is None or (
                        (row.completed_at is not None and (row.result_ref is None or row.result_ref["key"] != key))
                        or (poll_cancelled is False and row.cancel_requested_at is not None and row.result_ref is None)
                    )
                if discard:
                    await self.runtime.objects.delete(key)

    async def _commit(
        self,
        record: ToolExecutionRecord,
        lease: Lease,
        ref: ObjectRef | None,
        shell: ShellExecutionState | None,
        mcp_task: McpTaskExecutionState | None,
        poll_cancelled: bool | None,
    ) -> bool:
        async with transaction(self.runtime.storage) as session:
            row = await lock(session, ToolExecutionRow, record.execution_id)
            current = await now(session)
            if row is None:
                # Only initial admission may create a row. Expired identities cannot be resurrected.
                if record.status != "queued":
                    raise LeaseLost()
                # The INSERT's Thread foreign key also takes a row lock: follow Thread → Run → Attempt.
                try:
                    thread, run, _, current = await lock_thread_lease(session, lease)
                    if thread.archived_at is not None or run.cancel_requested_at is not None:
                        raise LeaseLost()
                except LeaseLost:
                    raise ToolExecutionAdmissionRejected(
                        "Tool admission was rejected: its origin is no longer current."
                    ) from None
                selected_mounts = MOUNTS.get()
                row = ToolExecutionRow(
                    id=record.execution_id,
                    organization_id=lease.organization_id,
                    workspace_id=lease.workspace_id,
                    thread_id=lease.thread_id,
                    run_id=lease.run_id,
                    attempt_id=lease.attempt_id,
                    worker_id=lease.worker_id,
                    lease_token_hash=secret_hash(lease.token),
                    lease_expires_at=current + timedelta(seconds=self.runtime.settings.worker.lease_seconds),
                    status=record.status,
                    sequential=record.sequential,
                    created_at=record.created_at,
                    record=record.model_dump(mode="json"),
                    environment_mounts=[m.model_dump(mode="json") for m in selected_mounts]
                    if selected_mounts is not None
                    else run.environment_mounts,
                )
                session.add(row)
                return False
            if (
                row.worker_id != lease.worker_id
                or row.lease_token_hash is None
                or not hmac.compare_digest(row.lease_token_hash, secret_hash(lease.token))
            ):
                raise LeaseLost()
            if row.completed_at is not None:
                # A retry (or late foreground release) never changes the first terminal result or deadlines.
                previous = observation(row)
                if record.foreground_released and not previous.foreground_released:
                    row.record = previous.model_copy(update={"foreground_released": True}).model_dump(mode="json")
                    if row.first_delivered_at is None and row.expires_at is not None and row.expires_at > current:
                        await notify(session, row)
                return ref is not None and row.result_ref is not None and row.result_ref.get("key") == ref.key
            if row.lease_expires_at is None or row.lease_expires_at <= current:
                raise LeaseLost()
            if poll_cancelled is False and row.cancel_requested_at is not None:
                raise LeaseLost()
            if observation(row).foreground_released:
                record = record.model_copy(update={"foreground_released": True})
            row.status, row.record = record.status, record.model_dump(mode="json")
            if shell is not None:
                row.shell = shell.model_dump(mode="json")
            if mcp_task is not None:
                row.mcp_task = mcp_task.model_dump(mode="json", by_alias=True)
                row.mcp_poll_at = None if record.terminal else mcp_task.due_at
            if record.terminal:
                assert record.completed_at is not None
                row.completed_at = record.completed_at
                ended(session, row)
                row.expires_at = record.completed_at + timedelta(
                    seconds=self.runtime.settings.tool_executions.max_retention_seconds
                )
                row.result_ref = asdict(ref) if ref is not None else None
                if record.foreground_released:
                    await notify(session, row)
                return ref is not None
            return False

    async def get(self, thread_id: str, execution_id: str) -> StoredToolExecution | None:
        async with short_session(self.runtime.storage) as session:
            row = await session.scalar(
                select(ToolExecutionRow).where(
                    ToolExecutionRow.id == execution_id, ToolExecutionRow.thread_id == thread_id, available()
                )
            )
            if row is None:
                return None
            record, ref = observation(row), ObjectRef(**row.result_ref) if row.result_ref is not None else None
            shell = ShellExecutionState.model_validate(row.shell) if row.shell is not None else None
            mcp_task = McpTaskExecutionState.model_validate(row.mcp_task) if row.mcp_task is not None else None
            external = external_state(row)
        if ref is None:
            return StoredToolExecution(record, shell=shell, mcp_task=mcp_task, external=external)
        data = await read(self.runtime.objects, ref)
        return replace(
            Payload.model_validate_json(data).execution(record), shell=shell, mcp_task=mcp_task, external=external
        )

    async def list(self, thread_id: str, *, offset: int, limit: int) -> tuple[ToolExecutionRecord, ...]:
        priority = case(
            (ToolExecutionRow.completed_at.is_(None), 0),
            ((ToolExecutionRow.status == "succeeded") & ToolExecutionRow.first_delivered_at.is_(None), 1),
            (ToolExecutionRow.status.in_(["failed", "cancelled", "lost"]), 2),
            else_=3,
        )
        async with short_session(self.runtime.storage) as session:
            rows = (
                await session.execute(
                    select(
                        ToolExecutionRow.record,
                        ToolExecutionRow.sequential,
                        ToolExecutionRow.first_delivered_at.is_not(None),
                        ToolExecutionRow.cancel_requested_at.is_not(None),
                    )
                    .where(ToolExecutionRow.thread_id == thread_id, available())
                    .order_by(priority, ToolExecutionRow.created_at.desc(), ToolExecutionRow.id.desc())
                    .offset(offset)
                    .limit(limit)
                )
            ).all()
            return tuple(
                ToolExecutionRecord.model_validate(raw).model_copy(
                    update={
                        "sequential": sequential,
                        "delivery_acknowledged": delivered_ack,
                        "cancel_requested": cancel_requested,
                    }
                )
                for raw, sequential, delivered_ack, cancel_requested in rows
            )

    async def request_cancellation(self, thread_id: str, execution_id: str) -> None:
        async with transaction(self.runtime.storage) as session:
            thread = await lock(session, ThreadRow, thread_id)
            row = await lock(session, ToolExecutionRow, execution_id)
            if thread is not None and row is not None and row.thread_id == thread.id:
                await cancel_row(
                    session, thread, row, seconds=self.runtime.settings.tool_executions.max_retention_seconds
                )

    async def release_foreground(self, thread_id: str, execution_id: str) -> None:
        lease = ORIGIN.get()
        async with transaction(self.runtime.storage) as session:
            row = await lock(session, ToolExecutionRow, execution_id)
            current = await now(session)
            if (
                row is None
                or row.thread_id != thread_id
                or row.worker_id != lease.worker_id
                or row.lease_token_hash is None
                or not hmac.compare_digest(row.lease_token_hash, secret_hash(lease.token))
                or row.lease_expires_at is None
                or row.lease_expires_at <= current
            ):
                raise LeaseLost()
            record = observation(row)
            row.record = record.model_copy(update={"foreground_released": True}).model_dump(mode="json")
            if row.completed_at is not None and row.first_delivered_at is None:
                await notify(session, row)

    async def acknowledge_delivery(self, thread_id: str, execution_id: str) -> None:
        async with transaction(self.runtime.storage) as session:
            row = await lock(session, ToolExecutionRow, execution_id)
            if row is not None and row.thread_id == thread_id:
                run = await session.get(RunRow, row.run_id)
                if run is not None and await managed_inline(session, run):
                    # Harness reconciliation precedes durable checkpoint publication. Only that
                    # transaction may consume a managed inline result and shorten its retention.
                    return
                delivered(row, await now(session), self.runtime.settings.tool_executions.delivered_retention_seconds)
