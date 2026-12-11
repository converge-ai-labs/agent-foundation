"""Run discovery: narrow PostgreSQL reads with bounded, bidirectional history pages."""

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Literal

from sqlalchemy import ColumnElement, Select, case, func, literal, select, true, tuple_
from sqlalchemy.dialects.postgresql import aggregate_order_by
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, load_only

from a13n_service.infra import cursors, reads
from a13n_service.infra.db import Storage, short_session
from a13n_service.infra.errors import ServiceError, invalid, not_found
from a13n_service.resources.agents.tables import AgentRow
from a13n_service.runs import MAX_READ_WINDOW
from a13n_service.runs.previews import input_text
from a13n_service.runs.schemas import (
    RunInputPreview,
    RunListItem,
    RunPage,
    RunQuery,
    RunSample,
    RunSummary,
    RunSummaryGroup,
    RunSummaryQuery,
    ThreadRunItem,
    ThreadRunPage,
)
from a13n_service.runs.search import predicate
from a13n_service.runs.tables import InboxEntryRow, RunRow, ThreadRow
from a13n_service.runs.usage import run_metrics
from a13n_service.tenancy.access import workspace_scope
from a13n_service.tenancy.authorize import Principal

FIELDS = tuple(name for name in RunListItem.model_fields if name != "input_preview")


def query() -> Select[tuple[RunRow]]:
    """Fail closed if a list accidentally accesses full payloads, settings or checkpoints."""
    return select(RunRow).options(load_only(*(getattr(RunRow, name) for name in FIELDS), raiseload=True))


async def views(session: AsyncSession, rows: Sequence[RunRow]) -> list[RunListItem]:
    if not rows:
        return []
    previews = dict(
        (
            await session.execute(
                select(RunRow.id, input_text(201))
                .outerjoin(InboxEntryRow, InboxEntryRow.id == RunRow.source_entry_id)
                .where(RunRow.id.in_([row.id for row in rows]))
            )
        )
        .tuples()
        .all()
    )
    return [
        RunListItem(
            **{name: getattr(row, name) for name in FIELDS},
            input_preview=RunInputPreview(
                text=(previews[row.id] or "")[:200], truncated=len(previews[row.id] or "") > 200
            ),
        )
        for row in rows
    ]


async def list_runs(storage: Storage, actor: Principal, workspace_id: str, filters: RunQuery) -> RunPage:
    match = predicate(RunRow.search_vector, filters.text_query)
    sealed = filters.sealed_after is not None or filters.sealed_before is not None
    time = RunRow.sealed_at if sealed else RunRow.created_at
    excluded = {"limit", "cursor"} | {
        name for name in ("sealed_after", "sealed_before", "agent_revision_id") if getattr(filters, name) is None
    }
    async with short_session(storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "read")
        statement = query().where(RunRow.workspace_id == scope.workspace_id)
        for name in ("agent_id", "agent_revision_id", "session_id", "thread_id", "principal_id", "status"):
            if (value := getattr(filters, name)) is not None:
                statement = statement.where(getattr(RunRow, name) == value)
        if filters.created_after is not None:
            statement = statement.where(RunRow.created_at >= filters.created_after)
        if filters.created_before is not None:
            statement = statement.where(RunRow.created_at < filters.created_before)
        if filters.sealed_after is not None:
            statement = statement.where(RunRow.sealed_at >= filters.sealed_after)
        if filters.sealed_before is not None:
            statement = statement.where(RunRow.sealed_at < filters.sealed_before)
        owner = cursors.query_owner(scope.workspace_id, filters.model_dump(mode="json", exclude=excluded))
        if match is not None:
            statement = statement.where(match)
        rows, following = await cursors.keyset_page(
            session,
            statement,
            (time, RunRow.id),
            kind="runs",
            owner=owner,
            cursor=filters.cursor,
            limit=filters.limit,
            newest_first=True,
        )
        values = await views(session, rows)
        count = reads.fit_count(values)
        if count < len(rows):
            last = rows[count - 1]
            stamp = last.sealed_at if sealed else last.created_at
            assert stamp is not None
            following = cursors.encode("runs", owner, stamp.isoformat(), last.id)
        return RunPage(items=values[:count], next_cursor=following)


def investigable_runs(workspace_id: str, agent_id: str | None) -> tuple[ColumnElement[bool], ...]:
    conditions = (
        RunRow.workspace_id == workspace_id,
        RunRow.started_at.is_not(None),
        RunRow.sealed_at.is_not(None),
        RunRow.status.in_(("completed", "failed", "cancelled")),
        AgentRow.preset_kind.is_distinct_from("finding"),
    )
    return (*conditions, RunRow.agent_id == agent_id) if agent_id is not None else conditions


async def summarize_runs(storage: Storage, actor: Principal, workspace_id: str, filters: RunSummaryQuery) -> RunSummary:
    """One bounded PostgreSQL response: counts over all matches and up to 12 representative groups."""
    cap = 12
    async with short_session(storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "read")
        before = filters.sealed_before or datetime.now(UTC)
        if not timedelta(0) < before - filters.sealed_after <= MAX_READ_WINDOW:
            raise invalid("sealed_after", "the window must end after it starts and span at most 31 days")
        priority = case(
            (RunRow.status == "failed", 0),
            ((RunRow.status == "completed") & (RunRow.attempts > 1), 1),
            (RunRow.status == "completed", 2),
            else_=3,
        )
        query = (
            select(
                RunRow.id,
                RunRow.agent_id,
                AgentRow.name.label("agent_name"),
                RunRow.agent_revision_id,
                RunRow.status,
                RunRow.attempts,
                priority.label("priority"),
                func.row_number()
                .over(
                    partition_by=(RunRow.agent_id, RunRow.agent_revision_id, priority),
                    order_by=(RunRow.sealed_at.desc(), RunRow.id.desc()),
                )
                .label("sample_rank"),
            )
            .join(AgentRow, AgentRow.id == RunRow.agent_id)
            .where(
                *investigable_runs(scope.workspace_id, filters.agent_id),
                RunRow.sealed_at > filters.sealed_after,
                RunRow.sealed_at <= before,
            )
        )
        if filters.agent_revision_id is not None:
            query = query.where(RunRow.agent_revision_id == filters.agent_revision_id)
        if filters.session_ids:
            query = query.where(RunRow.session_id.in_(filters.session_ids))
        runs = query.subquery()
        sample_kind = case({0: "failed", 1: "recovered", 2: "completed", 3: "cancelled"}, value=runs.c.priority)
        groups = (
            select(
                runs.c.agent_id,
                runs.c.agent_name,
                runs.c.agent_revision_id,
                func.count().label("total"),
                func.count().filter(runs.c.status == "completed").label("completed"),
                func.count().filter(runs.c.status == "failed").label("failed"),
                func.count().filter(runs.c.status == "cancelled").label("cancelled"),
                func.count().filter(runs.c.attempts > 1).label("retried"),
                func.jsonb_agg(
                    aggregate_order_by(
                        func.jsonb_build_object("run_id", runs.c.id, "kind", sample_kind), runs.c.priority
                    )
                )
                .filter(runs.c.sample_rank == 1)
                .label("samples"),
            )
            .group_by(runs.c.agent_id, runs.c.agent_name, runs.c.agent_revision_id)
            .subquery()
        )
        counts = ("total", "completed", "failed", "cancelled", "retried")
        rows = (
            (
                await session.execute(
                    select(
                        groups,
                        func.count().over().label("group_count"),
                        *(func.sum(groups.c[name]).over().label(f"window_{name}") for name in counts),
                    )
                    .order_by(
                        groups.c.failed.desc(),
                        groups.c.retried.desc(),
                        groups.c.total.desc(),
                        groups.c.agent_id,
                        groups.c.agent_revision_id.asc().nulls_last(),
                    )
                    .limit(cap)
                )
            )
            .mappings()
            .all()
        )
        totals = {name: int(rows[0][f"window_{name}"]) for name in counts} if rows else {}
        return RunSummary(
            **totals,
            omitted_groups=max(0, rows[0].group_count - cap) if rows else 0,
            groups=[
                RunSummaryGroup(
                    agent_id=row.agent_id,
                    agent_name=row.agent_name,
                    agent_revision_id=row.agent_revision_id,
                    samples=[RunSample.model_validate(sample) for sample in row.samples[:3]],
                    **{name: row[name] for name in counts},
                )
                for row in rows
            ],
        )


async def list_thread_runs(
    storage: Storage,
    actor: Principal,
    workspace_id: str,
    thread_id: str,
    *,
    limit: int,
    cursor: str | None,
    anchor: str | None = None,
    sort: Literal["cost", "calls", "duration"] | None = None,
    direction: Literal["asc", "desc"] = "desc",
) -> ThreadRunPage:
    """Start at the newest run or an anchor; page in either direction without loading intervening runs."""
    if cursor is not None and anchor is not None:
        raise invalid("anchor", "anchor and cursor exclude each other")
    async with short_session(storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "read")
        if (
            await session.scalar(
                select(ThreadRow.id).where(ThreadRow.workspace_id == scope.workspace_id, ThreadRow.id == thread_id)
            )
            is None
        ):
            raise not_found("thread", thread_id)
        scoped = (RunRow.workspace_id == scope.workspace_id, RunRow.thread_id == thread_id)
        if sort is not None:
            if anchor is not None:
                raise invalid("anchor", "metric sorting starts at its first ranked page")
            return await _ranked_page(session, scope.workspace_id, thread_id, sort, direction, cursor, limit)
        owner = cursors.query_owner(scope.workspace_id, thread_id)
        statement = query().where(*scoped)
        order = tuple_(RunRow.created_at, RunRow.id)
        newer = False
        if cursor is not None:
            position = cursors.decode(cursor, "thread_runs", owner)
            try:
                cursor_direction, timestamp, key = position
                if (
                    cursor_direction not in ("older", "newer")
                    or not isinstance(timestamp, str)
                    or not isinstance(key, str)
                    or len(key) > 72
                ):
                    raise ValueError("position")
                time = datetime.fromisoformat(timestamp)
                if time.tzinfo is None:
                    raise ValueError("timestamp")
            except (TypeError, ValueError):
                raise ServiceError("invalid_cursor", "Invalid collection cursor") from None
            newer = cursor_direction == "newer"
            boundary = tuple_(literal(time), literal(key))
            statement = statement.where(order > boundary if newer else order < boundary)
        elif anchor is not None:
            target = (
                await session.execute(select(RunRow.created_at, RunRow.id).where(*scoped, RunRow.id == anchor))
            ).one_or_none()
            if target is None:
                raise not_found("run", anchor)
            statement = statement.where(order <= tuple_(*map(literal, target)))
        ordered = (RunRow.created_at, RunRow.id) if newer else (RunRow.created_at.desc(), RunRow.id.desc())
        # Select the bounded metadata window and its counts in one PostgreSQL snapshot.
        # The aggregate scans this thread's index once; it never hydrates other Run payloads.
        page = (
            statement.with_only_columns(*(getattr(RunRow, name) for name in FIELDS))
            .order_by(*ordered)
            .limit(limit)
            .cte("run_page")
        )
        page_order = (page.c.created_at, page.c.id)
        if not newer:
            page_order = tuple(column.desc() for column in page_order)
        first = select(page.c.created_at, page.c.id).order_by(*page_order).limit(1).scalar_subquery()
        counts = (
            select(func.count().label("total"), func.count().filter(order <= first).label("number"))
            .select_from(RunRow)
            .where(*scoped)
            .cte("run_counts")
        )
        run = aliased(RunRow, page)
        result = (
            await session.execute(
                select(run, counts.c.total, counts.c.number)
                .select_from(counts.outerjoin(page, true()))
                .options(load_only(*(getattr(run, name) for name in FIELDS), raiseload=True))
                .order_by(*page_order)
            )
        ).all()
        total, number = result[0][1:]
        rows = [row[0] for row in result if row[0] is not None]
        numbers = [number + index if newer else number - index for index in range(len(rows))]
        values = await _thread_views(session, rows, numbers)
        count = reads.fit_count(values)
        rows, values = rows[:count], values[:count]
        if newer:
            rows.reverse()
            values.reverse()
            number += len(rows) - 1 if rows else 0

        def cursor_at(direction: str, row: RunRow) -> str:
            return cursors.encode("thread_runs", owner, direction, row.created_at.isoformat(), row.id)

        return ThreadRunPage(
            items=values,
            total=total,
            previous_cursor=cursor_at("newer", rows[0]) if rows and number < total else None,
            next_cursor=cursor_at("older", rows[-1]) if rows and number > len(rows) else None,
        )


async def _thread_views(session: AsyncSession, rows: Sequence[RunRow], numbers: list[int]) -> list[ThreadRunItem]:
    if not rows:
        return []
    metrics = {
        row.run_id: row
        for row in (
            await session.execute(run_metrics(rows[0].workspace_id).where(RunRow.id.in_([run.id for run in rows])))
        ).mappings()
    }
    return [
        ThreadRunItem(
            **view.model_dump(),
            number=number,
            cost=metrics[view.id].cost if view.id in metrics else None,
            model_calls=metrics[view.id].model_calls if view.id in metrics else 0,
            unpriced_requests=metrics[view.id].unpriced_requests if view.id in metrics else 0,
        )
        for view, number in zip(await views(session, rows), numbers, strict=True)
    ]


async def _ranked_page(
    session: AsyncSession,
    workspace_id: str,
    thread_id: str,
    sort: Literal["cost", "calls", "duration"],
    direction: Literal["asc", "desc"],
    cursor: str | None,
    limit: int,
) -> ThreadRunPage:
    """Rank the Thread in SQL, then hydrate only one metadata page; unknown values always come last."""
    scoped = (RunRow.workspace_id == workspace_id, RunRow.thread_id == thread_id)
    numbered = (
        select(
            RunRow.id,
            func.row_number().over(order_by=(RunRow.created_at, RunRow.id)).label("number"),
            func.count().over().label("total"),
        )
        .where(*scoped)
        .cte("numbered_runs")
    )
    statement = query().join(numbered, numbered.c.id == RunRow.id)
    if sort == "duration":
        metric = case(
            (
                (RunRow.status != "waiting") & RunRow.sealed_at.is_not(None),
                func.extract("epoch", RunRow.sealed_at - RunRow.started_at),
            )
        )
    else:
        metrics = run_metrics(workspace_id).where(RunRow.thread_id == thread_id).subquery()
        statement = statement.outerjoin(metrics, metrics.c.run_id == RunRow.id)
        metric = metrics.c.cost if sort == "cost" else func.coalesce(metrics.c.model_calls, 0)
    owner = cursors.query_owner(workspace_id, {"thread_id": thread_id, "sort": sort, "direction": direction})
    descending = direction == "desc"
    chronology = tuple_(RunRow.created_at, RunRow.id)
    if cursor:
        position = cursors.decode(cursor, "thread_run_ranking", owner)
        try:
            if (
                len(position) != 3
                or not isinstance(position[1], str)
                or not isinstance(position[2], str)
                or len(position[2]) > 72
            ):
                raise ValueError("position")
            time = datetime.fromisoformat(position[1])
            if time.tzinfo is None:
                raise ValueError("timestamp")
        except ValueError:
            raise ServiceError("invalid_cursor", "Invalid collection cursor") from None
        value = None if position[0] is None else cursors.numeric_value(position[0])
        after = chronology > tuple_(literal(time), literal(position[2]))
        statement = statement.where(cursors.metric_after(metric, value, after, descending=descending))
    result = (
        await session.execute(
            statement.add_columns(metric, numbered.c.number, numbered.c.total)
            .order_by((metric.desc() if descending else metric.asc()).nulls_last(), RunRow.created_at, RunRow.id)
            .limit(limit + 1)
        )
    ).all()
    page = result[:limit]
    values = await _thread_views(session, [row[0] for row in page], [row[2] for row in page])
    count = reads.fit_count(values)
    following = None
    if count and (len(result) > limit or count < len(page)):
        row, value, _, _ = page[count - 1]
        following = cursors.encode(
            "thread_run_ranking", owner, None if value is None else str(value), row.created_at.isoformat(), row.id
        )
    total = result[0][3] if result else await session.scalar(select(func.count()).select_from(RunRow).where(*scoped))
    return ThreadRunPage(
        items=values[:count],
        total=total or 0,
        next_cursor=following,
        previous_cursor=None,
    )


async def lineage(
    storage: Storage,
    actor: Principal,
    workspace_id: str,
    run_id: str,
    *,
    cursor: str | None,
    limit: int = 50,
) -> RunPage:
    """A bounded recursive read of the run and its ancestors, including fork origins."""
    async with short_session(storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "read")
        start = cursors.id_position(cursor, "lineage", run_id) or run_id
        chain = (
            select(RunRow.id, RunRow.parent_run_id, literal(1).label("depth"))
            .where(
                RunRow.workspace_id == scope.workspace_id,
                RunRow.id == start,
            )
            .cte("lineage", recursive=True)
        )
        chain = chain.union_all(
            select(RunRow.id, RunRow.parent_run_id, chain.c.depth + 1)
            .join(
                chain,
                RunRow.id == chain.c.parent_run_id,
            )
            .where(RunRow.workspace_id == scope.workspace_id, chain.c.depth < limit)
        )
        rows = (await session.scalars(query().join(chain, RunRow.id == chain.c.id).order_by(chain.c.depth))).all()
        if not rows:
            raise not_found("run", start)
        values = await views(session, rows)
        count = reads.fit_count(values)
        older = rows[count - 1].parent_run_id
        return RunPage(items=values[:count], next_cursor=cursors.encode("lineage", run_id, older) if older else None)
