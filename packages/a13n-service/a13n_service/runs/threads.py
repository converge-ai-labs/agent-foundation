"""Threads: lookup under tenant scope with the per-thread lock every run write starts from, new thread rows,
and the thread resource's reads and settings."""

from collections.abc import Sequence
from typing import Literal

from pydantic.experimental.missing_sentinel import MISSING
from sqlalchemy import func, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer, load_only

from a13n_service.execution_policy import ExecutionOverride
from a13n_service.infra import cursors, reads
from a13n_service.infra.db import Storage, short_session, transaction
from a13n_service.infra.errors import conflict, not_found
from a13n_service.infra.http import require_match
from a13n_service.infra.ids import new_object_id
from a13n_service.infra.labels import label_filter
from a13n_service.resources.connections.service import validate_caller_headers
from a13n_service.runs.environments.read_views import mount_view
from a13n_service.runs.environments.tables import EnvironmentRow, ThreadEnvironmentRow
from a13n_service.runs.findings.tables import AnalysisRow
from a13n_service.runs.history import HISTORY, MessageHistory
from a13n_service.runs.read_views import ThreadSummary, ThreadSummaryPage
from a13n_service.runs.schedules.tables import OccurrenceRow
from a13n_service.runs.schemas import (
    McpHeaders,
    ThreadDetail,
    ThreadNavigation,
    ThreadNavigationPage,
    ThreadPage,
    ThreadReference,
    ThreadUpdate,
    ThreadView,
)
from a13n_service.runs.search import predicate
from a13n_service.runs.tables import RunRow, SessionRow, ThreadRow
from a13n_service.tenancy.access import workspace_scope
from a13n_service.tenancy.authorize import Principal


async def get_thread(
    session: AsyncSession,
    workspace_id: str,
    thread_id: str,
    *,
    lock: bool | Literal["acceptance"] = False,
    history: bool = True,
) -> ThreadRow:
    query = select(ThreadRow).where(ThreadRow.workspace_id == workspace_id, ThreadRow.id == thread_id)
    if not history:
        query = query.options(defer(ThreadRow.message_history, raiseload=True))
    if lock:
        # Acceptance serializes writers but lets a concurrent fork validate its foreign key to its origin.
        query = query.with_for_update(key_share=lock == "acceptance").execution_options(populate_existing=True)
    thread = await session.scalar(query)
    if thread is None:
        raise not_found("thread", thread_id)
    return thread


async def lock_thread(session: AsyncSession, thread_id: str, *, skip_locked: bool = False) -> ThreadRow | None:
    """Take the same non-key writer lock as get_thread for an internal thread ID."""
    return await session.get(
        ThreadRow, thread_id, with_for_update={"key_share": True, "skip_locked": skip_locked}, populate_existing=True
    )


async def get_run(session: AsyncSession, workspace_id: str, run_id: str, *, lock: bool = False) -> RunRow:
    query = select(RunRow).where(RunRow.workspace_id == workspace_id, RunRow.id == run_id)
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    run = await session.scalar(query)
    if run is None:
        raise not_found("run", run_id)
    return run


def require_open(thread: ThreadRow) -> None:
    if thread.purpose == "memory_organization":
        raise conflict("thread", thread.id, "managed_organization")
    if thread.archived_at is not None:
        raise conflict("thread", thread.id, "archived")


def new_thread(
    session_row: SessionRow,
    *,
    mcp_headers: McpHeaders,
    execution: ExecutionOverride | None = None,
    message_history: MessageHistory | None = None,
    origin: str = "new",
    origin_thread_id: str | None = None,
    origin_run_id: str | None = None,
    origin_tool_call_id: str | None = None,
    subagent: str | None = None,
    schedule_occurrence_id: str | None = None,
) -> ThreadRow:
    return ThreadRow(
        id=new_object_id("thread"),
        organization_id=session_row.organization_id,
        workspace_id=session_row.workspace_id,
        session_id=session_row.id,
        app_id=session_row.app_id,
        app_context=session_row.app_context,
        schedule_occurrence_id=schedule_occurrence_id,
        origin=origin,
        origin_thread_id=origin_thread_id,
        origin_run_id=origin_run_id,
        origin_tool_call_id=origin_tool_call_id,
        subagent=subagent,
        message_history=HISTORY.dump_python(message_history or [], mode="json"),
        mcp_headers=dict(mcp_headers),
        execution=execution.model_dump(exclude_none=True) if execution is not None else None,
        labels={},
    )


async def refresh_version(session: AsyncSession, thread: ThreadRow) -> ThreadRow:
    """Inbox triggers bump the thread version in SQL; reload it before returning the thread ETag."""
    await session.flush()
    await session.refresh(thread)
    return thread


async def list_threads(
    storage: Storage,
    actor: Principal,
    workspace_id: str,
    *,
    session_id: str | None,
    label: Sequence[str],
    limit: int,
    cursor: str | None,
    text_query: str | None = None,
    occurrence_id: str | None = None,
    origins: Sequence[str] = (),
    origin_run_id: str | None = None,
    view: reads.ReadView = "detailed",
    q: str | None = None,
    event_target: bool = False,
) -> ThreadPage | ThreadSummaryPage:
    """Oldest first, so a session opens at its first thread and child threads follow their parents."""
    match = predicate(RunRow.search_vector, text_query)
    async with short_session(storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "read")
        query = (
            select(ThreadRow)
            .options(defer(ThreadRow.message_history, raiseload=True))
            .where(
                ThreadRow.workspace_id == scope.workspace_id,
                ThreadRow.purpose == "conversation",
                label_filter(ThreadRow.labels, list(label)),
            )
        )
        if view == "compact":
            query = query.options(
                load_only(
                    ThreadRow.id,
                    ThreadRow.workspace_id,
                    ThreadRow.session_id,
                    ThreadRow.created_at,
                    raiseload=True,
                )
            )
        if q and (needle := q.strip()):
            query = query.where(
                ThreadRow.id.startswith(needle, autoescape=True) if session_id else ThreadRow.id == needle
            )
        if event_target:
            query = query.where(
                ThreadRow.archived_at.is_(None),
                ThreadRow.agent_snapshot.is_(None),
                ~select(AnalysisRow.id)
                .join(RunRow, AnalysisRow.run_id == RunRow.id)
                .where(RunRow.thread_id == ThreadRow.id)
                .exists(),
            )
        if session_id is not None:
            query = query.where(ThreadRow.session_id == session_id)
        if occurrence_id is not None:
            query = query.where(
                (ThreadRow.schedule_occurrence_id == occurrence_id)
                | ThreadRow.id.in_(select(OccurrenceRow.thread_id).where(OccurrenceRow.id == occurrence_id))
            )
        if origins:
            query = query.where(ThreadRow.origin.in_(origins))
        if origin_run_id is not None:
            query = query.where(ThreadRow.origin_run_id == origin_run_id)
        if match is not None:
            query = query.where(
                ThreadRow.id.in_(select(RunRow.thread_id).where(RunRow.workspace_id == scope.workspace_id, match))
            )
        identity = [scope.workspace_id, session_id, label, text_query, occurrence_id, sorted(origins), origin_run_id]
        if view != "detailed" or q or event_target:
            identity.append({"view": view, "q": q, "event_target": event_target})
        owner = cursors.query_owner(*identity)
        rows, next_cursor = await cursors.keyset_page(
            session,
            query,
            (ThreadRow.created_at, ThreadRow.id),
            kind="threads",
            owner=owner,
            cursor=cursor,
            limit=limit,
            newest_first=False,
        )
        if view == "compact":
            items = [ThreadSummary.model_validate(row) for row in rows]
            count = reads.fit_count(items)
            if count < len(items):
                last = items[count - 1]
                next_cursor = cursors.encode("threads", owner, last.created_at.isoformat(), last.id)
            return ThreadSummaryPage(items=items[:count], next_cursor=next_cursor)
        return ThreadPage(items=[ThreadView.model_validate(row) for row in rows], next_cursor=next_cursor)


async def get(storage: Storage, actor: Principal, workspace_id: str, thread_id: str) -> ThreadDetail:
    async with short_session(storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "read")
        # One statement keeps the desired mounts and their optimistic-concurrency version consistent.
        rows = (
            await session.execute(
                select(ThreadRow, ThreadEnvironmentRow, EnvironmentRow)
                .options(defer(ThreadRow.message_history, raiseload=True))
                .outerjoin(ThreadEnvironmentRow, ThreadEnvironmentRow.thread_id == ThreadRow.id)
                .outerjoin(EnvironmentRow, EnvironmentRow.id == ThreadEnvironmentRow.environment_id)
                .where(ThreadRow.workspace_id == scope.workspace_id, ThreadRow.id == thread_id)
                .order_by(ThreadEnvironmentRow.name)
            )
        ).all()
        if not rows:
            raise not_found("thread", thread_id)
        return ThreadDetail(
            **ThreadView.model_validate(rows[0][0]).model_dump(),
            environment_mounts=[mount_view(mount, environment) for _, mount, environment in rows if mount is not None],
        )


async def navigation(
    storage: Storage,
    actor: Principal,
    workspace_id: str,
    session_id: str,
    *,
    origins: Sequence[str],
    thread_ids: Sequence[str],
    limit: int,
    cursor: str | None,
) -> ThreadNavigationPage:
    """Read one lightweight page without loading execution settings or message history."""
    owner = cursors.query_owner(workspace_id, session_id, sorted(origins), sorted(thread_ids))
    async with short_session(storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "read")
        if not await session.scalar(
            select(SessionRow.id).where(SessionRow.workspace_id == scope.workspace_id, SessionRow.id == session_id)
        ):
            raise not_found("session", session_id)
        fields = (
            ThreadRow.id,
            ThreadRow.session_id,
            ThreadRow.origin,
            ThreadRow.subagent,
            ThreadRow.origin_thread_id,
            ThreadRow.created_at,
        )
        numbered = (
            select(
                *fields,
                func.row_number()
                .over(partition_by=ThreadRow.origin, order_by=(ThreadRow.created_at, ThreadRow.id))
                .label("origin_number"),
                func.count().over(partition_by=ThreadRow.origin).label("origin_count"),
            )
            .where(
                ThreadRow.workspace_id == scope.workspace_id,
                ThreadRow.session_id == session_id,
                ThreadRow.purpose == "conversation",
            )
            .cte("navigation")
        )
        parent = numbered.alias("parent")
        parent_fields = ("id", "origin", "subagent", "origin_number", "origin_count")
        query = select(numbered, *(parent.c[name].label(f"parent_{name}") for name in parent_fields)).outerjoin(
            parent, parent.c.id == numbered.c.origin_thread_id
        )
        if origins:
            query = query.where(numbered.c.origin.in_(origins))
        if thread_ids:
            query = query.where(numbered.c.id.in_(thread_ids))
        if cursor:
            query = query.where(
                tuple_(numbered.c.created_at, numbered.c.id) > cursors.time_position(cursor, "thread-navigation", owner)
            )
        rows = (
            (await session.execute(query.order_by(numbered.c.created_at, numbered.c.id).limit(limit + 1)))
            .mappings()
            .all()
        )
    items = [
        ThreadNavigation.model_validate(
            {
                **row,
                "origin_thread": ThreadReference.model_validate({name: row[f"parent_{name}"] for name in parent_fields})
                if row["parent_id"]
                else None,
            }
        )
        for row in rows[:limit]
    ]
    return ThreadNavigationPage(
        items=items,
        next_cursor=cursors.encode("thread-navigation", owner, items[-1].created_at.isoformat(), items[-1].id)
        if len(rows) > limit
        else None,
    )


async def update(
    storage: Storage, actor: Principal, workspace_id: str, thread_id: str, body: ThreadUpdate, *, if_match: str | None
) -> ThreadView:
    """Headers apply to runs accepted afterwards; an accepted run keeps the headers frozen with it."""
    async with transaction(storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "run")
        thread = await get_thread(session, scope.workspace_id, thread_id, lock=True)
        require_match(if_match, thread.id, thread.version)
        if body.labels is not MISSING:
            thread.labels = dict(body.labels)
        if body.execution is not MISSING:
            require_open(thread)
            current = ExecutionOverride.model_validate(thread.execution or {})
            thread.execution = current.patch(body.execution).model_dump(exclude_none=True) if body.execution else None
        if body.mcp_headers is not MISSING:
            require_open(thread)
            await validate_caller_headers(session, scope.workspace_id, body.mcp_headers)
            thread.mcp_headers = dict(body.mcp_headers)
        await session.flush()
        return ThreadView.model_validate(thread)
