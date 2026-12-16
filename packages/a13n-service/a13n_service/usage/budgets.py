"""Live budget representations and the Workspace-scoped HTTP/MCP query surface."""

from datetime import datetime
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Response
from pydantic import BaseModel, ConfigDict
from sqlalchemy import case, func, literal, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from a13n_service.infra import cursors
from a13n_service.infra.db import short_session
from a13n_service.infra.errors import ServiceError, not_found
from a13n_service.infra.http import IfMatch, PageLimit, etag_responses, mcp_operation, tagged
from a13n_service.infra.ids import ObjectId
from a13n_service.resources.agents.tables import AgentRow
from a13n_service.resources.budgets import service
from a13n_service.resources.budgets.schemas import (
    BudgetCreate,
    BudgetMetric,
    BudgetMode,
    BudgetPeriod,
    BudgetScope,
    BudgetState,
    BudgetUpdate,
)
from a13n_service.resources.budgets.tables import BudgetRow
from a13n_service.resources.requests import CurrentRuntime
from a13n_service.runs.budgets.current import current_window, state
from a13n_service.tenancy.access import workspace_scope
from a13n_service.tenancy.authorize import allowed_verbs, authorize
from a13n_service.tenancy.requests import Actor, WorkspaceId
from a13n_service.tenancy.tables import PrincipalRow, WorkspaceRow

router = APIRouter(prefix="/api/v1/budgets", tags=["budgets"])


class Budget(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    organization_id: str
    workspace_id: str
    scope: BudgetScope
    agent_id: str | None
    principal_id: str | None
    target_name: str
    target_active: bool
    period: BudgetPeriod
    timezone: str
    reset_day: int | None
    reset_hour: int
    metric: BudgetMetric
    limit_amount: Decimal
    warning_percent: int | None
    mode: BudgetMode
    enabled: bool
    period_start: datetime
    period_end: datetime
    effective_start: datetime
    last_reset_at: datetime | None
    spent_amount: Decimal
    requests: int
    unpriced_requests: int
    progress_percent: float
    state: BudgetState
    blocking: bool
    as_of: datetime
    version: int
    created_by_id: str
    updated_by_id: str
    created_at: datetime
    updated_at: datetime


class BudgetPage(BaseModel):
    items: list[Budget]
    next_cursor: str | None


_SCOPE_RANK = case((BudgetRow.scope == "workspace", 0), (BudgetRow.scope == "agent", 1), else_=2)


def _view():
    query, bounds, totals = current_window()
    return (
        query.join_from(BudgetRow, WorkspaceRow, WorkspaceRow.id == BudgetRow.workspace_id)
        .join_from(BudgetRow, AgentRow, AgentRow.id == BudgetRow.agent_id, isouter=True)
        .join_from(BudgetRow, PrincipalRow, PrincipalRow.id == BudgetRow.principal_id, isouter=True)
        .add_columns(
            func.coalesce(AgentRow.name, PrincipalRow.name, WorkspaceRow.name),
            case(
                (BudgetRow.scope == "agent", AgentRow.archived_at.is_(None)),
                (BudgetRow.scope == "service_account", PrincipalRow.status == "active"),
                else_=True,
            ),
            bounds.c.period_start,
            bounds.c.period_end,
            totals.c.spent,
            totals.c.requests,
            totals.c.unpriced_requests,
            func.statement_timestamp(),
        )
    )


def _present(found) -> Budget:
    row, name, active, start, end, spent, requests, unpriced, as_of = found
    budget_state = state(enabled=row.enabled, spent=spent, limit=row.limit_amount, warning_percent=row.warning_percent)
    # Feed both policy fields and computed fields to the wire schema's validators.
    return Budget.model_validate(
        {
            **{name: getattr(row, name) for name in Budget.model_fields if name in BudgetRow.__table__.columns},
            "target_name": name,
            "target_active": active,
            "period_start": start,
            "period_end": end,
            "effective_start": max(start, row.last_reset_at) if row.last_reset_at is not None else start,
            "spent_amount": spent,
            "requests": requests,
            "unpriced_requests": unpriced,
            "progress_percent": spent * 100 / row.limit_amount,
            "state": budget_state,
            "blocking": row.mode == "block" and budget_state == "exceeded",
            "as_of": as_of,
        }
    )


async def _get(session: AsyncSession, workspace_id: str, budget_id: str, *, admin: bool) -> Budget:
    query = _view().where(BudgetRow.workspace_id == workspace_id, BudgetRow.id == budget_id)
    if not admin:
        query = query.where(BudgetRow.scope != "service_account")
    found = (await session.execute(query)).one_or_none()
    if found is None:
        raise not_found("budget", budget_id)
    return _present(found)


def _after(cursor: str, owner: str) -> tuple[int, datetime, str]:
    values = cursors.decode(cursor, "budgets", owner)
    if len(values) == 3:
        rank, start, budget_id = values
        if type(rank) is int and 0 <= rank <= 2 and isinstance(start, str) and isinstance(budget_id, str):
            try:
                parsed = datetime.fromisoformat(start)
                if parsed.tzinfo is not None and len(budget_id) <= 72:
                    return rank, parsed, budget_id
            except ValueError:
                pass
    raise ServiceError("invalid_cursor", "Invalid collection cursor")


@router.get("", response_model=BudgetPage, openapi_extra=mcp_operation("read"))
async def list_budgets(
    workspace_id: WorkspaceId,
    actor: Actor,
    runtime: CurrentRuntime,
    scope: Literal["workspace", "agent", "service_account"] | None = None,
    agent_id: ObjectId | None = None,
    principal_id: ObjectId | None = None,
    limit: PageLimit = 50,
    cursor: str | None = None,
) -> BudgetPage:
    """List budget policies with their live current-period totals. Service account budgets require workspace admin."""
    async with short_session(runtime.storage) as session:
        workspace = await workspace_scope(session, actor, workspace_id, "read")
        if scope == "service_account" or principal_id is not None:
            authorize(actor, workspace, "admin")
        admin = "admin" in allowed_verbs(actor, workspace)
        owner = cursors.query_owner(workspace_id, admin, scope, agent_id, principal_id)
        query = _view().where(BudgetRow.workspace_id == workspace.workspace_id)
        if not admin:
            query = query.where(BudgetRow.scope != "service_account")
        if scope is not None:
            query = query.where(BudgetRow.scope == scope)
        if agent_id is not None:
            query = query.where(BudgetRow.agent_id == agent_id)
        if principal_id is not None:
            query = query.where(BudgetRow.principal_id == principal_id)
        if cursor is not None:
            query = query.where(
                tuple_(_SCOPE_RANK, BudgetRow.created_at, BudgetRow.id) > tuple_(*map(literal, _after(cursor, owner)))
            )
        found = (
            await session.execute(query.order_by(_SCOPE_RANK, BudgetRow.created_at, BudgetRow.id).limit(limit + 1))
        ).all()
        items = [_present(row) for row in found[:limit]]
        next_cursor = None
        if len(found) > limit:
            last = items[-1]
            next_cursor = cursors.encode(
                "budgets",
                owner,
                ("workspace", "agent", "service_account").index(last.scope),
                last.created_at.isoformat(),
                last.id,
            )
        return BudgetPage(items=items, next_cursor=next_cursor)


@router.get("/{budget_id}", responses=etag_responses(), response_model=Budget, openapi_extra=mcp_operation("read"))
async def get_budget(
    response: Response,
    workspace_id: WorkspaceId,
    budget_id: ObjectId,
    actor: Actor,
    runtime: CurrentRuntime,
) -> Budget:
    """Read a budget and its live current-period totals."""
    async with short_session(runtime.storage) as session:
        workspace = await workspace_scope(session, actor, workspace_id, "read")
        view = await _get(session, workspace.workspace_id, budget_id, admin="admin" in allowed_verbs(actor, workspace))
    return tagged(response, view)


@router.post("", responses=etag_responses(201), response_model=Budget, status_code=201)
async def create_budget(
    response: Response,
    workspace_id: WorkspaceId,
    body: BudgetCreate,
    actor: Actor,
    runtime: CurrentRuntime,
) -> Budget:
    """Create a budget and seed it with usage already recorded in the active period."""
    async with service.administering(runtime.storage, runtime.access, actor, workspace_id, "create") as (
        session,
        scope,
    ):
        row = await service.create(session, scope, actor, body)
        view = await _get(session, scope.workspace_id, row.id, admin=True)
    return tagged(response, view)


@router.patch("/{budget_id}", responses=etag_responses(), response_model=Budget)
async def update_budget(
    response: Response,
    workspace_id: WorkspaceId,
    budget_id: ObjectId,
    body: BudgetUpdate,
    actor: Actor,
    runtime: CurrentRuntime,
    if_match: IfMatch = None,
) -> Budget:
    """Update budget policy with a strong If-Match precondition."""
    async with service.administering(runtime.storage, runtime.access, actor, workspace_id, "update") as (
        session,
        scope,
    ):
        await service.update(session, scope, actor, budget_id, body, if_match)
        view = await _get(session, scope.workspace_id, budget_id, admin=True)
    return tagged(response, view)


@router.post("/{budget_id}/reset", responses=etag_responses(), response_model=Budget)
async def reset_budget(
    response: Response,
    workspace_id: WorkspaceId,
    budget_id: ObjectId,
    actor: Actor,
    runtime: CurrentRuntime,
    if_match: IfMatch = None,
) -> Budget:
    """Reset the current budget counter without changing its schedule or deleting usage facts."""
    async with service.administering(runtime.storage, runtime.access, actor, workspace_id, "reset") as (session, scope):
        await service.reset(session, scope, actor, budget_id, if_match)
        view = await _get(session, scope.workspace_id, budget_id, admin=True)
    return tagged(response, view)


@router.delete("/{budget_id}", status_code=204)
async def delete_budget(
    workspace_id: WorkspaceId,
    budget_id: ObjectId,
    actor: Actor,
    runtime: CurrentRuntime,
    if_match: IfMatch = None,
) -> Response:
    """Delete a budget with a strong If-Match precondition."""
    async with service.administering(runtime.storage, runtime.access, actor, workspace_id, "delete") as (
        session,
        scope,
    ):
        await service.delete(session, scope, actor, budget_id, if_match)
    return Response(status_code=204)
