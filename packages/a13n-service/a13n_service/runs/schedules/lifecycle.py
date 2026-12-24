"""ScheduleTrigger records and timeline changes inside the caller's locked Schedule transaction."""

from datetime import datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from a13n_service.infra.db import after_commit
from a13n_service.infra.ids import new_object_id
from a13n_service.infra.telemetry import meter
from a13n_service.resources.agents import stored
from a13n_service.runs.runtime import Runtime
from a13n_service.runs.schedules import webhooks
from a13n_service.runs.schedules.calendar import TIMEZONE_DATA_VERSION, Calendar
from a13n_service.runs.schedules.schemas import (
    CronSchedule,
    OccurrenceSnapshot,
    OccurrenceStatus,
    OnceSchedule,
    ScheduleInvocation,
    ScheduleRule,
    ScheduleTrigger,
)
from a13n_service.runs.schedules.tables import OccurrenceRow, ScheduleRow
from a13n_service.tenancy.authorize import ExecutionAuthority

DISPOSITIONS = meter.create_counter(
    "a13n.schedule.dispositions",
    unit="{occurrence}",
    description="Committed occurrence dispositions; submitted does not mean execution started",
)
DISPATCH_DELAY = meter.create_histogram(
    "a13n.schedule.dispatch_delay",
    unit="s",
    description="Scheduled fire to automatic disposition; no human or execution wait",
    explicit_bucket_boundaries_advisory=(1, 5, 15, 30, 60, 300, 900, 3600, 86400),
)


def _observe(session: AsyncSession, item: OccurrenceRow, at: datetime) -> None:
    labels = {"trigger": item.trigger, "status": item.status, "reason": item.reason or "none"}
    delay = max(0, (at - item.scheduled_at).total_seconds()) if item.scheduled_at else None

    async def committed() -> None:
        DISPOSITIONS.add(1, labels)
        if delay is not None:
            DISPATCH_DELAY.record(delay, {"status": labels["status"]})

    after_commit(session, committed)


def rule(row: ScheduleRow) -> ScheduleRule:
    if row.schedule_type == "once":
        assert row.run_at is not None
        return OnceSchedule(type="once", run_at=row.run_at)
    assert row.cron_expression is not None and row.timezone is not None
    return CronSchedule(expression=row.cron_expression, timezone=row.timezone)


def calendar(row: ScheduleRow) -> Calendar:
    assert row.cron_expression is not None and row.timezone is not None
    return Calendar.parse(row.cron_expression, row.timezone)


def next_fire(row: ScheduleRow, current: datetime) -> datetime | None:
    after = max(current, row.last_processed_fire_at) if row.last_processed_fire_at else current
    if row.schedule_type == "once":
        return row.run_at if row.run_at is not None and row.run_at > after else None
    return calendar(row).next(after)


def latest_due(row: ScheduleRow, current: datetime) -> datetime | None:
    if row.next_fire_at is None or row.next_fire_at > current:
        return None
    if row.schedule_type == "once":
        return row.next_fire_at
    return calendar(row).previous(current + timedelta(microseconds=1))


async def occurrence(
    session: AsyncSession,
    runtime: Runtime,
    row: ScheduleRow,
    current: datetime,
    *,
    trigger: ScheduleTrigger,
    scheduled_at: datetime | None = None,
    status: OccurrenceStatus = "pending",
    reason: str | None = None,
    requested_by_id: str | None = None,
    request_key: str | None = None,
    request_digest: str | None = None,
    authority: ExecutionAuthority | None = None,
) -> OccurrenceRow:
    offset = (
        scheduled_at.astimezone(calendar(row).timezone).utcoffset()
        if scheduled_at and row.schedule_type == "cron"
        else None
    )
    snapshot = OccurrenceSnapshot(
        environment_paths="alias",
        name=row.name,
        schedule=rule(row),
        max_lateness_seconds=row.max_lateness_seconds,
        invocation=stored.read(ScheduleInvocation, row.invocation, kind="schedule", id=row.id),
        timezone_data_version=TIMEZONE_DATA_VERSION,
        utc_offset_seconds=int(offset.total_seconds()) if offset is not None else None,
    )
    result = OccurrenceRow(
        id=new_object_id("occ"),
        app_id=row.app_id,
        app_context=row.app_context,
        organization_id=row.organization_id,
        workspace_id=row.workspace_id,
        schedule_id=row.id,
        session_id=row.session_id,
        trigger=trigger,
        scheduled_at=scheduled_at,
        covered_from_at=row.next_fire_at if scheduled_at else None,
        schedule_version=row.version,
        snapshot=snapshot.model_dump(mode="json"),
        principal_id=row.principal_id,
        authority=row.authority if authority is None else authority.model_dump(mode="json"),
        requested_by_id=requested_by_id,
        request_key=request_key,
        request_digest=request_digest,
        status=status,
        reason=reason,
        deadline_at=(scheduled_at or current) + timedelta(seconds=row.max_lateness_seconds),
        dispatch_attempts=0,
        next_attempt_at=current if status == "pending" else None,
        finished_at=None if status == "pending" else current,
    )
    session.add(result)
    await session.flush()
    row.last_occurrence_id = result.id
    if status == "pending":
        row.pending_occurrence_id = result.id
    if scheduled_at is not None:
        row.last_processed_fire_at = scheduled_at
    await webhooks.occurrence_changed(session, runtime, result, current)
    if status != "pending":
        _observe(session, result, current)
    return result


async def complete_once(
    session: AsyncSession, runtime: Runtime, row: ScheduleRow, item: OccurrenceRow, at: datetime
) -> None:
    """Completion concerns automatic submission, never the resulting Run or manual dispatch."""
    if (
        row.schedule_type == "once"
        and row.state == "enabled"
        and item.trigger == "scheduled"
        and item.status in {"submitted", "skipped", "failed"}
    ):
        row.state, row.pause_reason, row.next_fire_at = "completed", None, None
        await webhooks.schedule_changed(session, runtime, row, at)


async def finish(
    session: AsyncSession,
    runtime: Runtime,
    row: ScheduleRow,
    item: OccurrenceRow,
    current: datetime,
    *,
    status: OccurrenceStatus,
    reason: str | None,
) -> None:
    item.status, item.reason, item.finished_at = status, reason, current
    _observe(session, item, current)
    item.next_attempt_at = None
    if row.pending_occurrence_id == item.id:
        row.pending_occurrence_id = None
    await complete_once(session, runtime, row, item, current)
    await webhooks.occurrence_changed(session, runtime, item, current)


async def cancel_pending(
    session: AsyncSession, runtime: Runtime, row: ScheduleRow, current: datetime, reason: str
) -> str | None:
    if row.pending_occurrence_id is None:
        return None
    item = await session.get_one(OccurrenceRow, row.pending_occurrence_id)
    await finish(session, runtime, row, item, current, status="cancelled", reason=reason)
    await session.flush()
    return item.id


async def close_due(session: AsyncSession, runtime: Runtime, row: ScheduleRow, current: datetime, reason: str) -> None:
    """Before replacing a timeline, retain one skipped record for its unprocessed elapsed range."""
    due = latest_due(row, current)
    if due is not None:
        await occurrence(
            session, runtime, row, current, trigger="scheduled", scheduled_at=due, status="skipped", reason=reason
        )
