"""index root thread touch order.

Revision ID: 0d735ebadfef
Revises: 2f353cd18162
Create Date: 2026-11-30 09:23:54.709337+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0d735ebadfef"
down_revision: str | Sequence[str] | None = "2f353cd18162"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply the schema change."""
    # SQLite reflection cannot autogenerate changes to expression indexes.
    op.create_index(
        "ix_thread_root_touched",
        "thread",
        [sa.text("coalesce(touched_at, created_at) DESC"), sa.text("thread_id DESC")],
        sqlite_where=sa.text("+memory_scope IS NULL AND +parent_thread_id IS NULL"),
    )


def downgrade() -> None:
    """Reverse the schema change when it is safe to do so."""
    op.drop_index("ix_thread_root_touched", table_name="thread")
