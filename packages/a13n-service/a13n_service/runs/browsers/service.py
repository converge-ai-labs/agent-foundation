"""Browser resource operations and desired Thread bindings."""

from collections.abc import Sequence

from pydantic import ValidationError
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from a13n_service.app_plugins import AppActivation, AppPolicy
from a13n_service.app_provenance import AppProvenance
from a13n_service.infra import cursors
from a13n_service.infra.audit import record
from a13n_service.infra.db import now, short_session, transaction
from a13n_service.infra.errors import conflict, invalid, not_found
from a13n_service.infra.http import require_match
from a13n_service.infra.ids import new_object_id
from a13n_service.infra.outbound import validate_cdp_endpoint
from a13n_service.providers.registry import Registry
from a13n_service.resources.connections.headers import normalize_headers
from a13n_service.resources.providers.service import resolve_provider
from a13n_service.resources.providers.tables import BrowserProviderRow
from a13n_service.runs.browsers import lifecycle
from a13n_service.runs.browsers.schemas import Browser, BrowserAttach, BrowserBinding, BrowserCreate, BrowserPage
from a13n_service.runs.browsers.tables import BrowserBlockedRow, BrowserRow, ThreadBrowserRow
from a13n_service.runs.runtime import Runtime
from a13n_service.runs.tables import RunRow, ThreadRow
from a13n_service.runs.threads import get_thread, require_open
from a13n_service.tenancy.access import workspace_scope
from a13n_service.tenancy.authorize import ExecutionAuthority, Principal, WorkspaceScope
from a13n_service.tenancy.provider_access import organization_policy, provider_available


def audit(session: AsyncSession, actor: Principal, row: BrowserRow, verb: str) -> None:
    record(
        session,
        WorkspaceScope(row.organization_id, row.workspace_id),
        actor_id=actor.id,
        action=f"browser.{verb}",
        target_kind="browser",
        target_id=row.id,
    )


async def insert_managed(
    session: AsyncSession,
    runtime: Runtime,
    actor: Principal,
    scope: WorkspaceScope,
    body: BrowserCreate,
    *,
    provenance: AppProvenance | None = None,
) -> BrowserRow:
    """Reserve a managed Browser within the caller's authorized transaction."""
    account = await resolve_provider(
        session, actor, BrowserProviderRow, scope, body.provider_id, registry=runtime.registry
    )
    definition = runtime.registry.get("browser", account.type)
    try:
        recipe = definition.recipe_model.model_validate(body.recipe).model_dump(mode="json")
    except ValidationError:
        raise invalid("recipe", "Recipe does not match the Browser provider schema") from None
    legacy = "idle_seconds" in body.model_fields_set
    policies = body.model_fields_set & {"stop_after_seconds", "delete_after_seconds"}
    if legacy and policies:
        raise invalid("idle_seconds", "Use legacy idle_seconds or independent stop/delete policies, not both")
    if not definition.supports_stop and "stop_after_seconds" in policies and body.stop_after_seconds is not None:
        raise invalid("stop_after_seconds", "This provider does not retain stopped Browser profiles")
    row = BrowserRow(
        id=new_object_id("browser"),
        organization_id=scope.organization_id,
        workspace_id=scope.workspace_id,
        provider_id=account.id,
        name=body.name,
        recipe=recipe,
        provider_identity=lifecycle.identity(runtime, account),
        idle_seconds=body.idle_seconds if legacy else (None if definition.supports_stop or policies else 1800),
        stop_after_seconds=body.stop_after_seconds if definition.supports_stop and not legacy else None,
        delete_after_seconds=body.delete_after_seconds if not legacy else None,
        created_by_id=actor.id,
        app_id=provenance.app_id if provenance else None,
        app_context=provenance.app_context if provenance else None,
    )
    session.add(row)
    await session.flush()
    audit(session, actor, row, "create")
    return row


async def create(runtime: Runtime, actor: Principal, workspace_id: str, body: BrowserCreate) -> Browser:
    async with transaction(runtime.storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "run")
        row = await insert_managed(session, runtime, actor, scope, body)
        browser_id = row.id
    if body.prepare:
        await lifecycle.prepare(runtime, workspace_id, browser_id)
    return await get(runtime, actor, workspace_id, browser_id)


async def attach(runtime: Runtime, actor: Principal, workspace_id: str, body: BrowserAttach) -> Browser:
    async with transaction(runtime.storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "run")
        try:
            endpoint = await validate_cdp_endpoint(runtime.endpoint_policy, body.cdp_url.get_secret_value())
            headers = normalize_headers(
                {name: value.get_secret_value() for name, value in body.headers.items()}, authentication=True
            )
        except ValueError:
            raise invalid("connection", "CDP destination or headers are not permitted") from None
        row = BrowserRow(
            id=new_object_id("browser"),
            organization_id=scope.organization_id,
            workspace_id=scope.workspace_id,
            source="external_cdp",
            provider_id=None,
            name=body.name,
            recipe={},
            provider_identity={},
            idle_seconds=body.idle_seconds,
            created_by_id=actor.id,
        )
        row.handle = lifecycle.protect(runtime, row, "handle", {"cdp_url": endpoint, "headers": headers})
        session.add(row)
        await session.flush()
        audit(session, actor, row, "attach")
        browser_id = row.id
    if body.prepare:
        await lifecycle.prepare(runtime, workspace_id, browser_id)
    return await get(runtime, actor, workspace_id, browser_id)


def _view(runtime: Runtime, row: BrowserRow, policy: AppPolicy) -> Browser:
    view = Browser.model_validate(row)
    if row.source != "managed":
        return view
    type_ = row.provider_identity.get("type")
    definition = runtime.registry.browsers.get(type_) if isinstance(type_, str) else None
    if definition is None:
        view.provider_availability = "unavailable"
    else:
        view.supports_stop = definition.supports_stop
        view.supports_viewer = definition.supports_viewer
        if not provider_available(runtime.registry, "browser", definition.type, policy):
            view.provider_availability = "app_disabled"
    return view


async def get(runtime: Runtime, actor: Principal, workspace_id: str, browser_id: str) -> Browser:
    async with short_session(runtime.storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "read")
        row = await lifecycle.find(session, workspace_id, browser_id)
        selection = (
            await organization_policy(session, scope.organization_id) if runtime.registry.app_owners else AppPolicy()
        )
        return _view(runtime, row, selection)


async def list_browsers(
    runtime: Runtime, actor: Principal, workspace_id: str, *, limit: int, cursor: str | None, app_id: str | None = None
) -> BrowserPage:
    async with short_session(runtime.storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "read")
        query = select(BrowserRow).where(BrowserRow.workspace_id == workspace_id, BrowserRow.status != "deleted")
        if app_id is not None:
            query = query.where(BrowserRow.app_id == app_id)
        rows, next_cursor = await cursors.id_page(
            session,
            query,
            BrowserRow.id,
            kind="browsers",
            owner=workspace_id if app_id is None else cursors.query_owner(workspace_id, app_id),
            limit=limit,
            cursor=cursor,
        )
        selection = (
            await organization_policy(session, scope.organization_id) if runtime.registry.app_owners else AppPolicy()
        )
        return BrowserPage(items=[_view(runtime, row, selection) for row in rows], next_cursor=next_cursor)


async def prepare(runtime: Runtime, actor: Principal, workspace_id: str, browser_id: str) -> Browser:
    async with short_session(runtime.storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "run")
        row = await lifecycle.find(session, workspace_id, browser_id)
        await lifecycle.authorize_use(session, actor, row, scope, registry=runtime.registry)
        external = row.source == "external_cdp"
    await lifecycle.prepare(runtime, workspace_id, browser_id, inspect_ready=external)
    return await get(runtime, actor, workspace_id, browser_id)


async def stop(
    runtime: Runtime, actor: Principal, workspace_id: str, browser_id: str, *, if_match: str | None
) -> Browser:
    async with transaction(runtime.storage) as session:
        await workspace_scope(session, actor, workspace_id, "write")
        row = await lifecycle.find(session, workspace_id, browser_id, lock=True)
        require_match(if_match, row.id, row.version)
        lifecycle.usable(row)
        selected = await lifecycle.target(session, runtime, row)
        if selected.account is None or not runtime.registry.get("browser", selected.account.type).supports_stop:
            raise conflict("browser", browser_id, "browser_stop_unsupported")
        if await lifecycle.in_use(session, row):
            raise conflict("browser", browser_id, "browser_in_use")
        if row.claim_until is not None and row.claim_until > await now(session):
            raise conflict("browser", browser_id, "browser_operation_pending")
        if row.status in {"reserved", "stopped"}:
            return Browser.model_validate(row)
        if row.status not in {"ready", "stopping"}:
            raise conflict("browser", browser_id, "browser_operation_pending")
        lifecycle.stop_intent(row)
        audit(session, actor, row, "stop")
    await lifecycle.reconcile(runtime, workspace_id, browser_id)
    return await get(runtime, actor, workspace_id, browser_id)


async def release(
    runtime: Runtime, actor: Principal, workspace_id: str, browser_id: str, *, if_match: str | None
) -> Browser:
    async with transaction(runtime.storage) as session:
        await workspace_scope(session, actor, workspace_id, "write")
        row = await lifecycle.find(session, workspace_id, browser_id, lock=True)
        require_match(if_match, row.id, row.version)
        if row.status == "deleted":
            return Browser.model_validate(row)
        retiring_return = row.source == "managed" and row.control == "returning"
        if row.status != "lost" and await lifecycle.in_use(
            session,
            row,
            include_control=not retiring_return,
            include_notices=not retiring_return,
        ):
            raise conflict("browser", browser_id, "browser_in_use")
        if row.claim_until is not None and row.claim_until > await now(session):
            raise conflict("browser", browser_id, "browser_operation_pending")
        if retiring_return:
            await session.execute(
                update(BrowserBlockedRow).where(BrowserBlockedRow.browser_id == row.id).values(suppressed=True)
            )
        lifecycle.release_intent(row)
        audit(session, actor, row, "release")
    await lifecycle.reconcile(runtime, workspace_id, browser_id)
    return await get(runtime, actor, workspace_id, browser_id)


async def desired_bindings(session: AsyncSession, thread_id: str) -> list[BrowserBinding]:
    rows = await session.scalars(
        select(ThreadBrowserRow).where(ThreadBrowserRow.thread_id == thread_id).order_by(ThreadBrowserRow.position)
    )
    return [BrowserBinding.model_validate(row) for row in rows]


async def bindings(
    runtime: Runtime, actor: Principal, workspace_id: str, thread_id: str
) -> tuple[list[BrowserBinding], int]:
    async with short_session(runtime.storage) as session:
        await workspace_scope(session, actor, workspace_id, "read")
        # Read the Thread version and desired rows under one READ COMMITTED statement snapshot.
        result = await session.execute(
            select(ThreadRow.version, ThreadBrowserRow)
            .outerjoin(ThreadBrowserRow, ThreadBrowserRow.thread_id == ThreadRow.id)
            .where(ThreadRow.id == thread_id, ThreadRow.workspace_id == workspace_id)
            .order_by(ThreadBrowserRow.position)
        )
        rows = result.all()
        if not rows:
            raise not_found("thread", thread_id)
        return [BrowserBinding.model_validate(row) for _, row in rows if row is not None], rows[0][0]


async def _lock_bindings(
    session: AsyncSession,
    actor: Principal,
    scope: WorkspaceScope,
    selected: Sequence[BrowserBinding],
    *,
    authority: ExecutionAuthority | None = None,
    previous: Sequence[BrowserBinding] = (),
    registry: Registry | None = None,
    activation: AppActivation | None = None,
) -> list[BrowserRow]:
    fresh = {item.browser_id for item in selected}
    locked = {}
    for browser_id in sorted(fresh | {item.browser_id for item in previous}):
        row = await lifecycle.find(session, scope.workspace_id, browser_id, lock=True)
        if browser_id in fresh:
            lifecycle.usable(row)
            await lifecycle.authorize_use(
                session, actor, row, scope, authority=authority, registry=registry, activation=activation
            )
        locked[browser_id] = row
    return [locked[item.browser_id] for item in selected]


def _insert_bindings(session: AsyncSession, thread: ThreadRow, selected: Sequence[BrowserBinding]) -> None:
    session.add_all(
        ThreadBrowserRow(thread_id=thread.id, workspace_id=thread.workspace_id, position=position, **item.model_dump())
        for position, item in enumerate(selected)
    )


async def bind_initial(
    session: AsyncSession,
    actor: Principal,
    thread: ThreadRow,
    selected: Sequence[BrowserBinding],
    *,
    authority: ExecutionAuthority,
    registry: Registry | None = None,
) -> None:
    """Install desired bindings before submitting the new Thread's first input."""
    scope = WorkspaceScope(thread.organization_id, thread.workspace_id)
    rows = await _lock_bindings(session, actor, scope, selected, authority=authority, registry=registry)
    current = await now(session)
    for row in rows:
        if row.expires_at is not None and row.expires_at <= current:
            raise conflict("browser", row.id, "browser_expired")
    _insert_bindings(session, thread, selected)
    await session.flush()


async def bind(
    runtime: Runtime,
    actor: Principal,
    workspace_id: str,
    thread_id: str,
    items: list[BrowserBinding],
    *,
    if_match: str | None,
) -> int:
    async with transaction(runtime.storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "run")
        thread = await get_thread(session, workspace_id, thread_id, lock="acceptance", history=False)
        require_open(thread)
        previous = await desired_bindings(session, thread.id)
        require_match(if_match, thread.id, thread.version)
        await replace_binding(session, actor, scope, thread, items, previous=previous, registry=runtime.registry)
        return thread.version


async def replace_binding(
    session: AsyncSession,
    actor: Principal,
    scope: WorkspaceScope,
    thread: ThreadRow,
    selected: list[BrowserBinding],
    *,
    previous: list[BrowserBinding],
    registry: Registry | None = None,
) -> None:
    await _lock_bindings(session, actor, scope, selected, previous=previous, registry=registry)
    if previous != selected:
        await session.execute(delete(ThreadBrowserRow).where(ThreadBrowserRow.thread_id == thread.id))
        _insert_bindings(session, thread, selected)
        changed = {item.browser_id for item in previous if item not in selected}
        if changed:
            await session.execute(
                update(BrowserBlockedRow)
                .where(BrowserBlockedRow.thread_id == thread.id, BrowserBlockedRow.browser_id.in_(changed))
                .values(suppressed=True)
            )
    thread.updated_at = await now(session)
    await session.flush()


async def freeze(
    session: AsyncSession,
    actor: Principal,
    thread: ThreadRow,
    authority: ExecutionAuthority,
    *,
    inherited: RunRow | None = None,
    handback_origin: RunRow | None = None,
    registry: Registry | None = None,
    activation: AppActivation | None = None,
) -> list[dict]:
    """Freeze desired state, the exact resumed snapshot, or the handback's matching subset."""
    if inherited is not None:
        selected = [BrowserBinding.model_validate(item) for item in inherited.frozen_browser_bindings]
    else:
        selected = await desired_bindings(session, thread.id)
        if handback_origin is not None:
            selected = [
                item for item in selected if item.model_dump(mode="json") in handback_origin.frozen_browser_bindings
            ]
    if selected:
        rows = await _lock_bindings(
            session,
            actor,
            WorkspaceScope(thread.organization_id, thread.workspace_id),
            selected,
            authority=authority,
            registry=registry,
            activation=activation,
        )
        current = await now(session)
        for row in rows:
            row.last_used_at = current
    return [item.model_dump(mode="json") for item in selected]
