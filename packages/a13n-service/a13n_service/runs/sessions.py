"""Caller-owned Session identity and listings with bounded execution previews."""

import re
from collections.abc import Sequence

from pydantic.experimental.missing_sentinel import MISSING
from sqlalchemy import ColumnElement, Select, case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from a13n_service.app_provenance import AppProvenance
from a13n_service.infra import cursors, reads
from a13n_service.infra.db import Storage, short_session, transaction
from a13n_service.infra.errors import ServiceError, conflict, invalid, not_found
from a13n_service.infra.http import require_match
from a13n_service.infra.ids import OBJECT_ID_PATTERN, new_object_id
from a13n_service.infra.labels import label_filter
from a13n_service.resources.agents.tables import AgentRow
from a13n_service.runs.memories.session_memory import configure
from a13n_service.runs.previews import input_text
from a13n_service.runs.read_views import SessionSummary, SessionSummaryPage
from a13n_service.runs.schedules.tables import ScheduleRow
from a13n_service.runs.schemas import (
    SessionCreate,
    SessionPage,
    SessionPreview,
    SessionQuery,
    SessionUpdate,
    SessionView,
)
from a13n_service.runs.search import predicate
from a13n_service.runs.tables import InboxEntryRow, RunRow, SessionRow, ThreadRow
from a13n_service.runs.usage import session_costs
from a13n_service.tenancy.access import workspace_scope
from a13n_service.tenancy.authorize import Principal

PREVIEW_INPUT = 256
PREVIEW_OUTPUT = 512


def new_session(
    organization_id: str,
    workspace_id: str,
    created_by_id: str,
    details: SessionCreate | None = None,
    *,
    provenance: AppProvenance | None = None,
) -> SessionRow:
    details = details or SessionCreate()
    return SessionRow(
        id=new_object_id("sess"),
        organization_id=organization_id,
        workspace_id=workspace_id,
        auto_recreate_lost_environment=details.auto_recreate_lost_environment,
        private_network_access=details.private_network_access,
        title=details.title,
        origin=details.origin.model_dump(mode="json") if details.origin is not None else None,
        labels=dict(details.labels),
        created_by_id=created_by_id,
        app_id=provenance.app_id if provenance else None,
        app_context=provenance.app_context if provenance else None,
    )


async def _views(session: AsyncSession, rows: Sequence[SessionRow]) -> list[SessionView]:
    """Views with the latest run's preview and each session's run count, and Schedule association, batched per page."""
    if not rows:
        return []
    workspace_id = rows[0].workspace_id
    ids = [row.id for row in rows]
    schedules = dict(
        (
            await session.execute(
                select(ScheduleRow.session_id, func.min(ScheduleRow.id))
                .where(ScheduleRow.session_id.in_(ids))
                .group_by(ScheduleRow.session_id)
                .having(func.count() == 1)
            )
        ).all()
    )
    previews: dict[str, SessionPreview] = {}
    for row in (
        await session.execute(
            select(
                SessionRow.id.label("session_id"),
                RunRow.id.label("run_id"),
                RunRow.thread_id,
                RunRow.agent_id,
                AgentRow.name.label("agent_name"),
                RunRow.status,
                RunRow.trigger,
                input_text(PREVIEW_INPUT).label("input_text"),
                case(
                    (
                        func.jsonb_typeof(RunRow.output) == "string",
                        func.left(RunRow.output[()].astext, PREVIEW_OUTPUT),
                    )
                ).label("output_text"),
            )
            .join(RunRow, RunRow.id == SessionRow.last_run_id)
            .join(AgentRow, AgentRow.id == RunRow.agent_id)
            .outerjoin(InboxEntryRow, InboxEntryRow.id == RunRow.source_entry_id)
            .where(SessionRow.id.in_(ids))
        )
    ).mappings():
        previews[row["session_id"]] = SessionPreview.model_validate(row)
    counts = dict(
        (
            await session.execute(
                select(RunRow.session_id, func.count())
                .where(RunRow.workspace_id == workspace_id, RunRow.session_id.in_(ids))
                .group_by(RunRow.session_id)
            )
        ).all()
    )
    costs = {
        row.session_id: row
        for row in (await session.execute(session_costs(workspace_id).where(RunRow.session_id.in_(ids)))).mappings()
    }
    return [
        SessionView.model_validate(
            {
                "id": row.id,
                "app_id": row.app_id,
                "workspace_id": row.workspace_id,
                "auto_recreate_lost_environment": row.auto_recreate_lost_environment,
                "private_network_access": row.private_network_access,
                "title": row.title,
                "origin": row.origin,
                "labels": row.labels,
                "created_by_id": row.created_by_id,
                "last_run_id": row.last_run_id,
                "memory": row.memory,
                "purpose": row.purpose,
                "version": row.version,
                "created_at": row.created_at,
                "updated_at": row.updated_at,
                "preview": previews.get(row.id),
                "run_count": counts.get(row.id, 0),
                "cost": costs[row.id].cost if row.id in costs else None,
                "unpriced_requests": costs[row.id].unpriced_requests if row.id in costs else 0,
                "schedule_id": schedules.get(row.id),
            }
        )
        for row in rows
    ]


def require_conversation(row: SessionRow) -> None:
    if row.purpose != "conversation":
        raise conflict("session", row.id, "managed_organization")


async def find_session(session: AsyncSession, workspace_id: str, session_id: str, *, lock: bool = False) -> SessionRow:
    query = select(SessionRow).where(SessionRow.workspace_id == workspace_id, SessionRow.id == session_id)
    found = await session.scalar(query.with_for_update(key_share=True) if lock else query)
    if found is None:
        raise not_found("session", session_id)
    return found


async def list_sessions(
    storage: Storage, actor: Principal, workspace_id: str, filters: SessionQuery
) -> SessionPage | SessionSummaryPage:
    """Sort the authorized, filtered collection before taking a bounded page."""
    if filters.view == "compact" and filters.sort != "updated_at":
        raise invalid("sort", "Compact Sessions require updated_at ordering")
    match = await predicate(RunRow.search_vector, filters.text_query)
    needle = filters.q.strip() if filters.q else ""
    exact_id = needle.startswith(("sess_", "thread_")) and re.fullmatch(OBJECT_ID_PATTERN, needle)
    text_match = await predicate(RunRow.search_vector, needle) if needle and not exact_id else None
    async with short_session(storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "read")
        query = select(SessionRow).where(
            SessionRow.workspace_id == scope.workspace_id,
            SessionRow.purpose == "conversation",
            label_filter(SessionRow.labels, list(filters.label)),
        )
        if filters.view == "compact":
            query = query.options(
                load_only(
                    SessionRow.id,
                    SessionRow.workspace_id,
                    SessionRow.title,
                    SessionRow.created_at,
                    SessionRow.updated_at,
                    raiseload=True,
                )
            )
        if filters.event_target:
            query = query.where(SessionRow.app_id.is_(None))
        if filters.title:
            query = query.where(SessionRow.title.icontains(filters.title.strip(), autoescape=True))
        if needle:
            by_thread = select(ThreadRow.session_id).where(
                ThreadRow.workspace_id == scope.workspace_id, ThreadRow.id == needle
            )
            matches = [SessionRow.id == needle, SessionRow.id.in_(by_thread)]
            if not exact_id:
                label_values = func.jsonb_each_text(SessionRow.labels).table_valued("key", "value")
                matches.extend(
                    [
                        SessionRow.title.icontains(needle, autoescape=True),
                        *[
                            SessionRow.origin[field].astext.icontains(needle, autoescape=True)
                            for field in ("application", "name", "external_id")
                        ],
                        select(1)
                        .select_from(label_values)
                        .where(label_values.c.value.icontains(needle, autoescape=True))
                        .exists(),
                    ]
                )
                if text_match is not None:
                    matches.append(
                        SessionRow.id.in_(
                            select(RunRow.session_id).where(RunRow.workspace_id == scope.workspace_id, text_match)
                        )
                    )
            query = query.where(or_(*matches))
        if filters.app_id is not None:
            query = query.where(SessionRow.app_id == filters.app_id)
        if filters.application:
            query = query.where(SessionRow.origin["application"].astext == filters.application)
        if filters.updated_after:
            query = query.where(SessionRow.updated_at >= filters.updated_after)
        if filters.updated_before:
            query = query.where(SessionRow.updated_at < filters.updated_before)
        if filters.agent_id or filters.status or filters.trigger:
            query = query.join(RunRow, RunRow.id == SessionRow.last_run_id)
            if filters.agent_id:
                query = query.where(RunRow.agent_id == filters.agent_id)
            if filters.status:
                query = query.where(RunRow.status.in_(filters.status))
            if filters.trigger:
                query = query.where(RunRow.trigger.in_(filters.trigger))
        if match is not None:
            query = query.where(
                SessionRow.id.in_(select(RunRow.session_id).where(RunRow.workspace_id == scope.workspace_id, match))
            )
        fingerprint = filters.model_dump(exclude={"limit", "cursor"})
        for name in ("app_id", "title"):
            if fingerprint[name] is None:
                del fingerprint[name]
        if filters.view == "detailed":
            del fingerprint["view"]
        if not filters.event_target:
            del fingerprint["event_target"]
        owner = cursors.query_owner(scope.workspace_id, fingerprint)
        if filters.sort == "updated_at":
            rows, next_cursor = await cursors.keyset_page(
                session,
                query,
                (SessionRow.updated_at, SessionRow.id),
                kind="sessions",
                owner=owner,
                cursor=filters.cursor,
                limit=filters.limit,
                newest_first=filters.direction == "desc",
            )
        else:
            candidates = query.with_only_columns(SessionRow.id).correlate(None)
            if filters.sort == "runs":
                counts = (
                    select(RunRow.session_id, func.count().label("count"))
                    .where(RunRow.workspace_id == scope.workspace_id, RunRow.session_id.in_(candidates))
                    .group_by(RunRow.session_id)
                    .subquery()
                )
                query = query.outerjoin(counts, counts.c.session_id == SessionRow.id)
                metric = func.coalesce(counts.c.count, 0)
            else:
                costs = session_costs(scope.workspace_id).where(RunRow.session_id.in_(candidates)).subquery()
                query = query.outerjoin(costs, costs.c.session_id == SessionRow.id)
                metric = costs.c.cost
            rows, next_cursor = await _metric_page(session, query, metric, filters, owner)
        if filters.view == "compact":
            items = [SessionSummary.model_validate(row) for row in rows]
            count = reads.fit_count(items)
            if count < len(items):
                last = items[count - 1]
                next_cursor = cursors.encode("sessions", owner, last.updated_at.isoformat(), last.id)
            return SessionSummaryPage(items=items[:count], next_cursor=next_cursor)
        return SessionPage(items=await _views(session, rows), next_cursor=next_cursor)


async def _metric_page(
    session: AsyncSession, query: Select, metric: ColumnElement, filters: SessionQuery, owner: str
) -> tuple[Sequence[SessionRow], str | None]:
    """Exact numeric keysets, with unavailable cost last in either direction and identity breaking ties."""
    descending = filters.direction == "desc"
    if filters.cursor:
        position = cursors.decode(filters.cursor, "sessions", owner)
        try:
            if len(position) != 2 or not isinstance(position[1], str) or len(position[1]) > 72:
                raise ValueError("position")
        except ValueError:
            raise ServiceError("invalid_cursor", "Invalid collection cursor") from None
        value = None if position[0] is None else cursors.numeric_value(position[0])
        query = query.where(cursors.metric_after(metric, value, SessionRow.id > position[1], descending=descending))
    values = (
        await session.execute(
            query.add_columns(metric)
            .order_by((metric.desc() if descending else metric.asc()).nulls_last(), SessionRow.id)
            .limit(filters.limit + 1)
        )
    ).all()
    page = values[: filters.limit]
    next_cursor = None
    if len(values) > filters.limit:
        row, value = page[-1]
        next_cursor = cursors.encode("sessions", owner, None if value is None else str(value), row.id)
    return [row for row, _ in page], next_cursor


async def get_session(storage: Storage, actor: Principal, workspace_id: str, session_id: str) -> SessionView:
    async with short_session(storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "read")
        return (await _views(session, [await find_session(session, scope.workspace_id, session_id)]))[0]


async def create_session(storage: Storage, actor: Principal, workspace_id: str, body: SessionCreate) -> SessionView:
    """An empty session; threads join it through `POST /threads` with its ID."""
    async with transaction(storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "run")
        row = new_session(scope.organization_id, scope.workspace_id, actor.id, body)
        session.add(row)
        await session.flush()
        if body.memory is not None:
            await configure(session, row, body.memory)
            await session.flush()
        return (await _views(session, [row]))[0]


async def update_session(
    storage: Storage, actor: Principal, workspace_id: str, session_id: str, body: SessionUpdate, *, if_match: str | None
) -> SessionView:
    async with transaction(storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "run")
        row = await find_session(session, scope.workspace_id, session_id, lock=True)
        require_match(if_match, row.id, row.version)
        if isinstance(body.auto_recreate_lost_environment, bool):
            row.auto_recreate_lost_environment = body.auto_recreate_lost_environment
        if body.private_network_access is not MISSING:
            row.private_network_access = body.private_network_access
        if body.title is not MISSING:
            row.title = body.title
        if body.origin is not MISSING:
            row.origin = body.origin.model_dump(mode="json") if body.origin is not None else None
        if body.labels is not MISSING:
            row.labels = dict(body.labels)
        if body.memory is not MISSING:
            require_conversation(row)
            await configure(session, row, body.memory)
        await session.flush()
        return (await _views(session, [row]))[0]
