"""One MVCC query shape for current-window spend in admission, alerting and API views."""

from decimal import Decimal

from sqlalchemy import case, func, select, true

from a13n_service.resources.budgets.schemas import BudgetState
from a13n_service.resources.budgets.tables import BudgetRow
from a13n_service.runs.budgets.tables import BudgetUsageRow


def current_window():
    """Budget, exact SQL bounds and totals from its current generation (at most eight stripes)."""
    at = func.statement_timestamp()
    bounds = (
        func.budget_period_bounds(at, BudgetRow.period, BudgetRow.timezone, BudgetRow.reset_day, BudgetRow.reset_hour)
        .table_valued("period_start", "period_end")
        .lateral("bounds")
    )
    totals = (
        select(
            func.coalesce(func.sum(BudgetUsageRow.requests), 0).label("requests"),
            func.coalesce(func.sum(BudgetUsageRow.unpriced_requests), 0).label("unpriced_requests"),
            case(
                (BudgetRow.metric == "usd", func.coalesce(func.sum(BudgetUsageRow.known_cost_usd), 0)),
                else_=func.coalesce(func.sum(BudgetUsageRow.total_tokens), 0),
            ).label("spent"),
        )
        .where(
            BudgetUsageRow.budget_id == BudgetRow.id,
            BudgetUsageRow.period_start == bounds.c.period_start,
            BudgetUsageRow.reset_seq == BudgetRow.reset_seq,
        )
        .correlate(BudgetRow, bounds)
        .lateral("totals")
    )
    query = select(BudgetRow).select_from(BudgetRow.__table__.join(bounds, true()).join(totals, true()))
    return query, bounds, totals


def state(*, enabled: bool, spent: Decimal, limit: Decimal, warning_percent: int | None) -> BudgetState:
    if not enabled:
        return "disabled"
    if spent >= limit:
        return "exceeded"
    if warning_percent is not None and spent >= limit * warning_percent / 100:
        return "warning"
    return "normal"
