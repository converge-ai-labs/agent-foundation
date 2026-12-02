"""rename inbox payload to input

Revision ID: f2de0d48f002
Revises: 73ac7d2678e2
"""

from alembic import op

revision = "f2de0d48f002"
down_revision = "73ac7d2678e2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column("inbox_entries", "payload", new_column_name="input")


def downgrade() -> None:
    op.alter_column("inbox_entries", "input", new_column_name="payload")
