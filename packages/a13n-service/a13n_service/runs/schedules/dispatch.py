"""Durable manual intent and atomic submission through the ordinary Thread/inbox path."""

from functools import partial

from a13n_logging import exception_details, get_logger
from sqlalchemy import literal, select
from sqlalchemy.ext.asyncio import AsyncSession

from a13n_service.app_provenance import AppProvenance
from a13n_service.infra.audit import record
from a13n_service.infra.db import advisory_lock, after_commit, now, transaction
from a13n_service.infra.errors import IDEMPOTENCY_KEY_REUSED, ServiceError, conflict
from a13n_service.infra.http import require_match
from a13n_service.infra.telemetry import meter
from a13n_service.resources.agents import stored
from a13n_service.runs import submission_errors
from a13n_service.runs.accept import accept
from a13n_service.runs.runtime import Runtime
from a13n_service.runs.schedules import lifecycle, queries, service, webhooks
from a13n_service.runs.schedules.schemas import Occurrence, OccurrenceSnapshot
from a13n_service.runs.schedules.tables import OccurrenceRow, ScheduleRow
from a13n_service.runs.schemas import Message, NewThread
from a13n_service.runs.search import retry_after_search_warmup
from a13n_service.runs.submit import prepare_existing_thread, prepare_thread
from a13n_service.tenancy.access import principal_for, require_active_workspace, workspace_scope
from a13n_service.tenancy.authorize import ExecutionAuthority, Principal, WorkspaceScope, authorize, execution_authority

logger = get_logger(__name__)
RETRIES = meter.create_counter(
    "a13n.schedule.retries", unit="{attempt}", description="Committed dispatch retries, not model or run retries"
)


async def manual(
    runtime: Runtime, actor: Principal, workspace_id: str, schedule_id: str, *, request_key: str, if_match: str | None
) -> tuple[Occurrence, bool]:
    async with transaction(runtime.storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "run")
        # Request keys are unique across this requester's schedules, not merely within one Schedule.
        await advisory_lock(session, "schedule.dispatch", scope.workspace_id, actor.id, request_key)
        row = await queries.find(session, scope.workspace_id, schedule_id, lock=True)
        service.require_owner(row, actor)
        saved = ExecutionAuthority.model_validate(row.authority)
        authorize(actor, scope, "run", authority=saved)
        digest = service.request_digest("schedule.dispatch", row.id, {})
        found = await session.scalar(
            select(OccurrenceRow).where(
                OccurrenceRow.workspace_id == scope.workspace_id,
                OccurrenceRow.requested_by_id == actor.id,
                OccurrenceRow.request_key == request_key,
                # A generic prepared plan can only prove the partial index predicate from a SQL literal.
                OccurrenceRow.trigger == literal("manual", literal_execute=True),
            )
        )
        if found is not None:
            if found.request_digest != digest:
                raise conflict("request", request_key, IDEMPOTENCY_KEY_REUSED)
            return stored.read(Occurrence, found, kind="schedule_occurrence", id=found.id), False
        require_match(if_match, row.id, row.version)
        service.require_editable(row)
        if row.pending_occurrence_id is not None or await queries.has_unfinished(session, row):
            raise conflict("schedule", row.id, "schedule_busy")
        current = await now(session)
        authority = saved.model_copy(update={"verbs": saved.verbs & execution_authority(actor, scope).verbs})
        item = await lifecycle.occurrence(
            session,
            runtime,
            row,
            current,
            trigger="manual",
            requested_by_id=actor.id,
            request_key=request_key,
            request_digest=digest,
            authority=authority,
        )
        record(
            session,
            scope,
            actor_id=actor.id,
            action="schedule.dispatch",
            target_kind="schedule",
            target_id=row.id,
            details={"session_id": row.session_id, "occurrence_id": item.id},
        )
        await session.flush()
        return stored.read(Occurrence, item, kind="schedule_occurrence", id=item.id), True


async def _log(details: dict[str, object]) -> None:
    logger.info("Schedule occurrence processed", extra=details)


def log_after_commit(
    session: AsyncSession, row: ScheduleRow, item: OccurrenceRow, *, run_id: str | None = None
) -> None:
    delay = ((item.finished_at or item.created_at) - item.scheduled_at).total_seconds() if item.scheduled_at else None
    details: dict[str, object] = {
        "schedule_id": row.id,
        "schedule_type": row.schedule_type,
        "schedule_state": row.state,
        "occurrence_id": item.id,
        "status": item.status,
        "reason": item.reason,
        "thread_id": item.thread_id,
        "entry_id": item.entry_id,
        "scheduled_at": item.scheduled_at,
        "run_id": run_id,
        "delay_seconds": delay,
    }
    after_commit(session, partial(_log, details))


async def process(runtime: Runtime, schedule_id: str) -> None:
    """One pending submission; competing scans skip the locked Schedule. A failed transaction leaves intent intact."""
    occurrence_id = None

    async def process_once() -> None:
        nonlocal occurrence_id
        occurrence_id = None
        async with transaction(runtime.storage) as session:
            row = await session.scalar(
                select(ScheduleRow).where(ScheduleRow.id == schedule_id).with_for_update(skip_locked=True)
            )
            if row is None or row.pending_occurrence_id is None:
                return
            item = await session.get_one(OccurrenceRow, row.pending_occurrence_id, with_for_update=True)
            if item.status != "pending":
                return
            occurrence_id = item.id
            current = await now(session)
            if item.snapshot.get("environment_paths") != "alias":
                await lifecycle.finish(
                    session, runtime, row, item, current, status="failed", reason="environment_path_format_changed"
                )
                log_after_commit(session, row, item)
                return
            if current >= item.deadline_at:
                await lifecycle.finish(session, runtime, row, item, current, status="skipped", reason="missed_deadline")
                log_after_commit(session, row, item)
                return
            if item.next_attempt_at is not None and item.next_attempt_at > current:
                return
            if await queries.has_unfinished(session, row):
                await lifecycle.finish(session, runtime, row, item, current, status="skipped", reason="overlap")
                log_after_commit(session, row, item)
                return
            scope = WorkspaceScope(row.organization_id, row.workspace_id)
            authority = ExecutionAuthority.model_validate(item.authority)
            actor = await principal_for(session, runtime.access, item.principal_id, confinement=scope)
            await require_active_workspace(session, row.workspace_id)
            authorize(actor, scope, "run", authority=authority)
            invocation = stored.require(
                OccurrenceSnapshot, item.snapshot, kind="schedule_occurrence", id=item.id
            ).invocation
            if row.thread_id is None:
                thread, source = await prepare_thread(
                    session,
                    runtime,
                    actor,
                    scope,
                    NewThread(
                        session_id=item.session_id,
                        delivery="next_run",
                        input=invocation.payload,
                        agent_id=invocation.agent_id,
                        agent_revision_id=invocation.agent_revision_id,
                        options=invocation.options,
                        memories=invocation.memories,
                        environments=invocation.environments,
                        browser_binding=invocation.browser_binding,
                        browser_bindings=invocation.browser_bindings,
                    ),
                    request=None,
                    authority=authority,
                    schedule_occurrence_id=item.id,
                    provenance=AppProvenance(item.app_id, item.app_context) if item.app_id else None,
                )
            else:
                thread, source = await prepare_existing_thread(
                    session,
                    runtime,
                    actor,
                    scope,
                    row.thread_id,
                    Message(
                        delivery="next_run",
                        input=invocation.payload,
                        agent_id=invocation.agent_id,
                        agent_revision_id=invocation.agent_revision_id,
                        options=invocation.options,
                    ),
                    None,
                    authority=authority,
                    schedule_occurrence_id=item.id,
                    trigger_app_id=item.app_id,
                )
                item.session_id = thread.session_id
            await accept(session, runtime, thread, explicit=source, retry_cold_search=True)
            assert source.entry is not None
            finished_at = await now(session)
            item.dispatch_attempts += 1
            item.thread_id, item.entry_id = thread.id, source.entry.id
            await lifecycle.finish(session, runtime, row, item, finished_at, status="submitted", reason=None)
            await session.flush()
            log_after_commit(session, row, item, run_id=source.entry.assigned_run_id)

    try:
        await retry_after_search_warmup(process_once)
    except Exception as error:
        if occurrence_id is None:
            raise
        # Roll back candidates and their after-commit callbacks together. Re-read first: a lost commit response
        # may already have left a submitted input, or a concurrent pause may have cancelled this intent.
        await _failed_attempt(runtime, schedule_id, occurrence_id, error)


async def _failed_attempt(runtime: Runtime, schedule_id: str, occurrence_id: str, error: Exception) -> None:
    async with transaction(runtime.storage) as session:
        row = await session.get_one(ScheduleRow, schedule_id, with_for_update=True)
        item = await session.get_one(OccurrenceRow, occurrence_id, with_for_update=True)
        if item.status != "pending":
            return
        current = await now(session)
        item.dispatch_attempts += 1
        item.last_error = submission_errors.label(error)
        retryable = submission_errors.is_transient(error)
        if current >= item.deadline_at:
            await lifecycle.finish(session, runtime, row, item, current, status="skipped", reason="missed_deadline")
        elif retryable and item.dispatch_attempts < runtime.settings.schedules.dispatch_max_attempts:
            item.next_attempt_at = min(
                item.deadline_at, submission_errors.retry_at(error, item.dispatch_attempts, current)
            )

            async def retried() -> None:
                RETRIES.add(1)

            after_commit(session, retried)
        elif retryable:
            await lifecycle.finish(
                session, runtime, row, item, current, status="failed", reason="dispatch_attempts_exhausted"
            )
        else:
            pause_reason = _pause_reason(error, row)
            reason = pause_reason or (
                "internal_error" if submission_errors.is_internal(error) else "submission_rejected"
            )
            await lifecycle.finish(session, runtime, row, item, current, status="failed", reason=reason)
            if pause_reason is not None and row.state != "completed":
                await lifecycle.close_due(session, runtime, row, current, reason)
                previous_state = (row.state, row.pause_reason)
                row.state, row.pause_reason, row.next_fire_at = "paused", reason, None
                if previous_state != (row.state, row.pause_reason):
                    await webhooks.schedule_changed(session, runtime, row, current)
                record(
                    session,
                    WorkspaceScope(row.organization_id, row.workspace_id),
                    actor_id=None,
                    action="schedule.auto_pause",
                    target_kind="schedule",
                    target_id=row.id,
                    details={
                        "principal_id": row.principal_id,
                        "session_id": row.session_id,
                        "occurrence_id": item.id,
                        "reason": reason,
                    },
                )
        await session.flush()
        log_after_commit(session, row, item)
    logger.warning(
        "Schedule submission failed",
        extra={
            "schedule_id": schedule_id,
            "occurrence_id": occurrence_id,
            "reason": submission_errors.label(error),
            "exception_details": exception_details(error),
        },
    )


def _pause_reason(error: Exception, row: ScheduleRow) -> str | None:
    """Only a known persistent authority/target refusal stops future occurrences."""
    if not isinstance(error, ServiceError):
        return None
    if error.code in {"forbidden", "unauthenticated"}:
        return "authority_invalid"
    kind, resource_id = error.details.get("kind"), error.details.get("id")
    if not isinstance(kind, str):
        return None
    # A target-only edit can leave an older occurrence pending in its original Session.
    if kind == "session" and resource_id != row.session_id:
        return None
    if kind == "thread" and resource_id != row.thread_id:
        return None
    if error.code in {"not_found", "disabled"} and kind in {
        "workspace",
        "session",
        "thread",
        "agent",
        "agent_revision",
        "model",
        "environment",
        "environment_template",
        "browser",
    }:
        return "target_invalid"
    reason = error.details.get("reason")
    if (
        error.code == "conflict"
        and isinstance(reason, str)
        and (kind, reason)
        in {
            ("thread", "archived"),
            ("thread", "app_owner_mismatch"),
            ("session", "app_managed_session"),
            ("session", "app_owner_mismatch"),
            ("agent", "archived"),
            ("environment", "environment_disabled"),
            ("environment", "environment_deleted"),
            ("environment", "environment_deleting"),
            ("browser", "browser_expired"),
            ("browser", "browser_deleted"),
        }
    ):
        return "target_invalid"
    return None
