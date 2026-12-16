"""Bounded striped usage counters and durable alert deduplication."""

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Numeric,
    SmallInteger,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from a13n_service.infra.db import Base, rules, trigger
from a13n_service.runs.budgets.projection import (
    INSERT_TRIGGER,
    MODEL_AMOUNTS,
    PERIOD_BOUNDS,
    PROJECT,
    SEED,
    UPDATE_TRIGGER,
)


class BudgetUsageRow(Base):
    __tablename__ = "budget_usage"
    __table_args__ = (
        ForeignKeyConstraint(["organization_id", "workspace_id"], ["workspaces.organization_id", "workspaces.id"]),
        CheckConstraint("stripe BETWEEN 0 AND 7", name="stripe"),
        Index("ix_budget_usage_workspace_period_start", "workspace_id", "period_start"),
        Index("ix_budget_usage_period_start", "period_start"),
        rules(PERIOD_BOUNDS, MODEL_AMOUNTS, PROJECT, SEED, INSERT_TRIGGER, UPDATE_TRIGGER),
    )
    organization_id: Mapped[str]
    workspace_id: Mapped[str]
    budget_id: Mapped[str] = mapped_column(ForeignKey("budgets.id", ondelete="CASCADE"), primary_key=True)
    period_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    reset_seq: Mapped[int] = mapped_column(primary_key=True)
    stripe: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    requests: Mapped[int] = mapped_column(BigInteger, server_default=text("0"))
    total_tokens: Mapped[int] = mapped_column(BigInteger, server_default=text("0"))
    known_cost_usd: Mapped[Decimal] = mapped_column(Numeric(), server_default=text("0"))
    unpriced_requests: Mapped[int] = mapped_column(BigInteger, server_default=text("0"))


class BudgetAlertRow(Base):
    __tablename__ = "budget_alerts"
    __table_args__ = (
        ForeignKeyConstraint(["organization_id", "workspace_id"], ["workspaces.organization_id", "workspaces.id"]),
        CheckConstraint("kind IN ('warning', 'exceeded')", name="kind"),
        UniqueConstraint(
            "budget_id", "period_start", "reset_seq", "rearmed_seq", "kind", name="uq_budget_alerts_cycle_kind"
        ),
        # The parent Budget may be deleted, cascading to this evidence along with its projection.
        rules(trigger("budget_alerts", "refuse_mutation")),
    )
    id: Mapped[str] = mapped_column(String(72), primary_key=True)
    organization_id: Mapped[str]
    workspace_id: Mapped[str]
    budget_id: Mapped[str] = mapped_column(ForeignKey("budgets.id", ondelete="CASCADE"))
    period_start: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    reset_seq: Mapped[int]
    rearmed_seq: Mapped[int]
    kind: Mapped[str]
    threshold_percent: Mapped[int] = mapped_column(SmallInteger)
    limit_amount: Mapped[Decimal] = mapped_column(Numeric(20, 6))
    observed_amount: Mapped[Decimal] = mapped_column(Numeric())
    unpriced_requests: Mapped[int] = mapped_column(BigInteger)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
