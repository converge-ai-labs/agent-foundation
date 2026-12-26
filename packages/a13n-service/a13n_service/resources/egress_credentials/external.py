"""Preflight and observe external values without retaining a database session across network I/O."""

from dataclasses import dataclass, field
from functools import partial

from redis.asyncio import Redis
from sqlalchemy import and_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from a13n_service.infra.crypto import KeyRing, SecretLocation
from a13n_service.infra.db import Storage, after_commit, short_session, transaction
from a13n_service.infra.errors import conflict, disabled, not_found
from a13n_service.providers.secret_stores.definition import SecretStoreError
from a13n_service.resources.egress_credentials.schemas import ExternalSecretRef
from a13n_service.resources.egress_credentials.tables import CredentialRow
from a13n_service.resources.egress_signals import notify
from a13n_service.resources.rows import audit_row, find_row
from a13n_service.resources.secret_stores.backends import SecretStores, upstream_error
from a13n_service.resources.secret_stores.resolver import ResolvedSecret, SecretRef, SecretResolver
from a13n_service.resources.secret_stores.tables import SecretStoreRow
from a13n_service.tenancy.access import workspace_scope
from a13n_service.tenancy.authorize import Principal, WorkspaceScope


def secret_location(row: CredentialRow, column: str = "secret_ref") -> SecretLocation:
    return SecretLocation(row.organization_id, "egress_credentials", column, row.id)


def store_join():
    return and_(
        SecretStoreRow.id == CredentialRow.secret_store_id,
        SecretStoreRow.workspace_id == CredentialRow.workspace_id,
        SecretStoreRow.organization_id == CredentialRow.organization_id,
    )


@dataclass(frozen=True, slots=True)
class Preflight:
    reference: SecretRef = field(repr=False)
    tag: str = field(repr=False)
    store_version: int

    def set_value(self, row: CredentialRow, keys: KeyRing) -> None:
        row.source = "external"
        row.value = None
        row.secret_store_id = self.reference.store_id
        row.secret_ref = keys.protect(self.reference.model_dump_json().encode(), secret_location(row)).model_dump(
            mode="json"
        )
        row.external_tag = self.tag


async def preflight(
    storage: Storage,
    stores: SecretStores,
    resolver: SecretResolver,
    actor: Principal,
    workspace_id: str,
    selection: ExternalSecretRef,
) -> Preflight:
    async with short_session(storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "write")
        row = await find_row(session, actor, SecretStoreRow, scope, selection.store_id, "write")
        if not row.enabled:
            raise disabled(row.KIND, row.id)
    reference = SecretRef.new(row.id, selection.selector())
    try:
        resolved = await resolver.external(stores.bind(row), reference)
    except SecretStoreError as error:
        raise upstream_error(error, "secret_ref") from None
    assert resolved.tag is not None
    return Preflight(reference, resolved.tag, row.version)


async def lock_store(session: AsyncSession, workspace_id: str, store_id: str, version: int) -> bool:
    """Keep a verified store enabled and unchanged through the short credential write."""
    return (
        await session.scalar(
            select(SecretStoreRow.id)
            .where(
                SecretStoreRow.workspace_id == workspace_id,
                SecretStoreRow.id == store_id,
                SecretStoreRow.enabled.is_(True),
                SecretStoreRow.version == version,
            )
            .with_for_update(read=True)
        )
        is not None
    )


async def require_current_store(session: AsyncSession, scope: WorkspaceScope, verified: Preflight | None) -> None:
    if verified is not None and not await lock_store(
        session, scope.workspace_id, verified.reference.store_id, verified.store_version
    ):
        raise conflict(SecretStoreRow.KIND, verified.reference.store_id, "secret_store_changed")


async def resolve_external(
    stores: SecretStores,
    resolver: SecretResolver,
    row: CredentialRow,
    store: SecretStoreRow,
    *,
    bypass_cache: bool = False,
) -> ResolvedSecret:
    if row.secret_ref is None or row.secret_store_id != store.id:
        raise SecretStoreError("secret_format_invalid")
    ref = resolver.open_ref(row.secret_ref, secret_location(row))
    return await resolver.external(
        stores.bind(store),
        ref,
        key=(row.id, row.credential_version, store.version),
        bypass_cache=bypass_cache,
    )


async def commit_observation(
    storage: Storage,
    redis: Redis,
    previous: CredentialRow,
    store_version: int,
    tag: str | None,
    *,
    actor: Principal | None = None,
    notify_unchanged: bool = False,
) -> CredentialRow | None:
    """CAS the observed upstream value against both credential and store versions."""
    store_id = previous.secret_store_id
    assert store_id is not None
    async with transaction(storage) as session:
        if not await lock_store(session, previous.workspace_id, store_id, store_version):
            return None
        conditions = (
            CredentialRow.id == previous.id,
            CredentialRow.workspace_id == previous.workspace_id,
            CredentialRow.state == "active",
            CredentialRow.source == "external",
            CredentialRow.credential_version == previous.credential_version,
            CredentialRow.external_tag.is_not_distinct_from(previous.external_tag),
            CredentialRow.secret_store_id == store_id,
        )
        changed = tag != previous.external_tag
        if changed:
            values = {"external_tag": tag, "credential_version": CredentialRow.credential_version + 1}
            if actor is not None:
                values["updated_by_id"] = actor.id
            row = await session.scalar(
                update(CredentialRow).where(*conditions).values(**values).returning(CredentialRow)
            )
            if row is not None:
                audit_row(session, actor, row, "refresh", {"credential_version": row.credential_version})
        else:
            row = await session.scalar(select(CredentialRow).where(*conditions))
        if row is not None and (changed or notify_unchanged):
            after_commit(session, partial(notify, redis, row.id, row.credential_version))
        return row


async def request_refresh(
    storage: Storage,
    stores: SecretStores,
    resolver: SecretResolver,
    redis: Redis,
    actor: Principal,
    workspace_id: str,
    credential_id: str,
) -> CredentialRow:
    async with short_session(storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "write")
        row = await find_row(session, actor, CredentialRow, scope, credential_id, "write")
        if row.state != "active":
            raise conflict(row.KIND, row.id, "credential_revoked")
        if row.source != "external":
            raise conflict(row.KIND, row.id, "credential_inline")
        store = await session.scalar(
            select(SecretStoreRow).where(
                SecretStoreRow.workspace_id == scope.workspace_id,
                SecretStoreRow.id == row.secret_store_id,
            )
        )
        if store is None:
            raise not_found(SecretStoreRow.KIND, row.secret_store_id or "")
        if not store.enabled:
            raise disabled(store.KIND, store.id)
    try:
        resolved = await resolve_external(stores, resolver, row, store, bypass_cache=True)
    except SecretStoreError as error:
        if error.code == "secret_not_found":
            await commit_observation(storage, redis, row, store.version, None, actor=actor)
        raise upstream_error(error, "secret_ref") from None
    assert resolved.tag is not None
    current = await commit_observation(
        storage, redis, row, store.version, resolved.tag, actor=actor, notify_unchanged=True
    )
    if current is None:
        raise conflict(row.KIND, row.id, "external_refresh_superseded")
    return current
