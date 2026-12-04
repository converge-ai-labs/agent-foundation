"""add app owned threads and navigation visibility.

Revision ID: 46bf98e0323d
Revises: fe3f941be8bb
Create Date: 2026-12-04 01:52:19.730630+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "46bf98e0323d"
down_revision: str | Sequence[str] | None = "fe3f941be8bb"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


_INDEXES = (
    (
        "ix_thread_root_touched",
        (sa.text("coalesce(touched_at, created_at) DESC"), sa.text("thread_id DESC")),
        "+memory_scope IS NULL AND +parent_thread_id IS NULL",
    ),
    (
        "ix_thread_unread",
        ("memory_scope", "unread", "parent_thread_id", "archived", "updated_at", "thread_id"),
        "unread = 1 AND memory_scope IS NULL AND parent_thread_id IS NULL AND archived IS 0",
    ),
    (
        "ix_thread_pinned",
        (sa.text("pinned_at DESC"), sa.text("thread_id DESC")),
        "pinned_at IS NOT NULL AND +memory_scope IS NULL AND +parent_thread_id IS NULL AND archived IS 0",
    ),
)


def _create_navigation_indexes(*, visible_only: bool) -> None:
    for name, columns, predicate in _INDEXES:
        if visible_only:
            predicate += " AND hidden IS 0"
        op.create_index(name, "thread", list(columns), sqlite_where=sa.text(predicate))


def _set_source_check(*, allow_app: bool) -> None:
    kinds = "'agent', 'markdown', 'memory', 'live', 'bot', 'dynamic', 'acp_agent'"
    if allow_app:
        kinds += ", 'app'"
    with op.batch_alter_table("thread_configuration", recreate="always") as batch_op:
        batch_op.drop_constraint(op.f("ck_thread_configuration_agent_source_kind"), type_="check")
        batch_op.create_check_constraint(
            op.f("ck_thread_configuration_agent_source_kind"), f"agent_source_kind IN ({kinds})"
        )


def upgrade() -> None:
    _set_source_check(allow_app=True)
    # Direct DDL preserves existing expression indexes until explicitly replaced.
    op.add_column("thread", sa.Column("app_id", sa.String(64), nullable=True))
    op.add_column("thread", sa.Column("app_key", sa.String(128), nullable=True))
    op.add_column("thread", sa.Column("hidden", sa.Boolean(), server_default=sa.text("0"), nullable=False))
    op.create_index(
        "uq_thread_app_key",
        "thread",
        ["app_id", "app_key"],
        unique=True,
        sqlite_where=sa.text("app_id IS NOT NULL AND app_key IS NOT NULL"),
    )
    for name, _, _ in _INDEXES:
        op.drop_index(name, table_name="thread")
    _create_navigation_indexes(visible_only=True)


def downgrade() -> None:
    if op.get_bind().execute(sa.text("SELECT 1 FROM thread WHERE app_id IS NOT NULL LIMIT 1")).first():
        raise RuntimeError("Cannot downgrade while App-owned Threads exist")
    _set_source_check(allow_app=False)
    for name, _, _ in _INDEXES:
        op.drop_index(name, table_name="thread")
    op.drop_index("uq_thread_app_key", table_name="thread")
    for column in ("hidden", "app_key", "app_id"):
        op.drop_column("thread", column)
    _create_navigation_indexes(visible_only=False)
