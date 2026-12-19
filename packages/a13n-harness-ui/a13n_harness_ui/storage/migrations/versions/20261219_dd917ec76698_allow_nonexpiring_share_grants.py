"""allow nonexpiring share grants.

Revision ID: dd917ec76698
Revises: 8f7d888a029b
Create Date: 2026-12-19 00:12:20.325785+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "dd917ec76698"
down_revision: str | Sequence[str] | None = "8f7d888a029b"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Allow sharing grants with no expiry timestamp."""
    with op.batch_alter_table("share_grant", schema=None) as batch_op:
        batch_op.alter_column("expires_at", existing_type=sa.DATETIME(), nullable=True)


def downgrade() -> None:
    """A schema downgrade cannot represent shares with no expiry."""
    raise NotImplementedError("The share expiry migration is forward-only; restore a pre-upgrade backup.")
