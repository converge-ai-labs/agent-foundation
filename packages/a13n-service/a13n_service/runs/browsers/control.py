"""Browser-wide human control, with durable gates before any supplier input grant."""

from datetime import datetime, timedelta

import anyio
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from a13n_service.infra.db import now, short_session, transaction
from a13n_service.infra.errors import ServiceError, conflict, invalid
from a13n_service.infra.http import require_match
from a13n_service.infra.ids import new_object_id
from a13n_service.infra.outbox import enqueue_once
from a13n_service.providers.browser.definition import ResizableBrowserProvider, ViewerGrant
from a13n_service.resources.providers.service import resolve_provider
from a13n_service.resources.providers.tables import BrowserProviderRow
from a13n_service.runs.browsers import lifecycle, service
from a13n_service.runs.browsers.schemas import Browser, BrowserTakeover, BrowserViewer, RenewControl
from a13n_service.runs.browsers.tables import BrowserBlockedRow, BrowserRow
from a13n_service.runs.runtime import Runtime
from a13n_service.runs.tables import ThreadRow
from a13n_service.tenancy.access import principal_for, workspace_scope
from a13n_service.tenancy.authorize import Principal, WorkspaceScope, authorize


def require_viewer(row: BrowserRow) -> None:
    if row.source == "external_cdp":
        raise conflict("browser", row.id, "browser_viewer_unsupported")


def lease_seconds(runtime: Runtime, requested: int | None) -> int:
    policy = runtime.settings.control
    seconds = policy.browser_control_seconds if requested is None else requested
    if not policy.browser_control_min_seconds <= seconds <= policy.browser_control_max_seconds:
        raise invalid(
            "lease_seconds",
            f"must be between {policy.browser_control_min_seconds} and {policy.browser_control_max_seconds}",
        )
    return seconds


async def takeover(
    runtime: Runtime,
    actor: Principal,
    workspace_id: str,
    browser_id: str,
    body: BrowserTakeover,
    *,
    if_match: str | None,
) -> Browser:
    async with transaction(runtime.storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "run")
        # Legacy clients may supply a Thread as a viewport selection hint. It grants no control rights.
        thread_id = (
            await session.scalar(
                select(ThreadRow.id)
                .where(ThreadRow.id == body.thread_id, ThreadRow.workspace_id == workspace_id)
                .with_for_update(read=True, key_share=True)
            )
            if body.thread_id is not None
            else None
        )
        row = await lifecycle.find(session, workspace_id, browser_id, lock=True)
        require_match(if_match, row.id, row.version)
        lifecycle.usable(row)
        require_viewer(row)
        assert row.provider_id is not None
        account = await resolve_provider(
            session, actor, BrowserProviderRow, scope, row.provider_id, registry=runtime.registry
        )
        if not runtime.registry.get("browser", account.type).supports_viewer:
            raise conflict("browser", row.id, "browser_viewer_unsupported")
        if row.control != "automation":
            raise conflict("browser", row.id, "browser_control_pending")
        current = await now(session)
        row.control_expires_at = current + timedelta(seconds=lease_seconds(runtime, body.lease_seconds))
        row.control = "draining"
        lease = row.control_due_at = current + claim_window(runtime)
        row.episode += 1
        row.controller_id, row.controller_thread_id = actor.id, thread_id
        row.viewer_id = new_object_id("bview")
        row.viewer_revoked = False
        row.viewer = None
        row.observation_epoch += 1
        await session.execute(
            update(BrowserBlockedRow)
            .where(
                BrowserBlockedRow.browser_id == row.id,
            )
            .values(suppressed=True)
        )
        service.audit(session, actor, row, "takeover")
    await reconcile_reserved(runtime, workspace_id, browser_id, lease, prepare=True)
    return await service.get(runtime, actor, workspace_id, browser_id)


async def handback(
    runtime: Runtime, actor: Principal, workspace_id: str, browser_id: str, *, if_match: str | None
) -> Browser:
    async with transaction(runtime.storage) as session:
        await workspace_scope(session, actor, workspace_id, "run")
        row = await lifecycle.find(session, workspace_id, browser_id, lock=True)
        require_match(if_match, row.id, row.version)
        lifecycle.usable(row)
        require_viewer(row)
        if row.control == "automation":
            return Browser.model_validate(row)
        await return_control(session, row)
        current = await now(session)
        lease = None
        # An active provider claim still has to finish. Keep a new return intent due for maintenance.
        if (
            row.control == "returning"
            and (row.control_due_at is None or row.control_due_at <= current)
            and (row.claim_until is None or row.claim_until <= current)
        ):
            lease = row.control_due_at = current + claim_window(runtime)
        service.audit(session, actor, row, "handback")
    if lease is not None:
        await reconcile_reserved(runtime, workspace_id, browser_id, lease)
    return await service.get(runtime, actor, workspace_id, browser_id)


async def renew(runtime: Runtime, actor: Principal, workspace_id: str, browser_id: str, body: RenewControl) -> Browser:
    """Each accepted keepalive extends from database time, never from the old deadline."""
    async with transaction(runtime.storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "run")
        row = await lifecycle.find(session, workspace_id, browser_id, lock=True)
        lifecycle.usable(row)
        require_viewer(row)
        await lifecycle.authorize_use(session, actor, row, scope, registry=runtime.registry)
        current = await now(session)
        if (
            row.generation != body.generation
            or row.episode != body.episode
            or row.controller_id != actor.id
            or row.control not in {"draining", "human"}
        ):
            raise conflict("browser", browser_id, "browser_control_changed")
        previous_deadline = row.control_expires_at
        if previous_deadline is None or previous_deadline <= current:
            raise conflict("browser", browser_id, "browser_control_expired")
        if (row.expires_at is not None and row.expires_at <= current) or not await controller_allowed(
            session, runtime, row
        ):
            raise conflict("browser", browser_id, "browser_control_unavailable")
        if row.control == "human":
            grant = (
                BrowserViewer.model_validate(lifecycle.reveal(runtime, row, "viewer", row.viewer))
                if row.viewer
                else None
            )
            if grant is None or grant.expires_at <= current:
                raise conflict("browser", browser_id, "browser_viewer_expired")
        new_deadline = max(
            previous_deadline,
            current + timedelta(seconds=lease_seconds(runtime, body.lease_seconds)),
        )
        row.control_expires_at = new_deadline
        if row.control == "human" and new_deadline > previous_deadline:
            row.control_due_at = current
        await session.flush()
        result = Browser.model_validate(row)
    return result


async def return_control(session: AsyncSession, row: BrowserRow, *, may_have_granted: bool = False) -> None:
    """Shared manual/expiry intent; only a proven pre-grant cancellation avoids revocation."""
    if row.control == "draining" and row.claim_id is None and row.viewer is None and not may_have_granted:
        row.control = "automation"
        row.control_expires_at = row.control_due_at = None
        row.viewer_id = row.controller_id = row.controller_thread_id = None
        row.claim_id = row.claim_until = None
        row.observation_epoch += 1
        await session.execute(
            update(BrowserBlockedRow).where(BrowserBlockedRow.browser_id == row.id).values(suppressed=True)
        )
        return
    # Changing intent fences publication immediately; an active claim still owns its I/O window.
    if row.control != "returning":
        row.control_due_at = None
    row.control = "returning"
    row.viewer = None


def owns_claim(row: BrowserRow, claim: str, generation: int, episode: int, phase: str, current: datetime) -> bool:
    return (
        row.claim_id == claim
        and row.claim_until is not None
        and row.claim_until > current
        and row.generation == generation
        and row.episode == episode
        and row.status == "ready"
        and row.control == phase
    )


def maintenance_interval(runtime: Runtime) -> float:
    return min(runtime.settings.providers.operation_scan_seconds, 5.0)


def claim_window(runtime: Runtime) -> timedelta:
    # Provider open and operation have separate budgets; close is shielded for 10s.
    return timedelta(seconds=2 * runtime.settings.providers.operation_seconds + 25)


def recovery_window(runtime: Runtime) -> timedelta:
    # One crashed provider claim, a replacement open/operation/close, and polling slack.
    return timedelta(seconds=4 * runtime.settings.providers.operation_seconds + 35 + 2 * maintenance_interval(runtime))


def renewal_window(runtime: Runtime) -> timedelta:
    # A new short grant must leave room for crash recovery and a useful maintenance interval.
    return recovery_window(runtime) + timedelta(seconds=2 * maintenance_interval(runtime))


async def viewer(runtime: Runtime, actor: Principal, workspace_id: str, browser_id: str) -> BrowserViewer:
    async with short_session(runtime.storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "run")
        row = await lifecycle.find(session, workspace_id, browser_id)
        lifecycle.usable(row)
        require_viewer(row)
        assert row.provider_id is not None
        if row.expires_at is not None and row.expires_at <= await now(session):
            raise conflict("browser", row.id, "browser_expired")
        await resolve_provider(session, actor, BrowserProviderRow, scope, row.provider_id, registry=runtime.registry)
        current = await now(session)
        if (
            row.control != "human"
            or row.controller_id != actor.id
            or row.viewer is None
            or row.control_expires_at is None
            or row.control_expires_at <= current
            or not await controller_allowed(session, runtime, row)
        ):
            raise conflict("browser", row.id, "browser_viewer_unavailable")
        value = BrowserViewer.model_validate(lifecycle.reveal(runtime, row, "viewer", row.viewer))
        value.expires_at = min(value.expires_at, row.control_expires_at)
        if value.expires_at <= current:
            raise conflict("browser", row.id, "browser_viewer_expired")
        return value


async def controller_allowed(session: AsyncSession, runtime: Runtime, row: BrowserRow) -> bool:
    if row.controller_id is None:
        return False
    scope = WorkspaceScope(row.organization_id, row.workspace_id)
    try:
        actor = await principal_for(session, runtime.access, row.controller_id, confinement=scope)
        authorize(actor, scope, "run")
        await lifecycle.authorize_use(session, actor, row, scope)
    except ServiceError as error:
        if error.code == "unavailable":
            raise
        return False
    return True


async def reconcile_reserved(
    runtime: Runtime, workspace_id: str, browser_id: str, lease: datetime, *, prepare: bool = False
) -> None:
    try:
        # Readiness may allocate; the Browser gate and dispatch reservation are already committed.
        if prepare:
            await lifecycle.prepare(runtime, workspace_id, browser_id)
        await reconcile(runtime, workspace_id, browser_id, lease=lease)
    finally:
        with anyio.move_on_after(5, shield=True):
            async with transaction(runtime.storage) as session:
                row = await lifecycle.find(session, workspace_id, browser_id, lock=True)
                if row.control_due_at == lease:
                    current = await now(session)
                    row.control_due_at = next_control_due(runtime, row, current)


def next_control_due(runtime: Runtime, row: BrowserRow, current: datetime) -> datetime | None:
    if row.control == "automation" or row.status in {"deleted", "lost", "deleting"}:
        return None
    retry = current + timedelta(seconds=maintenance_interval(runtime))
    if row.claim_until is not None and row.claim_until > current:
        return row.claim_until
    if row.control == "human" and row.viewer and row.control_expires_at:
        grant = BrowserViewer.model_validate(lifecycle.reveal(runtime, row, "viewer", row.viewer))
        due = min(current + timedelta(seconds=30), row.control_expires_at)
        if grant.expires_at < row.control_expires_at:
            due = min(due, max(retry, grant.expires_at - recovery_window(runtime)))
        return due
    return retry


async def reconcile(runtime: Runtime, workspace_id: str, browser_id: str, *, lease: datetime | None = None) -> None:
    claim = new_object_id("bclaim")
    from a13n_service.runs.browsers.geometry import record

    async with transaction(runtime.storage) as session:
        row = await lifecycle.find(session, workspace_id, browser_id, lock=True)
        current = await now(session)
        if lease is not None and (row.control_due_at != lease or lease <= current):
            return
        if (
            row.control in {"draining", "returning"}
            and row.control_due_at is not None
            and row.control_due_at > current
            and row.control_due_at != lease
        ):
            return
        if (
            row.claim_id is not None
            and row.claim_until is not None
            and row.claim_until <= current
            and row.status == "ready"
            and row.control in {"human", "returning"}
        ):
            # A controller's expired claim may have dispatched geometry before exiting.
            row.claim_id = row.claim_until = None
            row.observation_epoch += 1
            record(row, None, row.desktop_resize_available)
        if await lifecycle.expire(session, row):
            return
        if row.control == "automation":
            return
        if row.control in {"draining", "human"}:
            previous = (
                BrowserViewer.model_validate(lifecycle.reveal(runtime, row, "viewer", row.viewer))
                if row.viewer
                else None
            )
            reason = None
            if row.control_expires_at is None or row.control_expires_at <= current:
                reason = "browser_control_expired"
            elif not await controller_allowed(session, runtime, row):
                reason = "browser_controller_unavailable"
            elif row.control == "human" and (previous is None or previous.expires_at <= current):
                reason = "browser_viewer_expired"
            if reason is not None:
                row.failure = reason
                await return_control(session, row)
            elif row.control == "human":
                assert previous is not None and row.control_expires_at is not None
                if previous.expires_at >= row.control_expires_at or previous.expires_at > current + recovery_window(
                    runtime
                ):
                    return
        if row.status != "ready" or row.control == "automation":
            return
        if row.claim_until is not None and row.claim_until > current:
            return
        selected = await lifecycle.target(session, runtime, row)
        assert selected.account is not None
        phase, generation, episode, grant_id = row.control, row.generation, row.episode, row.viewer_id
        assert grant_id is not None and selected.state is not None
        deadline = row.control_expires_at
        row.claim_id = claim
        row.claim_until = current + claim_window(runtime)
    granted: ViewerGrant | None = None
    geometry = None
    failure = None
    try:
        async with lifecycle.open_provider(runtime, selected.account) as provider:
            with anyio.fail_after(runtime.settings.providers.operation_seconds):
                if phase in {"draining", "human"}:
                    assert deadline is not None
                    if not selected.account.enabled:
                        raise conflict("browser", browser_id, "browser_provider_disabled")
                    async with transaction(runtime.storage) as session:
                        row = await lifecycle.find(session, workspace_id, browser_id, lock=True)
                        current = await now(session)
                        if not owns_claim(row, claim, generation, episode, phase, current):
                            return
                        if row.control_expires_at is None or row.control_expires_at <= current:
                            await return_control(session, row)
                            return
                        deadline = row.control_expires_at
                    granted = await provider.ensure_viewer(
                        selected.state, grant_id, episode=episode, expires_at=deadline
                    )
                else:
                    await provider.revoke_viewer(selected.state, grant_id, episode=episode)
                    if phase == "returning":
                        if isinstance(provider, ResizableBrowserProvider):
                            with anyio.move_on_after(3):
                                try:
                                    geometry = await provider.display_geometry(selected.state)
                                except Exception:
                                    pass  # An unavailable measurement does not undo verified input revocation.
    except Exception:
        failure = "browser_viewer_grant_failed" if phase in {"draining", "human"} else "browser_viewer_revoke_failed"
    async with transaction(runtime.storage) as session:
        row = await lifecycle.find(session, workspace_id, browser_id, lock=True)
        current = await now(session)
        if not owns_claim(row, claim, generation, episode, phase, current):
            # Clear only our still-current claim, never a replacement claimant's token.
            if row.claim_id == claim and row.claim_until is not None and row.claim_until > current:
                row.claim_id = row.claim_until = None
            return
        row.claim_id = row.claim_until = None
        row.failure = failure
        if phase in {"draining", "human"}:
            if failure is None:
                assert granted is not None and row.control_expires_at is not None
                if row.control_expires_at <= current:
                    failure = "browser_control_expired"
                elif not await controller_allowed(session, runtime, row):
                    failure = "browser_controller_unavailable"
                elif granted.expires_at <= current or granted.expires_at > row.control_expires_at:
                    failure = "browser_viewer_expired"
                elif granted.expires_at < row.control_expires_at and granted.expires_at <= current + renewal_window(
                    runtime
                ):
                    failure = "browser_viewer_lifetime_short"
            if failure is not None:
                row.failure = failure
                await return_control(session, row, may_have_granted=True)
                return
            assert granted is not None
            # Never replace a newer grant observation with an older URL/expiry.
            previous = (
                BrowserViewer.model_validate(lifecycle.reveal(runtime, row, "viewer", row.viewer))
                if row.viewer
                else None
            )
            if previous is not None and previous.expires_at > granted.expires_at:
                return
            row.viewer = lifecycle.protect(
                runtime,
                row,
                "viewer",
                BrowserViewer.model_validate(
                    {
                        **granted.state,
                        "url": granted.url,
                        "expires_at": granted.expires_at,
                        "episode": episode,
                        "generation": generation,
                    }
                ).model_dump(mode="json"),
            )
            row.control = "human"
            # A keepalive may have advanced the deadline while this supplier call was
            # in flight. Wake maintenance even if another lane rescheduled our lease.
            current_deadline = row.control_expires_at
            if (
                deadline is not None
                and current_deadline is not None
                and deadline < current_deadline
                and granted.expires_at < current_deadline
            ):
                row.control_due_at = current
            return
        if failure is not None:
            row.control_due_at = current + timedelta(seconds=runtime.settings.providers.operation_scan_seconds)
            return
        row.viewer_revoked = True
        if geometry is not None:
            record(row, *geometry)
        row.viewer = None
        row.viewer_id = row.controller_id = row.controller_thread_id = None
        row.control = "automation"
        row.control_expires_at = row.control_due_at = None
        row.observation_epoch += 1
        row.last_used_at = await now(session)
        for registration in await session.scalars(
            select(BrowserBlockedRow).where(
                BrowserBlockedRow.browser_id == row.id,
                BrowserBlockedRow.generation == row.generation,
                BrowserBlockedRow.episode == episode,
                BrowserBlockedRow.suppressed.is_(False),
            )
        ):
            registration.expires_at = row.last_used_at + timedelta(
                seconds=runtime.settings.control.browser_notice_seconds
            )
            await enqueue_once(
                session,
                organization_id=row.organization_id,
                workspace_id=workspace_id,
                kind="browser_handback",
                dedupe_key=registration.id,
                target={"thread_id": registration.thread_id},
                payload={
                    "registration_id": registration.id,
                    "display_size": row.display_size,
                    "geometry_revision": row.geometry_revision,
                },
            )
