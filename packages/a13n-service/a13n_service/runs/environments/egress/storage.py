"""Session credential references and confirmed application; callers own all write fences."""

import asyncio
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal

from a13n_harness.environment.session_recovery import RecoveryIdentityV1
from sqlalchemy import case, delete, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from a13n_service.infra.db import Storage, short_session
from a13n_service.providers.secret_stores.definition import SecretStoreError
from a13n_service.resources.egress_credentials import external
from a13n_service.resources.egress_credentials.tables import CredentialRow
from a13n_service.resources.environment_instances.session_configuration import SessionConfiguration
from a13n_service.resources.secret_stores.resolver import resolve_inline
from a13n_service.resources.secret_stores.tables import SecretStoreRow
from a13n_service.runs.environments.egress.state import Credential, Snapshot
from a13n_service.runs.environments.egress.tables import SessionCredentialRow
from a13n_service.runs.runtime import Runtime
from a13n_service.tenancy.authorize import WorkspaceScope


async def _plan(storage: Storage, scope: WorkspaceScope, configuration: SessionConfiguration):
    async with short_session(storage) as session:
        return {
            row.id: (row, store)
            for row, store in await session.execute(
                select(CredentialRow, SecretStoreRow)
                .outerjoin(SecretStoreRow, external.store_join())
                .where(
                    CredentialRow.organization_id == scope.organization_id,
                    CredentialRow.workspace_id == scope.workspace_id,
                    CredentialRow.id.in_({binding.credential_id for binding in configuration.credential_references}),
                )
            )
        }


def _removal(row: CredentialRow | None, store: SecretStoreRow | None) -> Credential | None:
    if row is None:
        return None
    if row.state != "active":
        return Credential(row.id, row.credential_version, removal="revoked")
    if row.source == "external" and (store is None or not store.enabled):
        return Credential(
            row.id, row.credential_version, store_version=store.version if store else None, removal="disabled"
        )
    return None


async def recheck(storage: Storage, scope: WorkspaceScope, snapshot: Snapshot) -> Snapshot:
    if not snapshot.credentials:
        return snapshot
    rows = await _plan(storage, scope, snapshot.configuration)
    checked = {}
    for key, previous in snapshot.credentials.items():
        row, store = rows.get(key, (None, None))
        current_store_version = store.version if store is not None else None
        if row is None:
            checked[key] = Credential(key, previous.version, removal="not_found")
        elif (removed := _removal(row, store)) is not None:
            checked[key] = removed
        elif (row.credential_version, current_store_version) == previous.fingerprint and previous.removal not in {
            "revoked",
            "disabled",
        }:
            checked[key] = previous
        elif row.source == "external" and row.external_tag is None:
            checked[key] = Credential(
                key, row.credential_version, store_version=current_store_version, removal="not_found"
            )
        else:
            # A concurrent rotation or re-enable invalidates an already resolved value.
            checked[key] = Credential(
                key,
                row.credential_version,
                store_version=current_store_version,
                error=SecretStoreError("secret_store_unavailable", retryable=True),
            )
    return Snapshot(snapshot.configuration, checked)


type Observed = dict[str, tuple[tuple[int, int | None], bool]]


async def load(
    runtime: Runtime,
    scope: WorkspaceScope,
    configuration: SessionConfiguration,
    *,
    observed: Observed | None = None,
) -> Snapshot:
    references = configuration.credential_references
    if not references:
        return Snapshot(configuration, {})
    plan = await _plan(runtime.storage, scope, configuration)
    credentials: dict[str, Credential] = {}
    pending: dict[str, asyncio.Task[Credential]] = {}
    async with asyncio.TaskGroup() as group:
        for binding in references:
            key = binding.credential_id
            row, store = plan.get(key, (None, None))
            if row is None:
                credentials[key] = Credential(key, 0, removal="not_found")
            elif not set(binding.inject_hosts) <= set(row.allowed_hosts):
                credentials[key] = Credential(
                    key, row.credential_version, error=SecretStoreError("secret_access_denied")
                )
            elif key not in credentials and key not in pending:
                previous = observed.get(key) if observed is not None else None
                refresh_missing = store is not None and (previous is None or previous[0][1] != store.version)
                pending[key] = group.create_task(_resolve(runtime, row, store, refresh_missing=refresh_missing))
    for key, task in pending.items():
        credentials.setdefault(key, task.result())
    return await recheck(runtime.storage, scope, Snapshot(configuration, credentials))


async def _resolve(
    runtime: Runtime, row: CredentialRow, store: SecretStoreRow | None, *, refresh_missing: bool
) -> Credential:
    if (removed := _removal(row, store)) is not None:
        return removed
    outcome = Credential(row.id, row.credential_version, store_version=store.version if store else None)
    absent = row.source == "external" and row.external_tag is None
    if absent and not refresh_missing:
        return replace(outcome, removal="not_found")
    try:
        if row.source == "inline":
            assert row.value is not None
            resolved = resolve_inline(runtime.keys, row.value, external.secret_location(row, "value"))
        else:
            assert store is not None
            if (
                store.profile is not None
                and runtime.secret_stores.profile(store.profile, row.workspace_id, store.type) is None
            ):
                return replace(outcome, removal="not_found")
            # Leave the owner time to apply known removals after a resolution timeout.
            async with asyncio.timeout(runtime.settings.environments.credential_sync_timeout_seconds / 2):
                resolved = await external.resolve_external(
                    runtime.secret_stores, runtime.secret_resolver, row, store, bypass_cache=absent
                )
            if not resolved.cached:
                committed = await external.commit_observation(
                    runtime.storage, runtime.redis, runtime.secret_resolver, row, store.version, resolved
                )
                if committed is None:
                    raise SecretStoreError("secret_store_unavailable", retryable=True)
                outcome = replace(outcome, version=committed.row.credential_version)
        return replace(outcome, value=resolved.value)
    except TimeoutError:
        return replace(outcome, error=SecretStoreError("secret_store_timeout", retryable=True))
    except SecretStoreError as error:
        if error.code == "secret_not_found":
            assert store is not None
            committed = await external.commit_observation(
                runtime.storage, runtime.redis, runtime.secret_resolver, row, store.version, None
            )
            if committed is None:
                return replace(outcome, error=SecretStoreError("secret_store_unavailable", retryable=True))
            return replace(outcome, version=committed.row.credential_version, removal="not_found")
        return replace(outcome, error=error)


async def register(
    session: AsyncSession,
    scope: WorkspaceScope,
    thread_id: str,
    environment_id: str,
    binding_name: str,
    version: int,
    configuration: SessionConfiguration,
) -> None:
    if not configuration.credential_references:
        return
    await session.execute(
        insert(SessionCredentialRow)
        .values(
            [
                dict(
                    organization_id=scope.organization_id,
                    workspace_id=scope.workspace_id,
                    thread_id=thread_id,
                    environment_id=environment_id,
                    binding_name=binding_name,
                    session_version=version,
                    env=binding.env,
                    credential_id=binding.credential_id,
                    inject_hosts=list(binding.inject_hosts),
                )
                for binding in configuration.credential_references
            ]
        )
        .on_conflict_do_nothing()
    )


def selection(thread_id: str, key: tuple[str, str], version: int):
    return (
        SessionCredentialRow.thread_id == thread_id,
        SessionCredentialRow.environment_id == key[0],
        SessionCredentialRow.binding_name == key[1],
        SessionCredentialRow.session_version == version,
    )


async def reset(session: AsyncSession, thread_id: str, key: tuple[str, str], version: int) -> None:
    await session.execute(
        update(SessionCredentialRow)
        .where(*selection(thread_id, key, version))
        .values(
            applied_credential_version=None,
            applied_session_id=None,
            applied_device_generation=None,
            applied_at=None,
        )
    )


async def retire(session: AsyncSession, thread_id: str, key: tuple[str, str], version: int) -> None:
    await session.execute(delete(SessionCredentialRow).where(*selection(thread_id, key, version)))


async def retire_environment(session: AsyncSession, environment_id: str) -> None:
    """The caller holds the Environment lock and has confirmed no native Sessions can remain."""
    await session.execute(delete(SessionCredentialRow).where(SessionCredentialRow.environment_id == environment_id))


async def discard_unstarted(
    session: AsyncSession, thread_id: str, key: tuple[str, str], retained_version: int | None
) -> None:
    """Before admitting a replacement, keep only references to its still-existing predecessor."""
    query = delete(SessionCredentialRow).where(
        SessionCredentialRow.thread_id == thread_id,
        SessionCredentialRow.environment_id == key[0],
        SessionCredentialRow.binding_name == key[1],
    )
    if retained_version is not None:
        query = query.where(SessionCredentialRow.session_version != retained_version)
    await session.execute(query)


async def applied(
    session: AsyncSession,
    thread_id: str,
    key: tuple[str, str],
    version: int,
    snapshot: Snapshot,
    descriptor: RecoveryIdentityV1,
) -> None:
    absent = [credential.id for credential in snapshot.credentials.values() if credential.removal == "not_found"]
    if absent:
        await session.execute(
            update(SessionCredentialRow)
            .where(*selection(thread_id, key, version), SessionCredentialRow.credential_id.in_(absent))
            .values(
                applied_credential_version=None,
                applied_session_id=None,
                applied_device_generation=None,
                applied_at=None,
            )
        )
    versions = {
        credential.id: credential.version
        for credential in snapshot.credentials.values()
        if credential.removal != "not_found"
    }
    if versions:
        await session.execute(
            update(SessionCredentialRow)
            .where(
                *selection(thread_id, key, version),
                SessionCredentialRow.credential_id.in_(versions),
            )
            .values(
                applied_credential_version=case(versions, value=SessionCredentialRow.credential_id),
                applied_session_id=descriptor.session_id,
                applied_device_generation=Decimal(descriptor.generation),
                applied_at=datetime.now(UTC),
            )
        )
