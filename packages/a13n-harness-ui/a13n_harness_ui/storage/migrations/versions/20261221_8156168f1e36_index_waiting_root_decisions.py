"""index waiting root decisions.

Revision ID: 8156168f1e36
Revises: 20a6ac274bfd
Create Date: 2026-12-21 23:28:34.912268+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "8156168f1e36"
down_revision: str | Sequence[str] | None = "20a6ac274bfd"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply the schema change."""
    with op.batch_alter_table("thread", schema=None) as batch_op:
        batch_op.create_index(
            "ix_thread_waiting_root",
            ["memory_scope", "parent_thread_id", "thread_id"],
            unique=False,
            sqlite_where=sa.text(
                "parent_thread_id IS NULL AND memory_scope IS NULL AND archived IS 0 AND read_model_digest = continuation_digest AND read_model_schema_version = continuation_schema_version AND CASE WHEN json_valid(read_model_json) THEN json_type(read_model_json, '$.deferred_requests') END = 'object'"
            ),
        )


def downgrade() -> None:
    """Reverse the schema change when it is safe to do so."""
    with op.batch_alter_table("thread", schema=None) as batch_op:
        batch_op.drop_index("ix_thread_waiting_root")
