"""Bind one configuration path per data root.

Revision ID: 3b2565fbf3d7
Revises: dd917ec76698
Create Date: 2026-12-19 02:46:24.312860+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "3b2565fbf3d7"
down_revision: str | Sequence[str] | None = "dd917ec76698"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply the schema change."""
    op.create_table(
        "configuration_binding",
        sa.Column("singleton_id", sa.Integer(), nullable=False),
        sa.Column("path", sa.Text(), nullable=False),
        sa.CheckConstraint("singleton_id = 1", name=op.f("ck_configuration_binding_singleton")),
        sa.PrimaryKeyConstraint("singleton_id", name=op.f("pk_configuration_binding")),
    )

    # Only the file name was retained. The first matching App supplies the directory.
    op.execute(
        "INSERT INTO configuration_binding (singleton_id, path) "
        "SELECT 1, relative_path FROM configuration_source "
        "WHERE generation_digest = (SELECT generation_digest FROM current_configuration WHERE singleton_id = 1) "
        "AND resource_kind = 'root'"
    )


def downgrade() -> None:
    raise NotImplementedError("Configuration binding is forward-only; restore a pre-upgrade backup.")
