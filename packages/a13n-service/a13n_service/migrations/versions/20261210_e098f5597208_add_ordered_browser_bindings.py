"""add ordered browser bindings

Revision ID: e098f5597208
Revises: b684f589e53b
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "e098f5597208"
down_revision = "b684f589e53b"
branch_labels = None
depends_on = None


# Frozen column order from the Run rule. The predicate avoids detoasting checkpoint fields.
_STAMP_COLUMNS = (
    "id organization_id workspace_id session_id thread_id agent_id agent_revision_id revision_selection "
    "principal_id authority options app_activation options_digest mcp_headers environment_mounts browser_binding "
    "browser_bindings memory_mounts source_entry_id occurrence_trigger_entry_id resume resumed_by_id request_key "
    "request_digest trigger lineage parent_run_id status wait_reason pending cancel_requested_at current_attempt_id "
    "available_at attempts max_attempts output failure usage_at_seal labels started_at sealed_at version created_at updated_at"
).split()


def _stamp(*, plural: bool) -> None:
    names = [name for name in _STAMP_COLUMNS if plural or name != "browser_bindings"]
    old = ", ".join(f'OLD."{name}"' for name in names)
    new = ", ".join(f'NEW."{name}"' for name in names)
    op.execute("DROP TRIGGER stamp_resource ON runs")
    op.execute(
        f"CREATE TRIGGER stamp_resource BEFORE UPDATE ON runs FOR EACH ROW "
        f"WHEN (ROW({old}) IS DISTINCT FROM ROW({new})) EXECUTE FUNCTION stamp_resource()"
    )


def upgrade() -> None:
    # Leave existing frozen snapshots untouched, including sealed and waiting Runs.
    op.add_column(
        "runs", sa.Column("browser_bindings", postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True)
    )
    _stamp(plural=True)
    op.add_column("thread_browsers", sa.Column("position", sa.Integer(), server_default=sa.text("0"), nullable=False))
    op.create_unique_constraint(
        op.f("uq_thread_browsers_thread_id_position"), "thread_browsers", ["thread_id", "position"]
    )
    op.create_check_constraint(op.f("ck_thread_browsers_position"), "thread_browsers", "position >= 0")
    # PostgreSQL constraint changes are not covered by Alembic's primary-key autodetection.
    op.drop_constraint(op.f("pk_thread_browsers"), "thread_browsers", type_="primary")
    op.create_primary_key(op.f("pk_thread_browsers"), "thread_browsers", ["thread_id", "browser_id"])
    op.add_column("browser_operations", sa.Column("execution_id", sa.String(length=72), nullable=True))
    op.create_foreign_key(
        op.f("fk_browser_operations_execution_id_tool_executions"),
        "browser_operations",
        "tool_executions",
        ["execution_id"],
        ["id"],
        ondelete="CASCADE",
    )
    # Retained-result cleanup deletes execution rows individually; index the sparse cascade key.
    op.create_index(
        "ix_browser_operations_execution_id",
        "browser_operations",
        ["execution_id"],
        unique=False,
        postgresql_where=sa.text("execution_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.execute("LOCK TABLE runs, thread_browsers, schedules, schedule_occurrences IN ACCESS EXCLUSIVE MODE")
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM thread_browsers WHERE position <> 0)
                OR EXISTS (SELECT 1 FROM runs WHERE jsonb_array_length(browser_bindings) > 0)
                OR EXISTS (SELECT 1 FROM schedules WHERE invocation ? 'browser_bindings')
                OR EXISTS (SELECT 1 FROM schedule_occurrences WHERE snapshot->'invocation' ? 'browser_bindings')
            THEN RAISE EXCEPTION 'Cannot downgrade with ordered browser bindings'; END IF;
        END $$
    """)
    op.drop_constraint(
        op.f("fk_browser_operations_execution_id_tool_executions"), "browser_operations", type_="foreignkey"
    )
    op.drop_index("ix_browser_operations_execution_id", table_name="browser_operations")
    op.drop_column("browser_operations", "execution_id")
    op.drop_constraint(op.f("pk_thread_browsers"), "thread_browsers", type_="primary")
    op.create_primary_key(op.f("pk_thread_browsers"), "thread_browsers", ["thread_id"])
    op.drop_constraint(op.f("ck_thread_browsers_position"), "thread_browsers", type_="check")
    op.drop_constraint(op.f("uq_thread_browsers_thread_id_position"), "thread_browsers", type_="unique")
    op.drop_column("thread_browsers", "position")
    _stamp(plural=False)
    op.drop_column("runs", "browser_bindings")
