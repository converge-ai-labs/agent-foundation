"""allow the reserved Computer thread source.

Revision ID: 8f7d888a029b
Revises: e5eb95f455e7
Create Date: 2026-12-15 12:21:05.750894+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "8f7d888a029b"
down_revision: str | Sequence[str] | None = "e5eb95f455e7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _source_check(*, computer: bool) -> None:
    # SQLite autogenerate does not compare changes to named CHECK expressions.
    kinds = "'agent', 'markdown', 'memory', 'live', 'bot', 'dynamic', 'acp_agent', 'app'"
    if computer:
        kinds += ", 'computer'"
    with op.batch_alter_table("thread_configuration", recreate="always") as batch:
        name = op.f("ck_thread_configuration_agent_source_kind")
        batch.drop_constraint(name, type_="check")
        batch.create_check_constraint(name, f"agent_source_kind IN ({kinds})")


def upgrade() -> None:
    _source_check(computer=True)


def downgrade() -> None:
    if (
        op.get_bind()
        .execute(sa.text("SELECT 1 FROM thread_configuration WHERE agent_source_kind = 'computer' LIMIT 1"))
        .first()
    ):
        raise RuntimeError("Cannot downgrade while Computer Thread history exists")
    _source_check(computer=False)
