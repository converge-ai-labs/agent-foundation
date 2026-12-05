"""Append newly verified evidence without replacing a Finding's original diagnosis or review."""

from datetime import datetime
from typing import cast

from a13n_harness.observation import redact_json
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from a13n_service.infra import cursors
from a13n_service.infra.audit import record as audit
from a13n_service.infra.db import Storage, short_session, transaction
from a13n_service.infra.errors import invalid
from a13n_service.infra.ids import new_object_id
from a13n_service.resources.rows import find_row, record_update
from a13n_service.runs.findings.schemas import (
    Evidence,
    FindingRecurrence,
    RecurrencePage,
    RecurrenceResult,
    ReopenSkippedReason,
)
from a13n_service.runs.findings.service import validate_root
from a13n_service.runs.findings.tables import AnalysisRow, FindingRecurrenceRow, FindingRow
from a13n_service.runs.runtime import Runtime
from a13n_service.runs.tables import RunRow
from a13n_service.runs.threads import get_run
from a13n_service.tenancy.access import workspace_scope
from a13n_service.tenancy.authorize import Principal, Scope, WorkspaceScope, authorize


def _view(row: FindingRecurrenceRow) -> FindingRecurrence:
    return FindingRecurrence(
        id=row.id,
        finding_id=row.finding_id,
        source_analysis_id=row.source_analysis_id,
        evidence=Evidence(run_id=row.evidence_run_id, trace_id=row.trace_id, span_ids=row.span_ids),
        note=row.note,
        reopened=row.reopened,
        created_at=row.created_at,
    )


async def list_recurrences(
    storage: Storage,
    actor: Principal,
    workspace_id: str,
    finding_id: str,
    *,
    limit: int,
    cursor: str | None,
) -> RecurrencePage:
    async with short_session(storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "read")
        await find_row(session, actor, FindingRow, scope, finding_id, "read")
        rows, next_cursor = await cursors.keyset_page(
            session,
            select(FindingRecurrenceRow).where(
                FindingRecurrenceRow.workspace_id == scope.workspace_id,
                FindingRecurrenceRow.finding_id == finding_id,
            ),
            (FindingRecurrenceRow.created_at, FindingRecurrenceRow.id),
            kind="finding_recurrences",
            owner=cursors.query_owner(scope.workspace_id, finding_id),
            limit=limit,
            cursor=cursor,
            newest_first=True,
        )
        return RecurrencePage(items=[_view(row) for row in rows], next_cursor=next_cursor)


async def _origin(session: AsyncSession, scope: WorkspaceScope, source_run_id: str | None) -> AnalysisRow:
    row = (
        await session.scalar(
            select(AnalysisRow)
            .join(RunRow, RunRow.id == AnalysisRow.run_id)
            .where(
                AnalysisRow.workspace_id == scope.workspace_id,
                AnalysisRow.run_id == source_run_id,
                RunRow.status == "running",
            )
        )
        if source_run_id is not None
        else None
    )
    if row is None:
        raise invalid("origin", "record_finding_recurrence requires an active managed Finding analysis")
    return row


async def _existing(session: AsyncSession, finding_id: str, run_id: str) -> FindingRecurrenceRow | None:
    return await session.scalar(
        select(FindingRecurrenceRow).where(
            FindingRecurrenceRow.finding_id == finding_id,
            FindingRecurrenceRow.evidence_run_id == run_id,
        )
    )


def _replay(row: FindingRecurrenceRow, reopen: bool) -> RecurrenceResult:
    reason = cast(ReopenSkippedReason | None, row.reopen_skipped_reason)
    return RecurrenceResult(
        recurrence=_view(row),
        created=False,
        reopened=row.reopened,
        reopen_skipped_reason=(reason or "already_recorded") if reopen and not row.reopened else None,
    )


def _can_reopen(row: FindingRow, source: AnalysisRow, sealed_at: datetime) -> ReopenSkippedReason | None:
    if not source.auto_reopen:
        return "automatic_reopen_disabled"
    if not row.closed:
        return "not_closed"
    if row.assessment != "confirmed":
        return "not_confirmed"
    if row.closed_at is None:
        return "unknown_close_time"
    if sealed_at <= row.closed_at:
        return "evidence_predates_close"
    return None


async def record_recurrence(
    runtime: Runtime,
    actor: Principal,
    workspace_id: str,
    finding_id: str,
    evidence: Evidence,
    *,
    note: str,
    reopen: bool,
    source_run_id: str | None,
) -> RecurrenceResult:
    async with short_session(runtime.storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "write")
        authorize(actor, scope, "read")
        source = await _origin(session, scope, source_run_id)
        await find_row(session, actor, FindingRow, scope, finding_id, "write")
        if (existing := await _existing(session, finding_id, evidence.run_id)) is not None:
            return _replay(existing, reopen)
        if evidence.trace_id not in source.read_trace_ids:
            raise invalid("evidence", "the analysis must read a trace before citing it")
    await validate_root(runtime, actor, workspace_id, evidence)
    note = str(redact_json(note))
    async with transaction(runtime.storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "write")
        authorize(actor, scope, "read")
        finding = await find_row(session, actor, FindingRow, scope, finding_id, "write", lock=True)
        source = await _origin(session, scope, source_run_id)
        if (existing := await _existing(session, finding_id, evidence.run_id)) is not None:
            return _replay(existing, reopen)
        if finding.agent_revision_id is None:
            raise invalid("evidence", "recurrences require a Finding pinned to an Agent revision")
        run = await get_run(session, scope.workspace_id, evidence.run_id)
        if (
            run.agent_revision_id != finding.agent_revision_id
            or run.agent_id != finding.agent_id
            or run.started_at is None
            or run.sealed_at is None
            or run.status not in {"completed", "failed", "cancelled"}
        ):
            raise invalid("evidence", "use a started, ended Run from the same Agent revision as the Finding")
        if any(item["run_id"] == run.id for item in finding.evidence):
            raise invalid("evidence", "recurrence evidence must come from a Run not cited by the original Finding")
        reason = _can_reopen(finding, source, run.sealed_at) if reopen else None
        reopened = reopen and reason is None
        if reopened:
            finding.closed = False
            finding.closed_at = None
            record_update(session, actor, finding, ["closed", "closed_at"])
        row = FindingRecurrenceRow(
            id=new_object_id("frc"),
            workspace_id=scope.workspace_id,
            finding_id=finding.id,
            source_analysis_id=source.id,
            evidence_run_id=run.id,
            trace_id=evidence.trace_id,
            span_ids=evidence.span_ids,
            note=note,
            reopened=reopened,
            reopen_skipped_reason=reason,
        )
        session.add(row)
        audit(
            session,
            Scope(scope.organization_id, scope.workspace_id),
            actor_id=actor.id,
            action="finding_recurrence.create",
            target_kind=row.KIND,
            target_id=row.id,
            details={"finding_id": finding.id, "analysis_id": source.id, "reopened": reopened},
        )
        await session.flush()
        return RecurrenceResult(recurrence=_view(row), created=True, reopened=reopened, reopen_skipped_reason=reason)
