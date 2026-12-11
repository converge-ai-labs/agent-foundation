"""Query current model contributions and Run lifetimes without precomputed accounting.

Consumption follows first ingestion, Runs follow their first start. Aggregate those two
populations independently before joining: a Run with many requests still counts once.
"""

from datetime import timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import (
    BigInteger,
    ColumnElement,
    DateTime,
    RowMapping,
    Select,
    and_,
    case,
    func,
    or_,
    select,
    tuple_,
)
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from a13n_service.infra import cursors
from a13n_service.infra.db import Storage, short_session
from a13n_service.infra.errors import ServiceError, not_found
from a13n_service.resources.agents.tables import AgentRow
from a13n_service.resources.models.tables import ModelRow
from a13n_service.runs.tables import RunRow, SessionRow, UsageRecordRow
from a13n_service.runs.usage import model_cost
from a13n_service.tenancy.access import workspace_scope
from a13n_service.tenancy.authorize import Principal, Verb
from a13n_service.tenancy.tables import PrincipalRow
from a13n_service.usage.schemas import (
    AgentUsage,
    AgentUsagePage,
    AppModelUsageQuery,
    BreakdownQuery,
    DailyUsage,
    FilteredModelUsageQuery,
    MemberUsage,
    MemberUsagePage,
    ModelMetrics,
    ModelRequestMetrics,
    ModelUsage,
    ModelUsageGroup,
    ModelUsagePage,
    OverviewQuery,
    RunMetrics,
    RunUsage,
    RunUsagePage,
    RunUsageQuery,
    SessionUsage,
    SessionUsagePage,
    SessionUsageQuery,
    UsageFilter,
    UsageOverview,
    UsageSeries,
    UsageSummary,
    UsageWindow,
)


def _model_totals() -> Select:
    usage = UsageRecordRow.record["request_usage"]
    cost = model_cost()
    return select(
        func.count().label("requests"),
        *(
            func.coalesce(func.sum(usage[name].astext.cast(BigInteger)), 0).label(name)
            for name in ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens")
        ),
        func.sum(cost).label("cost"),
        func.count().filter(cost.is_(None)).label("unpriced_requests"),
    ).where(UsageRecordRow.record["kind"].astext == "model")


def _model_query(workspace_id: str, window: UsageWindow, *, run_labels: dict[str, str] | None = None) -> Select:
    statement = _model_totals().where(
        UsageRecordRow.workspace_id == workspace_id,
        UsageRecordRow.ingested_at >= window.start,
        UsageRecordRow.ingested_at < window.end,
    )

    if window.principal_id is not None or run_labels:
        run = select(RunRow.id).where(RunRow.id == UsageRecordRow.run_id)
        if window.principal_id is not None:
            run = run.where(RunRow.principal_id == window.principal_id)
        if run_labels:
            run = run.where(RunRow.options["labels"].contains(run_labels))
        statement = statement.where(run.correlate(UsageRecordRow).exists())
    return statement


def _run_query(workspace_id: str, window: UsageWindow) -> Select:
    statement = select(
        func.count().label("runs"),
        func.avg(func.extract("epoch", RunRow.sealed_at - RunRow.started_at)).label("average_duration_seconds"),
    ).where(
        RunRow.workspace_id == workspace_id,
        RunRow.started_at >= window.start,
        RunRow.started_at < window.end,
    )

    if window.principal_id is not None:
        statement = statement.where(RunRow.principal_id == window.principal_id)
    return statement


def _metrics(row: RowMapping) -> ModelMetrics:
    requests = row["requests"] or 0
    input_tokens = row["input_tokens"] or 0
    cached = row["cache_read_tokens"] or 0
    return ModelMetrics(
        requests=requests,
        input_tokens=input_tokens,
        output_tokens=row["output_tokens"] or 0,
        cache_read_tokens=cached,
        cache_hit_rate=cached / input_tokens if input_tokens else None,
        cost=row["cost"] if requests else Decimal(0),
        unpriced_requests=row["unpriced_requests"] or 0,
    )


def _runs(row: RowMapping) -> RunMetrics:
    return RunMetrics(runs=row["runs"] or 0, average_duration_seconds=row["average_duration_seconds"])


def _stacked_overview(workspace_id: str, query: OverviewQuery, day: ColumnElement) -> Select:
    """Rank the full window, then bound the returned daily series to five plus Others."""
    if query.group_by == "agents":
        key, name = RunRow.agent_id, AgentRow.name
        source = _model_query(workspace_id, query).join(RunRow, RunRow.id == UsageRecordRow.run_id)
        source = source.join(AgentRow, AgentRow.id == RunRow.agent_id)
    else:
        key, name = func.coalesce(ModelRow.key, ""), ModelRow.name
        source = _model_query(workspace_id, query).outerjoin(ModelRow, ModelRow.id == UsageRecordRow.model_id)
    buckets = (
        source.add_columns(day.label("day"), key.label("key"), name.label("name"))
        .group_by(day, key, name)
        .cte("daily_groups")
    )
    amount = (
        func.sum(buckets.c.cost)
        if query.metric == "cost"
        else func.sum(buckets.c.input_tokens + buckets.c.output_tokens)
    )
    ranked = (
        select(
            buckets.c.key,
            func.row_number().over(order_by=(amount.desc().nulls_last(), buckets.c.key)).label("rank"),
        )
        .group_by(buckets.c.key)
        .cte("ranked_groups")
    )
    rank = case((ranked.c.rank <= 5, ranked.c.rank), else_=6)
    series_key = case((ranked.c.rank <= 5, buckets.c.key), else_=None)
    series_name = case((ranked.c.rank <= 5, buckets.c.name), else_=None)
    # Totals, daily totals and stacks share one statement/snapshot, including unknown costs.
    return (
        select(
            buckets.c.day,
            rank.label("rank"),
            series_key.label("key"),
            series_name.label("name"),
            *(
                func.sum(buckets.c[field]).label(field)
                for field in (
                    "requests",
                    "input_tokens",
                    "output_tokens",
                    "cache_read_tokens",
                    "cost",
                    "unpriced_requests",
                )
            ),
        )
        .select_from(buckets.join(ranked, ranked.c.key == buckets.c.key))
        .group_by(
            func.grouping_sets(tuple_(), tuple_(buckets.c.day), tuple_(buckets.c.day, rank, series_key, series_name))
        )
        .order_by(rank, buckets.c.day)
    )


async def overview(storage: Storage, actor: Principal, workspace_id: str, query: OverviewQuery) -> UsageOverview:
    async with short_session(storage) as session:
        scope = await workspace_scope(
            session, actor, workspace_id, "admin" if query.principal_id is not None else "read"
        )
        # One statement computes totals and daily buckets from the same observations.
        day = func.date(func.timezone(query.timezone, UsageRecordRow.ingested_at))
        statement = _model_query(scope.workspace_id, query).add_columns(day.label("day"))
        rows = (
            (
                await session.execute(
                    _stacked_overview(scope.workspace_id, query, day)
                    if query.group_by
                    else statement.group_by(func.rollup(day))
                )
            )
            .mappings()
            .all()
        )
        runs = (await session.execute(_run_query(scope.workspace_id, query))).mappings().one()
    totals = next(row for row in rows if row["day"] is None)
    days = {row["day"]: _metrics(row) for row in rows if row["day"] is not None and row.get("rank") is None}
    series: dict[int, UsageSeries] = {}
    for row in rows:
        if row.get("rank") is not None:
            item = series.setdefault(row["rank"], UsageSeries(key=row["key"], name=row["name"], daily=[]))
            item.daily.append(DailyUsage(date=row["day"], usage=_metrics(row)))
    empty = ModelMetrics(
        requests=0,
        input_tokens=0,
        output_tokens=0,
        cache_read_tokens=0,
        cache_hit_rate=None,
        cost=Decimal(0),
        unpriced_requests=0,
    )
    zone = ZoneInfo(query.timezone)
    first = query.start.astimezone(zone).date()
    last = (query.end - timedelta(microseconds=1)).astimezone(zone).date()
    return UsageOverview(
        usage=_metrics(totals),
        runs=_runs(runs),
        series=list(series.values()),
        daily=[
            DailyUsage(date=day, usage=days.get(day, empty))
            for offset in range((last - first).days + 1)
            for day in (first + timedelta(days=offset),)
        ],
    )


async def _page(
    session: AsyncSession,
    statement: Select,
    cost: ColumnElement,
    key: ColumnElement,
    workspace_id: str,
    query: BreakdownQuery,
    kind: str,
) -> tuple[list[RowMapping], str | None]:
    """Known cost descending, identity ascending; -1 sorts unknown cost after known zero."""
    order_cost = func.coalesce(cost, -1)
    owner = cursors.query_owner(workspace_id, query.start, query.end)
    if query.principal_id is not None:
        owner = cursors.query_owner(owner, query.principal_id)
    if isinstance(query, SessionUsageQuery):
        owner = cursors.query_owner(owner, query.agent_id)
    if isinstance(query, FilteredModelUsageQuery) and query.run_labels:
        owner = cursors.query_owner(owner, sorted(query.run_labels.items()))
    if query.cursor is not None:
        position = cursors.decode(query.cursor, kind, owner)
        try:
            if len(position) != 2 or not all(isinstance(item, str) for item in position):
                raise ValueError("position")
            value = cursors.numeric_value(position[0])
            if (value < 0 and value != -1) or len(str(position[1])) > 128:
                raise ValueError("position")
        except ValueError:
            raise ServiceError("invalid_cursor", "Invalid collection cursor") from None
        statement = statement.where(or_(order_cost < value, (order_cost == value) & (key > position[1])))
    rows = (
        (
            await session.execute(
                statement.add_columns(order_cost.label("sort_cost"), key.label("sort_key"))
                .order_by(order_cost.desc(), key)
                .limit(query.limit + 1)
            )
        )
        .mappings()
        .all()
    )
    page = list(rows[: query.limit])
    next_cursor = (
        cursors.encode(kind, owner, str(page[-1]["sort_cost"]), page[-1]["sort_key"])
        if len(rows) > query.limit
        else None
    )
    return page, next_cursor


def _group_totals(workspace_id: str, query: BreakdownQuery, identity: InstrumentedAttribute[str]) -> Select:
    consumption = _model_query(workspace_id, query).join(RunRow, RunRow.id == UsageRecordRow.run_id)
    started = _run_query(workspace_id, query)
    if isinstance(query, SessionUsageQuery):
        consumption = consumption.where(RunRow.agent_id == query.agent_id)
        started = started.where(RunRow.agent_id == query.agent_id)
    usage = consumption.add_columns(identity.label("identity_id")).group_by(identity).subquery()
    runs = started.add_columns(identity.label("identity_id")).group_by(identity).subquery()
    # Preserve Run-only identities and late consumption from Runs outside the window.
    key = func.coalesce(usage.c.identity_id, runs.c.identity_id)
    cost = case((func.coalesce(usage.c.requests, 0) == 0, 0), else_=usage.c.cost)
    return select(
        key.label("identity_id"),
        usage.c.requests,
        usage.c.input_tokens,
        usage.c.output_tokens,
        usage.c.cache_read_tokens,
        cost.label("cost"),
        usage.c.unpriced_requests,
        runs.c.runs,
        runs.c.average_duration_seconds,
    ).select_from(usage.join(runs, usage.c.identity_id == runs.c.identity_id, full=True))


async def agents(storage: Storage, actor: Principal, workspace_id: str, query: BreakdownQuery) -> AgentUsagePage:
    async with short_session(storage) as session:
        scope = await workspace_scope(
            session, actor, workspace_id, "admin" if query.principal_id is not None else "read"
        )
        totals = _group_totals(scope.workspace_id, query, RunRow.agent_id).subquery()
        statement = select(totals, AgentRow.id.label("agent_id"), AgentRow.name).join(
            AgentRow, AgentRow.id == totals.c.identity_id
        )
        rows, cursor = await _page(
            session, statement, totals.c.cost, totals.c.identity_id, scope.workspace_id, query, "usage-agents"
        )
    return AgentUsagePage(
        items=[
            AgentUsage(agent_id=row["agent_id"], name=row["name"], usage=_metrics(row), runs=_runs(row)) for row in rows
        ],
        next_cursor=cursor,
    )


async def members(storage: Storage, actor: Principal, workspace_id: str, query: BreakdownQuery) -> MemberUsagePage:
    async with short_session(storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "admin")
        totals = _group_totals(scope.workspace_id, query, RunRow.principal_id).subquery()
        # Join only identities with facts in this workspace, never the global principal directory.
        statement = select(totals, PrincipalRow.name, PrincipalRow.kind, PrincipalRow.status).join(
            PrincipalRow, PrincipalRow.id == totals.c.identity_id
        )
        rows, cursor = await _page(
            session, statement, totals.c.cost, totals.c.identity_id, scope.workspace_id, query, "usage-members"
        )
    return MemberUsagePage(
        items=[
            MemberUsage(
                principal_id=row["identity_id"],
                name=row["name"],
                kind=row["kind"],
                status=row["status"],
                usage=_metrics(row),
                runs=_runs(row),
            )
            for row in rows
        ],
        next_cursor=cursor,
    )


async def sessions(storage: Storage, actor: Principal, workspace_id: str, query: SessionUsageQuery) -> SessionUsagePage:
    async with short_session(storage) as session:
        scope = await workspace_scope(
            session, actor, workspace_id, "admin" if query.principal_id is not None else "read"
        )
        totals = _group_totals(scope.workspace_id, query, RunRow.session_id).subquery()
        statement = select(totals, SessionRow.title).join(SessionRow, SessionRow.id == totals.c.identity_id)
        rows, cursor = await _page(
            session, statement, totals.c.cost, totals.c.identity_id, scope.workspace_id, query, "usage-sessions"
        )
    return SessionUsagePage(
        items=[
            SessionUsage(session_id=row["identity_id"], title=row["title"], usage=_metrics(row), runs=_runs(row))
            for row in rows
        ],
        next_cursor=cursor,
    )


async def models(storage: Storage, actor: Principal, workspace_id: str, query: BreakdownQuery) -> ModelUsagePage:
    verb = "admin" if query.principal_id is not None else "read"
    return await _models(storage, actor, workspace_id, query, verb)


async def filtered_models(
    storage: Storage, actor: Principal, workspace_id: str, query: FilteredModelUsageQuery
) -> ModelUsagePage:
    """Query model consumption with exact acceptance-time Run label filters."""
    return await models(storage, actor, workspace_id, query)


async def app_models(
    storage: Storage, actor: Principal, workspace_id: str, query: AppModelUsageQuery
) -> ModelUsagePage:
    """Read usage for an App resource after the App authorizes access to it.

    Resolve the required execution principal from the resource's stored binding;
    never forward a request-supplied principal. Service checks Workspace read access.
    """
    return await _models(storage, actor, workspace_id, query, "read")


async def _models(
    storage: Storage,
    actor: Principal,
    workspace_id: str,
    query: BreakdownQuery,
    verb: Verb,
) -> ModelUsagePage:
    run_labels = query.run_labels if isinstance(query, FilteredModelUsageQuery) else None
    async with short_session(storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, verb)
        usage = (
            _model_query(scope.workspace_id, query, run_labels=run_labels)
            .add_columns(UsageRecordRow.model_id)
            .group_by(UsageRecordRow.model_id)
            .subquery()
        )
        statement = select(usage, ModelRow.key.label("model"), ModelRow.name).outerjoin(
            ModelRow, ModelRow.id == usage.c.model_id
        )
        rows, cursor = await _page(
            session, statement, usage.c.cost, func.coalesce(ModelRow.key, ""), scope.workspace_id, query, "usage-models"
        )
    return ModelUsagePage(
        items=[ModelUsageGroup(model=row["model"], name=row["name"], usage=_metrics(row)) for row in rows],
        next_cursor=cursor,
    )


def _timing_metrics() -> dict[str, ColumnElement]:
    """One timing policy for a single contribution and weighted model aggregates."""
    record = UsageRecordRow.record
    started, first_chunk, ended = (
        record[name].astext.cast(DateTime(timezone=True))
        for name in ("request_started_at", "first_chunk_at", "request_ended_at")
    )
    completed = record["outcome"].astext == "completed"
    streamed = and_(completed, first_chunk < ended)
    timed = and_(completed, started < ended)
    elapsed = func.sum(func.extract("epoch", ended - started)).filter(timed)
    return {
        "time_to_first_chunk_seconds": func.avg(func.extract("epoch", first_chunk - started)).filter(streamed),
        "request_duration_seconds": elapsed,
        "output_tokens_per_second": (
            func.sum(record["request_usage"]["output_tokens"].astext.cast(BigInteger)).filter(timed) / elapsed
        ),
    }


async def request_metrics(storage: Storage, actor: Principal, workspace_id: str, record_id: str) -> ModelRequestMetrics:
    async with short_session(storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "read")
        row = (
            (
                await session.execute(
                    select(*(value.label(name) for name, value in _timing_metrics().items()))
                    .where(
                        UsageRecordRow.workspace_id == scope.workspace_id,
                        UsageRecordRow.id == record_id,
                        UsageRecordRow.record["kind"].astext == "model",
                    )
                    .group_by(UsageRecordRow.id)
                )
            )
            .mappings()
            .one_or_none()
        )
    if row is None:
        raise not_found("usage_record", record_id)
    return ModelRequestMetrics.model_validate(row)


def _scoped_usage(workspace_id: str, where: UsageFilter) -> Select:
    timing = _timing_metrics()
    query = (
        _model_totals()
        .add_columns(
            timing["time_to_first_chunk_seconds"].label("average_time_to_first_chunk_seconds"),
            timing["output_tokens_per_second"].label("output_tokens_per_second"),
            ModelRow.key.label("model"),
        )
        .join(RunRow, RunRow.id == UsageRecordRow.run_id)
        .outerjoin(ModelRow, ModelRow.id == UsageRecordRow.model_id)
        .where(UsageRecordRow.workspace_id == workspace_id)
    )
    for column, value in (
        (RunRow.id, where.run_id),
        (RunRow.thread_id, where.thread_id),
        (RunRow.session_id, where.session_id),
    ):
        if value is not None:
            query = query.where(column == value)
    if where.ingested_after is not None:
        query = query.where(UsageRecordRow.ingested_at >= where.ingested_after)
    if where.ingested_before is not None:
        query = query.where(UsageRecordRow.ingested_at < where.ingested_before)
    return query


def _run_numbers(workspace_id: str, where: UsageFilter) -> Select:
    # Number complete Threads before filtering usage or selecting a page.
    query = select(
        RunRow.id,
        func.row_number().over(partition_by=RunRow.thread_id, order_by=(RunRow.created_at, RunRow.id)).label("number"),
    ).where(RunRow.workspace_id == workspace_id)
    for column, value in ((RunRow.thread_id, where.thread_id), (RunRow.session_id, where.session_id)):
        if value is not None:
            query = query.where(column == value)
    if where.run_id is not None:
        query = query.where(
            RunRow.thread_id.in_(
                select(RunRow.thread_id).where(RunRow.workspace_id == workspace_id, RunRow.id == where.run_id)
            )
        )
    return query


def _run_usage_rows(rows: list[RowMapping]) -> list[RunUsage]:
    runs: dict[tuple[str, str, int], list[ModelUsage]] = {}
    for row in rows:
        runs.setdefault((row["run_id"], row["thread_id"], row["run_number"]), []).append(ModelUsage.model_validate(row))
    return [
        RunUsage(run_id=run, thread_id=thread, run_number=number, models=models)
        for (run, thread, number), models in runs.items()
    ]


async def summarize(storage: Storage, actor: Principal, workspace_id: str, where: UsageFilter) -> UsageSummary:
    """Current per-model totals, independent of the paginated Run breakdown."""
    async with short_session(storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "read")
        query = _scoped_usage(scope.workspace_id, where).group_by(ModelRow.key).order_by(ModelRow.key)
        rows = (await session.execute(query)).mappings().all()
    return UsageSummary(models=[ModelUsage.model_validate(row) for row in rows])


async def run_usage(storage: Storage, actor: Principal, workspace_id: str, where: RunUsageQuery) -> RunUsagePage:
    """Page whole Runs before aggregating their models, in one database snapshot."""
    owner = cursors.query_owner(workspace_id, where.model_dump(exclude={"limit", "cursor"}))
    async with short_session(storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "read")
        query = _scoped_usage(scope.workspace_id, where)
        page = query.with_only_columns(
            RunRow.created_at, RunRow.id, RunRow.thread_id, maintain_column_froms=True
        ).group_by(RunRow.created_at, RunRow.id, RunRow.thread_id)
        if where.cursor is not None:
            page = page.where(
                tuple_(RunRow.created_at, RunRow.id) > cursors.time_position(where.cursor, "run-usage", owner)
            )
        selected = page.order_by(RunRow.created_at, RunRow.id).limit(where.limit + 1).cte("usage_page")
        numbers = (
            _run_numbers(scope.workspace_id, where)
            .where(RunRow.thread_id.in_(select(selected.c.thread_id)))
            .cte("run_numbers")
        )
        query = (
            query.join(selected, selected.c.id == RunRow.id)
            .join(numbers, numbers.c.id == RunRow.id)
            .add_columns(
                RunRow.created_at,
                RunRow.id.label("run_id"),
                RunRow.thread_id,
                numbers.c.number.label("run_number"),
            )
            .group_by(RunRow.created_at, RunRow.id, RunRow.thread_id, numbers.c.number, ModelRow.key)
            .order_by(RunRow.created_at, RunRow.id, ModelRow.key)
        )
        rows = (await session.execute(query)).mappings().all()
    runs = _run_usage_rows(list(rows))
    items = runs[: where.limit]
    times = {row["run_id"]: row["created_at"] for row in rows}
    return RunUsagePage(
        items=items,
        next_cursor=cursors.encode("run-usage", owner, times[items[-1].run_id].isoformat(), items[-1].run_id)
        if len(runs) > where.limit
        else None,
    )
