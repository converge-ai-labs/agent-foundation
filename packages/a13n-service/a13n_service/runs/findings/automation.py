"""One serialized investigation policy and completed-Run watermark per workspace."""

from datetime import datetime, timedelta
from functools import partial
from typing import cast

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from a13n_service.infra.audit import record as audit
from a13n_service.infra.db import advisory_lock, assign, now, short_session, transaction
from a13n_service.infra.errors import ServiceError, conflict
from a13n_service.infra.http import require_match
from a13n_service.infra.ids import new_object_id
from a13n_service.infra.sweeps import Sweep
from a13n_service.resources.agents.tables import AgentRow
from a13n_service.runs import listings
from a13n_service.runs.findings import analysis
from a13n_service.runs.findings.schemas import (
    AnalysisCreate,
    AnalysisTrigger,
    AutomationConfig,
    AutomationDispatch,
    AutomationPolicy,
    AutomationStatus,
    DispatchOutcome,
)
from a13n_service.runs.findings.tables import AnalysisRow, FindingAutomationRow, FindingDispatchRow
from a13n_service.runs.runtime import Runtime
from a13n_service.runs.tables import RunRow
from a13n_service.tenancy.access import principal_for, require_active_workspace, workspace_scope
from a13n_service.tenancy.authorize import (
    ExecutionAuthority,
    Principal,
    Verb,
    WorkspaceScope,
    allowed_verbs,
    authorize,
    execution_authority,
)
from a13n_service.tenancy.tables import WorkspaceRow

_AUTOMATION_VERBS: frozenset[Verb] = frozenset({"read", "run", "write"})


def _config(workspace_id: str, row: FindingAutomationRow | None) -> AutomationConfig:
    policy = AutomationPolicy.model_validate(row, from_attributes=True) if row is not None else AutomationPolicy()
    return AutomationConfig(id=workspace_id, version=row.version if row is not None else 0, **policy.model_dump())


async def get_config(runtime: Runtime, actor: Principal, workspace_id: str) -> AutomationConfig:
    async with short_session(runtime.storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "read")
        return _config(scope.workspace_id, await session.get(FindingAutomationRow, scope.workspace_id))


def _authorize(actor: Principal, scope: WorkspaceScope, authority: ExecutionAuthority | None = None) -> None:
    for verb in _AUTOMATION_VERBS:
        authorize(actor, scope, verb, authority=authority)


def _ceiling(actor: Principal, scope: WorkspaceScope) -> ExecutionAuthority:
    authority = execution_authority(actor, scope)
    return authority.model_copy(update={"verbs": authority.verbs & _AUTOMATION_VERBS})


async def _locked(session: AsyncSession, workspace_id: str) -> FindingAutomationRow | None:
    return await session.get(FindingAutomationRow, workspace_id, with_for_update=True)


async def configure(
    runtime: Runtime,
    actor: Principal,
    workspace_id: str,
    body: AutomationPolicy,
    *,
    if_match: str | None,
) -> AutomationConfig:
    async with transaction(runtime.storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "write")
        _authorize(actor, scope)
        # Serializes the first write before the singleton exists; subsequent operations also lock its row.
        workspace_id = scope.workspace_id
        await advisory_lock(session, "finding_automation", workspace_id)
        row = await _locked(session, workspace_id)
        require_match(if_match, workspace_id, row.version if row is not None else 0)
        await analysis.validate_agent(session, scope, body.agent_id)
        data = {name: getattr(body, name) for name in AutomationPolicy.model_fields}
        data["authority"] = _ceiling(actor, scope).model_dump(mode="json")
        # Stable comparison when an editor repeatedly saves the same policy.
        data["authority"]["verbs"] = sorted(data["authority"]["verbs"])
        current = await now(session)
        if row is None:
            row = FindingAutomationRow(workspace_id=workspace_id, version=1, **data)
            session.add(row)
            changed = list(data)
        else:
            changed = assign(row, data)
            if changed:
                row.version += 1
        if "enabled" in changed or "cadence_seconds" in changed:
            row.next_due_at = current + timedelta(seconds=body.cadence_seconds) if body.enabled else None
        if row.enabled and row.watermark is None:
            row.watermark = current - timedelta(days=1)
        if changed:
            audit(
                session,
                scope,
                actor_id=actor.id,
                action="finding_automation.configure",
                target_kind=row.KIND,
                target_id=workspace_id,
                details={"fields": list(changed)},
            )
            await session.flush()
        return _config(workspace_id, row)


async def get_status(runtime: Runtime, actor: Principal, workspace_id: str) -> AutomationStatus:
    async with short_session(runtime.storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "read")
        row = await session.get(FindingAutomationRow, scope.workspace_id)
        last = (
            await session.get(AnalysisRow, row.last_analysis_id) if row is not None and row.last_analysis_id else None
        )
        return AutomationStatus(
            next_due_at=row.next_due_at if row is not None else None,
            watermark=row.watermark if row is not None else None,
            last_analysis=await analysis.view(session, last) if last is not None else None,
            last_successful_analysis_id=row.last_successful_analysis_id if row is not None else None,
            last_dispatch_outcome=cast(DispatchOutcome | None, row.last_dispatch_outcome) if row is not None else None,
        )


async def _settle(session: AsyncSession, row: FindingAutomationRow) -> bool:
    """Return True while the last investigation remains active. Only completion consumes its focus window."""
    if row.last_analysis_id is None or row.last_analysis_id == row.last_successful_analysis_id:
        return False
    last = await session.get_one(AnalysisRow, row.last_analysis_id)
    status = await session.scalar(select(RunRow.status).where(RunRow.id == last.run_id))
    if status == "completed":
        row.watermark = last.focus_before
        row.last_successful_analysis_id = last.id
    return status in {"accepted", "running"}


async def _dispatch(
    session: AsyncSession,
    runtime: Runtime,
    row: FindingAutomationRow,
    current: datetime,
    *,
    requester: tuple[Principal, WorkspaceScope] | None = None,
) -> tuple[DispatchOutcome, AnalysisRow | None]:
    trigger: AnalysisTrigger
    if requester is not None:
        trigger = "run_now"
        actor, scope = requester
        authority = _ceiling(actor, scope)
    else:
        trigger = "scheduled"
        ceiling = ExecutionAuthority.model_validate(row.authority)
        scope = WorkspaceScope(ceiling.organization_id, row.workspace_id)
        try:
            await require_active_workspace(session, scope.workspace_id)
            actor = await principal_for(session, runtime.access, ceiling.principal_id, confinement=scope)
            _authorize(actor, scope, ceiling)
            authority = ceiling.model_copy(update={"verbs": ceiling.verbs & allowed_verbs(actor, scope)})
        except ServiceError as error:
            if error.code not in {"unauthenticated", "forbidden", "disabled", "not_found"}:
                raise
            return "authority_invalid", None
    if runtime.traces is None:
        return "trace_unavailable", None
    assert row.watermark is not None  # Set on first enable and only moved by settlement.
    exists = (
        select(RunRow.id)
        .join(AgentRow, AgentRow.id == RunRow.agent_id)
        .where(
            *listings.investigable_runs(row.workspace_id, row.agent_id),
            RunRow.sealed_at > row.watermark,
            RunRow.sealed_at <= current,
        )
        .exists()
    )
    if not await session.scalar(select(exists)):
        return "no_new_runs", None
    body = AnalysisCreate(agent_id=row.agent_id, presets=row.presets, instructions=row.instructions)
    # A failed admission must not leave a partial Session/Thread or overwrite the watermark.
    try:
        async with session.begin_nested():
            await analysis.validate_agent(session, scope, row.agent_id)
            result = await analysis.admit(
                session,
                runtime,
                actor,
                scope,
                body,
                new_object_id("frq"),
                analysis.request_digest(body),
                authority,
                trigger=trigger,
                focus_after=row.watermark,
                focus_before=current,
                auto_reopen=row.auto_reopen,
            )
    except ServiceError:
        return "admission_failed", None
    row.last_analysis_id = result.id
    audit(
        session,
        scope,
        actor_id=actor.id,
        action="finding_automation.dispatch",
        target_kind=row.KIND,
        target_id=row.workspace_id,
        details={"analysis_id": result.id, "trigger": trigger},
    )
    return "admitted", result


async def run_now(
    runtime: Runtime,
    actor: Principal,
    workspace_id: str,
    *,
    request_key: str,
) -> AutomationDispatch:
    async with transaction(runtime.storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "write")
        _authorize(actor, scope)
        row = await _locked(session, scope.workspace_id)
        if row is None:
            raise conflict("finding_automation", workspace_id, "automation_disabled")
        receipt = await session.get(FindingDispatchRow, (scope.workspace_id, actor.id, request_key))
        if receipt is not None:
            previous = await session.get_one(AnalysisRow, receipt.analysis_id) if receipt.analysis_id else None
            return AutomationDispatch(
                outcome=cast(DispatchOutcome, receipt.outcome),
                analysis=await analysis.view(session, previous) if previous is not None else None,
            )
        if not row.enabled:
            raise conflict("finding_automation", workspace_id, "automation_disabled")
        if await _settle(session, row):
            raise conflict("finding_automation", workspace_id, "analysis_active")
        current = await now(session)
        outcome, result = await _dispatch(session, runtime, row, current, requester=(actor, scope))
        if outcome in {"admitted", "no_new_runs"}:
            row.next_due_at = current + timedelta(seconds=row.cadence_seconds)
        row.last_dispatch_outcome = outcome
        session.add(
            FindingDispatchRow(
                workspace_id=scope.workspace_id,
                principal_id=actor.id,
                request_key=request_key,
                outcome=outcome,
                analysis_id=result.id if result is not None else None,
            )
        )
        return AutomationDispatch(
            outcome=outcome, analysis=await analysis.view(session, result) if result is not None else None
        )


async def sweep(runtime: Runtime) -> None:
    batch = runtime.settings.control.sweep_batch
    async with short_session(runtime.storage) as session:
        policies = select(FindingAutomationRow.workspace_id, FindingAutomationRow.next_due_at)
        # Disabled policies can still settle their already accepted Run.
        unsettled = await session.execute(
            policies.join(AnalysisRow, AnalysisRow.id == FindingAutomationRow.last_analysis_id)
            .join(RunRow, RunRow.id == AnalysisRow.run_id)
            .where(
                FindingAutomationRow.last_analysis_id.is_not(None),
                FindingAutomationRow.last_successful_analysis_id.is_distinct_from(
                    FindingAutomationRow.last_analysis_id
                ),
                RunRow.status == "completed",
            )
            .order_by(FindingAutomationRow.next_due_at.asc().nullsfirst(), FindingAutomationRow.workspace_id)
            .limit(batch)
        )
        # Sample the volatile clock once so the due index can use its value as a range bound.
        cutoff = select(func.clock_timestamp()).scalar_subquery()
        due = await session.execute(
            policies.join(WorkspaceRow, WorkspaceRow.id == FindingAutomationRow.workspace_id)
            .outerjoin(AnalysisRow, AnalysisRow.id == FindingAutomationRow.last_analysis_id)
            .outerjoin(RunRow, RunRow.id == AnalysisRow.run_id)
            .where(
                FindingAutomationRow.enabled,
                WorkspaceRow.archived_at.is_(None),
                FindingAutomationRow.next_due_at <= cutoff,
                or_(RunRow.id.is_(None), RunRow.status.not_in(("accepted", "running"))),
            )
            .order_by(FindingAutomationRow.next_due_at, FindingAutomationRow.workspace_id)
            .limit(batch)
        )
        candidates = dict((*unsettled.tuples(), *due.tuples()))
        # Keep the original NULLS FIRST order across both paths within the shared batch.
        ordered = sorted(candidates.items(), key=lambda item: (item[1] is not None, item[1], item[0]))[:batch]
    for workspace_id, _ in ordered:
        async with transaction(runtime.storage) as session:
            row = await session.get(FindingAutomationRow, workspace_id, with_for_update={"skip_locked": True})
            if row is None or await _settle(session, row):
                continue
            current = await now(session)
            if row.enabled and row.next_due_at is not None and row.next_due_at <= current:
                row.next_due_at = current + timedelta(seconds=row.cadence_seconds)
                row.last_dispatch_outcome, _ = await _dispatch(session, runtime, row, current)


def finding_automation_sweep(runtime: Runtime) -> Sweep:
    return Sweep(name="finding_automation", every=10, run=partial(sweep, runtime), timeout=30)
