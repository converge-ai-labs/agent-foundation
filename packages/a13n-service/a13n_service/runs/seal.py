"""Ending an attempt: sealing its run, or returning the run to accepted for recovery or handoff.

Three callers hold different authority (worker lease, interrupt of an accepted run, the expiry sweep) but
share one transition, so thread pointers, input disposition, child notification and webhooks are decided
in one place. Cleanup is staged durably with the transition. The transaction owner advances successors
after commit; only telemetry uses callbacks. Every sealed run is the history its thread continues, but failed or
cancelled runs pause their thread's automatic advancement.
"""

from datetime import datetime, timedelta
from typing import Literal

from a13n_logging import exception_details, get_logger
from sqlalchemy import select, tuple_, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import set_committed_value

from a13n_service.infra.db import after_commit, lock, now, transaction
from a13n_service.infra.outbox import enqueue_once
from a13n_service.infra.sweeps import item
from a13n_service.infra.telemetry import meter
from a13n_service.runs import checkpoints, inbox
from a13n_service.runs.accept import advance
from a13n_service.runs.attempts import Lease, lock_thread_lease
from a13n_service.runs.runtime import Runtime
from a13n_service.runs.schedules.completion import complete as complete_occurrence
from a13n_service.runs.schemas import Failure, Outcome, Sealed
from a13n_service.runs.seal_events import publish_after_commit
from a13n_service.runs.tables import AttemptRow, RunRow, ThreadRow, ToolExecutionRow
from a13n_service.runs.usage import totals
from a13n_service.runs.webhooks import LifecycleKind, notify_subscribers

logger = get_logger(__name__)

ATTEMPT_DURATION = meter.create_histogram(
    "a13n.attempt.duration",
    unit="s",
    description="Time from claim to the end of an attempt, by how it ended",
    explicit_bucket_boundaries_advisory=(1, 2.5, 5, 10, 30, 60, 120, 300, 600, 1200, 1800, 3600),
)
ATTEMPTS_ENDED = meter.create_counter(
    "a13n.attempt.ended",
    unit="{attempt}",
    description="Committed attempt endings, including recovery and planned handoff",
)
RUN_DURATION = meter.create_histogram(
    "a13n.run.duration",
    unit="s",
    description="Run creation to seal, including queueing and recovery; not human wait after seal",
    explicit_bucket_boundaries_advisory=(1, 5, 15, 30, 60, 120, 300, 600, 1800, 3600, 14400, 86400),
)
RUNS_SEALED = meter.create_counter(
    "a13n.runs.sealed", unit="{run}", description="Sealed runs by status, and by failure code when they failed"
)

_ATTEMPT_STATUS: dict[Sealed, str] = {
    "completed": "succeeded",
    "waiting": "succeeded",
    "failed": "failed",
    "cancelled": "cancelled",
}
_RUN_EVENTS: dict[str, LifecycleKind] = {
    "accepted": "run.accepted",
    "waiting": "run.waiting",
    "completed": "run.completed",
    "failed": "run.failed",
    "cancelled": "run.cancelled",
}
_ATTEMPT_EVENTS: dict[str, LifecycleKind] = {
    "succeeded": "run_attempt.succeeded",
    "yielded": "run_attempt.yielded",
    "failed": "run_attempt.failed",
    "cancelled": "run_attempt.cancelled",
}


def _kinds(run_status: str, attempt_status: str | None) -> list[LifecycleKind]:
    return [_RUN_EVENTS[run_status], *([_ATTEMPT_EVENTS[attempt_status]] if attempt_status else [])]


def recovery_delay(attempts: int) -> timedelta:
    """Backoff before a recovered run is claimable again; bounded so recovery never stalls for long."""
    return timedelta(seconds=min(60, 2 ** max(0, attempts - 1)))


def _finish_attempt(
    session: AsyncSession, attempt: AttemptRow, status: str, *, at: datetime, failure: Failure | None = None
) -> None:
    attempt.status, attempt.finished_at = status, at
    if failure is not None:
        attempt.failure = failure.model_dump()
    seconds = (at - attempt.created_at).total_seconds()
    fields = {
        "run_id": attempt.run_id,
        "attempt_id": attempt.id,
        "status": status,
        "reason": failure.code if failure is not None else attempt.yield_reason,
        "duration_ms": round(seconds * 1000),
    }

    async def ended() -> None:
        ATTEMPT_DURATION.record(seconds, {"status": status})
        reason = (
            "lease_expired"
            if failure is not None and failure.code == "lease_expired"
            else "failure"
            if failure is not None
            else "handoff"
            if status == "yielded"
            else "none"
        )
        ATTEMPTS_ENDED.add(1, {"status": status, "reason": reason})
        logger.info("Attempt ended", extra=fields)

    after_commit(session, ended)


def _sealed(session: AsyncSession, run: RunRow, outcome: Outcome, at: datetime) -> None:
    reason = outcome.failure.code if outcome.failure is not None else outcome.reason
    labels = {"status": outcome.status} | ({"reason": reason} if reason is not None else {})
    fields = {"run_id": run.id, "status": outcome.status, "reason": reason}
    duration = max(0, (at - run.created_at).total_seconds())

    async def sealed() -> None:
        RUNS_SEALED.add(1, labels)
        RUN_DURATION.record(duration, {"status": outcome.status})
        logger.info("Run sealed", extra=fields)

    after_commit(session, sealed)


async def seal(
    session: AsyncSession,
    runtime: Runtime,
    thread: ThreadRow,
    run: RunRow,
    attempt: AttemptRow | None,
    outcome: Outcome,
    *,
    at: datetime,
) -> None:
    """The terminal transition. The caller holds thread → run → attempt locks and has verified its authority."""
    # Read before the run changes: the query would flush a sealed status, and sealed facts are immutable.
    usage = await totals(session, run.id)
    if outcome.status == "cancelled" and run.cancel_requested_at is None:
        await _cancel_mcp_tasks(session, run.id, at)
    if attempt is not None:
        _finish_attempt(session, attempt, _ATTEMPT_STATUS[outcome.status], at=at, failure=outcome.failure)
    _sealed(session, run, outcome, at)
    kinds = _kinds(outcome.status, attempt.status if attempt is not None else None)
    run.status, run.sealed_at, run.current_attempt_id = outcome.status, at, None
    run.output = outcome.output
    if outcome.pending is not None:
        run.pending, run.wait_reason = outcome.pending.model_dump(mode="json"), outcome.pending.reason
    if outcome.failure is not None:
        run.failure = outcome.failure.model_dump()
    run.usage_at_seal = usage
    await session.flush()
    # Update only the pointers and return their stamps. An ORM Thread flush would eagerly reload its
    # deferred imported history because that immutable column has an INSERT server default.
    version, updated_at = (
        await session.execute(
            update(ThreadRow)
            .where(ThreadRow.id == thread.id)
            .values(current_run_id=None, last_run_id=run.id)
            .returning(ThreadRow.version, ThreadRow.updated_at)
            .execution_options(synchronize_session="fetch")
        )
    ).one()
    set_committed_value(thread, "version", version)
    set_committed_value(thread, "updated_at", updated_at)
    await inbox.release_assigned(session, thread, run, at=at)
    if thread.origin == "child" and outcome.status != "waiting":
        # One result per sealed child run; the parent's delivery validates and inserts it later.
        await enqueue_once(
            session,
            organization_id=run.organization_id,
            workspace_id=run.workspace_id,
            kind="child_result",
            dedupe_key=run.id,
            target={"thread_id": thread.origin_thread_id, "origin_run_id": thread.origin_run_id},
            payload={"child_run_id": run.id},
        )
    await complete_occurrence(session, runtime, thread, run, at)
    await notify_subscribers(session, runtime, run, kinds, at=at, attempt=attempt)
    await publish_after_commit(session, runtime, run, outcome.status)
    await checkpoints.reclaim(session, run)


async def recover(
    session: AsyncSession,
    runtime: Runtime,
    thread: ThreadRow,
    run: RunRow,
    attempt: AttemptRow,
    *,
    at: datetime,
    status: Literal["yielded", "failed"],
    failure: Failure | None = None,
    yield_reason: str | None = None,
) -> None:
    """Close the attempt and return the run to accepted, or fail it when a failed attempt was its last one.

    Assignments stay with the run: the next attempt restores the last checkpoint and reoffers what is
    still assigned. A handoff is immediately due and uses none of `max_attempts`; a failure waits out a
    bounded backoff.
    """
    if run.cancel_requested_at is not None:
        await seal(session, runtime, thread, run, attempt, Outcome.cancelled(), at=at)
        return
    if run.trigger == "realtime":
        failure = failure or Failure(code="realtime_unavailable", message="The realtime attempt lost its connection")
        await seal(session, runtime, thread, run, attempt, Outcome(status="failed", failure=failure), at=at)
        return
    if status == "failed" and run.attempts >= run.max_attempts:
        await seal(session, runtime, thread, run, attempt, Outcome(status="failed", failure=failure), at=at)
        return
    attempt.yield_reason = yield_reason
    _finish_attempt(session, attempt, status, at=at, failure=failure)
    run.status, run.current_attempt_id = "accepted", None
    run.available_at = at if status == "yielded" else at + recovery_delay(run.attempts)
    await session.flush()
    await notify_subscribers(session, runtime, run, _kinds("accepted", status), at=at, attempt=attempt)
    if run.available_at <= at:
        runtime.wake_workers(session)


async def _cancel_mcp_tasks(session: AsyncSession, run_id: str, at: datetime) -> None:
    # Parked input-required tasks are otherwise not due until expiry. Keep their execution fences intact.
    await session.execute(
        update(ToolExecutionRow)
        .where(
            ToolExecutionRow.run_id == run_id,
            ToolExecutionRow.mcp_task.is_not(None),
            ToolExecutionRow.completed_at.is_(None),
            ToolExecutionRow.cancel_requested_at.is_(None),
        )
        .values(cancel_requested_at=at)
    )


async def stop(session: AsyncSession, runtime: Runtime, thread: ThreadRow, run: RunRow) -> None:
    """Cancel an active run under its thread and run locks: an accepted run seals now, a running one is asked to
    stop at its next safe boundary. A sealed run is left as it is."""
    from a13n_service.runs.notices import suppress

    if run.status != "accepted" and (run.status != "running" or run.cancel_requested_at is not None):
        return
    await suppress(session, thread.id, run_id=run.id)
    current = await now(session)
    if run.status == "accepted":
        await seal(session, runtime, thread, run, None, Outcome.cancelled(), at=current)
    else:
        run.cancel_requested_at = current
        await _cancel_mcp_tasks(session, run.id, current)
    await session.flush()


async def seal_attempt(
    runtime: Runtime, lease: Lease, outcome: Outcome, *, display: checkpoints.DisplayWrite | None = None
) -> None:
    """The worker's seal of a failure or cancellation; a completed or waiting outcome seals in its final checkpoint's
    transaction instead.

    A failed or cancelled attempt may pass the display it folded, its unfinished items interrupted, which becomes
    the run's final display in the same transaction; the state pointer stays at the last checkpoint, which a
    successor continues.
    """
    async with transaction(runtime.storage) as session:
        thread, run, attempt, current = await lock_thread_lease(session, lease)
        if display is not None:
            checkpoints.record_display(session, run, display)
        await seal(session, runtime, thread, run, attempt, outcome, at=current)
    if outcome.status in {"completed", "waiting"}:
        await advance(runtime, lease.thread_id)


async def release_attempt(
    runtime: Runtime,
    lease: Lease,
    *,
    status: Literal["yielded", "failed"],
    failure: Failure | None = None,
    yield_reason: str | None = None,
) -> None:
    """The worker gives the run back: a planned handoff, or a transient failure within `max_attempts`."""
    async with transaction(runtime.storage) as session:
        thread, run, attempt, current = await lock_thread_lease(session, lease)
        await recover(
            session,
            runtime,
            thread,
            run,
            attempt,
            at=current,
            status=status,
            failure=failure,
            yield_reason=yield_reason,
        )


class LeaseExpirer:
    """Recover a bounded page of expired attempts per pass, rotating past contention and failures.

    The cursor is only scan progress: each item rechecks durable authority under locks. Advancing before
    processing an item also lets a cancelled pass continue past it; a later rotation retries it.
    """

    def __init__(self, runtime: Runtime, *, batch: int):
        self.runtime, self.batch = runtime, batch
        self.after: tuple[datetime, str] | None = None

    async def __call__(self) -> None:
        runtime = self.runtime
        async with transaction(runtime.storage) as session:
            query = (
                select(RunRow.thread_id, RunRow.id, AttemptRow.id, AttemptRow.lease_expires_at)
                .join(RunRow, RunRow.current_attempt_id == AttemptRow.id)
                .where(AttemptRow.status.in_(("leased", "running")), AttemptRow.lease_expires_at < await now(session))
                .order_by(AttemptRow.lease_expires_at, AttemptRow.id)
                .limit(self.batch)
            )
            if self.after is not None:
                query = query.where(tuple_(AttemptRow.lease_expires_at, AttemptRow.id) > self.after)
            expired = (await session.execute(query)).all()
        for thread_id, run_id, attempt_id, expires_at in expired:
            self.after = expires_at, attempt_id
            try:
                with item("expire_leases"):
                    await _expire(runtime, thread_id, run_id, attempt_id)
            except Exception as error:
                logger.warning(
                    "Lease expiry failed",
                    extra={
                        "run_id": run_id,
                        "error_type": type(error).__name__,
                        "exception_details": exception_details(error),
                    },
                )
        if len(expired) < self.batch:
            self.after = None


async def _expire(runtime: Runtime, thread_id: str, run_id: str, attempt_id: str) -> None:
    async with transaction(runtime.storage) as session:
        thread = await lock(session, ThreadRow, thread_id, skip_locked=True)
        if thread is None:
            return
        run = await lock(session, RunRow, run_id, skip_locked=True)
        if run is None:
            return
        attempt = await lock(session, AttemptRow, attempt_id, skip_locked=True)
        if attempt is None:
            return
        current = await now(session)
        if (
            run.status != "running"
            or run.current_attempt_id != attempt.id
            or attempt.status not in {"leased", "running"}
            or attempt.lease_expires_at >= current
        ):
            return
        await recover(
            session,
            runtime,
            thread,
            run,
            attempt,
            at=current,
            status="failed",
            failure=Failure(code="lease_expired", message="The worker stopped renewing its lease"),
        )
