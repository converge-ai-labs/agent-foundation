"""add thread lifecycle retention timestamps.

Revision ID: f0a2d4960b04
Revises: 3713a42381ef
Create Date: 2026-12-20 15:05:21.246859+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f0a2d4960b04"
down_revision: str | Sequence[str] | None = "3713a42381ef"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply the schema change."""
    op.add_column("deleted_thread", sa.Column("files_removed_at", sa.DateTime(), nullable=True))
    op.add_column("thread", sa.Column("archived_at", sa.DateTime(), nullable=True))
    op.add_column("thread", sa.Column("archive_grace_until", sa.DateTime(), nullable=True))
    op.add_column("thread", sa.Column("restored_at", sa.DateTime(), nullable=True))
    op.execute(
        sa.text("""
        UPDATE thread
        SET archived_at = CURRENT_TIMESTAMP,
            archive_grace_until = datetime(CURRENT_TIMESTAMP, '+7 days')
        WHERE archived = 1 AND archived_at IS NULL
    """)
    )


def downgrade() -> None:
    raise RuntimeError("Harness UI storage migrations are forward-only; restore a pre-upgrade backup.")
