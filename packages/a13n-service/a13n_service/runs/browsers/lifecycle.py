"""Short durable claims around bounded supplier calls, shared by prepare and lazy use."""

import json
from collections.abc import AsyncIterator, Iterable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Literal

import anyio
from a13n_harness import RunConfiguration
from a13n_harness.capabilities.browser.cdp import Chromium
from a13n_harness.providers.endpoint_policy import EndpointPolicy
from anyio import fail_after
from pydantic import JsonValue
from sqlalchemy import delete, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from a13n_service.app_plugins import AppActivation
from a13n_service.infra.crypto import Envelope, SecretLocation
from a13n_service.infra.db import now, short_session, transaction
from a13n_service.infra.errors import ServiceError, conflict, not_found
from a13n_service.infra.ids import new_object_id
from a13n_service.infra.outbound import discover_cdp_endpoint
from a13n_service.providers.browser.definition import (
    BrowserCheckpoint,
    BrowserProvider,
    BrowserProviderError,
    LiveBrowser,
    StagedBrowserProvider,
)
from a13n_service.providers.registry import Registry
from a13n_service.resources.providers.service import ResolvedProvider, read_provider, resolve_provider
from a13n_service.resources.providers.tables import BrowserProviderRow
from a13n_service.runs.browsers.tables import (
    BrowserBlockedRow,
    BrowserRow,
    BrowserSelectionRow,
    BrowserTabRow,
)
from a13n_service.runs.runtime import Runtime
from a13n_service.runs.tables import InboxEntryRow, RunRow, ThreadRow, ToolExecutionRow
from a13n_service.tenancy.authorize import ExecutionAuthority, Principal, WorkspaceScope, authorize
from a13n_service.tenancy.provider_access import require_provider_access


async def find(session: AsyncSession, workspace_id: str, browser_id: str, *, lock: bool = False) -> BrowserRow:
    query = select(BrowserRow).where(BrowserRow.workspace_id == workspace_id, BrowserRow.id == browser_id)
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    row = await session.scalar(query)
    if row is None:
        raise not_found("browser", browser_id)
    return row


async def lock_owners(session: AsyncSession, thread_ids: Iterable[str]) -> None:
    """Take ownership FK locks before Browser locks, matching Thread-first control operations."""
    if owners := sorted(set(thread_ids)):
        await session.execute(
            select(ThreadRow.id)
            .where(ThreadRow.id.in_(owners))
            .order_by(ThreadRow.id)
            .with_for_update(read=True, key_share=True)
        )


def usable(row: BrowserRow) -> None:
    if row.status in {"lost", "deleting", "deleted"}:
        raise conflict("browser", row.id, f"browser_{row.status}")


def protect(runtime: Runtime, row: BrowserRow, column: str, value: dict) -> dict:
    return runtime.keys.protect(
        json.dumps(value).encode(), SecretLocation(row.organization_id, "browsers", column, row.id)
    ).model_dump(mode="json")


def reveal(runtime: Runtime, row: BrowserRow, column: str, value: dict | None) -> dict:
    if value is None:
        return {}
    return json.loads(
        runtime.keys.reveal(
            Envelope.model_validate(value), SecretLocation(row.organization_id, "browsers", column, row.id)
        )
    )


def identity(runtime: Runtime, account: ResolvedProvider) -> dict:
    definition = runtime.registry.get("browser", account.type)
    return {
        "type": account.type,
        "backend": definition.backend_identity(definition.configuration_model.model_validate(account.config)),
    }


@asynccontextmanager
async def open_provider(runtime: Runtime, account: ResolvedProvider) -> AsyncIterator[BrowserProvider]:
    definition = runtime.registry.get("browser", account.type)
    with fail_after(runtime.settings.browsers.operation_seconds):
        provider = await definition.open_provider(
            account.config, account.reveal_credential(runtime.keys), runtime.endpoint_policy
        )
    try:
        yield provider
    finally:
        with anyio.CancelScope(shield=True), anyio.move_on_after(10):
            await provider.close()


async def authorize_use(
    session: AsyncSession,
    actor: Principal,
    row: BrowserRow,
    scope: WorkspaceScope,
    *,
    authority: ExecutionAuthority | None = None,
    registry: Registry | None = None,
    activation: AppActivation | None = None,
) -> None:
    authorize(actor, scope, "run", authority=authority)
    if row.source == "managed":
        assert row.provider_id is not None
        await resolve_provider(
            session,
            actor,
            BrowserProviderRow,
            scope,
            row.provider_id,
            authority=authority,
            registry=registry,
            activation=activation,
        )


def release_intent(row: BrowserRow) -> None:
    row.claim_id = row.claim_until = None
    never_created = row.status == "reserved" or (row.status == "creating" and not row.create_dispatched)
    row.status = "deleted" if never_created else "deleting"
    if row.source == "external_cdp":
        row.status = "deleted"
        row.handle = None
        row.failure = None
        row.observation_epoch += 1


async def connect_external(runtime: Runtime, state: dict, policy: EndpointPolicy) -> tuple[Chromium, str | None]:
    discovered = await discover_cdp_endpoint(
        policy, state["cdp_url"], state["headers"], timeout=min(5, runtime.settings.browsers.operation_seconds)
    )
    browser = await Chromium.connect(
        discovered.url,
        headers=state["headers"],
        timeout=runtime.settings.browsers.operation_seconds,
        discover=False,
        endpoint_policy=policy,
    )
    try:
        # Browser-only command: reject a page-level debugger socket before exposing native tools.
        await browser.send("Target.getBrowserContexts")
        return browser, discovered.runtime_id
    except BaseException:
        with anyio.CancelScope(shield=True), anyio.move_on_after(5):
            await browser.close()
        raise


@dataclass(frozen=True)
class Target:
    browser_id: str
    workspace_id: str
    generation: int
    account: ResolvedProvider | None
    recipe: dict[str, JsonValue]
    state: dict[str, JsonValue] | None = field(repr=False)


async def target(session: AsyncSession, runtime: Runtime, row: BrowserRow) -> Target:
    if row.source == "external_cdp":
        return Target(row.id, row.workspace_id, row.generation, None, {}, reveal(runtime, row, "handle", row.handle))
    assert row.provider_id is not None
    account = await read_provider(session, BrowserProviderRow, row.provider_id)
    if identity(runtime, account) != row.provider_identity:
        raise conflict("browser", row.id, "provider_identity_changed")
    return Target(
        row.id,
        row.workspace_id,
        row.generation,
        account,
        row.recipe,
        reveal(runtime, row, "handle", row.handle) if row.handle else None,
    )


async def in_use(
    session: AsyncSession,
    row: BrowserRow,
    *,
    include_control: bool = True,
    include_notices: bool = True,
) -> bool:
    if include_control and row.control != "automation":
        return True
    current = await now(session)
    retained = (
        select(ToolExecutionRow.id)
        .where(
            ToolExecutionRow.run_id == RunRow.id,
            ToolExecutionRow.completed_at.is_(None),
            ToolExecutionRow.lease_expires_at > current,
        )
        .exists()
    )
    if (
        await session.scalar(
            select(RunRow.id)
            .where(
                or_(
                    RunRow.browser_bindings.contains([{"browser_id": row.id}]),
                    RunRow.browser_bindings.is_(None) & (RunRow.browser_binding["browser_id"].astext == row.id),
                ),
                or_(RunRow.status.in_(("accepted", "running", "waiting")), retained),
            )
            .limit(1)
        )
        is not None
    ):
        return True
    if not include_notices:
        return False
    return (
        await session.scalar(
            select(BrowserBlockedRow.id)
            .outerjoin(InboxEntryRow, InboxEntryRow.id == BrowserBlockedRow.entry_id)
            .where(
                BrowserBlockedRow.browser_id == row.id,
                BrowserBlockedRow.generation == row.generation,
                BrowserBlockedRow.episode == row.episode,
                BrowserBlockedRow.suppressed.is_(False),
                or_(BrowserBlockedRow.entry_id.is_(None), InboxEntryRow.status.in_(("pending", "assigned"))),
                BrowserBlockedRow.expires_at > current,
            )
            .limit(1)
        )
        is not None
    )


async def expire(session: AsyncSession, row: BrowserRow) -> bool:
    """End availability at the supplier deadline without pretending uncertain calls settled."""
    if row.status != "ready" or row.expires_at is None or row.expires_at > await now(session):
        return False
    await mark_lost(session, row, "browser_expired")
    return True


async def mark_lost(session: AsyncSession, row: BrowserRow, reason: str) -> None:
    row.status = "lost"
    row.failure = reason
    row.observation_epoch += 1
    clear_geometry(row)
    row.viewer = None
    await session.execute(
        update(BrowserBlockedRow).where(BrowserBlockedRow.browser_id == row.id).values(suppressed=True)
    )


def clear_geometry(row: BrowserRow) -> None:
    if row.display_size is not None or row.desktop_resize_available:
        row.display_size = None
        row.desktop_resize_available = False
        row.geometry_revision += 1


async def invalidate_runtime(session: AsyncSession, row: BrowserRow) -> None:
    """Retire exact target/control provenance; restored pages acquire no old ownership."""
    row.observation_epoch += 1
    clear_geometry(row)
    row.viewer = None
    row.viewer_id = row.controller_id = row.controller_thread_id = None
    row.control = "automation"
    row.control_expires_at = row.control_due_at = None
    row.viewer_revoked = False
    await session.execute(delete(BrowserSelectionRow).where(BrowserSelectionRow.browser_id == row.id))
    await session.execute(delete(BrowserTabRow).where(BrowserTabRow.browser_id == row.id))
    await session.execute(
        update(BrowserBlockedRow).where(BrowserBlockedRow.browser_id == row.id).values(suppressed=True)
    )


async def prepare_intent(session: AsyncSession, row: BrowserRow) -> None:
    usable(row)
    if row.status == "reserved":
        row.status = "creating"
    elif row.status == "stopped":
        row.generation += 1
        row.start_dispatched = False
        row.status = "starting"
        await invalidate_runtime(session, row)


def stop_intent(row: BrowserRow) -> None:
    row.status = "stopping"
    row.observation_epoch += 1


async def prepare(
    runtime: Runtime,
    workspace_id: str,
    browser_id: str,
    *,
    policy: EndpointPolicy | None = None,
    inspect_ready: bool = False,
    activation: AppActivation | None = None,
) -> None:
    """Start allocation once. Another caller or maintenance can complete the same intent."""
    async with transaction(runtime.storage) as session:
        row = await find(session, workspace_id, browser_id, lock=True)
        type_ = row.provider_identity.get("type") if row.source == "managed" else None
        if isinstance(type_, str):
            await require_provider_access(
                session, runtime.registry, row.organization_id, "browser", type_, activation=activation
            )
        await prepare_intent(session, row)
    if await reconcile(
        runtime, workspace_id, browser_id, policy=policy, inspect_ready=inspect_ready, activation=activation
    ):
        # A staged allocation is inert until its identity is durably recorded.
        # Continue inline so first-use callers can still get a ready Browser.
        await reconcile(
            runtime, workspace_id, browser_id, policy=policy, inspect_ready=inspect_ready, activation=activation
        )


async def reconcile(
    runtime: Runtime,
    workspace_id: str,
    browser_id: str,
    *,
    inspect_ready: bool = False,
    activation: AppActivation | None = None,
    policy: EndpointPolicy | None = None,
) -> Literal[True] | None:
    """Claim one lifecycle step. A timed-out create enters provider reconciliation."""
    claim_id = new_object_id("bclaim")
    async with transaction(runtime.storage) as session:
        row = await find(session, workspace_id, browser_id, lock=True)
        current = await now(session)
        phases = {"creating", "starting", "stopping", "deleting"}
        if inspect_ready:
            phases.update(("ready", "stopped"))
        if row.status not in phases or (row.claim_until is not None and row.claim_until > current):
            return
        if row.status == "ready" and row.control != "automation" and row.claim_id is not None:
            return  # Control owns recovery of its expired claims.
        selected = await target(session, runtime, row)
        phase, create = row.status, row.status == "creating" and not row.create_dispatched
        start = phase == "starting" and not row.start_dispatched
        if selected.account is not None and (create or start or activation is not None):
            try:
                await require_provider_access(
                    session,
                    runtime.registry,
                    row.organization_id,
                    "browser",
                    selected.account.type,
                    activation=activation,
                )
            except ServiceError as exc:
                if activation is not None or exc.code != "disabled":
                    raise
                # A disabled organization cannot dispatch new work. Keep the durable intent for re-enablement.
                return
        if phase in {"creating", "starting"} and selected.account is not None and not selected.account.enabled:
            row.failure = "browser_provider_disabled"
            return
        row.claim_id = claim_id
        row.claim_until = current + timedelta(seconds=runtime.settings.browsers.operation_seconds + 15)
        if phase == "creating":
            row.create_dispatched = True
        elif phase == "starting":
            row.start_dispatched = True
    result: LiveBrowser | BrowserCheckpoint | None = None
    failure: str | None = None
    not_dispatched = False
    rejected = False
    try:
        if selected.account is None:
            assert selected.state is not None
            if phase != "deleting":
                with fail_after(runtime.settings.browsers.operation_seconds):
                    browser, runtime_id = await connect_external(
                        runtime, selected.state, policy or runtime.endpoint_policy
                    )
                    with anyio.CancelScope(shield=True), anyio.move_on_after(5):
                        await browser.close()
                result = LiveBrowser(selected.state, runtime_id=runtime_id)
        else:
            async with open_provider(runtime, selected.account) as provider:
                with fail_after(runtime.settings.browsers.operation_seconds):
                    if phase == "deleting":
                        result = await provider.delete(browser_id, selected.state)
                    elif phase == "stopping":
                        assert selected.state is not None
                        result = await provider.stop(browser_id, selected.state)
                    elif start or (phase == "starting" and isinstance(provider, StagedBrowserProvider)):
                        assert selected.state is not None
                        result = await provider.start(browser_id, selected.state, generation=selected.generation)
                    elif create:
                        recipe = runtime.registry.get("browser", selected.account.type).recipe_model.model_validate(
                            selected.recipe
                        )
                        result = await provider.create(browser_id, recipe)
                    elif phase == "creating" and isinstance(provider, StagedBrowserProvider):
                        recipe = runtime.registry.get("browser", selected.account.type).recipe_model.model_validate(
                            selected.recipe
                        )
                        result = await provider.reconcile_create(browser_id, selected.state, recipe=recipe)
                    else:
                        result = await provider.inspect(browser_id, selected.state)
                        if result is None and phase in {"creating", "starting"}:
                            failure = f"browser_{'create' if phase == 'creating' else 'start'}_unresolved"
                        elif phase == "starting" and result is not None and result.status == "stopped":
                            failure = "browser_start_unresolved"
    except BrowserProviderError as error:
        # Provider codes are internal categories, never upstream exception text.
        failure = "browser_provider_failed"
        not_dispatched = error.certainty == "not_dispatched"
        rejected = error.certainty == "rejected"
    except Exception:
        failure = "browser_connection_failed" if selected.account is None else "browser_provider_unknown"
    async with transaction(runtime.storage) as session:
        row = await find(session, workspace_id, browser_id, lock=True)
        if row.claim_id != claim_id or row.status != phase:
            return
        # Wake a pending control action parked on this claim, preserving other dispatch reservations.
        if row.control in {"draining", "returning"} and row.control_due_at == row.claim_until:
            row.control_due_at = await now(session)
        row.claim_id = row.claim_until = None
        if row.generation != selected.generation:
            return
        row.failure = failure
        if isinstance(result, BrowserCheckpoint):
            row.handle = protect(runtime, row, "handle", result.state)
            return True
        live = result
        if failure is not None and not (
            phase == "starting"
            and failure == "browser_start_unresolved"
            and live is not None
            and live.status == "stopped"
        ):
            if phase == "creating" and create and (not_dispatched or rejected):
                row.create_dispatched = False
            elif phase == "starting" and start and not_dispatched:
                row.start_dispatched = False
            return
        if phase == "deleting":
            row.status = "deleted"
            clear_geometry(row)
            row.handle = row.viewer = None
            row.viewer_id = row.controller_id = row.controller_thread_id = None
            row.control = "automation"
            row.control_expires_at = None
        elif phase in {"ready", "stopped"} and live is None:
            await mark_lost(session, row, "browser_lost")
        else:
            assert live is not None
            if phase in {"ready", "stopped"} and live.runtime_id != row.runtime_id:
                row.generation += 1
                await invalidate_runtime(session, row)
            if live.status == "stopped" and phase != "stopped":
                await invalidate_runtime(session, row)
            row.handle = protect(runtime, row, "handle", live.state)
            row.runtime_id = live.runtime_id
            row.expires_at = live.expires_at
            row.status = live.status
            if live.status == "ready" and row.display_size is None:
                if live.display_size is not None or row.desktop_resize_available != live.desktop_resize_available:
                    row.display_size = live.display_size.model_dump() if live.display_size is not None else None
                    row.desktop_resize_available = live.desktop_resize_available
                    row.geometry_revision += 1
            if phase in {"creating", "starting"} and failure is None:
                row.last_used_at = await now(session)
            await expire(session, row)
    return None


async def record_external_runtime(runtime: Runtime, selected: Target, fingerprint: str | None) -> bool:
    """Publish verified discovery under the same generation fence as reconciliation."""
    async with transaction(runtime.storage) as session:
        row = await find(session, selected.workspace_id, selected.browser_id, lock=True)
        if row.generation != selected.generation or row.status != "ready":
            return False
        if row.runtime_id == fingerprint:
            return True
        row.runtime_id = fingerprint
        row.generation += 1
        await invalidate_runtime(session, row)
        return False


async def ready_target(
    runtime: Runtime,
    workspace_id: str,
    browser_id: str,
    *,
    configuration: RunConfiguration | None = None,
    activation: AppActivation | None = None,
) -> Target:
    await prepare(
        runtime,
        workspace_id,
        browser_id,
        policy=runtime.endpoint_policy if configuration is None else runtime.endpoint_policy.for_run(configuration),
        activation=activation,
    )
    async with short_session(runtime.storage) as session:
        row = await find(session, workspace_id, browser_id)
        usable(row)
        if row.status != "ready":
            raise conflict("browser", browser_id, "browser_preparing")
        if row.expires_at is not None and row.expires_at <= await now(session):
            raise conflict("browser", browser_id, "browser_expired")
        selected = await target(session, runtime, row)
        if selected.account is not None:
            await require_provider_access(
                session, runtime.registry, row.organization_id, "browser", selected.account.type, activation=activation
            )
        if selected.account is not None and not selected.account.enabled:
            raise conflict("browser", browser_id, "browser_provider_disabled")
        return selected
