"""Keep control ETags stable across viewer renewal

Revision ID: 2345760f1c86
Revises: a98b448d2732
"""

from alembic import op

revision = "2345760f1c86"
down_revision = "a98b448d2732"
branch_labels = None
depends_on = None


def _stamp(table: str, ignored: str) -> None:
    # Alembic autogenerate does not compare existing triggers. Replace only the
    # stamping predicates; both binary versions use the same columns and SQL writes.
    op.execute(f"""
        CREATE OR REPLACE TRIGGER stamp_resource BEFORE UPDATE ON {table} FOR EACH ROW
        WHEN ((to_jsonb(OLD) - '{ignored}'::text[]) IS DISTINCT FROM (to_jsonb(NEW) - '{ignored}'::text[]))
        EXECUTE FUNCTION stamp_resource()
    """)


def upgrade() -> None:
    _stamp("browsers", "{control_due_at,claim_id,claim_until,viewer}")
    _stamp("desktop_controls", "{due_at,claim_id,claim_until,viewer}")


def downgrade() -> None:
    _stamp("browsers", "{control_due_at}")
    _stamp("desktop_controls", "{due_at,claim_id,claim_until}")
