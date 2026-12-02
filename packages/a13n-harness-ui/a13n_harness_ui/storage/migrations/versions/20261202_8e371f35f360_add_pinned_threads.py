"""add pinned threads.

Revision ID: 8e371f35f360
Revises: 5b1b59a2210c
Create Date: 2026-12-02 12:57:18.935767+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "8e371f35f360"
down_revision: str | Sequence[str] | None = "5b1b59a2210c"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply the schema change."""
    # Direct DDL avoids SQLite table rebuilds that drop expression indexes.
    op.add_column("thread", sa.Column("pinned_at", sa.DateTime(), nullable=True))
    op.create_index(
        "ix_thread_pinned",
        "thread",
        [sa.text("pinned_at DESC"), sa.text("thread_id DESC")],
        sqlite_where=sa.text(
            "pinned_at IS NOT NULL AND +memory_scope IS NULL AND +parent_thread_id IS NULL AND archived IS 0"
        ),
    )


def downgrade() -> None:
    """Reverse the schema change when it is safe to do so."""
    op.drop_index("ix_thread_pinned", table_name="thread")
    op.drop_column("thread", "pinned_at")
