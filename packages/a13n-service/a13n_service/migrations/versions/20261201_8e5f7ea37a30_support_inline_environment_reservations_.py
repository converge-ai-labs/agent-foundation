"""support inline environment reservations and idle policy

Revision ID: 8e5f7ea37a30
Revises: 22283de0b1b6
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "8e5f7ea37a30"
down_revision = "22283de0b1b6"
branch_labels = None
depends_on = None


def _replace_managed_predicates(*, inline: bool) -> None:
    # Alembic does not detect changes to same-named CHECK expressions or partial-index predicates.
    for name in ("ck_environments_managed", "ck_environments_handle", "ck_environments_renewal"):
        op.drop_constraint(op.f(name), "environments", type_="check")
    op.create_check_constraint(
        op.f("ck_environments_managed"),
        "environments",
        "(kind = 'managed') = (provider_id IS NOT NULL) AND (template_id IS NULL OR kind = 'managed')"
        if inline
        else "(kind = 'managed') = (template_id IS NOT NULL) AND (template_id IS NULL) = (provider_id IS NULL)",
    )
    managed = "kind = 'managed'" if inline else "template_id IS NOT NULL"
    not_managed = "kind <> 'managed'" if inline else "template_id IS NULL"
    op.create_check_constraint(
        op.f("ck_environments_handle"),
        "environments",
        f"{not_managed} OR status NOT IN ('ready', 'starting', 'stopping', 'stopped') OR handle IS NOT NULL",
    )
    op.create_check_constraint(
        op.f("ck_environments_renewal"),
        "environments",
        f"(renew_at IS NULL AND expires_at IS NULL) OR (status = 'ready' AND {managed})",
    )
    op.drop_index("ix_environments_idle", table_name="environments")
    op.create_index(
        "ix_environments_idle",
        "environments",
        ["last_used_at"],
        postgresql_where=sa.text(f"{managed} AND status IN ('reserved', 'ready', 'stopped')"),
    )


def upgrade() -> None:
    op.add_column(
        "environments",
        sa.Column("accepted_recipe", postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        "environments",
        sa.Column("idle_policy", postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True),
    )
    op.create_check_constraint(
        op.f("ck_environments_accepted_recipe"),
        "environments",
        "(kind <> 'managed' OR template_id IS NOT NULL OR accepted_recipe IS NOT NULL)",
    )
    op.create_check_constraint(
        op.f("ck_environments_idle_policy"),
        "environments",
        "(kind <> 'managed' OR template_id IS NOT NULL OR idle_policy IS NOT NULL OR reclamation IS NOT NULL)"
        " AND (idle_policy IS NULL OR (kind = 'managed' AND reclamation IS NULL))",
    )
    _replace_managed_predicates(inline=True)


def downgrade() -> None:
    op.execute("LOCK TABLE environments IN ACCESS EXCLUSIVE MODE")
    op.execute(
        """
        DO $$ BEGIN
            IF EXISTS (
                SELECT 1 FROM environments
                WHERE (kind = 'managed' AND template_id IS NULL)
                   OR idle_policy IS NOT NULL
                   OR (handle IS NULL AND accepted_recipe IS NOT NULL AND status <> 'deleted')
            ) THEN
                RAISE EXCEPTION 'Cannot downgrade with inline environments, idle overrides, or unmaterialized recipes';
            END IF;
        END $$
        """
    )
    _replace_managed_predicates(inline=False)
    op.drop_constraint(op.f("ck_environments_idle_policy"), "environments", type_="check")
    op.drop_constraint(op.f("ck_environments_accepted_recipe"), "environments", type_="check")
    op.drop_column("environments", "idle_policy")
    op.drop_column("environments", "accepted_recipe")
