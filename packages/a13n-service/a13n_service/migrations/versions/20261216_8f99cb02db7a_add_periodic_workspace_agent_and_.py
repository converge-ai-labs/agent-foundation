"""add periodic workspace agent and service account budgets

Revision ID: 8f99cb02db7a
Revises: c9c74204b25b
"""

import sqlalchemy as sa
from alembic import op

revision = "8f99cb02db7a"
down_revision = "c9c74204b25b"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_unique_constraint("uq_principals_home_workspace_id_id", "principals", ["home_workspace_id", "id"])
    op.create_table(
        "budgets",
        sa.Column("id", sa.String(length=72), nullable=False),
        sa.Column("organization_id", sa.String(length=72), nullable=False),
        sa.Column("workspace_id", sa.String(), nullable=False),
        sa.Column("scope", sa.String(), nullable=False),
        sa.Column("agent_id", sa.String(), nullable=True),
        sa.Column("principal_id", sa.String(), nullable=True),
        sa.Column("period", sa.String(), nullable=False),
        sa.Column("timezone", sa.String(length=64), server_default="UTC", nullable=False),
        sa.Column("reset_day", sa.SmallInteger(), nullable=True),
        sa.Column("reset_hour", sa.SmallInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("metric", sa.String(), nullable=False),
        sa.Column("limit_amount", sa.Numeric(precision=20, scale=6), nullable=False),
        sa.Column("warning_percent", sa.SmallInteger(), server_default=sa.text("80"), nullable=True),
        sa.Column("mode", sa.String(), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("reset_seq", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("rearmed_seq", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("last_reset_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by_id", sa.String(length=72), nullable=False),
        sa.Column("updated_by_id", sa.String(length=72), nullable=False),
        sa.Column("version", sa.BigInteger(), server_default=sa.text("1"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("(period = 'month') = (reset_day IS NOT NULL)", name=op.f("ck_budgets_monthly_reset_day")),
        sa.CheckConstraint(
            "(scope = 'agent') = (agent_id IS NOT NULL) AND (scope = 'service_account') = (principal_id IS NOT NULL)",
            name=op.f("ck_budgets_target"),
        ),
        sa.CheckConstraint(
            "limit_amount > 0 AND limit_amount < 'Infinity'::numeric AND (metric = 'usd' OR limit_amount = trunc(limit_amount))",
            name=op.f("ck_budgets_limit_amount"),
        ),
        sa.CheckConstraint("metric IN ('usd', 'tokens')", name=op.f("ck_budgets_metric")),
        sa.CheckConstraint("mode IN ('notify', 'block')", name=op.f("ck_budgets_mode")),
        sa.CheckConstraint("period IN ('day', 'month')", name=op.f("ck_budgets_period")),
        sa.CheckConstraint("scope IN ('workspace', 'agent', 'service_account')", name=op.f("ck_budgets_scope")),
        sa.CheckConstraint("reset_day IS NULL OR reset_day BETWEEN 1 AND 28", name=op.f("ck_budgets_reset_day")),
        sa.CheckConstraint("reset_hour BETWEEN 0 AND 23", name=op.f("ck_budgets_reset_hour")),
        sa.CheckConstraint(
            "warning_percent IS NULL OR warning_percent BETWEEN 1 AND 99", name=op.f("ck_budgets_warning_percent")
        ),
        sa.ForeignKeyConstraint(["created_by_id"], ["principals.id"], name=op.f("fk_budgets_created_by_id_principals")),
        sa.ForeignKeyConstraint(
            ["organization_id", "workspace_id"],
            ["workspaces.organization_id", "workspaces.id"],
            name=op.f("fk_budgets_organization_id_workspaces"),
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"], name=op.f("fk_budgets_organization_id_organizations")
        ),
        sa.ForeignKeyConstraint(["updated_by_id"], ["principals.id"], name=op.f("fk_budgets_updated_by_id_principals")),
        sa.ForeignKeyConstraint(
            ["workspace_id", "agent_id"],
            ["agents.workspace_id", "agents.id"],
            name=op.f("fk_budgets_workspace_id_agents"),
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "principal_id"],
            ["principals.home_workspace_id", "principals.id"],
            name=op.f("fk_budgets_workspace_id_principals"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_budgets")),
    )
    op.create_index("ix_budgets_workspace_enabled_mode", "budgets", ["workspace_id", "enabled", "mode"], unique=False)
    op.create_index(
        "uq_budgets_account_period_metric",
        "budgets",
        ["workspace_id", "principal_id", "period", "metric"],
        unique=True,
        postgresql_where=sa.text("scope = 'service_account'"),
    )
    op.create_index(
        "uq_budgets_agent_period_metric",
        "budgets",
        ["workspace_id", "agent_id", "period", "metric"],
        unique=True,
        postgresql_where=sa.text("scope = 'agent'"),
    )
    op.create_index(
        "uq_budgets_workspace_period_metric",
        "budgets",
        ["workspace_id", "period", "metric"],
        unique=True,
        postgresql_where=sa.text("scope = 'workspace'"),
    )
    op.create_table(
        "budget_alerts",
        sa.Column("id", sa.String(length=72), nullable=False),
        sa.Column("organization_id", sa.String(), nullable=False),
        sa.Column("workspace_id", sa.String(), nullable=False),
        sa.Column("budget_id", sa.String(length=72), nullable=False),
        sa.Column("period_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reset_seq", sa.Integer(), nullable=False),
        sa.Column("rearmed_seq", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("threshold_percent", sa.SmallInteger(), nullable=False),
        sa.Column("limit_amount", sa.Numeric(precision=20, scale=6), nullable=False),
        sa.Column("observed_amount", sa.Numeric(), nullable=False),
        sa.Column("unpriced_requests", sa.BigInteger(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("kind IN ('warning', 'exceeded')", name=op.f("ck_budget_alerts_kind")),
        sa.ForeignKeyConstraint(
            ["budget_id"], ["budgets.id"], name=op.f("fk_budget_alerts_budget_id_budgets"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "workspace_id"],
            ["workspaces.organization_id", "workspaces.id"],
            name=op.f("fk_budget_alerts_organization_id_workspaces"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_budget_alerts")),
        sa.UniqueConstraint(
            "budget_id", "period_start", "reset_seq", "rearmed_seq", "kind", name="uq_budget_alerts_cycle_kind"
        ),
    )
    op.create_table(
        "budget_usage",
        sa.Column("organization_id", sa.String(), nullable=False),
        sa.Column("workspace_id", sa.String(), nullable=False),
        sa.Column("budget_id", sa.String(length=72), nullable=False),
        sa.Column("period_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reset_seq", sa.Integer(), nullable=False),
        sa.Column("stripe", sa.SmallInteger(), nullable=False),
        sa.Column("requests", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("total_tokens", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("known_cost_usd", sa.Numeric(), server_default=sa.text("0"), nullable=False),
        sa.Column("unpriced_requests", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.CheckConstraint("stripe BETWEEN 0 AND 7", name=op.f("ck_budget_usage_stripe")),
        sa.ForeignKeyConstraint(
            ["budget_id"], ["budgets.id"], name=op.f("fk_budget_usage_budget_id_budgets"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "workspace_id"],
            ["workspaces.organization_id", "workspaces.id"],
            name=op.f("fk_budget_usage_organization_id_workspaces"),
        ),
        sa.PrimaryKeyConstraint("budget_id", "period_start", "reset_seq", "stripe", name=op.f("pk_budget_usage")),
    )
    op.create_index("ix_budget_usage_period_start", "budget_usage", ["period_start"], unique=False)
    op.create_index(
        "ix_budget_usage_workspace_period_start", "budget_usage", ["workspace_id", "period_start"], unique=False
    )
    op.execute(
        """
    CREATE TRIGGER stamp_resource BEFORE UPDATE ON budgets FOR EACH ROW EXECUTE FUNCTION stamp_resource()
    """
    )
    op.execute(
        """
    CREATE TRIGGER guard_identity BEFORE UPDATE ON budgets FOR EACH ROW EXECUTE FUNCTION guard_identity()
    """
    )
    op.execute(
        """
    CREATE FUNCTION guard_budget_target() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
        IF ROW(NEW.scope, NEW.agent_id, NEW.principal_id, NEW.metric)
            IS DISTINCT FROM ROW(OLD.scope, OLD.agent_id, OLD.principal_id, OLD.metric)
        THEN RAISE EXCEPTION 'budget target and metric are immutable'; END IF;
        RETURN NEW;
    END $$
    """
    )
    op.execute(
        """
    CREATE TRIGGER guard_budget_target BEFORE UPDATE ON budgets FOR EACH ROW EXECUTE FUNCTION guard_budget_target()
    """
    )
    op.execute(
        """
    CREATE TRIGGER refuse_mutation BEFORE UPDATE ON budget_alerts FOR EACH ROW EXECUTE FUNCTION refuse_mutation()
    """
    )
    op.execute(
        """
    CREATE FUNCTION budget_period_bounds(ts timestamptz, p_period text, p_tz text,
        p_reset_day smallint, p_reset_hour smallint)
    RETURNS TABLE(period_start timestamptz, period_end timestamptz) LANGUAGE sql STABLE AS $$
        WITH local_time AS (
            SELECT ts AT TIME ZONE p_tz AS local_ts,
                CASE WHEN p_period = 'day' THEN interval '1 day' ELSE interval '1 month' END AS step,
                make_interval(days => COALESCE(p_reset_day - 1, 0), hours => p_reset_hour) AS offset_from_start
        ), candidate AS (
            SELECT date_trunc(p_period, local_ts) AS base, step, offset_from_start FROM local_time
        ), mapped AS (
            -- The extra neighbors bracket a full-day IANA date skip, where two local resets can map to one instant.
            SELECT (base + step * n + offset_from_start) AT TIME ZONE p_tz AS boundary
            FROM candidate CROSS JOIN (VALUES (-2), (-1), (0), (1), (2)) AS shifts(n)
        )
        SELECT max(boundary) FILTER (WHERE boundary <= ts), min(boundary) FILTER (WHERE boundary > ts)
        FROM mapped
    $$
    """
    )
    op.execute(
        """
    CREATE FUNCTION budget_model_amounts(record jsonb)
    RETURNS TABLE(tokens bigint, cost numeric, unpriced integer) LANGUAGE sql IMMUTABLE AS $$
        SELECT COALESCE((record #>> '{request_usage,input_tokens}')::bigint, 0)
                + COALESCE((record #>> '{request_usage,output_tokens}')::bigint, 0),
               COALESCE((record #>> '{request_usage,cost}')::numeric, 0),
               (record #>> '{request_usage,cost}' IS NULL)::integer
    $$
    """
    )
    op.execute(
        """
    CREATE FUNCTION project_budget_usage() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE
        ws text;
        shard record;
    BEGIN
        FOR ws IN SELECT DISTINCT n.workspace_id FROM new_rows n
            WHERE n.record->>'kind' = 'model' ORDER BY n.workspace_id
        LOOP
            PERFORM pg_advisory_xact_lock_shared(hashtext('a13n.budgets'), hashtext(ws));
        END LOOP;
        IF NOT FOUND THEN RETURN NULL; END IF;
        -- One Run uses one stripe, including any older contribution it refines. Taking it before updating
        -- any counters also orders locks across the separate INSERT and UPDATE statements of delta ingest.
        FOR shard IN
            SELECT DISTINCT n.workspace_id, (abs(hashtext(n.run_id)::bigint) % 8)::int AS stripe
            FROM new_rows n WHERE n.record->>'kind' = 'model'
            AND EXISTS (SELECT 1 FROM budgets b WHERE b.workspace_id = n.workspace_id)
            ORDER BY n.workspace_id, stripe
        LOOP
            PERFORM pg_advisory_xact_lock(hashtext('a13n.budget_stripe:' || shard.workspace_id), shard.stripe);
        END LOOP;
        IF NOT FOUND THEN RETURN NULL; END IF;

        IF TG_OP = 'INSERT' THEN
            INSERT INTO budget_usage (organization_id, workspace_id, budget_id, period_start, reset_seq, stripe,
                requests, total_tokens, known_cost_usd, unpriced_requests)
            SELECT b.organization_id, b.workspace_id, b.id, bounds.period_start, b.reset_seq,
                abs(hashtext(n.run_id)::bigint) % 8 AS stripe, count(*), sum(a.tokens), sum(a.cost), sum(a.unpriced)
            FROM new_rows n
            JOIN runs r ON r.id = n.run_id
            JOIN budgets b ON b.workspace_id = n.workspace_id AND (b.scope = 'workspace' OR b.agent_id = r.agent_id OR b.principal_id = r.principal_id)
            CROSS JOIN LATERAL budget_period_bounds(n.ingested_at,b.period,b.timezone,b.reset_day,b.reset_hour) bounds
            CROSS JOIN LATERAL budget_model_amounts(n.record) a
            WHERE n.record->>'kind' = 'model'
              AND n.ingested_at >= greatest(bounds.period_start, b.last_reset_at)
              AND n.ingested_at < bounds.period_end
            GROUP BY b.id, bounds.period_start, stripe
            ORDER BY b.id, bounds.period_start, b.reset_seq, stripe
            ON CONFLICT (budget_id, period_start, reset_seq, stripe) DO UPDATE
            SET requests = budget_usage.requests + excluded.requests,
                total_tokens = budget_usage.total_tokens + excluded.total_tokens,
                known_cost_usd = budget_usage.known_cost_usd + excluded.known_cost_usd,
                unpriced_requests = budget_usage.unpriced_requests + excluded.unpriced_requests;
        ELSE
            INSERT INTO budget_usage (organization_id, workspace_id, budget_id, period_start, reset_seq, stripe,
                requests, total_tokens, known_cost_usd, unpriced_requests)
            SELECT b.organization_id, b.workspace_id, b.id, bounds.period_start, b.reset_seq,
                abs(hashtext(o.run_id)::bigint) % 8 AS stripe,
                0, sum(a.tokens - prior.tokens), sum(a.cost - prior.cost), sum(a.unpriced - prior.unpriced)
            FROM new_rows n
            JOIN old_rows o USING (id)
            JOIN runs r ON r.id = o.run_id
            JOIN budgets b ON b.workspace_id = o.workspace_id AND (b.scope = 'workspace' OR b.agent_id = r.agent_id OR b.principal_id = r.principal_id)
            CROSS JOIN LATERAL budget_period_bounds(o.ingested_at,b.period,b.timezone,b.reset_day,b.reset_hour) bounds
            CROSS JOIN LATERAL budget_model_amounts(n.record) a
            CROSS JOIN LATERAL budget_model_amounts(o.record) prior
            WHERE n.record->>'kind' = 'model' AND n.record IS DISTINCT FROM o.record
              AND o.ingested_at >= greatest(bounds.period_start, b.last_reset_at)
              AND o.ingested_at < bounds.period_end
              AND bounds.period_end >= statement_timestamp() - interval '45 days'
              AND ROW(a.tokens, a.cost, a.unpriced) IS DISTINCT FROM ROW(prior.tokens, prior.cost, prior.unpriced)
            GROUP BY b.id, bounds.period_start, stripe
            ORDER BY b.id, bounds.period_start, b.reset_seq, stripe
            ON CONFLICT (budget_id, period_start, reset_seq, stripe) DO UPDATE
            SET total_tokens = budget_usage.total_tokens + excluded.total_tokens,
                known_cost_usd = budget_usage.known_cost_usd + excluded.known_cost_usd,
                unpriced_requests = budget_usage.unpriced_requests + excluded.unpriced_requests;
        END IF;
        RETURN NULL;
    END $$
    """
    )
    op.execute(
        """
    CREATE FUNCTION seed_budget_usage(p_budget_id text, p_now timestamptz) RETURNS void LANGUAGE sql VOLATILE AS $$
        INSERT INTO budget_usage (organization_id, workspace_id, budget_id, period_start, reset_seq, stripe,
            requests, total_tokens, known_cost_usd, unpriced_requests)
        SELECT b.organization_id, b.workspace_id, b.id, bounds.period_start, b.reset_seq, 0,
               count(*), sum(a.tokens), sum(a.cost), sum(a.unpriced)
        FROM budgets b
        CROSS JOIN LATERAL budget_period_bounds(p_now,b.period,b.timezone,b.reset_day,b.reset_hour) bounds
        JOIN usage_records u ON u.workspace_id = b.workspace_id
            AND u.record->>'kind' = 'model'
            AND u.ingested_at >= greatest(bounds.period_start, b.last_reset_at)
            AND u.ingested_at < bounds.period_end
        JOIN runs r ON r.id = u.run_id AND (b.scope = 'workspace' OR b.agent_id = r.agent_id OR b.principal_id = r.principal_id)
        CROSS JOIN LATERAL budget_model_amounts(u.record) a
        WHERE b.id = p_budget_id
        GROUP BY b.id, bounds.period_start
    $$
    """
    )
    op.execute(
        """
    CREATE TRIGGER project_budget_usage_insert AFTER INSERT ON usage_records
    REFERENCING NEW TABLE AS new_rows FOR EACH STATEMENT EXECUTE FUNCTION project_budget_usage()
    """
    )
    op.execute(
        """
    CREATE TRIGGER project_budget_usage_update AFTER UPDATE ON usage_records
    REFERENCING OLD TABLE AS old_rows NEW TABLE AS new_rows FOR EACH STATEMENT EXECUTE FUNCTION project_budget_usage()
    """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER project_budget_usage_insert ON usage_records")
    op.execute("DROP TRIGGER project_budget_usage_update ON usage_records")
    op.execute("DROP FUNCTION project_budget_usage()")
    op.execute("DROP FUNCTION seed_budget_usage(text, timestamptz)")
    op.execute("DROP FUNCTION budget_model_amounts(jsonb)")
    op.execute("DROP FUNCTION budget_period_bounds(timestamptz, text, text, smallint, smallint)")
    op.drop_table("budget_usage")
    op.drop_table("budget_alerts")
    op.drop_table("budgets")
    op.execute("DROP FUNCTION guard_budget_target()")
    op.drop_constraint("uq_principals_home_workspace_id_id", "principals", type_="unique")
