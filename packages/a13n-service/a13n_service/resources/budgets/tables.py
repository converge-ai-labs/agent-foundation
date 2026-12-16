"""Durable budget policy; the current usage lives in a separate Run projection."""

from datetime import datetime
from decimal import Decimal
from typing import ClassVar

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Numeric,
    SmallInteger,
    String,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from a13n_service.infra.db import Base, Stamped, identity_guarded, rules, trigger

_GUARD_BUDGET_TARGET = """
CREATE FUNCTION guard_budget_target() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF ROW(NEW.scope, NEW.agent_id, NEW.principal_id, NEW.metric)
        IS DISTINCT FROM ROW(OLD.scope, OLD.agent_id, OLD.principal_id, OLD.metric)
    THEN RAISE EXCEPTION 'budget target and metric are immutable'; END IF;
    RETURN NEW;
END $$
"""


class BudgetRow(Stamped, Base):
    __tablename__ = "budgets"
    KIND: ClassVar[str] = "budget"
    __table_args__ = (
        ForeignKeyConstraint(["organization_id", "workspace_id"], ["workspaces.organization_id", "workspaces.id"]),
        ForeignKeyConstraint(["workspace_id", "agent_id"], ["agents.workspace_id", "agents.id"]),
        ForeignKeyConstraint(["workspace_id", "principal_id"], ["principals.home_workspace_id", "principals.id"]),
        CheckConstraint("scope IN ('workspace', 'agent', 'service_account')", name="scope"),
        CheckConstraint(
            "(scope = 'agent') = (agent_id IS NOT NULL) AND (scope = 'service_account') = (principal_id IS NOT NULL)",
            name="target",
        ),
        CheckConstraint("period IN ('day', 'month')", name="period"),
        CheckConstraint("(period = 'month') = (reset_day IS NOT NULL)", name="monthly_reset_day"),
        CheckConstraint("reset_day IS NULL OR reset_day BETWEEN 1 AND 28", name="reset_day"),
        CheckConstraint("reset_hour BETWEEN 0 AND 23", name="reset_hour"),
        CheckConstraint("metric IN ('usd', 'tokens')", name="metric"),
        CheckConstraint(
            "limit_amount > 0 AND limit_amount < 'Infinity'::numeric "
            "AND (metric = 'usd' OR limit_amount = trunc(limit_amount))",
            name="limit_amount",
        ),
        CheckConstraint("warning_percent IS NULL OR warning_percent BETWEEN 1 AND 99", name="warning_percent"),
        CheckConstraint("mode IN ('notify', 'block')", name="mode"),
        Index(
            "uq_budgets_workspace_period_metric",
            "workspace_id",
            "period",
            "metric",
            unique=True,
            postgresql_where=text("scope = 'workspace'"),
        ),
        Index(
            "uq_budgets_agent_period_metric",
            "workspace_id",
            "agent_id",
            "period",
            "metric",
            unique=True,
            postgresql_where=text("scope = 'agent'"),
        ),
        Index(
            "uq_budgets_account_period_metric",
            "workspace_id",
            "principal_id",
            "period",
            "metric",
            unique=True,
            postgresql_where=text("scope = 'service_account'"),
        ),
        Index("ix_budgets_workspace_enabled_mode", "workspace_id", "enabled", "mode"),
        rules(identity_guarded("budgets"), _GUARD_BUDGET_TARGET, trigger("budgets", "guard_budget_target")),
    )
    id: Mapped[str] = mapped_column(String(72), primary_key=True)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"))
    workspace_id: Mapped[str]
    scope: Mapped[str]
    agent_id: Mapped[str | None]
    principal_id: Mapped[str | None]
    period: Mapped[str]
    timezone: Mapped[str] = mapped_column(String(64), server_default="UTC")
    reset_day: Mapped[int | None] = mapped_column(SmallInteger)
    reset_hour: Mapped[int] = mapped_column(SmallInteger, server_default=text("0"))
    metric: Mapped[str]
    limit_amount: Mapped[Decimal] = mapped_column(Numeric(20, 6))
    warning_percent: Mapped[int | None] = mapped_column(SmallInteger().evaluates_none(), server_default=text("80"))
    mode: Mapped[str]
    enabled: Mapped[bool] = mapped_column(server_default=text("true"))
    reset_seq: Mapped[int] = mapped_column(server_default=text("0"))
    rearmed_seq: Mapped[int] = mapped_column(server_default=text("0"))
    last_reset_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by_id: Mapped[str] = mapped_column(ForeignKey("principals.id"))
    updated_by_id: Mapped[str] = mapped_column(ForeignKey("principals.id"))
