"""Preflight and observe external values without retaining a database session across network I/O."""

from dataclasses import dataclass, field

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
    bound = stores.bind(store)
    key = row.id, row.credential_version, store.version
    resolved = await resolver.external(bound, ref, key=key, bypass_cache=bypass_cache)
    # A fresh result can reach the burst cache before its observation commits.
    if resolved.cached and resolved.tag != row.external_tag:
        return await resolver.external(bound, ref, key=key, bypass_cache=True)
    return resolved


@dataclass(frozen=True, slots=True)
class Observation:
    row: CredentialRow
    changed: bool


async def commit_observation(
    storage: Storage,
    redis: Redis,
    resolver: SecretResolver,
    previous: CredentialRow,
    store_version: int,
    resolved: ResolvedSecret | None,
    *,
    actor: Principal | None = None,
    notify_unchanged: bool = False,
) -> Observation | None:
    """Fence every fresh observation, including a value whose tag has not changed."""
    store_id = previous.secret_store_id
    assert store_id is not None
    assert resolved is None or (resolved.tag is not None and not resolved.cached)
    tag = resolved.tag if resolved is not None else None
    async with transaction(storage) as session:
        if not await lock_store(session, previous.workspace_id, store_id, store_version):
            return None
        identity = (
            CredentialRow.id == previous.id,
            CredentialRow.workspace_id == previous.workspace_id,
            CredentialRow.state == "active",
            CredentialRow.source == "external",
            CredentialRow.secret_store_id == store_id,
        )
        changed = tag != previous.external_tag
        values = {"external_observation_version": CredentialRow.external_observation_version + 1}
        if changed:
            values.update(external_tag=tag, credential_version=CredentialRow.credential_version + 1)
            if actor is not None:
                values["updated_by_id"] = actor.id
        row = await session.scalar(
            update(CredentialRow)
            .where(
                *identity,
                CredentialRow.credential_version == previous.credential_version,
                CredentialRow.external_tag.is_not_distinct_from(previous.external_tag),
                CredentialRow.external_observation_version == previous.external_observation_version,
            )
            .values(**values)
            .returning(CredentialRow)
        )
        if row is None:
            changed = False
            row = await session.scalar(
                select(CredentialRow).where(
                    *identity,
                    CredentialRow.secret_ref == previous.secret_ref,
                    CredentialRow.external_tag.is_not_distinct_from(tag),
                    CredentialRow.external_observation_version > previous.external_observation_version,
                )
            )
            if row is None:
                return None
        if changed:
            audit_row(session, actor, row, "refresh", {"credential_version": row.credential_version})
        key = row.id, row.credential_version, store_version
        promote = resolved is not None and row.credential_version != previous.credential_version

        async def publish() -> None:
            if promote and resolved is not None:
                resolver.cache.put(key, resolved)
            if changed or notify_unchanged:
                await notify(redis, *key[:2])

        if promote or changed or notify_unchanged:
            after_commit(session, publish)
        return Observation(row, changed)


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
        if error.code != "secret_not_found":
            raise upstream_error(error, "secret_ref") from None
        resolved = None
    current = await commit_observation(
        storage, redis, resolver, row, store.version, resolved, actor=actor, notify_unchanged=True
    )
    if current is None:
        raise conflict(row.KIND, row.id, "external_refresh_superseded")
    return current.row
