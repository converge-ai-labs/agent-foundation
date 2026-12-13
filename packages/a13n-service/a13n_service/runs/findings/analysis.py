"""Admit an ordinary Run with frozen scope, not a preselected list of traces."""

import hashlib
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import cast

from sqlalchemy import distinct, func, select, true, type_coerce, union_all
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from a13n_service.infra import cursors
from a13n_service.infra.db import advisory_lock, short_session, transaction, violated_constraint
from a13n_service.infra.errors import ServiceError, conflict, invalid, not_found
from a13n_service.infra.ids import new_object_id
from a13n_service.resources.agents import presets
from a13n_service.resources.agents import service as agents
from a13n_service.resources.agents.tables import AgentRow
from a13n_service.resources.rows import audit_row
from a13n_service.runs import listings, traces
from a13n_service.runs.accept import Source, accept
from a13n_service.runs.findings import preset
from a13n_service.runs.findings.inputs import AnalysisInput
from a13n_service.runs.findings.schemas import (
    DEFAULT_PRESETS,
    Analysis,
    AnalysisCreate,
    AnalysisPage,
    AnalysisScope,
    AnalysisTrigger,
)
from a13n_service.runs.findings.tables import AnalysisRow, FindingRecurrenceRow, FindingRow
from a13n_service.runs.inbox import Request, append_message, find_request
from a13n_service.runs.runtime import Runtime
from a13n_service.runs.schemas import (
    JsonPart,
    Message,
    MessagePayload,
    RunOptions,
    TextPart,
    UsageLimit,
    canonical_json,
)
from a13n_service.runs.sessions import new_session
from a13n_service.runs.submit import validate_message
from a13n_service.runs.tables import RunRow, SessionRow
from a13n_service.runs.threads import new_thread
from a13n_service.tenancy.access import workspace_scope
from a13n_service.tenancy.authorize import ExecutionAuthority, Principal, WorkspaceScope, execution_authority


async def _finding_counts(session: AsyncSession, rows: Sequence[AnalysisRow]) -> dict[str, tuple[int, int, int]]:
    if not rows:
        return {}
    ids = [row.id for row in rows]
    evidence = func.jsonb_array_elements(FindingRow.evidence).table_valued("value").lateral()
    original = (
        select(
            AnalysisRow.id.label("analysis_id"),
            FindingRow.id.label("event_id"),
            type_coerce(evidence.c.value, JSONB)["trace_id"].astext.label("trace_id"),
        )
        .select_from(FindingRow)
        .join(AnalysisRow, AnalysisRow.run_id == FindingRow.source_run_id)
        .join(evidence, true())
        .where(FindingRow.workspace_id == rows[0].workspace_id, AnalysisRow.id.in_(ids))
    )
    recurrences = select(
        FindingRecurrenceRow.source_analysis_id, FindingRecurrenceRow.id, FindingRecurrenceRow.trace_id
    ).where(FindingRecurrenceRow.source_analysis_id.in_(ids))
    events = union_all(original, recurrences).subquery()
    query = select(
        events.c.analysis_id,
        func.count(distinct(events.c.event_id)).filter(events.c.event_id.startswith("fnd_")),
        func.count(distinct(events.c.event_id)).filter(events.c.event_id.startswith("frc_")),
        func.count(distinct(events.c.trace_id)),
    ).group_by(events.c.analysis_id)
    return {key: (new, recurring, cited) for key, new, recurring, cited in await session.execute(query)}


def _read_model(row: AnalysisRow, run: RunRow, counts: tuple[int, int, int]) -> Analysis:
    return Analysis(
        id=row.id,
        agent_id=row.agent_id,
        run_id=run.id,
        session_id=run.session_id,
        thread_id=run.thread_id,
        run_status=run.status,
        scope=AnalysisScope.model_validate({k: v for k, v in row.selection.items() if k in AnalysisScope.model_fields}),
        presets=row.selection.get("presets", list(DEFAULT_PRESETS)),
        instructions=row.selection.get("instructions", ""),
        trigger=cast(AnalysisTrigger, row.trigger or "manual"),  # Historical analyses are manual.
        focus_after=row.focus_after,
        focus_before=row.focus_before,
        previous_analysis_id=row.previous_analysis_id,
        auto_reopen=row.auto_reopen,
        read_trace_ids=row.read_trace_ids,
        finding_count=counts[0],
        recurrence_count=counts[1],
        cited_trace_count=counts[2],
        created_at=row.created_at,
    )


async def view(session: AsyncSession, row: AnalysisRow) -> Analysis:
    run = await session.get_one(RunRow, row.run_id)
    counts = await _finding_counts(session, [row])
    return _read_model(row, run, counts.get(row.id, (0, 0, 0)))


async def get_analysis(runtime: Runtime, actor: Principal, workspace_id: str, analysis_id: str) -> Analysis:
    async with short_session(runtime.storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "read")
        row = await session.scalar(
            select(AnalysisRow).where(AnalysisRow.workspace_id == scope.workspace_id, AnalysisRow.id == analysis_id)
        )
        if row is None:
            raise not_found("finding_analysis", analysis_id)
        return await view(session, row)


def request_digest(body: AnalysisCreate) -> str:
    return hashlib.sha256(canonical_json(body.model_dump(mode="json"))).hexdigest()


async def replay(
    session: AsyncSession, scope: WorkspaceScope, actor: Principal, request_key: str, digest: str
) -> AnalysisRow | None:
    row = await session.scalar(
        select(AnalysisRow).where(
            AnalysisRow.workspace_id == scope.workspace_id,
            AnalysisRow.created_by_id == actor.id,
            AnalysisRow.request_key == request_key,
        )
    )
    if row is not None and row.request_digest != digest:
        raise conflict("request", request_key, "idempotency_key_reused")
    return row


async def validate_agent(session: AsyncSession, scope: WorkspaceScope, agent_id: str | None) -> None:
    if agent_id is not None:
        agent = await agents.resolve_agent(session, scope.workspace_id, agent_id)
        if agent.preset_kind == "finding":
            raise invalid("agent_id", "Finding Agent cannot analyze itself")


async def start(
    runtime: Runtime, actor: Principal, workspace_id: str, body: AnalysisCreate, *, request_key: str
) -> tuple[Analysis, bool]:
    digest = request_digest(body)
    async with short_session(runtime.storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "run")
        await workspace_scope(session, actor, workspace_id, "write")
        existing = await replay(session, scope, actor, request_key, digest)
        if existing is not None:
            return await view(session, existing), False
        await validate_agent(session, scope, body.agent_id)
        if body.session_ids:
            found = await session.scalar(
                select(func.count())
                .select_from(SessionRow)
                .where(
                    SessionRow.workspace_id == scope.workspace_id,
                    SessionRow.id.in_(body.session_ids),
                )
            )
            if found != len(body.session_ids):
                raise invalid("session_ids", "Unknown session in this workspace")
    traces.parse_attribute_selectors(body.attribute)
    traces.parse_skill_selectors(body.skill_available, body.skill_accessed)
    if runtime.traces is None:
        raise ServiceError("unavailable", "Trace query is not configured", {"dependency": "trace"})
    evidence_run_id = None
    if body.trace_id is not None:
        root = await traces.get_trace(runtime.storage, runtime.traces, actor, scope.workspace_id, body.trace_id)
        reference = root.attributes.get("a13n.observation.metadata.service_run_id")
        if root.ended_at is None or not isinstance(reference, str):
            raise invalid("trace_id", "the trace must belong to a started, ended Run")
        evidence_run_id = reference
    else:
        before = body.started_before or datetime.now(UTC)
        after = body.started_after or before - (traces.MAX_WINDOW if body.session_ids else timedelta(days=1))
        if not timedelta(0) < before - after <= traces.MAX_WINDOW:
            raise invalid("started_after", "the window must end after it starts and span at most 31 days")
        body = body.model_copy(update={"started_after": after, "started_before": before})
    try:
        async with transaction(runtime.storage) as session:
            scope = await workspace_scope(session, actor, workspace_id, "run")
            await workspace_scope(session, actor, workspace_id, "write")
            await advisory_lock(session, "finding_analysis", scope.workspace_id, actor.id, request_key)
            existing = await replay(session, scope, actor, request_key, digest)
            if existing is not None:
                return await view(session, existing), False
            if evidence_run_id is not None:
                target_id = await session.scalar(
                    select(RunRow.agent_id)
                    .join(AgentRow, AgentRow.id == RunRow.agent_id)
                    .where(
                        RunRow.id == evidence_run_id,
                        *listings.investigable_runs(scope.workspace_id, body.agent_id),
                    )
                )
                if target_id is None:
                    raise invalid("trace_id", "the trace must belong to a started, ended non-Finding Run in scope")
                body = body.model_copy(update={"agent_id": target_id})
            row = await admit(
                session,
                runtime,
                actor,
                scope,
                body,
                request_key,
                digest,
                execution_authority(actor, scope),
                focus_after=body.started_after,
                focus_before=body.started_before,
            )
            return await view(session, row), True
    except IntegrityError as error:
        if violated_constraint(error) != "uq_inbox_entries_request":
            raise
        raise conflict("request", request_key, "idempotency_key_reused") from error


async def _previous_success(session: AsyncSession, scope: WorkspaceScope, body: AnalysisCreate) -> AnalysisRow | None:
    if body.trace_id is not None:
        return None
    # Same broad investigation scope, without the historical window bounds. Containment in
    # both directions compares sets, including selections stored before this rule.
    sessions = func.coalesce(AnalysisRow.selection["session_ids"], type_coerce([], JSONB))
    attributes = func.coalesce(AnalysisRow.selection["attribute"], type_coerce([], JSONB))
    session_ids = type_coerce(body.session_ids, JSONB)
    selectors = type_coerce(body.attribute, JSONB)
    return await session.scalar(
        select(AnalysisRow)
        .join(RunRow, RunRow.id == AnalysisRow.run_id)
        .where(
            AnalysisRow.workspace_id == scope.workspace_id,
            AnalysisRow.agent_id.is_not_distinct_from(body.agent_id),
            AnalysisRow.selection["trace_id"].astext.is_(None),
            AnalysisRow.selection["skill_available"].astext.is_not_distinct_from(body.skill_available),
            AnalysisRow.selection["skill_accessed"].astext.is_not_distinct_from(body.skill_accessed),
            RunRow.status == "completed",
            sessions.contains(session_ids),
            sessions.contained_by(session_ids),
            attributes.contains(selectors),
            attributes.contained_by(selectors),
        )
        .order_by(AnalysisRow.created_at.desc(), AnalysisRow.id.desc())
        .limit(1)
    )


async def admit(
    session: AsyncSession,
    runtime: Runtime,
    actor: Principal,
    scope: WorkspaceScope,
    body: AnalysisCreate,
    request_key: str,
    digest: str,
    authority: ExecutionAuthority,
    *,
    trigger: AnalysisTrigger = "manual",
    focus_after: datetime | None = None,
    focus_before: datetime | None = None,
    auto_reopen: bool = False,
) -> AnalysisRow:
    if await find_request(session, scope.workspace_id, actor.id, request_key) is not None:
        raise conflict("request", request_key, "idempotency_key_reused")
    analysis_id = new_object_id("fan")
    previous = await _previous_success(session, scope, body)
    task = AnalysisInput(
        analysis_id=analysis_id,
        scope=AnalysisScope.model_validate(
            {k: v for k, v in body.model_dump().items() if k in AnalysisScope.model_fields}
        ),
        trigger=trigger,
        focus_after=focus_after,
        focus_before=focus_before,
        previous_analysis_id=previous.id if previous else None,
        previous_run_id=previous.run_id if previous else None,
        previous_analysis_at=(previous.focus_before or previous.created_at) if previous else None,
        trace_queryable_since=datetime.now(UTC) - traces.MAX_WINDOW,
        presets={key: preset.RULES[key] for key in body.presets},
        requirements=body.instructions,
        auto_reopen=auto_reopen,
    )
    finder = await presets.prepare_in_session(
        session,
        actor,
        scope,
        kind="finding",
        name=preset.NAME,
        description=preset.DESCRIPTION,
        configuration=preset.configuration,
        preferred=(),
        registry=runtime.registry,
        plugins=runtime.plugins,
        max_agent_skills=runtime.settings.control.max_agent_skills,
    )
    message = Message(
        agent_id=finder.id,
        agent_revision_id=finder.default_revision_id,
        input=MessagePayload(
            content=(
                TextPart(
                    type="text",
                    text="Investigate the supplied scope. Verify trace evidence and report findings, recurrences and coverage limits.",
                ),
                JsonPart(type="json", value=task.model_dump(mode="json")),
            )
        ),
        options=RunOptions(max_usage=UsageLimit(requests=100)),
    )
    owner = new_session(scope.organization_id, scope.workspace_id, actor.id)
    owner.labels = {"a13n.finding": analysis_id}
    session.add(owner)
    thread = new_thread(owner, mcp_headers={})
    session.add(thread)
    await session.flush()
    revision, overrides, options = await validate_message(
        session, runtime, actor, scope, thread, message, authority=authority
    )
    entry = await append_message(
        session,
        thread,
        message,
        principal_id=actor.id,
        authority=authority,
        request=Request.of(request_key, "thread", scope.workspace_id, body),
        control=runtime.settings.control,
    )
    await accept(
        session, runtime, thread, explicit=Source.message(entry, "input", actor, revision, overrides, options=options)
    )
    if entry.assigned_run_id is None:
        raise conflict("workspace", scope.workspace_id, "analysis_not_accepted")
    row = AnalysisRow(
        id=analysis_id,
        organization_id=scope.organization_id,
        workspace_id=scope.workspace_id,
        agent_id=body.agent_id,
        run_id=entry.assigned_run_id,
        request_key=request_key,
        request_digest=digest,
        selection=body.model_dump(mode="json"),
        trigger=trigger,
        focus_after=focus_after,
        focus_before=focus_before,
        previous_analysis_id=task.previous_analysis_id,
        auto_reopen=auto_reopen,
        read_trace_ids=[],
        created_by_id=actor.id,
        updated_by_id=actor.id,
    )
    session.add(row)
    audit_row(session, actor, row, "create")
    await session.flush()
    return row


async def list_analyses(
    runtime: Runtime, actor: Principal, workspace_id: str, *, limit: int, cursor: str | None
) -> AnalysisPage:
    async with short_session(runtime.storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "read")
        rows, next_cursor = await cursors.keyset_page(
            session,
            select(AnalysisRow).where(AnalysisRow.workspace_id == scope.workspace_id),
            (AnalysisRow.created_at, AnalysisRow.id),
            kind="finding_analyses",
            owner=scope.workspace_id,
            limit=limit,
            cursor=cursor,
            newest_first=True,
        )
        runs = {
            run.id: run
            for run in await session.scalars(select(RunRow).where(RunRow.id.in_([row.run_id for row in rows])))
        }
        counts = await _finding_counts(session, rows)
        return AnalysisPage(
            items=[_read_model(row, runs[row.run_id], counts.get(row.id, (0, 0, 0))) for row in rows],
            next_cursor=next_cursor,
        )


async def record_read(runtime: Runtime, actor: Principal, workspace_id: str, run_id: str | None, trace_id: str) -> None:
    """Record a trace an analysis Run read, the evidence its findings may cite."""
    if run_id is None:
        return
    async with transaction(runtime.storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "read")
        row = await session.scalar(
            select(AnalysisRow)
            .where(
                AnalysisRow.workspace_id == scope.workspace_id,
                AnalysisRow.run_id == run_id,
            )
            .with_for_update()
        )
        if row is not None and trace_id not in row.read_trace_ids:
            row.read_trace_ids = [*row.read_trace_ids, trace_id]
            row.updated_by_id = actor.id
