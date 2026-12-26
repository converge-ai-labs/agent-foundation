"""Encrypted workspace credentials; Sessions retain only references and application evidence."""

from datetime import datetime
from typing import ClassVar

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from a13n_service.infra.db import Base, Stamped, identity_guarded, rules, trigger


class CredentialRow(Stamped, Base):
    __tablename__ = "egress_credentials"
    KIND: ClassVar[str] = "egress_credential"
    __table_args__ = (
        UniqueConstraint("workspace_id", "id"),
        ForeignKeyConstraint(["organization_id", "workspace_id"], ["workspaces.organization_id", "workspaces.id"]),
        ForeignKeyConstraint(["workspace_id", "secret_store_id"], ["secret_stores.workspace_id", "secret_stores.id"]),
        CheckConstraint("source IN ('inline', 'external')", name="source"),
        CheckConstraint("credential_version > 0 AND version > 0", name="versions"),
        CheckConstraint(
            "(state = 'active' AND revoked_at IS NULL AND ("
            "  (source = 'inline' AND value IS NOT NULL AND secret_store_id IS NULL AND secret_ref IS NULL AND external_tag IS NULL) OR "
            "  (source = 'external' AND value IS NULL AND secret_store_id IS NOT NULL AND secret_ref IS NOT NULL))) OR "
            "(state = 'revoked' AND revoked_at IS NOT NULL AND value IS NULL AND "
            " secret_store_id IS NULL AND secret_ref IS NULL AND external_tag IS NULL)",
            name="state",
        ),
        Index("ix_egress_credentials_workspace_created", "workspace_id", "created_at", "id"),
        Index(
            "ix_egress_credentials_secret_store",
            "workspace_id",
            "secret_store_id",
            postgresql_where=text("secret_store_id IS NOT NULL"),
        ),
        rules(
            identity_guarded("egress_credentials"),
            """
            CREATE FUNCTION guard_egress_credential() RETURNS trigger LANGUAGE plpgsql AS $$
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
            """,
            trigger("egress_credentials", "guard_egress_credential"),
            unversioned=("external_tag", "external_observation_version"),
        ),
    )
    id: Mapped[str] = mapped_column(String(72), primary_key=True)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"))
    workspace_id: Mapped[str]
    name: Mapped[str]
    description: Mapped[str]
    app_id: Mapped[str | None] = mapped_column(String(128))
    allowed_hosts: Mapped[list[str]] = mapped_column(JSONB)
    value: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    source: Mapped[str] = mapped_column(String(16), server_default=text("'inline'"))
    secret_store_id: Mapped[str | None] = mapped_column(String(72))
    secret_ref: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    external_tag: Mapped[str | None] = mapped_column(String(64))
    external_observation_version: Mapped[int] = mapped_column(BigInteger, server_default=text("0"))
    state: Mapped[str] = mapped_column(server_default=text("'active'"))
    credential_version: Mapped[int] = mapped_column(BigInteger, server_default=text("1"))
    created_by_id: Mapped[str] = mapped_column(ForeignKey("principals.id"))
    updated_by_id: Mapped[str] = mapped_column(ForeignKey("principals.id"))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
