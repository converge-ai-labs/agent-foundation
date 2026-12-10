"""save thread git branch snapshot.

Revision ID: 9e32c03ebd6f
Revises: 7e7dff662336
Create Date: 2026-12-10 07:46:49.929516+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "9e32c03ebd6f"
down_revision: str | Sequence[str] | None = "7e7dff662336"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Direct SQLite DDL preserves the expression indexes on thread.
    op.add_column("thread", sa.Column("git_branch_snapshot", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("thread", "git_branch_snapshot")
