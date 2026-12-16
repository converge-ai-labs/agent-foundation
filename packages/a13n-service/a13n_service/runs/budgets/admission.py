"""Built-in limits gate execution without reserving spend or taking policy/counter locks."""

from pydantic import JsonValue
from sqlalchemy import or_
from sqlalchemy.ext.asyncio import AsyncSession

from a13n_service.infra.errors import ServiceError
from a13n_service.resources.budgets.tables import BudgetRow
from a13n_service.runs.budgets.current import current_window


def budget_exceeded(error: ServiceError) -> bool:
    return (
        error.code == "conflict"
        and error.details.get("kind") == "budget"
        and error.details.get("reason") == "budget_exceeded"
    )


async def require_within_budget(
    session: AsyncSession,
    *,
    workspace_id: str,
    agent_id: str,
    principal_id: str,
) -> None:
    query, bounds, totals = current_window()
    tripped = (
        await session.execute(
            query.with_only_columns(BudgetRow.scope, bounds.c.period_end, maintain_column_froms=True)
            .where(
                BudgetRow.workspace_id == workspace_id,
                BudgetRow.enabled,
                BudgetRow.mode == "block",
                or_(
                    BudgetRow.scope == "workspace",
                    BudgetRow.agent_id == agent_id,
                    BudgetRow.principal_id == principal_id,
                ),
                totals.c.spent >= BudgetRow.limit_amount,
            )
            .order_by(bounds.c.period_end, BudgetRow.scope, BudgetRow.id)
            .limit(1)
        )
    ).one_or_none()
    if tripped is None:
        return
    scope, period_end = tripped
    details: dict[str, JsonValue] = {"kind": "budget", "reason": "budget_exceeded", "resets_at": period_end.isoformat()}
    message_scope = "execution"
    if scope != "service_account":
        details["scope"] = scope
        message_scope = scope
    raise ServiceError("conflict", f"The {message_scope} budget has been exceeded", details)
