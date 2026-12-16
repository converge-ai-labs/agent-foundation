"""The database owns budget windows and projects committed model usage in the ingest transaction."""

PERIOD_BOUNDS = """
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

MODEL_AMOUNTS = """
CREATE FUNCTION budget_model_amounts(record jsonb)
RETURNS TABLE(tokens bigint, cost numeric, unpriced integer) LANGUAGE sql IMMUTABLE AS $$
    SELECT COALESCE((record #>> '{request_usage,input_tokens}')::bigint, 0)
            + COALESCE((record #>> '{request_usage,output_tokens}')::bigint, 0),
           COALESCE((record #>> '{request_usage,cost}')::numeric, 0),
           (record #>> '{request_usage,cost}' IS NULL)::integer
$$
"""


def _target_matches(budget: str, run: str) -> str:
    return f"({budget}.scope = 'workspace' OR {budget}.agent_id = {run}.agent_id OR {budget}.principal_id = {run}.principal_id)"


# Read transition tables only. The lock is intentionally acquired even if the Workspace has no visible budgets:
# its first CREATE may already be taking the exclusive side and scanning committed facts.
# VOLATILE gives the upsert a fresh snapshot after the advisory lock has been acquired.
PROJECT = f"""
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
        JOIN budgets b ON b.workspace_id = n.workspace_id AND {_target_matches("b", "r")}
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
        JOIN budgets b ON b.workspace_id = o.workspace_id AND {_target_matches("b", "r")}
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

INSERT_TRIGGER = """
CREATE TRIGGER project_budget_usage_insert AFTER INSERT ON usage_records
REFERENCING NEW TABLE AS new_rows FOR EACH STATEMENT EXECUTE FUNCTION project_budget_usage()
"""
UPDATE_TRIGGER = """
CREATE TRIGGER project_budget_usage_update AFTER UPDATE ON usage_records
REFERENCING OLD TABLE AS old_rows NEW TABLE AS new_rows FOR EACH STATEMENT EXECUTE FUNCTION project_budget_usage()
"""

SEED = f"""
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
    JOIN runs r ON r.id = u.run_id AND {_target_matches("b", "r")}
    CROSS JOIN LATERAL budget_model_amounts(u.record) a
    WHERE b.id = p_budget_id
    GROUP BY b.id, bounds.period_start
$$
"""
