"""SQLite authority for Schedule definitions, occurrence claims, and settlement."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import cast
from uuid import uuid4

from sqlalchemy import delete, func, or_, select, tuple_, update
from sqlalchemy.orm import Session
from sqlalchemy.sql import ColumnElement

from a13n_harness_ui.storage.checkpoint_lock import checkpoint_lock
from a13n_harness_ui.storage.database import DatabaseSessions, short_session, transaction, write_transaction
from a13n_harness_ui.storage.models import (
    CoordinatorWorkerRecord,
    ScheduleOccurrenceRecord,
    ScheduleRecord,
    ThreadConfigurationRecord,
    ThreadRecord,
    ToolExecutionHeadRecord,
)
from a13n_harness_ui.storage.ownership import OwnershipLocks

from .models import (
    AttachedScheduleSummary,
    CreatedVia,
    ExistingThread,
    NewThread,
    OccurrencePage,
    OccurrenceStatus,
    OccurrenceView,
    Outcome,
    ScheduleCreate,
    ScheduleError,
    ScheduleOrigin,
    SchedulePage,
    ScheduleRead,
    ScheduleStatus,
    ScheduleSummary,
    ScheduleView,
    Trigger,
)
from .rules import CronRule, IntervalRule, OnceRule, Rule, latest_fire, next_fire

S = ScheduleRecord
OccurrenceRow = ScheduleOccurrenceRecord
ACTIVE_INSTANCE_LIMIT = 50
ACTIVE_THREAD_LIMIT = 10


def _rule(row: ScheduleRecord) -> Rule:
    if row.rule_kind == "cron":
        assert row.cron_expression is not None and row.timezone is not None
        return CronRule(kind="cron", expression=row.cron_expression, timezone=row.timezone)
    if row.rule_kind == "interval":
        assert row.interval_seconds is not None
        return IntervalRule(kind="interval", interval_seconds=row.interval_seconds)
    assert row.once_at is not None
    return OnceRule(kind="once", run_at=row.once_at)


def _view(row: ScheduleRecord, *, thread_title: str | None = None) -> ScheduleView:
    target = (
        ExistingThread(thread_id=row.target_thread_id)
        if row.target_thread_id is not None
        else NewThread(project_id=row.project_id, agent_id=row.agent_id, model_id=row.model_id)
    )
    return ScheduleView(
        schedule_id=row.schedule_id,
        name=row.name,
        prompt=row.prompt,
        target=target,
        thread_title=thread_title,
        rule=_rule(row),
        interval_anchor_at=row.interval_anchor_at,
        next_at=row.next_at,
        last_processed_fire_at=row.last_processed_fire_at,
        max_runs=row.max_runs,
        expires_at=row.expires_at,
        max_lateness_seconds=row.max_lateness_seconds,
        status=cast(ScheduleStatus, row.status),
        reason=row.reason,
        run_count=row.run_count,
        failure_streak=row.failure_streak,
        version=row.version,
        created_via=cast(CreatedVia, row.created_via),
        created_by_thread_id=row.created_by_thread_id,
        created_at=row.created_at,
        updated_at=row.updated_at,
        delete_requested_at=row.delete_requested_at,
    )


def _cursor(value: str) -> tuple[datetime, str]:
    try:
        instant, key = value.split("/", 1)
        parsed = datetime.fromisoformat(instant)
        if parsed.tzinfo is not None and key:
            return parsed, key
    except ValueError:
        pass
    raise ScheduleError("Invalid page cursor.", code="schedule_invalid_cursor")


def _missing() -> ScheduleError:
    return ScheduleError("Schedule not found.", code="schedule_not_found")


def _busy() -> ScheduleError:
    return ScheduleError("This Schedule cannot start another Run.", code="schedule_busy")


def _change(row: ScheduleRecord, now: datetime) -> None:
    row.updated_at = now
    row.version += 1


def _complete(row: ScheduleRecord, reason: str) -> None:
    row.status = "completed"
    row.reason = reason
    row.next_at = None


def _assign(row: ScheduleRecord, command: ScheduleCreate, now: datetime, *, initialize: bool = False) -> None:
    row.name, row.prompt = command.name, command.prompt
    row.target_mode = command.target.mode
    if isinstance(command.target, ExistingThread):
        row.target_thread_id = command.target.thread_id
        row.project_id = row.agent_id = row.model_id = None
    else:
        row.target_thread_id = None
        row.project_id, row.agent_id, row.model_id = (
            command.target.project_id,
            command.target.agent_id,
            command.target.model_id,
        )
    row.max_runs, row.expires_at = command.max_runs, command.expires_at
    row.max_lateness_seconds = command.max_lateness_seconds
    if initialize or command.rule != _rule(row):
        row.rule_kind = command.rule.kind
        row.cron_expression = command.rule.expression if isinstance(command.rule, CronRule) else None
        row.timezone = command.rule.timezone if isinstance(command.rule, CronRule) else None
        row.interval_seconds = command.rule.interval_seconds if isinstance(command.rule, IntervalRule) else None
        row.interval_anchor_at = now if isinstance(command.rule, IntervalRule) else None
        row.once_at = command.rule.run_at if isinstance(command.rule, OnceRule) else None
        row.next_at = next_fire(command.rule, after=now, anchor=now)
        row.last_processed_fire_at = None
        if row.next_at is None:
            raise ScheduleError("Choose a future time for a one-time Schedule.", code="schedule_time_in_past")
    if row.status != command.status:
        if command.status == "enabled":
            row.failure_streak = 0
            if not initialize and row.last_processed_fire_at is not None and row.next_at is None:
                raise _busy()
        row.status = command.status
        row.reason = None
    if row.max_runs is not None and row.run_count >= row.max_runs:
        _complete(row, "max_runs")
    elif row.expires_at is not None and row.expires_at <= now:
        _complete(row, "expired")


class ScheduleRepository:
    def __init__(self, sessions: DatabaseSessions, root: Path) -> None:
        self._sessions = sessions
        self._root = root
        self._lock_directory = root / "schedule-run-locks"

    @asynccontextmanager
    async def execution_lock(self, schedule_id: str) -> AsyncIterator[bool]:
        """Exclude recovery from active receipts, including continuations in another local App."""
        locks = OwnershipLocks(self._lock_directory)
        try:
            yield await locks.acquire(schedule_id)
        finally:
            await locks.release(schedule_id)

    async def get(self, schedule_id: str) -> ScheduleView:
        async with short_session(self._sessions) as session:
            row = await session.get(S, schedule_id)
            if row is None:
                raise _missing()
            title = (
                await session.scalar(select(ThreadRecord.title).where(ThreadRecord.thread_id == row.target_thread_id))
                if row.target_thread_id
                else None
            )
            return _view(row, thread_title=title)

    async def list(
        self,
        *,
        status: ScheduleStatus | None = None,
        thread_id: str | None = None,
        project_id: str | None = None,
        cursor: str | None = None,
        limit: int = 50,
    ) -> SchedulePage:
        query = (
            select(S, ThreadRecord.title)
            .outerjoin(ThreadRecord, ThreadRecord.thread_id == S.target_thread_id)
            .where(S.delete_requested_at.is_(None))
        )
        if status is not None:
            query = query.where(S.status == status)
        if thread_id is not None:
            query = query.where(S.target_thread_id == thread_id)
        if project_id is not None:
            query = query.where(
                or_(
                    S.project_id == project_id,
                    S.target_thread_id.in_(
                        select(ThreadConfigurationRecord.thread_id).where(
                            ThreadConfigurationRecord.project_id == project_id
                        )
                    ),
                )
            )
        if cursor is not None:
            query = query.where(tuple_(S.created_at, S.schedule_id) < _cursor(cursor))
        async with short_session(self._sessions) as session:
            rows = list(
                await session.execute(query.order_by(S.created_at.desc(), S.schedule_id.desc()).limit(limit + 1))
            )
            items = tuple(_view(row, thread_title=title) for row, title in rows[:limit])
        next_cursor = f"{items[-1].created_at.isoformat()}/{items[-1].schedule_id}" if len(rows) > limit else None
        return SchedulePage(items=items, next_cursor=next_cursor)

    async def history(self, schedule_id: str, *, cursor: str | None = None, limit: int = 50) -> OccurrencePage:
        query = select(OccurrenceRow).where(OccurrenceRow.schedule_id == schedule_id)
        if cursor is not None:
            query = query.where(tuple_(OccurrenceRow.due_at, OccurrenceRow.occurrence_id) < _cursor(cursor))
        async with short_session(self._sessions) as session:
            if await session.get(S, schedule_id) is None:
                raise _missing()
            rows = list(
                await session.scalars(
                    query.order_by(OccurrenceRow.due_at.desc(), OccurrenceRow.occurrence_id.desc()).limit(limit + 1)
                )
            )
            items = tuple(OccurrenceView.model_validate(row) for row in rows[:limit])
        next_cursor = f"{items[-1].due_at.isoformat()}/{items[-1].occurrence_id}" if len(rows) > limit else None
        return OccurrencePage(items=items, next_cursor=next_cursor)

    async def occurrence(self, schedule_id: str, occurrence_id: str) -> OccurrenceView:
        async with short_session(self._sessions) as session:
            row = await session.get(OccurrenceRow, occurrence_id)
            if row is None or row.schedule_id != schedule_id:
                raise ScheduleError("Occurrence not found.", code="schedule_occurrence_not_found")
            return OccurrenceView.model_validate(row)

    async def summary(self) -> ScheduleSummary:
        async with short_session(self._sessions) as session:
            running, unread, waiting = (
                await session.execute(
                    select(
                        func.count().filter(OccurrenceRow.status.in_(("dispatching", "running"))),
                        func.count().filter(OccurrenceRow.revision > OccurrenceRow.read_revision),
                        func.count().filter(OccurrenceRow.status == "suspended"),
                    )
                    .join(S, S.schedule_id == OccurrenceRow.schedule_id)
                    .where(S.delete_requested_at.is_(None))
                )
            ).one()
            paused = await session.scalar(
                select(func.count())
                .select_from(S)
                .where(S.status == "paused", S.reason.is_not(None), S.delete_requested_at.is_(None))
            )
            attached = (
                await session.execute(
                    select(
                        S.target_thread_id,
                        func.count(),
                        func.count().filter(S.status == "enabled"),
                        func.min(S.next_at).filter(S.status == "enabled"),
                    )
                    .where(S.target_thread_id.is_not(None), S.delete_requested_at.is_(None))
                    .group_by(S.target_thread_id)
                )
            ).all()
        return ScheduleSummary(
            attention_count=(paused or 0) + waiting,
            running_count=running,
            unread_count=unread,
            by_thread_counts={
                thread_id: AttachedScheduleSummary(active_count=active, total_count=total, next_at=next_at)
                for thread_id, total, active, next_at in attached
                if thread_id is not None
            },
        )

    async def mark_read(self, reads: tuple[ScheduleRead, ...]) -> None:
        def persist(session: Session) -> None:
            for request in reads:
                session.execute(
                    update(OccurrenceRow)
                    .where(
                        OccurrenceRow.occurrence_id == request.occurrence_id,
                        OccurrenceRow.read_revision < request.revision,
                        OccurrenceRow.revision >= request.revision,
                    )
                    .values(read_revision=request.revision)
                )

        await write_transaction(self._sessions, persist)

    async def save(
        self,
        command: ScheduleCreate,
        *,
        now: datetime,
        schedule_id: str | None = None,
        expected_version: int | None = None,
        created_via: CreatedVia = "webui",
        created_by_thread_id: str | None = None,
    ) -> ScheduleView:
        def persist(session: Session) -> ScheduleView:
            if schedule_id is None:
                row = S(
                    schedule_id=f"sch_{uuid4().hex}",
                    created_via=created_via,
                    created_by_thread_id=created_by_thread_id,
                    created_at=now,
                    updated_at=now,
                    status=command.status,
                    run_count=0,
                    failure_streak=0,
                    version=1,
                )
            else:
                row = session.get(S, schedule_id)
                if row is None or row.delete_requested_at is not None:
                    raise _missing()
                if row.version != expected_version:
                    raise ScheduleError(
                        "This Schedule changed. Reload it before saving.", code="schedule_version_conflict"
                    )
                if command.target.mode != row.target_mode:
                    raise ScheduleError("A Schedule cannot change target mode.", code="schedule_target_mode_immutable")
                if row.status == "completed":
                    raise _busy()
                if command.target != _view(row).target and self._unfinished(session, row.schedule_id):
                    raise _busy()
                _change(row, now)
            if isinstance(command.target, ExistingThread):
                self._validate_thread(session, command.target.thread_id, enabled=command.status == "enabled")
            _assign(row, command, now, initialize=schedule_id is None)
            if row.status == "enabled":
                self._check_capacity(session, row)
            session.add(row)
            session.flush()
            return _view(row)

        return await write_transaction(self._sessions, persist)

    @staticmethod
    def _validate_thread(session: Session, thread_id: str, *, enabled: bool) -> None:
        thread = session.get(ThreadRecord, thread_id)
        configuration = session.get(ThreadConfigurationRecord, thread_id)
        if (
            thread is None
            or thread.parent_thread_id is not None
            or thread.memory_scope is not None
            or thread.app_id is not None
            or thread.schedule_id is not None
            or configuration is None
            or configuration.agent_source_kind in {"app", "live", "memory"}
            or (thread.hidden and thread_id != "thread_bot")
            or session.get(CoordinatorWorkerRecord, thread_id) is not None
        ):
            raise ScheduleError("Select an eligible root chat, Coordinator, or Bot.", code="schedule_target_ineligible")
        if enabled and thread.archived:
            raise ScheduleError("Unarchive the chat before enabling its Schedule.", code="target_archived")

    async def validate_thread(self, thread_id: str, *, enabled: bool = True) -> None:
        async with short_session(self._sessions) as session:
            await session.run_sync(self._validate_thread, thread_id, enabled=enabled)

    async def attached_count(self, thread_id: str) -> int:
        async with short_session(self._sessions) as session:
            return (
                await session.scalar(select(func.count()).select_from(S).where(S.target_thread_id == thread_id))
            ) or 0

    async def has_pending_question(self, thread_id: str) -> bool:
        async with short_session(self._sessions) as session:
            return (
                await session.scalar(
                    select(ToolExecutionHeadRecord.execution_id)
                    .where(
                        ToolExecutionHeadRecord.thread_id == thread_id,
                        ToolExecutionHeadRecord.terminal.is_(False),
                        func.json_extract(ToolExecutionHeadRecord.record_json, "$.external_kind")
                        == "ask_user_question",
                    )
                    .limit(1)
                )
                is not None
            )

    async def for_agent(self, thread_id: str) -> tuple[ScheduleView, ...]:
        async with short_session(self._sessions) as session:
            return tuple(
                _view(row)
                for row in await session.scalars(
                    select(S)
                    .where(
                        S.delete_requested_at.is_(None),
                        or_(
                            S.target_thread_id == thread_id,
                            (S.created_by_thread_id == thread_id) & (S.target_mode == "new_thread"),
                        ),
                    )
                    .order_by(S.created_at.desc(), S.schedule_id.desc())
                    .limit(100)
                )
            )

    @staticmethod
    def _check_capacity(session: Session, row: ScheduleRecord) -> None:
        remaining = select(func.count()).select_from(S).where(S.status == "enabled", S.schedule_id != row.schedule_id)
        if (session.scalar(remaining) or 0) >= ACTIVE_INSTANCE_LIMIT:
            raise ScheduleError("The instance has reached its enabled Schedule limit.", code="schedule_instance_limit")
        subject = row.target_thread_id or row.created_by_thread_id
        if (
            subject is not None
            and (
                session.scalar(remaining.where(func.coalesce(S.target_thread_id, S.created_by_thread_id) == subject))
                or 0
            )
            >= ACTIVE_THREAD_LIMIT
        ):
            raise ScheduleError("This chat has reached its enabled Schedule limit.", code="schedule_thread_limit")

    @staticmethod
    def _unfinished(session: Session, schedule_id: str) -> str | None:
        return session.scalar(
            select(OccurrenceRow.occurrence_id).where(
                OccurrenceRow.schedule_id == schedule_id, OccurrenceRow.finished_at.is_(None)
            )
        )

    async def expire(self, now: datetime) -> tuple[str, ...]:
        def persist(session: Session) -> tuple[str, ...]:
            result = session.scalars(
                update(S)
                .where(S.expires_at <= now, S.status.in_(("enabled", "paused")), S.delete_requested_at.is_(None))
                .values(status="completed", reason="expired", next_at=None, version=S.version + 1, updated_at=now)
                .returning(S.schedule_id)
            )
            return tuple(result)

        return await write_transaction(self._sessions, persist)

    async def due(self, now: datetime) -> tuple[ScheduleView, ...]:
        async with short_session(self._sessions) as session:
            rows = await session.scalars(
                select(S)
                .where(S.status == "enabled", S.next_at <= now)
                .order_by(S.next_at, S.schedule_id)
                .limit(ACTIVE_INSTANCE_LIMIT)
            )
            return tuple(_view(row) for row in rows)

    async def claim_timer(self, schedule: ScheduleView, now: datetime) -> OccurrenceView | None:
        first = schedule.next_at
        if first is None or first > now:
            return None
        anchor = schedule.interval_anchor_at or schedule.created_at
        due = latest_fire(schedule.rule, now=now, anchor=anchor, first=first)
        following = next_fire(schedule.rule, after=due, anchor=anchor)

        def persist(session: Session) -> OccurrenceView | None:
            row = session.get(S, schedule.schedule_id)
            # BEGIN IMMEDIATE serializes this compare-and-select across Apps.
            if row is None or row.version != schedule.version or row.status != "enabled" or row.next_at != first:
                return None
            if row.expires_at is not None and row.expires_at <= now:
                _complete(row, "expired")
                _change(row, now)
                return None
            reason = None
            if now - due > timedelta(seconds=row.max_lateness_seconds):
                reason = "missed_deadline"
            elif self._unfinished(session, row.schedule_id):
                reason = "overlap"
            row.last_processed_fire_at = due
            row.next_at = following
            if following is None:
                _complete(row, "once_elapsed")
            _change(row, now)
            return self._insert(session, row, "timer", due, first, now, reason=reason)

        return await write_transaction(self._sessions, persist)

    async def claim_manual(self, schedule_id: str, now: datetime) -> tuple[ScheduleView, OccurrenceView]:
        def persist(session: Session) -> tuple[ScheduleView, OccurrenceView]:
            row = session.get(S, schedule_id)
            if row is None or row.delete_requested_at is not None:
                raise _missing()
            if (
                row.status == "completed"
                or (row.expires_at is not None and row.expires_at <= now)
                or self._unfinished(session, schedule_id)
            ):
                raise _busy()
            return _view(row), self._insert(session, row, "manual", now, now, now)

        return await write_transaction(self._sessions, persist)

    @staticmethod
    def _insert(
        session: Session,
        row: ScheduleRecord,
        trigger: Trigger,
        due: datetime,
        first: datetime,
        now: datetime,
        *,
        reason: str | None = None,
    ) -> OccurrenceView:
        occurrence = OccurrenceRow(
            occurrence_id=f"occ_{uuid4().hex}",
            schedule_id=row.schedule_id,
            trigger=trigger,
            due_at=due,
            covered_from_at=first,
            status="skipped" if reason else "dispatching",
            reason=reason,
            thread_id=row.target_thread_id,
            name_snapshot=row.name,
            finished_at=now if reason else None,
            revision=1,
            read_revision=1,
        )
        session.add(occurrence)
        session.flush()
        return OccurrenceView.model_validate(occurrence)

    async def suspended_origin(self, thread_id: str, digest: str) -> ScheduleOrigin | None:
        async with short_session(self._sessions) as session:
            row = await session.scalar(
                select(OccurrenceRow).where(
                    OccurrenceRow.thread_id == thread_id,
                    OccurrenceRow.status == "suspended",
                    OccurrenceRow.continuation_digest == digest,
                )
            )
            return OccurrenceView.model_validate(row).origin if row is not None else None

    async def admit(
        self,
        origin: ScheduleOrigin,
        *,
        thread_id: str,
        receipt_id: str,
        now: datetime,
        digest: str | None = None,
        restart_receipt: str | None = None,
    ) -> None:
        def persist(session: Session) -> None:
            occurrence = session.get(OccurrenceRow, origin.occurrence_id)
            schedule = session.get(S, origin.schedule_id)
            if (
                occurrence is None
                or schedule is None
                or occurrence.schedule_id != schedule.schedule_id
                or occurrence.name_snapshot != origin.name_snapshot
            ):
                raise _busy()
            resumed = (
                occurrence.status == "suspended"
                and occurrence.thread_id == thread_id
                and digest is not None
                and digest == occurrence.continuation_digest
            ) or (
                restart_receipt is not None
                and occurrence.thread_id == thread_id
                and occurrence.status in {"running", "suspended"}
                and occurrence.receipt_id == restart_receipt
            )
            if schedule.delete_requested_at is not None and schedule.reason == "delete_stop_requested":
                raise _busy()
            if not resumed and (
                occurrence.status != "dispatching"
                or schedule.delete_requested_at is not None
                or (
                    occurrence.trigger == "timer" and schedule.status != "enabled" and schedule.reason != "once_elapsed"
                )
                or (schedule.expires_at is not None and schedule.expires_at <= now)
            ):
                raise _busy()
            if not resumed:
                if isinstance(_view(schedule).target, ExistingThread):
                    self._validate_thread(session, thread_id, enabled=True)
                    if schedule.target_thread_id != thread_id:
                        raise _busy()
                else:
                    target = session.get(ThreadRecord, thread_id)
                    if (
                        target is None
                        or target.schedule_id != origin.schedule_id
                        or target.schedule_occurrence_id != origin.occurrence_id
                    ):
                        raise _busy()
            occurrence.status = "running"
            occurrence.thread_id = thread_id
            occurrence.receipt_id = receipt_id
            occurrence.continuation_digest = None
            if not resumed:
                occurrence.started_at = now
                if occurrence.trigger == "timer":
                    schedule.run_count += 1
                    if schedule.max_runs is not None and schedule.run_count >= schedule.max_runs:
                        _complete(schedule, "max_runs")
                    _change(schedule, now)

        await write_transaction(self._sessions, persist)

    async def settle(
        self,
        origin: ScheduleOrigin,
        *,
        receipt_id: str | None,
        outcome: Outcome,
        now: datetime,
        run_id: str | None = None,
        digest: str | None = None,
        reason: str | None = None,
        error_code: str | None = None,
        error_message: str | None = None,
        pause: bool = False,
        steered_thread_id: str | None = None,
        expected_status: OccurrenceStatus | None = None,
    ) -> OccurrenceView | None:
        def persist(session: Session) -> OccurrenceView | None:
            occurrence = session.get(OccurrenceRow, origin.occurrence_id)
            if (
                occurrence is None
                or occurrence.schedule_id != origin.schedule_id
                or occurrence.name_snapshot != origin.name_snapshot
                or occurrence.receipt_id != receipt_id
                or (expected_status is not None and occurrence.status != expected_status)
                or occurrence.finished_at is not None
            ):
                return None
            if outcome == "suspended" and digest is not None:
                # Copy an existing durable root in this transaction. A stale
                # receipt cannot revive a checkpoint the sweep may have removed.
                selected = session.scalar(
                    select(ThreadRecord.continuation_digest).where(ThreadRecord.thread_id == occurrence.thread_id)
                )
                if digest != selected:
                    return None
            schedule = session.get(S, origin.schedule_id)
            assert schedule is not None
            if steered_thread_id is not None:
                assert occurrence.status == "dispatching" and receipt_id is None and outcome == "succeeded"
                occurrence.thread_id = steered_thread_id
                occurrence.started_at = now
                if occurrence.trigger == "timer":
                    schedule.run_count += 1
                    if schedule.max_runs is not None and schedule.run_count >= schedule.max_runs:
                        _complete(schedule, "max_runs")
                    _change(schedule, now)
            occurrence.status = outcome
            occurrence.finished_at = None if outcome == "suspended" else now
            occurrence.continuation_digest = digest if outcome == "suspended" else None
            occurrence.reason = reason
            occurrence.run_id = run_id or occurrence.run_id
            occurrence.error_code, occurrence.error_message = error_code, error_message
            occurrence.revision += 1
            if outcome in ("quiet", "skipped"):
                occurrence.read_revision = occurrence.revision
            previous = schedule.failure_streak
            if outcome == "failed":
                schedule.failure_streak += 1
            elif outcome in ("succeeded", "quiet"):
                schedule.failure_streak = 0
            if schedule.status == "enabled" and (pause or schedule.failure_streak >= 5):
                schedule.status = "paused"
                schedule.reason = reason if pause else "consecutive_failures"
                _change(schedule, now)
            elif previous != schedule.failure_streak:
                _change(schedule, now)
            session.flush()
            return OccurrenceView.model_validate(occurrence)

        return await write_transaction(self._sessions, persist)

    async def discard_manual_overlap(self, occurrence_id: str) -> None:
        def persist(session: Session) -> None:
            session.execute(
                delete(OccurrenceRow).where(
                    OccurrenceRow.occurrence_id == occurrence_id,
                    OccurrenceRow.trigger == "manual",
                    OccurrenceRow.status == "dispatching",
                    OccurrenceRow.receipt_id.is_(None),
                )
            )

        await write_transaction(self._sessions, persist)

    async def running_or_dispatching(self) -> tuple[OccurrenceView, ...]:
        async with short_session(self._sessions) as session:
            rows = await session.scalars(
                select(OccurrenceRow).where(OccurrenceRow.status.in_(("running", "dispatching")))
            )
            return tuple(OccurrenceView.model_validate(row) for row in rows)

    @asynccontextmanager
    async def bot_steering(self, origin: ScheduleOrigin) -> AsyncIterator[None]:
        """Order a local Bot offer and its settlement against Schedule deletion."""
        async with checkpoint_lock(self._root, origin.schedule_id):
            async with short_session(self._sessions) as session:
                schedule = await session.get(S, origin.schedule_id)
                if schedule is None or schedule.delete_requested_at is not None:
                    raise _busy()
            yield

    async def stop_requested(self, origin: ScheduleOrigin, receipt_id: str) -> bool:
        async with short_session(self._sessions) as session:
            return bool(
                await session.scalar(
                    select(S.schedule_id)
                    .join(OccurrenceRow, S.schedule_id == OccurrenceRow.schedule_id)
                    .where(
                        S.schedule_id == origin.schedule_id,
                        S.delete_requested_at.is_not(None),
                        S.reason == "delete_stop_requested",
                        OccurrenceRow.occurrence_id == origin.occurrence_id,
                        OccurrenceRow.receipt_id == receipt_id,
                        OccurrenceRow.status == "running",
                    )
                )
            )

    async def request_delete(
        self, schedule_id: str, *, now: datetime, stop_active: bool = False, self_delete: bool = False
    ) -> str | None:
        async with checkpoint_lock(self._root, schedule_id), transaction(self._sessions) as session:
            row = await session.get(S, schedule_id)
            if row is None:
                raise _missing()
            unfinished = await session.run_sync(self._unfinished, schedule_id)
            if unfinished is not None and not (stop_active or self_delete):
                raise ScheduleError(
                    "This Schedule has unfinished work. Stop it before deleting.", code="schedule_active"
                )
            if row.delete_requested_at is None or (stop_active and row.reason != "delete_stop_requested"):
                _complete(row, "delete_stop_requested" if stop_active else "deleted")
                row.delete_requested_at = row.delete_requested_at or now
                _change(row, now)
            return unfinished

    async def stopping(self) -> tuple[OccurrenceView, ...]:
        async with short_session(self._sessions) as session:
            rows = await session.scalars(
                select(OccurrenceRow)
                .join(S, S.schedule_id == OccurrenceRow.schedule_id)
                .where(
                    S.delete_requested_at.is_not(None),
                    S.reason == "delete_stop_requested",
                    OccurrenceRow.finished_at.is_(None),
                )
            )
            return tuple(OccurrenceView.model_validate(row) for row in rows)

    async def cleanup_candidates(self, schedule_id: str, *, limit: int) -> tuple[tuple[str, str], ...]:
        async with short_session(self._sessions) as session:
            schedule = await session.get(S, schedule_id)
            if schedule is None:
                return ()
            rows = await session.execute(
                select(ThreadRecord.thread_id, OccurrenceRow.occurrence_id)
                .join(OccurrenceRow, ThreadRecord.schedule_occurrence_id == OccurrenceRow.occurrence_id)
                .where(ThreadRecord.schedule_id == schedule_id, OccurrenceRow.finished_at.is_not(None))
                .order_by(OccurrenceRow.due_at.desc(), OccurrenceRow.occurrence_id.desc())
                .offset(0 if schedule.delete_requested_at else limit)
            )
            return tuple((thread_id, occurrence_id) for thread_id, occurrence_id in rows)

    async def cleanup_ids(self) -> tuple[str, ...]:
        async with short_session(self._sessions) as session:
            return tuple(await session.scalars(select(S.schedule_id)))

    async def finish_cleanup(self, schedule_id: str, *, limit: int) -> bool:
        def persist(session: Session) -> bool:
            row = session.get(S, schedule_id)
            if row is None:
                return False
            retained = select(ThreadRecord.schedule_occurrence_id).where(
                ThreadRecord.schedule_id == schedule_id, ThreadRecord.schedule_occurrence_id.is_not(None)
            )
            if (
                row.delete_requested_at is not None
                and not self._unfinished(session, schedule_id)
                and session.scalar(retained.limit(1)) is None
            ):
                session.delete(row)
                return True
            unowned: tuple[ColumnElement[bool], ...] = (
                OccurrenceRow.schedule_id == schedule_id,
                OccurrenceRow.finished_at.is_not(None),
                OccurrenceRow.occurrence_id.not_in(retained),
            )
            old = (
                select(OccurrenceRow.occurrence_id)
                .where(*unowned)
                .order_by(OccurrenceRow.due_at.desc(), OccurrenceRow.occurrence_id.desc())
                .offset(max(200, limit))
            )
            session.execute(delete(OccurrenceRow).where(OccurrenceRow.occurrence_id.in_(old)))
            return False

        return await write_transaction(self._sessions, persist)

    async def matches_thread(self, origin: ScheduleOrigin, *, thread_id: str) -> bool:
        async with short_session(self._sessions) as session:
            row = await session.get(OccurrenceRow, origin.occurrence_id)
            return row is not None and row.schedule_id == origin.schedule_id and row.thread_id == thread_id

    async def generated_thread(self, occurrence_id: str) -> str | None:
        async with short_session(self._sessions) as session:
            return await session.scalar(
                select(ThreadRecord.thread_id).where(ThreadRecord.schedule_occurrence_id == occurrence_id)
            )
