"""Workspace-owned endpoints and their encrypted authentication material."""

from typing import ClassVar

from sqlalchemy import Boolean, CheckConstraint, ForeignKey, ForeignKeyConstraint, Index, String, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from a13n_service.infra.db import Base, Stamped, identity_guarded, rules, trigger


class SecretStoreRow(Stamped, Base):
    __tablename__ = "secret_stores"
    KIND: ClassVar[str] = "secret_store"
    __table_args__ = (
        UniqueConstraint("workspace_id", "id"),
        ForeignKeyConstraint(["organization_id", "workspace_id"], ["workspaces.organization_id", "workspaces.id"]),
        CheckConstraint("(profile IS NULL) = (credential IS NOT NULL)", name="authentication"),
        Index("ix_secret_stores_workspace_created", "workspace_id", "created_at", "id"),
        rules(
            identity_guarded("secret_stores"),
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
            """,
            trigger("secret_stores", "guard_secret_store"),
        ),
    )
    id: Mapped[str] = mapped_column(String(72), primary_key=True)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"))
    workspace_id: Mapped[str]
    name: Mapped[str]
    description: Mapped[str]
    type: Mapped[str] = mapped_column(String(64))
    profile: Mapped[str | None] = mapped_column(String(128))
    config: Mapped[dict] = mapped_column(JSONB)
    credential: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    enabled: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    created_by_id: Mapped[str] = mapped_column(ForeignKey("principals.id"))
    updated_by_id: Mapped[str] = mapped_column(ForeignKey("principals.id"))
