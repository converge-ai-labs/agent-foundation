"""index service history

Revision ID: c9c74204b25b
Revises: 597c72066170
"""

import sqlalchemy as sa
from alembic import op

revision = "c9c74204b25b"
down_revision = "597c72066170"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Keep writers online. If a concurrent build was interrupted, replace only its invalid index.
    with op.get_context().autocommit_block():
        for name, table, columns, predicate in (
            (
                "ix_findings_workspace_source_run",
                "findings",
                ["workspace_id", "source_run_id"],
                "source_run_id IS NOT NULL",
            ),
            (
                "ix_outbox_subscription_history",
                "outbox",
                ["workspace_id", "subscription_id", "created_at", "id"],
                "subscription_id IS NOT NULL",
            ),
            ("ix_schedule_occurrences_submitted", "schedule_occurrences", ["schedule_id"], "status = 'submitted'"),
        ):
            valid = op.get_bind().scalar(
                sa.text("SELECT indisvalid FROM pg_index WHERE indexrelid = to_regclass(:name)"), {"name": name}
            )
            if valid is False:
                op.drop_index(name, postgresql_concurrently=True)
            op.create_index(
                name,
                table,
                columns,
                postgresql_where=sa.text(predicate),
                postgresql_concurrently=True,
                if_not_exists=True,
            )


def downgrade() -> None:
    # Keep index removal transactional if an older revision rejects the downgrade.
    op.drop_index("ix_schedule_occurrences_submitted", table_name="schedule_occurrences")
    op.drop_index("ix_outbox_subscription_history", table_name="outbox")
    op.drop_index("ix_findings_workspace_source_run", table_name="findings")
