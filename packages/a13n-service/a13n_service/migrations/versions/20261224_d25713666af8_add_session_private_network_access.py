"""add session private network access

Revision ID: d25713666af8
Revises: 8f99cb02db7a
"""

import sqlalchemy as sa
from alembic import op

revision = "d25713666af8"
down_revision = "8f99cb02db7a"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("sessions", sa.Column("private_network_access", sa.String(length=11), nullable=True))
    # All existing rows inherit; enforce writes without scanning under the DDL lock.
    op.create_check_constraint(
        op.f("ck_sessions_private_network_access"),
        "sessions",
        "private_network_access IN ('deny', 'allow_local')",
        postgresql_not_valid=True,
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_sessions_private_network_access"), "sessions", type_="check")
    op.drop_column("sessions", "private_network_access")
