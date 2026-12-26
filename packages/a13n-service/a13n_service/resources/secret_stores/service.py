"""Secret stores keep endpoint and authentication changes in the same transaction."""

import asyncio
from functools import partial

from pydantic.experimental.missing_sentinel import MISSING
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from a13n_service.infra import cursors
from a13n_service.infra.crypto import KeyRing
from a13n_service.infra.db import Storage, after_commit, assign, short_session, transaction, violated_constraint
from a13n_service.infra.errors import conflict, disabled, invalid, not_found
from a13n_service.infra.http import require_match
from a13n_service.infra.ids import new_object_id
from a13n_service.providers.secret_stores.definition import SecretStoreError
from a13n_service.resources.egress_signals import notify_store
from a13n_service.resources.rows import audit_row, find_row, given, record_update
from a13n_service.resources.secret_stores.backends import SecretStores, upstream_error
from a13n_service.resources.secret_stores.schemas import (
    SecretStore,
    SecretStoreCreate,
    SecretStorePage,
    SecretStoreType,
    SecretStoreUpdate,
)
from a13n_service.resources.secret_stores.tables import SecretStoreRow
from a13n_service.tenancy.access import workspace_scope
from a13n_service.tenancy.authorize import Principal


async def list_types(
    storage: Storage, stores: SecretStores, actor: Principal, workspace_id: str
) -> list[SecretStoreType]:
    async with short_session(storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "read")
    return stores.types(scope.workspace_id)


async def list_stores(
    storage: Storage, actor: Principal, workspace_id: str, *, limit: int, cursor: str | None
) -> SecretStorePage:
    async with short_session(storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "read")
        rows, next_cursor = await cursors.keyset_page(
            session,
            select(SecretStoreRow).where(SecretStoreRow.workspace_id == scope.workspace_id),
            (SecretStoreRow.created_at, SecretStoreRow.id),
            kind="secret_stores",
            owner=scope.workspace_id,
            cursor=cursor,
            limit=limit,
            newest_first=True,
        )
        return SecretStorePage(items=[SecretStore.model_validate(row) for row in rows], next_cursor=next_cursor)


async def get_store(storage: Storage, actor: Principal, workspace_id: str, store_id: str) -> SecretStore:
    async with short_session(storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "read")
        return SecretStore.model_validate(await find_row(session, actor, SecretStoreRow, scope, store_id, "read"))


async def create_store(
    storage: Storage, stores: SecretStores, keys: KeyRing, actor: Principal, workspace_id: str, body: SecretStoreCreate
) -> SecretStore:
    async with transaction(storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "write")
        row = SecretStoreRow(
            id=new_object_id("sstore"),
            organization_id=scope.organization_id,
            workspace_id=scope.workspace_id,
            type=body.type,
            profile=body.profile,
            name=body.name,
            description=body.description,
            enabled=body.enabled,
            created_by_id=actor.id,
            updated_by_id=actor.id,
            config={},
        )
        if body.profile is not None:
            if stores.profile(body.profile, scope.workspace_id, body.type) is None:
                raise not_found("secret_store_profile", body.profile)
        else:
            assert body.config is not MISSING and body.credential is not MISSING
            row.config = stores.validate(body.type, body.config, body.credential)
            row.credential = stores.protect(keys, row, body.credential)
        session.add(row)
        audit_row(session, actor, row, "create", {"type": row.type})
        await session.flush()
        return SecretStore.model_validate(row)


async def update_store(
    storage: Storage,
    stores: SecretStores,
    keys: KeyRing,
    redis: Redis,
    actor: Principal,
    workspace_id: str,
    store_id: str,
    body: SecretStoreUpdate,
    *,
    if_match: str | None,
) -> SecretStore:
    async with transaction(storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "write")
        row = await find_row(session, actor, SecretStoreRow, scope, store_id, "write", lock=True)
        require_match(if_match, row.id, row.version)
        values = given(body, "name", "description", "enabled")
        if body.credential is not MISSING or body.config is not MISSING:
            if row.profile is not None:
                raise conflict(row.KIND, row.id, "secret_store_profile_managed")
            if body.credential is MISSING:
                raise invalid("credential", "secret_store_credential_required")
            config = row.config if body.config is MISSING else body.config
            values["config"] = stores.validate(row.type, config, body.credential)
            values["credential"] = stores.protect(keys, row, body.credential)
        changed = assign(row, values)
        if record_update(session, actor, row, changed):
            # guard_secret_store() bumps active references' credential_version on enabled, config, or credential changes.
            await session.flush()
            if any(name in changed for name in ("enabled", "credential", "config")):
                after_commit(session, partial(notify_store, redis, row.id))
        return SecretStore.model_validate(row)


async def delete_store(
    storage: Storage, actor: Principal, workspace_id: str, store_id: str, *, if_match: str | None
) -> None:
    try:
        async with transaction(storage) as session:
            scope = await workspace_scope(session, actor, workspace_id, "write")
            row = await find_row(session, actor, SecretStoreRow, scope, store_id, "write", lock=True)
            require_match(if_match, row.id, row.version)
            # The workspace-scoped reference check is the FK itself; it also closes the concurrent create race.
            audit_row(session, actor, row, "delete", {})
            await session.delete(row)
    except IntegrityError as error:
        if violated_constraint(error) != "fk_egress_credentials_workspace_id_secret_stores":
            raise
        raise conflict(SecretStoreRow.KIND, store_id, "secret_store_in_use") from None


async def test_store(
    storage: Storage, stores: SecretStores, keys: KeyRing, actor: Principal, workspace_id: str, store_id: str
) -> None:
    async with short_session(storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "run")
        row = await find_row(session, actor, SecretStoreRow, scope, store_id, "run")
        if not row.enabled:
            raise disabled(row.KIND, row.id)
    try:
        bound = stores.bind(row)
        async with asyncio.timeout(stores.settings.operation_seconds), bound.backend(keys) as backend:
            await backend.probe()
    except TimeoutError:
        raise upstream_error(SecretStoreError("secret_store_timeout", retryable=True), "store_id") from None
    except SecretStoreError as error:
        raise upstream_error(error, "store_id") from None
