"""Workspace-admin writes, coordinated with the budget usage projection in PostgreSQL."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from decimal import Decimal
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic.experimental.missing_sentinel import MISSING
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from a13n_service.infra.db import Storage, assign, now
from a13n_service.infra.errors import conflict, disabled, invalid, not_found
from a13n_service.infra.http import require_match
from a13n_service.infra.ids import new_object_id
from a13n_service.resources.agents.tables import AgentRow
from a13n_service.resources.budgets.schemas import BudgetCreate, BudgetUpdate
from a13n_service.resources.budgets.tables import BudgetRow
from a13n_service.resources.rows import audit_row, record_update
from a13n_service.tenancy.access import Access, administering_workspace
from a13n_service.tenancy.authorize import Principal, WorkspaceScope
from a13n_service.tenancy.tables import PrincipalRow

_SCHEDULE = ("period", "timezone", "reset_day", "reset_hour")
_DUPLICATE = {
    "uq_budgets_workspace_period_metric",
    "uq_budgets_agent_period_metric",
    "uq_budgets_account_period_metric",
}


@asynccontextmanager
async def administering(
    storage: Storage,
    access: Access,
    actor: Principal,
    workspace_id: str,
    action: Literal["create", "update", "delete", "reset"],
) -> AsyncGenerator[tuple[AsyncSession, WorkspaceScope]]:
    try:
        async with administering_workspace(storage, access, actor, workspace_id, action=f"budget.{action}") as ctx:
            yield ctx
    except IntegrityError as exc:
        if getattr(getattr(exc.orig, "diag", None), "constraint_name", None) in _DUPLICATE:
            raise conflict("workspace", workspace_id, "duplicate_budget") from None
        raise


async def _validate_timezone(session: AsyncSession, timezone: str) -> None:
    try:
        ZoneInfo(timezone)
        await session.execute(text("SELECT clock_timestamp() AT TIME ZONE :tz"), {"tz": timezone})
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise invalid("timezone", "expected an IANA time zone") from exc
    except DBAPIError as exc:
        if getattr(exc.orig, "sqlstate", None) != "22023":
            raise
        raise invalid("timezone", "time zone is unavailable in PostgreSQL") from exc


def _reset_day(period: str, day: int | MISSING | None) -> int | None:
    if day is MISSING:
        return 1 if period == "month" else None
    if (period == "month") != (day is not None):
        raise invalid("reset_day", "monthly budgets need a reset day; daily budgets have none")
    return day


def _validate_limit(metric: str, value: Decimal) -> None:
    if metric == "tokens" and value != value.to_integral_value():
        raise invalid("limit_amount", "token limits must be whole numbers")


async def _validate_target(session: AsyncSession, workspace_id: str, body: BudgetCreate) -> None:
    if (body.scope == "agent") != (body.agent_id is not None):
        raise invalid("agent_id", "required exactly when scope is agent")
    if (body.scope == "service_account") != (body.principal_id is not None):
        raise invalid("principal_id", "required exactly when scope is service_account")
    if body.agent_id is not None:
        agent = await session.scalar(
            select(AgentRow).filter_by(id=body.agent_id, workspace_id=workspace_id).with_for_update(read=True)
        )
        if agent is None:
            raise not_found("agent", body.agent_id)
        if agent.archived_at is not None:
            raise conflict("agent", body.agent_id, "archived")
    if body.principal_id is not None:
        account = await session.scalar(
            select(PrincipalRow)
            .filter_by(id=body.principal_id, home_workspace_id=workspace_id)
            .with_for_update(read=True)
        )
        if account is None:
            raise not_found("service_account", body.principal_id)
        if account.status != "active":
            raise disabled("service_account", account.id)


async def _projection_lock(session: AsyncSession, workspace_id: str) -> None:
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtext('a13n.budgets'), hashtext(:ws))"), {"ws": workspace_id}
    )


async def _locked_budget(session: AsyncSession, workspace_id: str, budget_id: str, if_match: str | None) -> BudgetRow:
    row = await session.scalar(
        select(BudgetRow).filter_by(id=budget_id, workspace_id=workspace_id).with_for_update(key_share=True)
    )
    if row is None:
        raise not_found("budget", budget_id)
    require_match(if_match, row.id, row.version)
    return row


async def _seed(session: AsyncSession, budget: BudgetRow) -> None:
    await session.flush()
    await session.execute(text("SELECT seed_budget_usage(:id, clock_timestamp())"), {"id": budget.id})


async def create(session: AsyncSession, scope: WorkspaceScope, actor: Principal, body: BudgetCreate) -> BudgetRow:
    await _validate_timezone(session, body.timezone)
    await _validate_target(session, scope.workspace_id, body)
    _validate_limit(body.metric, body.limit_amount)
    reset_day = _reset_day(body.period, body.reset_day)
    await _projection_lock(session, scope.workspace_id)
    row = BudgetRow(
        **body.model_dump(exclude={"reset_day"}),
        reset_day=reset_day,
        id=new_object_id("bgt"),
        organization_id=scope.organization_id,
        workspace_id=scope.workspace_id,
        created_by_id=actor.id,
        updated_by_id=actor.id,
    )
    session.add(row)
    audit_row(session, actor, row, "create")
    await _seed(session, row)
    return row


# A generation change covers still-crossed thresholds already recorded in the old generation. A new or
# newly crossed warning has no old marker and is eligible for ordinary delivery.
_ACTIVE_ALERTS = text("""
SELECT bounds.period_start, coalesce(sum(u.unpriced_requests), 0) AS unpriced,
       CASE b.metric WHEN 'usd' THEN coalesce(sum(u.known_cost_usd), 0)
       ELSE coalesce(sum(u.total_tokens), 0) END AS spent,
       ARRAY(SELECT a.kind FROM budget_alerts a WHERE a.budget_id = b.id AND a.period_start = bounds.period_start
         AND a.reset_seq = b.reset_seq AND a.rearmed_seq = b.rearmed_seq) AS covered
FROM budgets b
CROSS JOIN LATERAL budget_period_bounds(clock_timestamp(), b.period, b.timezone, b.reset_day, b.reset_hour) bounds
LEFT JOIN budget_usage u ON u.budget_id = b.id AND u.period_start = bounds.period_start AND u.reset_seq = b.reset_seq
WHERE b.id = :id
GROUP BY b.id, bounds.period_start
""")
_COVER_ALERT = text("""
INSERT INTO budget_alerts (id, organization_id, workspace_id, budget_id, period_start, reset_seq, rearmed_seq,
    kind, threshold_percent, limit_amount, observed_amount, unpriced_requests)
VALUES (:id, :org, :ws, :budget, :start, :reset, :rearmed, :kind, :percent, :limit, :spent, :unpriced)
ON CONFLICT ON CONSTRAINT uq_budget_alerts_cycle_kind DO NOTHING
""")


async def _rearm(session: AsyncSession, row: BudgetRow) -> None:
    active = (await session.execute(_ACTIVE_ALERTS, {"id": row.id})).one()
    percents = {"warning": row.warning_percent, "exceeded": 100}
    rearmed = False
    still_crossed: list[tuple[str, int]] = []
    for kind in active.covered:
        percent = percents[kind]
        if percent is not None and active.spent >= row.limit_amount * percent / 100:
            still_crossed.append((kind, percent))
        else:
            rearmed = True
    if not rearmed:
        return
    row.rearmed_seq += 1
    for kind, percent in still_crossed:
        await session.execute(
            _COVER_ALERT,
            {
                "id": new_object_id("bal"),
                "org": row.organization_id,
                "ws": row.workspace_id,
                "budget": row.id,
                "start": active.period_start,
                "reset": row.reset_seq,
                "rearmed": row.rearmed_seq,
                "kind": kind,
                "percent": percent,
                "limit": row.limit_amount,
                "spent": active.spent,
                "unpriced": int(active.unpriced),
            },
        )


async def update(
    session: AsyncSession,
    scope: WorkspaceScope,
    actor: Principal,
    budget_id: str,
    body: BudgetUpdate,
    if_match: str | None,
) -> BudgetRow:
    changes = body.model_dump()
    if any(k in changes for k in _SCHEDULE):
        # Lock before the budget row; an ingest holding the shared lock may be inserting a child row.
        await _projection_lock(session, scope.workspace_id)
    row = await _locked_budget(session, scope.workspace_id, budget_id, if_match)
    if body.timezone is not MISSING:
        await _validate_timezone(session, body.timezone)
    if body.limit_amount is not MISSING:
        _validate_limit(row.metric, body.limit_amount)
    if body.period is not MISSING or body.reset_day is not MISSING:
        period = row.period if body.period is MISSING else body.period
        day = row.reset_day if body.reset_day is MISSING and period == row.period else body.reset_day
        changes["reset_day"] = _reset_day(period, day)
    changed = assign(row, changes)
    if record_update(session, actor, row, changed):
        if any(name in _SCHEDULE for name in changed):
            row.reset_seq += 1
            row.rearmed_seq += 1
            await _seed(session, row)
        elif "limit_amount" in changed or "warning_percent" in changed:
            # Obtain the old generation before ORM flush stamps the new policy.
            with session.no_autoflush:
                await _rearm(session, row)
        await session.flush()
    return row


async def reset(
    session: AsyncSession, scope: WorkspaceScope, actor: Principal, budget_id: str, if_match: str | None
) -> BudgetRow:
    await _projection_lock(session, scope.workspace_id)
    row = await _locked_budget(session, scope.workspace_id, budget_id, if_match)
    row.last_reset_at = await now(session)
    row.reset_seq += 1
    row.rearmed_seq += 1
    row.updated_by_id = actor.id
    audit_row(session, actor, row, "reset")
    await session.flush()
    return row


async def delete(
    session: AsyncSession, scope: WorkspaceScope, actor: Principal, budget_id: str, if_match: str | None
) -> None:
    await _projection_lock(session, scope.workspace_id)
    row = await _locked_budget(session, scope.workspace_id, budget_id, if_match)
    audit_row(session, actor, row, "delete")
    await session.delete(row)
