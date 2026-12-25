"""Desired Thread mounts and individually frozen Run mount selections.

The frozen `runs.environment_mounts` of accepted and running runs is the durable active-use evidence that
stop and destroy check under the environment row lock; acceptance share-locks the same rows before installing it.
Desired mount edits are thread operations under the thread `If-Match`, and affect later acceptance only; a
new thread or fork takes its initial mounts through the same checks before its first acceptance.
"""

from collections.abc import Mapping, Sequence

from a13n_harness.environment.models import EnvironmentPermissionSet
from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from a13n_service.app_plugins import AppActivation
from a13n_service.app_provenance import AppProvenance
from a13n_service.infra.audit import record
from a13n_service.infra.db import Storage, short_session, transaction
from a13n_service.infra.errors import ServiceError, conflict, not_found
from a13n_service.infra.http import require_match
from a13n_service.providers.registry import Registry
from a13n_service.resources.agents import stored
from a13n_service.resources.agents.schemas import ChildEnvironmentPolicy
from a13n_service.resources.agents.service import load_revision
from a13n_service.resources.egress_credentials.service import validate_references
from a13n_service.resources.environment_instances.access import lock_environment_rows, lock_environments
from a13n_service.resources.environment_instances.access import require_usable as require_usable
from a13n_service.resources.providers.service import resolve_provider
from a13n_service.resources.providers.tables import EnvironmentProviderRow
from a13n_service.runs.environments import bindings
from a13n_service.runs.environments.clients.tables import ClientSettingsRow
from a13n_service.runs.environments.events import publish_after_commit as publish_event
from a13n_service.runs.environments.lifecycle import (
    LOST,
    confirmed_loss,
    latest_replacement,
    reserve,
    reserve_inline,
)
from a13n_service.runs.environments.read_views import mount_view
from a13n_service.runs.environments.schemas import (
    DEFAULT_MOUNT_PERMISSIONS,
    MAX_MOUNTS,
    MountCreate,
    MountPage,
    MountUpdate,
    MountView,
    SessionConfiguration,
)
from a13n_service.runs.environments.tables import EnvironmentRow, ThreadEnvironmentRow
from a13n_service.runs.runtime import Runtime
from a13n_service.runs.schemas import EnvironmentMount, RunOptions
from a13n_service.runs.tables import RunRow, SessionRow, ThreadRow
from a13n_service.runs.threads import get_thread, refresh_version, require_open
from a13n_service.tenancy.access import workspace_scope
from a13n_service.tenancy.authorize import ExecutionAuthority, Principal, WorkspaceScope

# The primary sandbox's mount name: an agent with an environment template gets one reserved at acceptance.
PRIMARY = "workspace"


def has_primary(mounts: Sequence[Mapping[str, object]]) -> bool:
    """Whether a run's frozen mount set includes the primary sandbox."""
    return any(mount["name"] == PRIMARY for mount in mounts)


async def thread_has_primary(session: AsyncSession, thread: ThreadRow) -> bool:
    """Whether the thread's desired mounts include the primary sandbox."""
    return await session.get(ThreadEnvironmentRow, (thread.id, PRIMARY)) is not None


async def primary_mount(session: AsyncSession, thread_id: str) -> EnvironmentMount | None:
    """The thread's desired mount of its primary sandbox."""
    row = await session.get(ThreadEnvironmentRow, (thread_id, PRIMARY))
    return None if row is None else await _selection(session, thread_id, row)


async def desired_mounts(session: AsyncSession, thread_id: str) -> list[ThreadEnvironmentRow]:
    return list(
        (
            await session.scalars(
                select(ThreadEnvironmentRow)
                .where(ThreadEnvironmentRow.thread_id == thread_id)
                .order_by(ThreadEnvironmentRow.name)
            )
        ).all()
    )


async def interactive_mounts(session: AsyncSession, thread: ThreadRow) -> list[EnvironmentMount]:
    """Current bindings for desktop control and handback, including a Run-only primary.

    A newer Run supersedes the temporary selection. Desired mounts remain live for
    all other names and for Threads without an explicit Run selection.
    """
    mounts = [await _selection(session, thread.id, row) for row in await desired_mounts(session, thread.id)]
    run_id = thread.current_run_id or thread.last_run_id
    run = await session.scalar(select(RunRow).where(RunRow.id == run_id)) if run_id else None
    if run is not None and stored.require(RunOptions, run.options, kind="run", id=run.id).environment is not None:
        mounts = [mount for mount in mounts if mount.name != PRIMARY]
        if run.status != "cancelled" and run.cancel_requested_at is None:
            mounts.extend(
                EnvironmentMount.model_validate(mount) for mount in run.environment_mounts if mount["name"] == PRIMARY
            )
    return mounts


def _mount(
    thread: ThreadRow,
    environment_id: str,
    name: str,
    working_directory: str | None,
    permission_ceiling: EnvironmentPermissionSet = DEFAULT_MOUNT_PERMISSIONS,
    session_binding: str = "default",
) -> ThreadEnvironmentRow:
    return ThreadEnvironmentRow(
        thread_id=thread.id,
        environment_id=environment_id,
        organization_id=thread.organization_id,
        workspace_id=thread.workspace_id,
        name=name,
        session_binding=session_binding,
        working_directory=working_directory,
        permission_ceiling=permission_ceiling.model_dump(mode="json"),
    )


async def shared_mounts(session: AsyncSession, origin: ThreadRow) -> list[MountCreate]:
    """The origin's desired mounts, which a fork shares unless it asks for fresh environments; the caller holds
    the origin thread lock."""
    return [
        MountCreate.model_validate(
            (await _selection(session, origin.id, mount)).model_dump(exclude={"session_version"})
        )
        for mount in await desired_mounts(session, origin.id)
    ]


async def adopt_mounts(session: AsyncSession, thread: ThreadRow, mounts: Sequence[EnvironmentMount]) -> None:
    """A child thread mounts its parent's: what the parent run froze when it was spawned, or later the parent thread's
    primary. The run that starts it locks and checks them."""
    for mount in mounts:
        await bindings.ensure(session, thread, mount.environment_id, mount.session_binding, mount.session_configuration)
        session.add(
            _mount(
                thread,
                mount.environment_id,
                mount.name,
                mount.working_directory,
                mount.permission_ceiling,
                mount.session_binding,
            )
        )
    await session.flush()


async def mount_environments(
    session: AsyncSession,
    thread: ThreadRow,
    mounts: Sequence[MountCreate],
    *,
    principal: Principal,
    default_session_configuration: SessionConfiguration | None = None,
    run_primary_id: str | None = None,
    registry: Registry | None = None,
    activation: AppActivation | None = None,
) -> list[ThreadEnvironmentRow]:
    """Add desired mounts under the caller's thread lock: each name and instance new to the thread, at most
    `MAX_MOUNTS` in all, and each instance usable by the principal. Lock an existing first-Run primary
    together with the desired mounts in ID order, even if it is not mounted by this call."""
    if not mounts:
        return []
    taken = await desired_mounts(session, thread.id)
    if len(taken) + len(mounts) > MAX_MOUNTS:
        raise conflict("thread", thread.id, "mount_limit", limit=MAX_MOUNTS)
    names = {mount.name for mount in taken}
    for mount in mounts:
        if mount.name in names:
            raise ServiceError(
                "already_exists", "The thread already has this mount", {"kind": "mount", "key": mount.name}
            )
        names.add(mount.name)
    ids = [mount.environment_id for mount in mounts]
    if run_primary_id is not None:
        ids.append(run_primary_id)
    locked = {
        row.id: row for row in await lock_environments(session, thread.workspace_id, ids, principal_id=principal.id)
    }
    for mount in mounts:
        await require_mount_provider(
            session, principal, locked[mount.environment_id], registry=registry, activation=activation
        )
        if mount.session_configuration is not None:
            await validate_references(
                session,
                principal,
                WorkspaceScope(thread.organization_id, thread.workspace_id),
                mount.session_configuration.credential_references,
            )
        await bindings.ensure(
            session,
            thread,
            mount.environment_id,
            mount.session_binding,
            mount.session_configuration,
            default_configuration=default_session_configuration if mount.name == PRIMARY else None,
        )
    rows = [
        _mount(
            thread,
            mount.environment_id,
            mount.name,
            mount.working_directory,
            mount.permission_ceiling,
            mount.session_binding,
        )
        for mount in mounts
    ]
    session.add_all(rows)
    await session.flush()
    return rows


async def require_mount_provider(
    session: AsyncSession,
    principal: Principal,
    environment: EnvironmentRow,
    *,
    registry: Registry | None,
    activation: AppActivation | None = None,
    authority: ExecutionAuthority | None = None,
) -> None:
    if (
        registry is not None
        and (registry.app_owners or (activation and activation.has_provider_types))
        and environment.provider_id is not None
    ):
        await resolve_provider(
            session,
            principal,
            EnvironmentProviderRow,
            WorkspaceScope(environment.organization_id, environment.workspace_id),
            environment.provider_id,
            registry=registry,
            activation=activation,
            authority=authority,
        )


async def reserve_primary(
    session: AsyncSession,
    principal: Principal,
    thread: ThreadRow,
    *,
    template_id: str,
    limit: int,
    session_configuration: SessionConfiguration | None = None,
    registry: Registry | None = None,
    activation: AppActivation | None = None,
) -> EnvironmentRow:
    """Reserve the primary under the Thread lock."""
    scope = WorkspaceScope(thread.organization_id, thread.workspace_id)
    environment = await reserve(
        session,
        principal,
        scope,
        template_id,
        limit=limit,
        registry=registry,
        activation=activation,
        provenance=AppProvenance(thread.app_id, thread.app_context) if thread.app_id else None,
    )
    await bindings.ensure(session, thread, environment.id, "default", session_configuration)
    session.add(_mount(thread, environment.id, PRIMARY, None))
    await session.flush()
    return environment


async def child_environment_policy(session: AsyncSession, thread: ThreadRow) -> ChildEnvironmentPolicy:
    """The named edge as frozen by the spawning Run."""
    origin = await session.get(RunRow, thread.origin_run_id)
    assert origin is not None and thread.origin_thread_id is not None and thread.subagent is not None
    assert origin.agent_revision_id is not None
    revision = await load_revision(session, origin.agent_id, origin.agent_revision_id)
    options = stored.require(RunOptions, origin.options, kind="run", id=origin.id)
    spawning = stored.require_effective(revision.config, options.overrides, revision_id=revision.revision_id)
    policy = spawning.subagents.named[thread.subagent].environment
    if policy.mode == "shared" and options.environment is not None and options.environment.mode == "none":
        # The spawning Run explicitly omitted the primary, even if its Thread has one.
        return ChildEnvironmentPolicy(mode="none")
    return policy


async def _recovery_enabled(session: AsyncSession, thread: ThreadRow) -> bool:
    if thread.agent_snapshot is not None:
        return False
    if thread.origin == "child" and (await child_environment_policy(session, thread)).mode != "dedicated":
        return False
    return bool(
        await session.scalar(
            select(SessionRow.auto_recreate_lost_environment).where(SessionRow.id == thread.session_id)
        )
    )


def _idle_retired_replacement(environment: EnvironmentRow) -> bool:
    return (
        environment.retired_for_idle
        and environment.status == "deleted"
        and environment.replaces_environment_id is not None
    )


async def _recover_primary(
    session: AsyncSession,
    runtime: Runtime,
    principal: Principal,
    thread: ThreadRow,
    mount: ThreadEnvironmentRow,
    latest: EnvironmentRow,
    limit: int,
    activation: AppActivation | None = None,
) -> None:
    scope = WorkspaceScope(thread.organization_id, thread.workspace_id)
    if confirmed_loss(latest) or _idle_retired_replacement(latest):
        if latest.template_id is None:
            latest = await reserve_inline(
                session, principal, scope, latest, registry=runtime.registry, limit=limit, activation=activation
            )
        else:
            latest = await reserve(
                session,
                principal,
                scope,
                latest.template_id,
                limit=limit,
                replaces=latest,
                registry=runtime.registry,
                activation=activation,
            )
        publish_event(session, runtime, latest, "recreated")
    require_usable(latest, principal.id)
    await require_mount_provider(session, principal, latest, registry=runtime.registry, activation=activation)
    record(
        session,
        scope,
        actor_id=principal.id,
        action="thread_environment.recreate",
        target_kind="thread",
        target_id=thread.id,
        details={"name": mount.name, "previous_environment_id": mount.environment_id, "environment_id": latest.id},
    )
    previous = await bindings.ensure(session, thread, mount.environment_id, mount.session_binding)
    await bindings.ensure(
        session, thread, latest.id, mount.session_binding, SessionConfiguration.model_validate(previous.configuration)
    )
    mount.environment_id = latest.id


async def freeze_mounts(
    session: AsyncSession,
    runtime: Runtime,
    thread: ThreadRow,
    *,
    principal: Principal,
    primary: EnvironmentMount | MountCreate | None = None,
    recreation_limit: int | None,
    omit_primary: bool = False,
    default_session_configuration: SessionConfiguration | None = None,
    authority: ExecutionAuthority | None = None,
    activation: AppActivation | None = None,
) -> list[dict]:
    """Freeze desired mounts with an optional Run-only primary; lock only the selected instances in ID order."""
    # Read recovery eligibility with the desired mount so its successor joins the same ID-ordered lock set.
    query = (
        select(
            ThreadEnvironmentRow, (EnvironmentRow.failure["code"].astext == LOST.code) | EnvironmentRow.retired_for_idle
        )
        .outerjoin(
            EnvironmentRow,
            and_(ThreadEnvironmentRow.name == PRIMARY, ThreadEnvironmentRow.environment_id == EnvironmentRow.id),
        )
        .where(ThreadEnvironmentRow.thread_id == thread.id)
    )
    if omit_primary or primary is not None:
        query = query.where(ThreadEnvironmentRow.name != PRIMARY)
    recovery_id = None
    selected: list[ThreadEnvironmentRow | EnvironmentMount | MountCreate] = []
    for mount, can_recover in await session.execute(query):
        selected.append(mount)
        if can_recover and recreation_limit is not None and await _recovery_enabled(session, thread):
            recovery_id = await latest_replacement(session, thread.workspace_id, mount.environment_id)
    if primary is not None:
        selected.append(primary)
    ids = [mount.environment_id for mount in selected]
    if recovery_id is not None:
        ids.append(recovery_id)
    locked = await lock_environment_rows(session, thread.workspace_id, ids)
    for mount in selected:
        environment = locked[mount.environment_id]
        if (
            recovery_id is not None
            and mount.name == PRIMARY
            and (confirmed_loss(environment) or _idle_retired_replacement(environment))
        ):
            assert isinstance(mount, ThreadEnvironmentRow) and recreation_limit is not None
            await _recover_primary(
                session, runtime, principal, thread, mount, locked[recovery_id], recreation_limit, activation
            )
        else:
            require_usable(environment, principal.id)
            await require_mount_provider(
                session, principal, environment, registry=runtime.registry, activation=activation, authority=authority
            )

    return await admit_mounts(
        session,
        thread,
        selected,
        locked,
        principal=principal,
        default_session_configuration=default_session_configuration,
        authority=authority,
    )


async def admit_mounts(
    session: AsyncSession,
    thread: ThreadRow,
    selected: Sequence[ThreadEnvironmentRow | EnvironmentMount | MountCreate],
    locked: Mapping[str, EnvironmentRow],
    *,
    principal: Principal,
    existing: Sequence[EnvironmentMount] = (),
    default_session_configuration: SessionConfiguration | None = None,
    authority: ExecutionAuthority | None = None,
) -> list[dict]:
    """Resolve directories, permission ceilings and Session versions under the caller's locks."""
    client_ids = [environment.id for environment in locked.values() if environment.kind == "external"]
    configurations = (
        {
            config.environment_id: config
            for config in await session.scalars(
                select(ClientSettingsRow).where(ClientSettingsRow.environment_id.in_(client_ids))
            )
        }
        if client_ids
        else {}
    )
    for environment_id in client_ids:
        if environment_id not in configurations:
            raise conflict("environment", environment_id, "client_configuration_missing")
    frozen = []
    for mount in sorted(selected, key=lambda mount: mount.name):
        if isinstance(mount, ThreadEnvironmentRow):
            selection = await _selection(session, thread.id, mount)
        elif isinstance(mount, MountCreate):
            # Resolve Run-only policy only after the complete instance set is locked and validated.
            binding = await bindings.ensure(
                session,
                thread,
                mount.environment_id,
                mount.session_binding,
                default_configuration=default_session_configuration,
            )
            selection = EnvironmentMount(
                **mount.model_dump(exclude={"session_configuration"}),
                session_configuration=mount.session_configuration
                or SessionConfiguration.model_validate(binding.configuration),
            )
        else:
            selection = mount
        directory = mount.working_directory
        permissions = EnvironmentPermissionSet.model_validate(mount.permission_ceiling)
        if config := configurations.get(mount.environment_id):
            directory = directory or config.default_working_directory
            operations = (
                permissions.operations & EnvironmentPermissionSet.model_validate(config.permission_ceiling).operations
            )
            if config.declared_capabilities is not None:
                operations &= EnvironmentPermissionSet.model_validate(config.declared_capabilities).operations
            permissions = EnvironmentPermissionSet(operations=operations)
        frozen.append(selection.model_copy(update={"working_directory": directory, "permission_ceiling": permissions}))
    await validate_references(
        session,
        principal,
        WorkspaceScope(thread.organization_id, thread.workspace_id),
        [reference for mount in frozen for reference in mount.session_configuration.credential_references],
        authority=authority,
    )
    admitted = await bindings.admit(session, thread, [*existing, *frozen])
    return [mount.model_dump(mode="json") for mount in admitted[len(existing) :]]


async def _selection(session: AsyncSession, thread_id: str, mount: ThreadEnvironmentRow) -> EnvironmentMount:
    from a13n_service.runs.environments.tables import ThreadSessionBindingRow

    binding = await session.get(ThreadSessionBindingRow, (thread_id, mount.environment_id, mount.session_binding))
    assert binding is not None
    return EnvironmentMount(
        name=mount.name,
        environment_id=mount.environment_id,
        session_binding=mount.session_binding,
        session_configuration=SessionConfiguration.model_validate(binding.configuration),
        working_directory=mount.working_directory,
        permission_ceiling=EnvironmentPermissionSet.model_validate(mount.permission_ceiling),
    )


async def list_mounts(storage: Storage, actor: Principal, workspace_id: str, thread_id: str) -> tuple[MountPage, int]:
    """The thread's desired mounts, and the thread version their edits must name."""
    async with short_session(storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "read")
        thread = await get_thread(session, scope.workspace_id, thread_id)
        rows = await session.execute(
            select(ThreadEnvironmentRow, EnvironmentRow)
            .join(EnvironmentRow, ThreadEnvironmentRow.environment_id == EnvironmentRow.id)
            .where(ThreadEnvironmentRow.thread_id == thread.id)
            .order_by(ThreadEnvironmentRow.name)
        )
        return MountPage(items=[mount_view(mount, environment) for mount, environment in rows]), thread.version


def _audit(
    session: AsyncSession,
    actor: Principal,
    thread: ThreadRow,
    verb: str,
    name: str,
    environment_id: str,
    *,
    permission_ceiling: EnvironmentPermissionSet | None = None,
) -> None:
    record(
        session,
        WorkspaceScope(thread.organization_id, thread.workspace_id),
        actor_id=actor.id,
        action=f"thread_environment.{verb}",
        target_kind="thread",
        target_id=thread.id,
        details={
            "name": name,
            "environment_id": environment_id,
            **(
                {"permission_ceiling": permission_ceiling.model_dump(mode="json")}
                if permission_ceiling is not None
                else {}
            ),
        },
    )


async def add_mount(
    storage: Storage,
    actor: Principal,
    workspace_id: str,
    thread_id: str,
    body: MountCreate,
    *,
    if_match: str | None,
    registry: Registry | None = None,
) -> tuple[MountView, int]:
    """Mount an environment for the thread's later runs; returns the mount and the new thread version.

    Replacing a mount is explicit: remove the name, then add it again.
    """
    async with transaction(storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "run")
        thread = await get_thread(session, scope.workspace_id, thread_id, lock=True)
        require_match(if_match, thread.id, thread.version)
        require_open(thread)
        [mount] = await mount_environments(session, thread, [body], principal=actor, registry=registry)
        _audit(session, actor, thread, "create", mount.name, mount.environment_id)
        await refresh_version(session, thread)
        environment = await session.get(EnvironmentRow, mount.environment_id)
        assert environment is not None
        return mount_view(mount, environment), thread.version


async def remove_mount(
    storage: Storage, actor: Principal, workspace_id: str, thread_id: str, name: str, *, if_match: str | None
) -> int:
    """Unmount for later runs; an active run keeps its frozen use. Returns the new thread version."""
    async with transaction(storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "run")
        thread = await get_thread(session, scope.workspace_id, thread_id, lock=True)
        require_match(if_match, thread.id, thread.version)
        mount = await session.get(ThreadEnvironmentRow, (thread.id, name))
        if mount is None:
            raise not_found("mount", name)
        from a13n_service.runs.environments.desktop.delivery import suppress

        await suppress(session, thread.id, mount_name=name)
        await session.delete(mount)
        _audit(session, actor, thread, "delete", name, mount.environment_id)
        await refresh_version(session, thread)
        return thread.version


async def update_mount(
    storage: Storage,
    actor: Principal,
    workspace_id: str,
    thread_id: str,
    name: str,
    body: MountUpdate,
    *,
    if_match: str | None,
) -> tuple[MountView, int]:
    """Change the exact action ceiling for later runs only."""
    async with transaction(storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "run")
        thread = await get_thread(session, scope.workspace_id, thread_id, lock=True)
        require_match(if_match, thread.id, thread.version)
        require_open(thread)
        mount = await session.get(ThreadEnvironmentRow, (thread.id, name))
        if mount is None:
            raise not_found("mount", name)
        await lock_environments(session, scope.workspace_id, [mount.environment_id], principal_id=actor.id)
        ceiling = body.permission_ceiling.model_dump(mode="json")
        if mount.permission_ceiling != ceiling:
            from a13n_service.runs.environments.desktop.delivery import suppress

            await suppress(session, thread.id, mount_name=name)
        mount.permission_ceiling = ceiling
        await session.flush()
        _audit(
            session,
            actor,
            thread,
            "update",
            mount.name,
            mount.environment_id,
            permission_ceiling=body.permission_ceiling,
        )
        await refresh_version(session, thread)
        environment = await session.get(EnvironmentRow, mount.environment_id)
        assert environment is not None
        return mount_view(mount, environment), thread.version
