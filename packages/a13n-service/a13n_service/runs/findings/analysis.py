"""On-demand analysis starts an ordinary run atomically with its bounded provenance."""

import asyncio
import hashlib
from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import distinct, func, select, true, type_coerce
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from a13n_service.infra import cursors
from a13n_service.infra.db import advisory_lock, short_session, transaction, violated_constraint
from a13n_service.infra.errors import conflict, invalid
from a13n_service.infra.ids import new_object_id
from a13n_service.providers.traces import Span
from a13n_service.resources.agents import presets
from a13n_service.resources.agents import service as agents
from a13n_service.resources.agents.tables import AgentRow
from a13n_service.resources.rows import audit_row
from a13n_service.runs import traces
from a13n_service.runs.accept import Source, accept
from a13n_service.runs.findings import preset
from a13n_service.runs.findings import service as findings
from a13n_service.runs.findings.inputs import AnalysisInput, Target
from a13n_service.runs.findings.schemas import Analysis, AnalysisCreate, AnalysisPage, AnalysisPreview, SelectedTrace
from a13n_service.runs.findings.tables import AnalysisRow, FindingRow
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
from a13n_service.tenancy.authorize import Principal, execution_authority


async def _finding_counts(session: AsyncSession, rows: Sequence[AnalysisRow]) -> dict[str, tuple[int, int]]:
    if not rows:
        return {}
    evidence = func.jsonb_array_elements(FindingRow.evidence).table_valued("value").lateral()
    query = (
        select(
            AnalysisRow.id,
            func.count(distinct(FindingRow.id)),
            func.count(distinct(type_coerce(evidence.c.value, JSONB)["trace_id"].astext)),
        )
        .select_from(FindingRow)
        .join(AnalysisRow, AnalysisRow.run_id == FindingRow.source_run_id)
        .join(evidence, true())
        .where(
            FindingRow.workspace_id == rows[0].workspace_id,
            AnalysisRow.id.in_([row.id for row in rows]),
        )
        .group_by(AnalysisRow.id)
    )
    return {analysis_id: (findings, traces) for analysis_id, findings, traces in await session.execute(query)}


def _read_model(row: AnalysisRow, run: RunRow, counts: tuple[int, int]) -> Analysis:
    return Analysis.model_validate(
        {
            **{
                name: getattr(row, name)
                for name in (
                    "id",
                    "agent_id",
                    "run_id",
                    "selection",
                    "selected_traces",
                    "selection_truncated",
                    "read_trace_ids",
                    "created_at",
                )
            },
            "session_id": run.session_id,
            "thread_id": run.thread_id,
            "run_status": run.status,
            "finding_count": counts[0],
            "cited_trace_count": counts[1],
        }
    )


async def _view(session: AsyncSession, row: AnalysisRow) -> Analysis:
    run = await session.get_one(RunRow, row.run_id)
    counts = await _finding_counts(session, [row])
    return _read_model(row, run, counts.get(row.id, (0, 0)))


async def _candidate_roots(
    runtime: Runtime, actor: Principal, workspace_id: str, body: AnalysisCreate, after: datetime, before: datetime
) -> tuple[list[Span], bool]:
    if body.trace_id:
        return [await traces.get_trace(runtime.storage, runtime.traces, actor, workspace_id, body.trace_id)], False

    # Each stream applies its scope at the provider before consuming the shared scan budget.
    streams: deque[tuple[str | None, str | None, str | None]] = deque()
    capped = False
    if body.agent_id or body.session_ids:
        async with short_session(runtime.storage) as session:
            if body.agent_id:
                # Agent scope caps unfiltered Runs before querying each Run's trace metadata.
                run_ids = list(
                    await session.scalars(
                        select(RunRow.id)
                        .where(
                            RunRow.workspace_id == workspace_id,
                            RunRow.agent_id == body.agent_id,
                            RunRow.status.in_(("completed", "failed", "cancelled")),
                            RunRow.created_at <= before,
                            RunRow.sealed_at >= after,
                        )
                        .order_by(RunRow.created_at.desc(), RunRow.id.desc())
                        .limit(101)
                    )
                )
                capped = len(run_ids) > 100
                streams.extend((None, run_id, None) for run_id in run_ids[:100])
            else:
                found = await session.scalar(
                    select(func.count())
                    .select_from(SessionRow)
                    .where(SessionRow.workspace_id == workspace_id, SessionRow.id.in_(body.session_ids))
                )
                if found != len(body.session_ids):
                    raise invalid("session_ids", "Unknown session in this workspace")
                streams.extend((session_id, None, None) for session_id in body.session_ids)
    else:
        streams.append((None, None, None))

    # Empty Agent streams still require a configured backend after scope validation.
    traces._available(runtime.traces)
    roots = []
    # Bound provider fan-out as well as returned roots, even for empty pages.
    budget = 100
    while streams and budget:
        limit = min(20, max(1, budget // len(streams)))
        batch = [streams.popleft() for _ in range(min(4, len(streams), budget // limit))]
        pages = await asyncio.gather(
            *(
                traces.list_traces(
                    runtime.storage,
                    runtime.traces,
                    actor,
                    workspace_id,
                    session_id=session_id,
                    run_id=run_id,
                    thread_id=None,
                    attributes=body.attribute,
                    started_after=after,
                    started_before=before,
                    cursor=cursor,
                    limit=limit,
                )
                for session_id, run_id, cursor in batch
            )
        )
        for (session_id, run_id, _), page in zip(batch, pages, strict=True):
            roots.extend(page.items)
            budget -= limit if page.next_cursor else max(1, len(page.items))
            if page.next_cursor:
                streams.append((session_id, run_id, page.next_cursor))
    return roots, capped or bool(streams)


@dataclass
class _Selection:
    preview: AnalysisPreview
    targets: dict[str, dict[str, str]]
    agent_id: str | None


async def _select(runtime: Runtime, actor: Principal, workspace_id: str, body: AnalysisCreate) -> _Selection:
    async with short_session(runtime.storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "run")
        await workspace_scope(session, actor, workspace_id, "write")
        if body.agent_id is not None:
            target = await agents.resolve_agent(session, scope.workspace_id, body.agent_id)
            if target.preset_kind == "finding":
                raise invalid("agent_id", "Finding Agent cannot analyze itself")
    # Validate even when an Agent has no candidate Runs, before any provider I/O.
    traces.parse_attribute_selectors(body.attribute)
    before = body.started_before or datetime.now(UTC)
    after = body.started_after or before - timedelta(days=1)
    if body.session_ids and body.started_after is None:
        after = before - traces.MAX_WINDOW
    if not body.trace_id and not timedelta(0) < before - after <= traces.MAX_WINDOW:
        raise invalid("started_after", "the window must end after it starts and span at most 31 days")
    selected: list[SelectedTrace] = []
    targets: dict[str, dict[str, str]] = {}
    target_id = body.agent_id
    priorities: dict[str, int] = {}
    console = f"{runtime.settings.server.public_url.rstrip('/')}/workspace/{scope.workspace_id}"
    roots, truncated = await _candidate_roots(runtime, actor, scope.workspace_id, body, after, before)
    run_ids = [root.attributes.get("a13n.observation.metadata.service_run_id") for root in roots]
    async with short_session(runtime.storage) as session:
        await workspace_scope(session, actor, workspace_id, "run")
        query = (
            select(RunRow, AgentRow.name)
            .join(AgentRow, RunRow.agent_id == AgentRow.id)
            .where(
                RunRow.workspace_id == scope.workspace_id,
                AgentRow.preset_kind.is_distinct_from("finding"),
                RunRow.sealed_at.is_not(None),
                RunRow.status.in_(("completed", "failed", "cancelled")),
                RunRow.id.in_([value for value in run_ids if isinstance(value, str)]),
            )
        )
        if body.agent_id is not None:
            query = query.where(RunRow.agent_id == body.agent_id)
        if body.session_ids:
            query = query.where(RunRow.session_id.in_(body.session_ids))
        allowed = {
            run.id: {
                "agent_id": run.agent_id,
                "agent_revision_id": run.agent_revision_id,
                "agent_name": name,
                "session_id": run.session_id,
                "agent_url": f"{console}/agents/{run.agent_id}",
                "run_url": f"{console}/sessions/{run.session_id}/threads/{run.thread_id}/runs/{run.id}?view=chat",
                "status": run.status,
            }
            for run, name in await session.execute(query)
        }
    for root, run_id in zip(roots, run_ids, strict=True):
        if (
            isinstance(run_id, str)
            and run_id in allowed
            and root.ended_at is not None
            and all(item.trace_id != root.trace_id for item in selected)
        ):
            selected.append(
                SelectedTrace(
                    trace_id=root.trace_id,
                    run_id=run_id,
                    session_id=allowed[run_id]["session_id"] if body.session_ids else None,
                )
            )
            targets[root.trace_id] = {
                key: value for key, value in allowed[run_id].items() if key not in {"status", "session_id"}
            } | {"trace_url": f"{console}/traces/{root.trace_id}"}
            priorities[root.trace_id] = int(
                ("execution" in body.presets or "recovery" in body.presets)
                and (
                    allowed[run_id]["status"] == "failed" or root.status == "error" or root.level in ("error", "fatal")
                )
            )
            if body.trace_id:
                target_id = allowed[run_id]["agent_id"]
    selected.sort(key=lambda item: -priorities[item.trace_id])
    if body.session_ids:
        # Reserve the highest-ranked candidate of each represented session.
        first = {}
        for item in selected:
            first.setdefault(item.session_id, item.trace_id)
        selected.sort(key=lambda item: item.trace_id not in first.values())
    truncated |= len(selected) > body.max_traces
    selected = selected[: body.max_traces]
    return _Selection(
        preview=AnalysisPreview(
            selection=body.model_copy(
                update={"started_after": after, "started_before": before} if body.trace_id is None else {}
            ),
            selected_traces=selected,
            selection_truncated=truncated,
            collected_at=datetime.now(UTC),
        ),
        targets=targets,
        agent_id=target_id,
    )


async def preview(runtime: Runtime, actor: Principal, workspace_id: str, body: AnalysisCreate) -> AnalysisPreview:
    return (await _select(runtime, actor, workspace_id, body)).preview


async def start(
    runtime: Runtime, actor: Principal, workspace_id: str, body: AnalysisCreate, *, request_key: str
) -> tuple[Analysis, bool]:
    digest = hashlib.sha256(canonical_json(body.model_dump(mode="json"))).hexdigest()
    async with short_session(runtime.storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "run")
        await workspace_scope(session, actor, workspace_id, "write")
        existing = await session.scalar(
            select(AnalysisRow).where(
                AnalysisRow.workspace_id == scope.workspace_id,
                AnalysisRow.created_by_id == actor.id,
                AnalysisRow.request_key == request_key,
            )
        )
        if existing is not None:
            if existing.request_digest != digest:
                raise conflict("request", request_key, "idempotency_key_reused")
            return await _view(session, existing), False
    selection = await _select(runtime, actor, workspace_id, body)
    selected = selection.preview.selected_traces
    truncated = selection.preview.selection_truncated
    targets = selection.targets
    target_id = selection.agent_id
    if not selected:
        raise invalid(
            "trace_id" if body.trace_id else "selection",
            "no completed, queryable traces in the selected scope",
        )
    context = await findings.analysis_context(
        runtime.storage,
        actor,
        workspace_id,
        {(targets[item.trace_id]["agent_id"], targets[item.trace_id]["agent_revision_id"]) for item in selected},
    )
    analysis_id = new_object_id("fan")
    task = AnalysisInput(
        analysis_id=analysis_id,
        attribute=body.attribute,
        targets=[Target.model_validate({**item.model_dump(), **targets[item.trace_id]}) for item in selected],
        presets={key: preset.RULES[key] for key in body.presets},
        requirements=body.instructions,
        selection_truncated=truncated,
        feedback=context,
    )
    payload = MessagePayload(
        content=(
            TextPart(
                type="text",
                text="Review the analysis task below, inspect evidence, submit defensible Findings and summarize conclusions and limitations.",
            ),
            JsonPart(type="json", value=task.model_dump(mode="json")),
        )
    )
    try:
        async with transaction(runtime.storage) as session:
            scope = await workspace_scope(session, actor, workspace_id, "run")
            await workspace_scope(session, actor, workspace_id, "write")
            await advisory_lock(session, "finding_analysis", scope.workspace_id, actor.id, request_key)
            existing = await session.scalar(
                select(AnalysisRow).where(
                    AnalysisRow.workspace_id == scope.workspace_id,
                    AnalysisRow.created_by_id == actor.id,
                    AnalysisRow.request_key == request_key,
                )
            )
            if existing is not None:
                if existing.request_digest != digest:
                    raise conflict("request", request_key, "idempotency_key_reused")
                return await _view(session, existing), False
            if await find_request(session, scope.workspace_id, actor.id, request_key) is not None:
                raise conflict("request", request_key, "idempotency_key_reused")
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
            )
            message = Message(
                agent_id=finder.id,
                agent_revision_id=finder.default_revision_id,
                payload=payload,
                options=RunOptions(max_usage=UsageLimit(requests=40)),
            )
            owner = new_session(scope.organization_id, scope.workspace_id, actor.id)
            owner.labels = {"a13n.finding": analysis_id}
            session.add(owner)
            thread = new_thread(owner, mcp_headers={})
            session.add(thread)
            await session.flush()
            authority = execution_authority(actor, scope)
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
                session,
                runtime,
                thread,
                explicit=Source.message(entry, "input", actor, revision, overrides, options=options),
            )
            if entry.assigned_run_id is None:
                raise conflict("workspace", scope.workspace_id, "analysis_not_accepted")
            row = AnalysisRow(
                id=analysis_id,
                organization_id=scope.organization_id,
                workspace_id=scope.workspace_id,
                agent_id=target_id,
                run_id=entry.assigned_run_id,
                request_key=request_key,
                request_digest=digest,
                selection=selection.preview.selection.model_dump(mode="json"),
                selected_traces=[item.model_dump(mode="json") for item in selected],
                selection_truncated=truncated,
                read_trace_ids=[],
                created_by_id=actor.id,
                updated_by_id=actor.id,
            )
            session.add(row)
            audit_row(session, actor, row, "create")
            await session.flush()
            return await _view(session, row), True
    except IntegrityError as error:
        if violated_constraint(error) != "uq_inbox_entries_request":
            raise
        raise conflict("request", request_key, "idempotency_key_reused") from error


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
        # Navigation and status come from Runs; evidence counts are aggregated for this bounded page.
        runs = {
            run.id: run
            for run in (await session.scalars(select(RunRow).where(RunRow.id.in_([row.run_id for row in rows])))).all()
        }
        counts = await _finding_counts(session, rows)
        return AnalysisPage(
            items=[_read_model(row, runs[row.run_id], counts.get(row.id, (0, 0))) for row in rows],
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
            .where(AnalysisRow.workspace_id == scope.workspace_id, AnalysisRow.run_id == run_id)
            .with_for_update()
        )
        if row is not None and trace_id not in row.read_trace_ids:
            row.read_trace_ids = [*row.read_trace_ids, trace_id]
            row.updated_by_id = actor.id
