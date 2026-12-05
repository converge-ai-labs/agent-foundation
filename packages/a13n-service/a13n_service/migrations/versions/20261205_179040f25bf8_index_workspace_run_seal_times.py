"""index workspace run seal times

Revision ID: 179040f25bf8
Revises: 0de6842d1fa9
"""

import sqlalchemy as sa
from alembic import op

revision = "179040f25bf8"
down_revision = "0de6842d1fa9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Keep Run writers online and make an interrupted concurrent build retryable.
    with op.get_context().autocommit_block():
        valid = op.get_bind().scalar(
            sa.text("SELECT indisvalid FROM pg_index WHERE indexrelid = to_regclass('ix_runs_workspace_sealed')")
        )
        if valid is False:
            op.drop_index("ix_runs_workspace_sealed", postgresql_concurrently=True)
        op.create_index(
            "ix_runs_workspace_sealed",
            "runs",
            ["workspace_id", "sealed_at", "id"],
            unique=False,
            postgresql_where=sa.text("sealed_at IS NOT NULL"),
            postgresql_concurrently=True,
            if_not_exists=True,
        )


def downgrade() -> None:
    op.drop_index("ix_runs_workspace_sealed", table_name="runs")
