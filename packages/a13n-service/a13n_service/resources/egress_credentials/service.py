"""Credential management in short transactions; secret values never enter resource views."""

from collections.abc import Sequence
from datetime import UTC, datetime
from functools import partial

from pydantic import SecretStr
from pydantic.experimental.missing_sentinel import MISSING
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from a13n_service.infra import cursors
from a13n_service.infra.crypto import KeyRing
from a13n_service.infra.db import Storage, after_commit, assign, short_session, transaction
from a13n_service.infra.errors import at_field, conflict, invalid, not_found
from a13n_service.infra.http import require_match
from a13n_service.infra.ids import new_object_id
from a13n_service.resources.egress_credentials import external
from a13n_service.resources.egress_credentials.schemas import (
    Credential,
    CredentialCreate,
    CredentialPage,
    CredentialRotation,
    CredentialUpdate,
    SecretReference,
)
from a13n_service.resources.egress_credentials.tables import CredentialRow
from a13n_service.resources.egress_signals import notify
from a13n_service.resources.rows import audit_row, find_row, given, record_update
from a13n_service.resources.secret_stores.backends import SecretStores
from a13n_service.resources.secret_stores.resolver import SecretResolver, resolve_inline
from a13n_service.tenancy.access import workspace_scope
from a13n_service.tenancy.authorize import ExecutionAuthority, Principal, Verb, WorkspaceScope, authorize


def require_active(row: CredentialRow) -> None:
    if row.state != "active":
        raise conflict(row.KIND, row.id, "credential_revoked")


def reveal(keys: KeyRing, row: CredentialRow) -> SecretStr:
    """Reveal an inline value; Session resolution also supports external references."""
    require_active(row)
    assert row.value is not None
    return resolve_inline(keys, row.value, external.secret_location(row, "value")).value


async def validate_references(
    session: AsyncSession,
    actor: Principal,
    scope: WorkspaceScope,
    references: Sequence[SecretReference],
    *,
    verb: Verb = "run",
    authority: ExecutionAuthority | None = None,
) -> None:
    """Check one selection in a bounded read without decrypting or freezing token values."""
    if not references:
        return
    authorize(actor, scope, verb, authority=authority)
    rows = {
        row.id: row
        for row in await session.scalars(
            select(CredentialRow).where(
                CredentialRow.workspace_id == scope.workspace_id,
                CredentialRow.id.in_({binding.credential_id for binding in references}),
            )
        )
    }
    for index, binding in enumerate(references):
        with at_field(f"egress.secrets.{index}"):
            row = rows.get(binding.credential_id)
            if row is None:
                raise not_found(CredentialRow.KIND, binding.credential_id)
            require_active(row)
            if not set(binding.inject_hosts) <= set(row.allowed_hosts):
                raise invalid("inject_hosts", "Injection hosts exceed the credential's allowed hosts")


async def create_credential(
    storage: Storage,
    keys: KeyRing,
    actor: Principal,
    workspace_id: str,
    body: CredentialCreate,
    *,
    stores: SecretStores | None = None,
    resolver: SecretResolver | None = None,
) -> Credential:
    verified = None
    if body.secret_ref is not MISSING:
        assert stores is not None and resolver is not None
        verified = await external.preflight(storage, stores, resolver, actor, workspace_id, body.secret_ref)
    async with transaction(storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "write")
        await external.require_current_store(session, scope, verified)
        return await insert_credential(session, keys, actor, scope, body, verified=verified)


async def insert_credential(
    session: AsyncSession,
    keys: KeyRing,
    actor: Principal,
    scope: WorkspaceScope,
    body: CredentialCreate,
    *,
    app_id: str | None = None,
    verified: external.Preflight | None = None,
) -> Credential:
    row = CredentialRow(
        id=new_object_id("ecred"),
        organization_id=scope.organization_id,
        workspace_id=scope.workspace_id,
        name=body.name,
        description=body.description,
        allowed_hosts=list(body.allowed_hosts),
        app_id=app_id,
        created_by_id=actor.id,
        updated_by_id=actor.id,
    )
    set_value(row, keys, body, verified)
    session.add(row)
    audit_credential(session, actor, row, "create", version=1)
    await session.flush()
    return Credential.model_validate(row)


def set_value(row: CredentialRow, keys: KeyRing, body: CredentialRotation, verified: external.Preflight | None) -> None:
    if verified is not None:
        assert row.app_id is None
        verified.set_value(row, keys)
        return
    assert body.value is not MISSING
    row.source = "inline"
    row.secret_store_id = None
    row.secret_ref = None
    row.external_tag = None
    row.value = keys.protect(body.value.get_secret_value().encode(), external.secret_location(row, "value")).model_dump(
        mode="json"
    )


def audit_credential(session: AsyncSession, actor: Principal, row: CredentialRow, verb: str, *, version: int) -> None:
    details = {"app_id": row.app_id} if row.app_id is not None else {}
    audit_row(session, actor, row, verb, {**details, "credential_version": version})


def require_operator_managed(row: CredentialRow) -> None:
    if row.app_id is not None:
        raise conflict(row.KIND, row.id, "app_managed_credential")


async def list_credentials(
    storage: Storage, actor: Principal, workspace_id: str, *, limit: int, cursor: str | None, app_id: str | None = None
) -> CredentialPage:
    async with short_session(storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "read")
        query = select(CredentialRow).where(CredentialRow.workspace_id == scope.workspace_id)
        if app_id is not None:
            query = query.where(CredentialRow.app_id == app_id)
        rows, next_cursor = await cursors.keyset_page(
            session,
            query,
            (CredentialRow.created_at, CredentialRow.id),
            kind="egress_credentials",
            owner=scope.workspace_id if app_id is None else cursors.query_owner(scope.workspace_id, app_id),
            cursor=cursor,
            limit=limit,
            newest_first=True,
        )
        return CredentialPage(items=[Credential.model_validate(row) for row in rows], next_cursor=next_cursor)


async def get_credential(storage: Storage, actor: Principal, workspace_id: str, credential_id: str) -> Credential:
    async with short_session(storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "read")
        row = await find_row(session, actor, CredentialRow, scope, credential_id, "read")
        return Credential.model_validate(row)


async def update_credential(
    storage: Storage,
    actor: Principal,
    workspace_id: str,
    credential_id: str,
    body: CredentialUpdate,
    *,
    if_match: str | None,
) -> Credential:
    async with transaction(storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "write")
        row = await find_row(session, actor, CredentialRow, scope, credential_id, "write", lock=True)
        require_operator_managed(row)
        require_match(if_match, row.id, row.version)
        values = given(body, "name", "description")
        if "description" in values and values["description"] is None:
            values["description"] = ""
        if record_update(session, actor, row, assign(row, values)):
            await session.flush()
        return Credential.model_validate(row)


async def rotate_credential(
    storage: Storage,
    keys: KeyRing,
    actor: Principal,
    workspace_id: str,
    credential_id: str,
    body: CredentialRotation,
    *,
    if_match: str | None,
    redis: Redis,
    stores: SecretStores | None = None,
    resolver: SecretResolver | None = None,
) -> Credential:
    verified = None
    if body.secret_ref is not MISSING:
        assert stores is not None and resolver is not None
        async with short_session(storage) as session:
            scope = await workspace_scope(session, actor, workspace_id, "write")
            row = await find_row(session, actor, CredentialRow, scope, credential_id, "write")
            require_operator_managed(row)
            require_match(if_match, row.id, row.version)
            require_active(row)
        verified = await external.preflight(storage, stores, resolver, actor, workspace_id, body.secret_ref)
    async with transaction(storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "write")
        await external.require_current_store(session, scope, verified)
        row = await find_row(session, actor, CredentialRow, scope, credential_id, "write", lock=True)
        require_operator_managed(row)
        require_match(if_match, row.id, row.version)
        return await rotate_locked(session, keys, actor, row, body, redis=redis, verified=verified)


async def rotate_locked(
    session: AsyncSession,
    keys: KeyRing,
    actor: Principal,
    row: CredentialRow,
    body: CredentialRotation,
    *,
    redis: Redis,
    verified: external.Preflight | None = None,
) -> Credential:
    require_active(row)
    set_value(row, keys, body, verified)
    return await record_value_change(session, actor, row, "rotate", redis=redis)


async def revoke_credential(
    storage: Storage, actor: Principal, workspace_id: str, credential_id: str, *, if_match: str | None, redis: Redis
) -> Credential:
    async with transaction(storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "write")
        row = await find_row(session, actor, CredentialRow, scope, credential_id, "write", lock=True)
        require_operator_managed(row)
        require_match(if_match, row.id, row.version)
        return await revoke_locked(session, actor, row, redis=redis)


async def revoke_locked(session: AsyncSession, actor: Principal, row: CredentialRow, *, redis: Redis) -> Credential:
    require_active(row)
    row.value = None
    row.secret_store_id = None
    row.secret_ref = None
    row.external_tag = None
    row.state = "revoked"
    row.revoked_at = datetime.now(UTC)
    return await record_value_change(session, actor, row, "revoke", redis=redis)


async def record_value_change(
    session: AsyncSession, actor: Principal, row: CredentialRow, verb: str, *, redis: Redis
) -> Credential:
    row.credential_version += 1
    row.updated_by_id = actor.id
    audit_credential(session, actor, row, verb, version=row.credential_version)
    after_commit(session, partial(notify, redis, row.id, row.credential_version))
    await session.flush()
    return Credential.model_validate(row)


async def request_sync(
    storage: Storage, actor: Principal, workspace_id: str, credential_id: str, *, redis: Redis
) -> Credential:
    """Wake existing owners without changing the value, acquiring leases, or claiming application success."""
    async with transaction(storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "write")
        row = await find_row(session, actor, CredentialRow, scope, credential_id, "write")
        audit_row(session, actor, row, "sync", {"credential_version": row.credential_version})
        after_commit(session, partial(notify, redis, row.id, row.credential_version))
        return Credential.model_validate(row)
