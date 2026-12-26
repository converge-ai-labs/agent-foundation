"""Add workspace secret stores and external egress credentials

Revision ID: a98b448d2732
Revises: d25713666af8
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "a98b448d2732"
down_revision = "d25713666af8"
branch_labels = None
depends_on = None


_OLD_EGRESS_GUARD = """
CREATE OR REPLACE FUNCTION guard_egress_credential() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                IF NEW.app_id IS DISTINCT FROM OLD.app_id
                THEN RAISE EXCEPTION 'credential App ownership is immutable'; END IF;
                IF NEW.allowed_hosts IS DISTINCT FROM OLD.allowed_hosts
                THEN RAISE EXCEPTION 'credential injection hosts are immutable'; END IF;
                IF OLD.state = 'revoked' AND ROW(NEW.state, NEW.value, NEW.revoked_at)
                    IS DISTINCT FROM ROW(OLD.state, OLD.value, OLD.revoked_at)
                THEN RAISE EXCEPTION 'credential revocation is final'; END IF;
                IF NEW.credential_version < OLD.credential_version
                    OR NEW.credential_version > OLD.credential_version + 1
                    OR (NEW.state IS DISTINCT FROM OLD.state AND NEW.credential_version <> OLD.credential_version + 1)
                THEN RAISE EXCEPTION 'invalid credential version transition'; END IF;
                RETURN NEW;
            END $$
"""

_EGRESS_GUARD = """
CREATE OR REPLACE FUNCTION guard_egress_credential() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                IF NEW.app_id IS DISTINCT FROM OLD.app_id
                THEN RAISE EXCEPTION 'credential App ownership is immutable'; END IF;
                IF NEW.allowed_hosts IS DISTINCT FROM OLD.allowed_hosts
                THEN RAISE EXCEPTION 'credential injection hosts are immutable'; END IF;
                IF OLD.state = 'revoked' AND ROW(NEW.state, NEW.source, NEW.revoked_at)
                    IS DISTINCT FROM ROW(OLD.state, OLD.source, OLD.revoked_at)
                THEN RAISE EXCEPTION 'credential revocation is final'; END IF;
                IF NEW.credential_version < OLD.credential_version
                    OR NEW.credential_version > OLD.credential_version + 1
                    OR (ROW(NEW.state, NEW.source, NEW.secret_store_id, NEW.secret_ref)
                        IS DISTINCT FROM ROW(OLD.state, OLD.source, OLD.secret_store_id, OLD.secret_ref)
                        AND NEW.credential_version <> OLD.credential_version + 1)
                THEN RAISE EXCEPTION 'invalid credential version transition'; END IF;
                RETURN NEW;
            END $$
"""


def upgrade() -> None:
    op.create_table(
        "secret_stores",
        sa.Column("id", sa.String(length=72), nullable=False),
        sa.Column("organization_id", sa.String(length=72), nullable=False),
        sa.Column("workspace_id", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("description", sa.String(), nullable=False),
        sa.Column("type", sa.String(length=64), nullable=False),
        sa.Column("profile", sa.String(length=128), nullable=True),
        sa.Column("config", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("credential", postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("created_by_id", sa.String(length=72), nullable=False),
        sa.Column("updated_by_id", sa.String(length=72), nullable=False),
        sa.Column("version", sa.BigInteger(), server_default=sa.text("1"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "(profile IS NULL) = (credential IS NOT NULL)", name=op.f("ck_secret_stores_authentication")
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"], ["principals.id"], name=op.f("fk_secret_stores_created_by_id_principals")
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "workspace_id"],
            ["workspaces.organization_id", "workspaces.id"],
            name=op.f("fk_secret_stores_organization_id_workspaces"),
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"], name=op.f("fk_secret_stores_organization_id_organizations")
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_id"], ["principals.id"], name=op.f("fk_secret_stores_updated_by_id_principals")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_secret_stores")),
        sa.UniqueConstraint("workspace_id", "id", name=op.f("uq_secret_stores_workspace_id_id")),
    )
    op.create_index(
        "ix_secret_stores_workspace_created", "secret_stores", ["workspace_id", "created_at", "id"], unique=False
    )
    op.add_column(
        "egress_credentials",
        sa.Column("source", sa.String(length=16), server_default=sa.text("'inline'"), nullable=False),
    )
    op.add_column("egress_credentials", sa.Column("secret_store_id", sa.String(length=72), nullable=True))
    op.add_column(
        "egress_credentials",
        sa.Column("secret_ref", postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True),
    )
    op.add_column("egress_credentials", sa.Column("external_tag", sa.String(length=64), nullable=True))
    op.add_column(
        "egress_credentials",
        sa.Column("external_observation_version", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
    )
    op.drop_constraint(op.f("ck_egress_credentials_state"), "egress_credentials", type_="check")
    op.create_check_constraint(
        op.f("ck_egress_credentials_source"), "egress_credentials", "source IN ('inline', 'external')"
    )
    op.create_check_constraint(
        op.f("ck_egress_credentials_state"),
        "egress_credentials",
        "(state = 'active' AND revoked_at IS NULL AND ("
        "  (source = 'inline' AND value IS NOT NULL AND secret_store_id IS NULL AND secret_ref IS NULL AND external_tag IS NULL) OR "
        "  (source = 'external' AND value IS NULL AND secret_store_id IS NOT NULL AND secret_ref IS NOT NULL))) OR "
        "(state = 'revoked' AND revoked_at IS NOT NULL AND value IS NULL AND "
        " secret_store_id IS NULL AND secret_ref IS NULL AND external_tag IS NULL)",
    )
    op.execute(_EGRESS_GUARD)
    op.execute("DROP TRIGGER stamp_resource ON egress_credentials")
    op.execute("""
        CREATE TRIGGER stamp_resource BEFORE UPDATE ON egress_credentials FOR EACH ROW
        WHEN ((to_jsonb(OLD) - '{external_tag,external_observation_version}'::text[]) IS DISTINCT FROM (to_jsonb(NEW) - '{external_tag,external_observation_version}'::text[]))
        EXECUTE FUNCTION stamp_resource()
    """)
    op.create_index(
        "ix_egress_credentials_secret_store",
        "egress_credentials",
        ["workspace_id", "secret_store_id"],
        unique=False,
        postgresql_where=sa.text("secret_store_id IS NOT NULL"),
    )
    op.create_foreign_key(
        op.f("fk_egress_credentials_workspace_id_secret_stores"),
        "egress_credentials",
        "secret_stores",
        ["workspace_id", "secret_store_id"],
        ["workspace_id", "id"],
    )
    op.execute(
        """
    CREATE TRIGGER stamp_resource BEFORE UPDATE ON secret_stores FOR EACH ROW EXECUTE FUNCTION stamp_resource()
    """
    )
    op.execute(
        """
    CREATE TRIGGER guard_identity BEFORE UPDATE ON secret_stores FOR EACH ROW EXECUTE FUNCTION guard_identity()
    """
    )
    op.execute(
        """
    CREATE FUNCTION guard_secret_store() RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN
                    IF ROW(NEW.type, NEW.profile) IS DISTINCT FROM ROW(OLD.type, OLD.profile)
                    THEN RAISE EXCEPTION 'secret store type and profile are immutable'; END IF;
                    IF OLD.profile IS NOT NULL AND ROW(NEW.config, NEW.credential) IS DISTINCT FROM ROW(OLD.config, OLD.credential)
                    THEN RAISE EXCEPTION 'secret store profile configuration is immutable'; END IF;
                    IF NEW.config IS DISTINCT FROM OLD.config AND NEW.credential IS NOT DISTINCT FROM OLD.credential
                    THEN RAISE EXCEPTION 'secret store configuration requires credential replacement'; END IF;
                    IF ROW(NEW.enabled, NEW.config, NEW.credential) IS DISTINCT FROM ROW(OLD.enabled, OLD.config, OLD.credential)
                    THEN
                        UPDATE egress_credentials SET credential_version = credential_version + 1
                        WHERE workspace_id = OLD.workspace_id AND secret_store_id = OLD.id AND state = 'active';
                    END IF;
                    RETURN NEW;
                END $$
    """
    )
    op.execute(
        """
    CREATE TRIGGER guard_secret_store BEFORE UPDATE ON secret_stores FOR EACH ROW EXECUTE FUNCTION guard_secret_store()
    """
    )


def downgrade() -> None:
    # Restore the inline state contract only after operators have rotated or revoked active references.
    op.drop_constraint(op.f("ck_egress_credentials_state"), "egress_credentials", type_="check")
    op.drop_constraint(op.f("ck_egress_credentials_source"), "egress_credentials", type_="check")
    op.create_check_constraint(
        op.f("ck_egress_credentials_state"),
        "egress_credentials",
        "(state = 'active' AND value IS NOT NULL AND revoked_at IS NULL) OR "
        "(state = 'revoked' AND value IS NULL AND revoked_at IS NOT NULL)",
    )
    op.execute(_OLD_EGRESS_GUARD)
    op.execute("DROP TRIGGER stamp_resource ON egress_credentials")
    op.execute("""
        CREATE TRIGGER stamp_resource BEFORE UPDATE ON egress_credentials FOR EACH ROW EXECUTE FUNCTION stamp_resource()
    """)
    op.drop_constraint(
        op.f("fk_egress_credentials_workspace_id_secret_stores"), "egress_credentials", type_="foreignkey"
    )
    op.drop_index(
        "ix_egress_credentials_secret_store",
        table_name="egress_credentials",
        postgresql_where=sa.text("secret_store_id IS NOT NULL"),
    )
    op.drop_column("egress_credentials", "external_observation_version")
    op.drop_column("egress_credentials", "external_tag")
    op.drop_column("egress_credentials", "secret_ref")
    op.drop_column("egress_credentials", "secret_store_id")
    op.drop_column("egress_credentials", "source")
    op.drop_index("ix_secret_stores_workspace_created", table_name="secret_stores")
    op.drop_table("secret_stores")
    op.execute(
        """
    DROP FUNCTION guard_secret_store()
    """
    )
