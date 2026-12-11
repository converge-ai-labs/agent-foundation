"""Save Thread URL link status snapshots.

Revision ID: e405208f7111
Revises: 9e32c03ebd6f
Create Date: 2026-12-11 02:40:36.907176+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e405208f7111"
down_revision: str | Sequence[str] | None = "9e32c03ebd6f"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply the schema change."""
    op.add_column("thread_link", sa.Column("status_snapshot_json", sa.Text(), nullable=True))


def downgrade() -> None:
    """Reverse the schema change when it is safe to do so."""
    op.drop_column("thread_link", "status_snapshot_json")
