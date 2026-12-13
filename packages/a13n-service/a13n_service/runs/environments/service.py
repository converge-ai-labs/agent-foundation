"""Environment instances as workspace resources: reads, managed reservation, external target registration,
updates, stop and delete.

Stop and delete arbitrate with active use under the environment lock and only begin an operation; the provider
calls happen in the fenced lifecycle, never in the request. Registering an external target, or pointing it at a
new endpoint or token, verifies the target outside any transaction first.
"""

from datetime import timedelta

import anyio
from a13n_harness.environment.errors import EnvironmentProviderError
from a13n_harness.environment.models import COMPUTER_ACTIONS, EnvironmentError
from pydantic.experimental.missing_sentinel import MISSING
from sqlalchemy import delete, select

from a13n_service.infra import cursors
from a13n_service.infra.db import assign, now, short_session, transaction
from a13n_service.infra.errors import ServiceError, conflict, invalid
from a13n_service.infra.http import require_match
from a13n_service.infra.ids import new_object_id
from a13n_service.resources.providers.service import resolve_provider
from a13n_service.resources.providers.tables import EnvironmentProviderRow
from a13n_service.runs.environments import bootstrap_snapshots, external
from a13n_service.runs.environments.access import audit, find, require_manager, writable
from a13n_service.runs.environments.adapters import (
    Target,
    close,
    execution_connector,
    managed_target,
    provider_identity,
)
from a13n_service.runs.environments.clients.tables import ClientSettingsRow
from a13n_service.runs.environments.egress.storage import retire_environment
from a13n_service.runs.environments.events import publish_after_commit as publish_event
from a13n_service.runs.environments.lifecycle import (
    PHASES,
    begin,
    in_use,
    mounted,
    require_usable_state,
    reserve,
    reserve_inline,
    settled,
    supports,
    unusable,
)
from a13n_service.runs.environments.monitoring.bindings import Selection, select_source
from a13n_service.runs.environments.mounts import require_usable
from a13n_service.runs.environments.read_views import environment_view
from a13n_service.runs.environments.schemas import (
    ComputerCheck,
    DebugHold,
    EnvironmentPage,
    EnvironmentUpdate,
    EnvironmentView,
    ExternalTargetCreate,
    Handle,
    InlineEnvironmentCreate,
    ManagedEnvironmentCreate,
)
from a13n_service.runs.environments.tables import EnvironmentRow, ThreadEnvironmentRow
from a13n_service.runs.runtime import Runtime
from a13n_service.runs.tables import ThreadRow
from a13n_service.tenancy.access import workspace_scope
from a13n_service.tenancy.authorize import Principal
from a13n_service.tenancy.provider_access import organization_policy, require_provider_access


async def list_environments(
    runtime: Runtime,
    actor: Principal,
    workspace_id: str,
    *,
    status: str | None,
    limit: int,
    cursor: str | None,
    app_id: str | None = None,
) -> EnvironmentPage:
    """Instances of the workspace; deleted tombstones only when asked for with `status=deleted`."""
    async with short_session(runtime.storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "read")
        query = select(EnvironmentRow).where(
            EnvironmentRow.workspace_id == scope.workspace_id,
            EnvironmentRow.status == status if status is not None else EnvironmentRow.status != "deleted",
        )
        if app_id is not None:
            query = query.where(EnvironmentRow.app_id == app_id)
        filters = (status,) if app_id is None else (status, app_id)
        rows, next_cursor = await cursors.id_page(
            session,
            query,
            EnvironmentRow.id,
            kind="environments",
            owner=cursors.query_owner(scope.workspace_id, *filters),
            cursor=cursor,
            limit=limit,
        )
        policy = await organization_policy(session, scope.organization_id) if runtime.registry.app_owners else None
    items = [environment_view(row, runtime.registry, policy) for row in rows]
    await runtime.client_connections.observe(items)
    return EnvironmentPage(items=items, next_cursor=next_cursor)


async def get_environment(
    runtime: Runtime, actor: Principal, workspace_id: str, environment_id: str
) -> EnvironmentView:
    async with short_session(runtime.storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "read")
        policy = await organization_policy(session, scope.organization_id) if runtime.registry.app_owners else None
        view = environment_view(await find(session, scope, environment_id), runtime.registry, policy)
    await runtime.client_connections.observe([view])
    return view


async def reserve_environment(
    runtime: Runtime, actor: Principal, workspace_id: str, body: ManagedEnvironmentCreate | InlineEnvironmentCreate
) -> EnvironmentView:
    """Reserve a workspace-managed instance and begin the create operation that maintenance dispatches."""
    async with transaction(runtime.storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "run")
        limit = runtime.settings.environments.managed_count
        if isinstance(body, InlineEnvironmentCreate):
            environment = await reserve_inline(session, actor, scope, body, registry=runtime.registry, limit=limit)
        else:
            environment = await reserve(
                session,
                actor,
                scope,
                body.template_id,
                limit=limit,
                registry=runtime.registry,
                name=body.name,
                recipe_overrides=body.recipe_overrides.model_dump(mode="json", exclude_unset=True) or None,
                idle_policy=body.idle_policy,
            )
        await select_source(session, actor, environment, body.metrics_data_source_id, body.metrics_labels)
        await begin(session, environment, "creating")
        await session.flush()
        audit(session, actor, environment, "create")
        return environment_view(environment, runtime.registry)


async def register_external(
    runtime: Runtime, actor: Principal, workspace_id: str, body: ExternalTargetCreate
) -> EnvironmentView:
    """A private, connect-only external target: its device is verified outside any transaction, then recorded."""
    async with short_session(runtime.storage) as session:
        await workspace_scope(session, actor, workspace_id, "write")
    environment_id = new_object_id("env")
    token = body.token.get_secret_value()
    device_id = await external.verify(runtime, environment_id, body.endpoint, token, device_id=None)
    async with transaction(runtime.storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "write")
        environment = EnvironmentRow(
            id=environment_id,
            kind="external_http",
            organization_id=scope.organization_id,
            workspace_id=scope.workspace_id,
            provider_id=None,
            template_id=None,
            device_id=device_id,
            endpoint=body.endpoint,
            owner_principal_id=actor.id,
            name=body.name or device_id,
            status="ready",
            generation=0,
            created_by_id=actor.id,
        )
        await select_source(session, actor, environment, body.metrics_data_source_id, body.metrics_labels)
        environment.token = external.seal(runtime.keys, environment, token)
        session.add(environment)
        await session.flush()
        audit(session, actor, environment, "register")
        publish_event(session, runtime, environment, "ready", origin="register")
        return environment_view(environment, runtime.registry)


async def select_metrics_source(
    runtime: Runtime,
    actor: Principal,
    workspace_id: str,
    environment_id: str,
    body: Selection,
    *,
    if_match: str | None,
) -> EnvironmentView:
    async with transaction(runtime.storage) as session:
        environment = await writable(session, actor, workspace_id, environment_id, if_match)
        if environment.status == "deleted" and body.metrics_data_source_id is not None:
            raise conflict("environment", environment.id, "environment_deleted")
        if await select_source(session, actor, environment, body.metrics_data_source_id, body.metrics_labels):
            await session.flush()
            audit(session, actor, environment, "metrics_binding.update")
        return environment_view(environment, runtime.registry)


async def update_environment(
    runtime: Runtime,
    actor: Principal,
    workspace_id: str,
    environment_id: str,
    body: EnvironmentUpdate,
    *,
    if_match: str | None,
) -> EnvironmentView:
    """Change instance metadata or idle settings, or verify and replace external connection details."""
    policy_fields = {"idle_policy", "reclamation"} & body.model_fields_set
    if body.token is not MISSING:
        if policy_fields:
            raise invalid(sorted(policy_fields)[0], "Only a managed instance has lifecycle settings")
        token = body.token.get_secret_value()
        return await _reconnect(runtime, actor, workspace_id, environment_id, body, token, if_match=if_match)
    if body.endpoint is not MISSING:
        raise invalid("token", "a new endpoint needs its token")
    async with transaction(runtime.storage) as session:
        environment = await writable(session, actor, workspace_id, environment_id, if_match)
        changes: dict = {}
        if policy_fields:
            if environment.kind != "managed":
                raise conflict("environment", environment.id, "connect_only")
            if environment.status in {"deleting", "deleted"}:
                raise conflict("environment", environment.id, f"environment_{environment.status}")
            if body.idle_policy is not MISSING:
                if environment.reclamation is not None:
                    raise invalid("idle_policy", "This instance uses reclamation")
                if body.idle_policy is None and environment.template_id is None:
                    raise invalid("idle_policy", "An inline environment has no template to inherit from")
                changes["idle_policy"] = (
                    body.idle_policy.model_dump(mode="json") if body.idle_policy is not None else None
                )
            if body.reclamation is not MISSING:
                if environment.reclamation is None:
                    raise invalid(
                        "reclamation", "This update requires an existing reclamation policy and a replacement value"
                    )
                if environment.status in {"creating", "starting"}:
                    raise conflict("environment", environment.id, f"environment_{environment.status}")
                changes["reclamation"] = body.reclamation.model_dump(mode="json")
        if body.name is not MISSING:
            changes["name"] = body.name
        if assign(environment, changes):
            await session.flush()
            audit(session, actor, environment, "update")
        return environment_view(environment, runtime.registry)


async def _reconnect(
    runtime: Runtime,
    actor: Principal,
    workspace_id: str,
    environment_id: str,
    body: EnvironmentUpdate,
    token: str,
    *,
    if_match: str | None,
) -> EnvironmentView:
    """Store an external target's new endpoint or token, and its new name if any, once they reach its device.

    The device is verified outside any transaction; the precondition then holds for both the verification and the
    write.
    """
    field = "endpoint" if body.endpoint is not MISSING else "token"
    async with short_session(runtime.storage) as session:
        environment = await writable(session, actor, workspace_id, environment_id, if_match, lock=False)
        if environment.endpoint is None or environment.device_id is None:
            raise invalid(field, "only an external target has an endpoint and token")
        if environment.status == "deleted":
            raise conflict("environment", environment.id, "environment_deleted")
        endpoint = environment.endpoint if body.endpoint is MISSING else body.endpoint
        device_id = environment.device_id
    await external.verify(runtime, environment_id, endpoint, token, device_id=device_id)
    async with transaction(runtime.storage) as session:
        environment = await writable(session, actor, workspace_id, environment_id, if_match)
        environment.endpoint = endpoint
        environment.token = external.seal(runtime.keys, environment, token)
        if body.name is not MISSING:
            environment.name = body.name
        await session.flush()
        audit(session, actor, environment, "update")
        return environment_view(environment, runtime.registry)


async def set_debug_hold(
    runtime: Runtime,
    actor: Principal,
    workspace_id: str,
    environment_id: str,
    body: DebugHold,
    *,
    if_match: str | None,
) -> EnvironmentView:
    async with transaction(runtime.storage) as session:
        environment = await writable(session, actor, workspace_id, environment_id, if_match)
        if environment.kind != "managed":
            raise conflict("environment", environment.id, "connect_only")
        if environment.status in {"deleting", "deleted"}:
            raise conflict("environment", environment.id, f"environment_{environment.status}")
        environment.debug_hold_until = (
            None if body.seconds is None else await now(session) + timedelta(seconds=body.seconds)
        )
        await session.flush()
        audit(session, actor, environment, "debug_hold.update")
        return EnvironmentView.model_validate(environment)


async def stop_environment(
    runtime: Runtime, actor: Principal, workspace_id: str, environment_id: str, *, if_match: str | None
) -> EnvironmentView:
    """Begin stopping an idle ready instance; a run accepted afterwards waits for the stop, then starts it."""
    async with transaction(runtime.storage) as session:
        environment = await writable(session, actor, workspace_id, environment_id, if_match)
        if environment.kind != "managed":
            raise conflict("environment", environment.id, "connect_only")
        if environment.status != "ready":
            raise conflict("environment", environment.id, f"environment_{environment.status}")
        require_usable_state(environment)
        if environment.provider_identity is None:
            raise conflict("environment", environment.id, "environment_provider_unavailable")
        if not supports(runtime.registry.get("environment", environment.provider_identity["type"]), "stopping"):
            raise conflict("environment", environment.id, "stop_unsupported")
        if await session.scalar(select(in_use(environment.id))):
            raise conflict("environment", environment.id, "in_use")
        await begin(session, environment, "stopping", environment_hooks=runtime.environment_hooks)
        await session.flush()
        audit(session, actor, environment, "stop")
        return environment_view(environment, runtime.registry)


async def start_environment(
    runtime: Runtime, actor: Principal, workspace_id: str, environment_id: str, *, if_match: str | None
) -> EnvironmentView:
    """Begin starting a stopped instance; maintenance dispatches the fenced operation."""
    async with transaction(runtime.storage) as session:
        environment = await writable(session, actor, workspace_id, environment_id, if_match)
        if environment.kind != "managed":
            raise conflict("environment", environment.id, "connect_only")
        if environment.status != "stopped":
            raise conflict("environment", environment.id, f"environment_{environment.status}")
        require_usable_state(environment)
        if environment.provider_identity is None:
            raise conflict("environment", environment.id, "environment_provider_unavailable")
        if not runtime.registry.get("environment", environment.provider_identity["type"]).supports_stop:
            raise conflict("environment", environment.id, "start_unsupported")
        await require_provider_access(
            session, runtime.registry, environment.organization_id, "environment", environment.provider_identity["type"]
        )
        await begin(session, environment, "starting", environment_hooks=runtime.environment_hooks)
        await session.flush()
        audit(session, actor, environment, "start")
        return environment_view(environment, runtime.registry)


async def delete_environment(
    runtime: Runtime, actor: Principal, workspace_id: str, environment_id: str, *, if_match: str | None
) -> EnvironmentView:
    """Retire an instance no thread mounts and no active run uses; a managed one is destroyed by the lifecycle.

    An instance a permanent failure makes unusable, such as a lost one, also leaves the threads that mount it,
    so their next runs can use another. A different operation replaces an outstanding one only once it provably
    can no longer take effect.
    """
    async with transaction(runtime.storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "write")
        threads: list[str] = []
        if unusable(await find(session, scope, environment_id)):
            # The threads whose mounts go with it precede the instance in the lock order.
            mounting = select(ThreadEnvironmentRow.thread_id).where(
                ThreadEnvironmentRow.environment_id == environment_id
            )
            threads = list(
                await session.scalars(
                    select(ThreadRow.id).where(ThreadRow.id.in_(mounting)).order_by(ThreadRow.id).with_for_update()
                )
            )
        environment = await find(session, scope, environment_id, lock=True)
        require_match(if_match, environment.id, environment.version)
        require_manager(actor, scope, environment)
        if environment.status in {"deleting", "deleted"}:
            return environment_view(environment, runtime.registry)
        if threads and unusable(environment):
            await session.execute(
                delete(ThreadEnvironmentRow).where(
                    ThreadEnvironmentRow.environment_id == environment.id, ThreadEnvironmentRow.thread_id.in_(threads)
                )
            )
        if await session.scalar(select(mounted(environment.id))):
            raise conflict("environment", environment.id, "mounted")
        if await session.scalar(select(in_use(environment.id))):
            raise conflict("environment", environment.id, "in_use")
        if environment.status in PHASES and not settled(environment):
            raise conflict("environment", environment.id, "operation_unresolved")
        if environment.kind != "managed" or environment.provider_identity is None:
            # Nothing to destroy: an external target keeps running outside the Service, which drops its token,
            # and an unclaimed reservation never reached its provider.
            environment.status = "deleted"
            await bootstrap_snapshots.discard(session, environment.id)
            environment.operation_id = environment.operation_started_at = environment.operation_deadline = None
            environment.handle = environment.failure = environment.token = None
            environment.operation_progress = None
            publish_event(session, runtime, environment, "deleted", reason="explicit")
            if environment.kind == "managed":
                await retire_environment(session, environment.id)
            if environment.kind == "external":
                config = await session.get(ClientSettingsRow, environment.id)
                if config is not None:
                    config.token_hash = None
                    config.credential_version += 1
        elif not supports(runtime.registry.get("environment", environment.provider_identity["type"]), "deleting"):
            raise conflict("environment", environment.id, "destroy_unsupported")
        else:
            await begin(session, environment, "deleting", environment_hooks=runtime.environment_hooks)
        await session.flush()
        audit(session, actor, environment, "delete")
        return environment_view(environment, runtime.registry)


async def check_computer(runtime: Runtime, actor: Principal, workspace_id: str, environment_id: str) -> ComputerCheck:
    """Probe a ready target without starting it, observing pixels or dispatching input."""
    async with short_session(runtime.storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "run")
        environment = await find(session, scope, environment_id)
        require_usable(environment, actor.id)
        if environment.status != "ready":
            return ComputerCheck(status="not_ready")
        if environment.kind == "external":
            # Probing Computer readiness would create an execution Session outside a run.
            return ComputerCheck(status="unsupported")
        if environment.kind == "external_http":
            target = Target(environment.id, external.account(environment), {}, None)
        else:
            assert environment.provider_id is not None
            provider = await resolve_provider(
                session, actor, EnvironmentProviderRow, scope, environment.provider_id, registry=runtime.registry
            )
            if environment.provider_identity != provider_identity(runtime.registry, provider):
                raise conflict("environment", environment.id, "provider_identity_changed")
            handle = Handle.model_validate(environment.handle)
            if handle.recipe.get("execution") == "envd_ws":
                return ComputerCheck(status="unsupported")
            target = managed_target(runtime.keys, environment, provider, handle)
    execution = None
    try:
        with anyio.fail_after(runtime.settings.providers.operation_seconds):
            connector = await execution_connector(runtime, target)
            execution = await connector.open()
            computer = execution.operations.computer
            if computer is None:
                return ComputerCheck(status="unsupported")
            description = await computer.describe()
            return ComputerCheck(
                status="checked",
                observe_ready=description.observe_ready,
                input_ready=description.input_ready,
                display_count=len(description.targets),
                operations=sorted(execution.descriptor.permissions.operations & COMPUTER_ACTIONS),
            )
    except (EnvironmentProviderError, EnvironmentError, TimeoutError) as error:
        raise ServiceError(
            "unavailable",
            "The desktop could not be checked",
            {"reason": "environment_timeout" if isinstance(error, TimeoutError) else error.code},
        ) from None
    finally:
        if execution is not None:
            await close(execution)
