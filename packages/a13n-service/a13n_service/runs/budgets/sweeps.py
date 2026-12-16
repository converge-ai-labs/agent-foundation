"""Control-owned, repeatable threshold evaluation and bounded counter cleanup."""

from datetime import datetime
from decimal import Decimal
from typing import Literal

from sqlalchemy import and_, func, or_, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from a13n_service.infra.db import transaction
from a13n_service.infra.ids import new_object_id
from a13n_service.infra.outbox import enqueue_batch
from a13n_service.resources.budgets.tables import BudgetRow
from a13n_service.resources.subscriptions.delivery import Subject, Transition, prepare_webhooks
from a13n_service.resources.subscriptions.schemas import LifecycleKind
from a13n_service.runs.budgets.current import current_window, state
from a13n_service.runs.budgets.tables import BudgetAlertRow
from a13n_service.runs.runtime import Runtime

_BATCH = 64


async def _mark(
    session: AsyncSession,
    budget: BudgetRow,
    kind: Literal["warning", "exceeded"],
    threshold: int,
    start: datetime,
    at: datetime,
    spent: Decimal,
    unpriced: int,
) -> str | None:
    return await session.scalar(
        insert(BudgetAlertRow)
        .values(
            id=new_object_id("bal"),
            organization_id=budget.organization_id,
            workspace_id=budget.workspace_id,
            budget_id=budget.id,
            period_start=start,
            reset_seq=budget.reset_seq,
            rearmed_seq=budget.rearmed_seq,
            kind=kind,
            threshold_percent=threshold,
            limit_amount=budget.limit_amount,
            observed_amount=spent,
            unpriced_requests=unpriced,
            occurred_at=at,
        )
        .on_conflict_do_nothing(constraint="uq_budget_alerts_cycle_kind")
        .returning(BudgetAlertRow.id)
    )


async def evaluate_budgets(runtime: Runtime) -> None:
    async with transaction(runtime.storage) as session:
        query, bounds, totals = current_window()
        seen = (
            select(BudgetAlertRow.id)
            .where(
                BudgetAlertRow.budget_id == BudgetRow.id,
                BudgetAlertRow.period_start == bounds.c.period_start,
                BudgetAlertRow.reset_seq == BudgetRow.reset_seq,
                BudgetAlertRow.rearmed_seq == BudgetRow.rearmed_seq,
                BudgetAlertRow.kind == state_for(totals.c.spent),
            )
            .correlate(BudgetRow, bounds, totals)
            .exists()
        )
        ids = (
            await session.scalars(
                query.with_only_columns(BudgetRow.id, maintain_column_froms=True)
                .where(
                    BudgetRow.enabled,
                    or_(
                        totals.c.spent >= BudgetRow.limit_amount,
                        and_(
                            BudgetRow.warning_percent.is_not(None),
                            totals.c.spent * 100 >= BudgetRow.limit_amount * BudgetRow.warning_percent,
                        ),
                    ),
                    ~seen,
                )
                .order_by(BudgetRow.id)
                .limit(_BATCH)
                .with_for_update(of=BudgetRow, skip_locked=True, key_share=True)
            )
        ).all()
        if not ids:
            return
        # Re-read with a fresh snapshot after locking policies. Admin edits and rearming share the lock;
        # the ingest transaction can still hold a key-share lock, and cannot be blocked by this sweep.
        found = await session.execute(
            query.add_columns(
                bounds.c.period_start,
                bounds.c.period_end,
                totals.c.spent,
                totals.c.unpriced_requests,
                func.statement_timestamp(),
            )
            .where(BudgetRow.id.in_(ids))
            .order_by(BudgetRow.id)
        )
        notices: list[Transition] = []
        for budget, start, end, spent, unpriced, at in found:
            kind = state(
                enabled=budget.enabled, spent=spent, limit=budget.limit_amount, warning_percent=budget.warning_percent
            )
            if kind == "exceeded":
                threshold, event = 100, "budget.exceeded"
                if budget.warning_percent is not None:
                    await _mark(session, budget, "warning", budget.warning_percent, start, at, spent, int(unpriced))
            elif kind == "warning" and budget.warning_percent is not None:
                threshold, event = budget.warning_percent, "budget.warning"
            else:
                continue
            alert_id = await _mark(session, budget, kind, threshold, start, at, spent, int(unpriced))
            if alert_id is not None:
                delivery_kind: LifecycleKind = event
                notices.append(
                    Transition(
                        Subject(budget.workspace_id, budget.agent_id),
                        [delivery_kind],
                        {
                            "occurred_at": at.isoformat(),
                            "workspace_id": budget.workspace_id,
                            "budget": {
                                "id": budget.id,
                                "scope": budget.scope,
                                "agent_id": budget.agent_id,
                                "principal_id": budget.principal_id,
                                "metric": budget.metric,
                                "mode": budget.mode,
                                "period": budget.period,
                                "timezone": budget.timezone,
                                "reset_day": budget.reset_day,
                                "reset_hour": budget.reset_hour,
                            },
                            "alert": {
                                "id": alert_id,
                                "kind": kind,
                                "period_start": start.isoformat(),
                                "period_end": end.isoformat(),
                                "threshold_percent": threshold,
                                "limit_amount": str(budget.limit_amount),
                                "observed_amount": str(spent),
                                "unpriced_requests": int(unpriced),
                            },
                        },
                    )
                )
        if notices:
            await enqueue_batch(
                session,
                await prepare_webhooks(session, runtime.keys, notices, limit=runtime.settings.control.subscriptions),
            )


def state_for(spent):
    from sqlalchemy import case

    return case((spent >= BudgetRow.limit_amount, "exceeded"), else_="warning")


async def prune_budget_usage(runtime: Runtime) -> None:
    async with transaction(runtime.storage) as session:
        await session.execute(
            text("""
        WITH expired AS (
            SELECT ctid FROM budget_usage
            WHERE period_start < statement_timestamp() - interval '95 days'
            ORDER BY period_start LIMIT 2048 FOR UPDATE SKIP LOCKED
        )
        DELETE FROM budget_usage u USING expired WHERE u.ctid = expired.ctid
        """)
        )
