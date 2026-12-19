"""The fenced lifecycle of managed environments: at most one outstanding external operation per instance.

An operation begins under the environment row lock: the status names it, `generation` advances and a durable
`operation_id` exists before any I/O. A dispatcher claims it with a token and expiry, calls the provider with
no database session held, and publishes only if generation, operation and claim still match, so a late result
never overwrites a newer operation. An expired claim lets the next dispatcher continue the *same* operation:
Provider management calls reconcile the explicit target (create looks up its correlation identity before
allocation; start, stop and destroy act on saved state), so continuing never issues conflicting work. Errors
stay on the phase with the same operation ID, and maintenance revisits it at its fixed interval.

Reaching `ready` schedules the first renewal of a sandbox whose type expires it unless renewed (`renewal`), and
beginning any operation ends renewal.
"""

import hmac
import secrets
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from time import monotonic
from typing import Literal

import anyio
from a13n_harness.environment.errors import (
    EnvironmentProviderError,
    EnvironmentProviderErrorCategory,
    EnvironmentProviderOutcomeCertainty,
)
from a13n_harness.environment.models import EnvironmentError as OperationError
from a13n_harness.environment.models import EnvironmentState
from a13n_logging import exception_details, get_logger
from pydantic import JsonValue, ValidationError
from sqlalchemy import ColumnElement, SQLColumnExpression, exists, func, or_, select, text, true
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from a13n_service.app_plugins import AppActivation
from a13n_service.app_provenance import AppProvenance
from a13n_service.app_sdk.hooks import (
    EnvironmentHookAbort,
    EnvironmentHookContext,
    EnvironmentLifecycleHook,
    LifecyclePhase,
)
from a13n_service.infra.audit import record
from a13n_service.infra.crypto import secret_hash
from a13n_service.infra.db import advisory_lock, after_commit, lock, now, transaction
from a13n_service.infra.errors import ServiceError, conflict, invalid
from a13n_service.infra.ids import new_object_id
from a13n_service.infra.telemetry import meter
from a13n_service.providers.environment import envd_policy
from a13n_service.providers.environment.definition import EnvironmentManagementDefinition
from a13n_service.providers.environment.errors import cancelled_management_failure, observed_environment_state
from a13n_service.providers.environment.management import (
    Completed,
    EnvdOwner,
    EnvironmentProvider,
    ManagementResult,
    Pending,
)
from a13n_service.providers.environment.metrics import MetricsLaunch
from a13n_service.providers.environment.recipes.daytona import DaytonaRecipe
from a13n_service.providers.environment.recipes.modal import ModalRecipe
from a13n_service.providers.registry import Registry
from a13n_service.resources.environment_instances.access import ENVIRONMENT_LOST, superseded
from a13n_service.resources.environment_instances.access import require_usable_state as require_usable_state
from a13n_service.resources.environment_instances.access import unusable as unusable
from a13n_service.resources.environment_templates.schemas import IdlePolicy, Reclamation
from a13n_service.resources.environment_templates.service import read_template, resolve_template
from a13n_service.resources.providers.service import (
    MANUAL_CLOUDFLARE_UNSUPPORTED,
    ResolvedProvider,
    manual_cloudflare_provider,
    read_provider,
    rejection_reason,
    resolve_provider,
)
from a13n_service.resources.providers.tables import EnvironmentProviderRow
from a13n_service.runs.environments import bootstrap, bootstrap_snapshots
from a13n_service.runs.environments.adapters import (
    Target,
    close,
    credential_version,
    execution_connector,
    managed_target,
    open_provider,
    provider_identity,
)
from a13n_service.runs.environments.app_hooks import invoke
from a13n_service.runs.environments.bindings import has_native_session, retire_envd_owner
from a13n_service.runs.environments.clients.routing import LifecycleCaller
from a13n_service.runs.environments.clients.worker import Target as RoutedTarget
from a13n_service.runs.environments.egress.storage import retire_environment
from a13n_service.runs.environments.events import publish_after_commit as publish_event
from a13n_service.runs.environments.monitoring import launch
from a13n_service.runs.environments.schemas import (
    Certainty,
    DeleteReason,
    EnvironmentFailure,
    Handle,
    InlineEnvironmentCreate,
    MetricsApplication,
    OperationProgress,
)
from a13n_service.runs.environments.tables import EnvironmentRow, ThreadEnvironmentRow, ThreadSessionBindingRow
from a13n_service.runs.runtime import Runtime
from a13n_service.runs.tables import InboxEntryRow, RunRow, ThreadRow, ToolExecutionRow
from a13n_service.settings import PUBLISH_SECONDS
from a13n_service.tenancy.app_plugins import policy as app_policy
from a13n_service.tenancy.authorize import Principal, WorkspaceScope
from a13n_service.tenancy.provider_access import require_provider_access
from a13n_service.tenancy.tables import OrganizationRow, WorkspaceRow

logger = get_logger(__name__)

OPERATION_DURATION = meter.create_histogram(
    "a13n.environment.operation.duration",
    unit="s",
    description="Claimed operation publication age, including pending polls; not individual provider latency",
    explicit_bucket_boundaries_advisory=(1, 5, 15, 30, 60, 300, 900, 3600, 14400),
)

type Phase = Literal["creating", "starting", "stopping", "deleting"]
_PHASES: dict[str, Phase] = {
    "creating": "creating",
    "starting": "starting",
    "stopping": "stopping",
    "deleting": "deleting",
}
PHASES = frozenset(_PHASES)
_REACHES: dict[str, str] = {"creating": "ready", "starting": "ready", "stopping": "stopped", "deleting": "deleted"}
# Refusals that repeating the same call cannot overcome; they refuse new mounts until the cause is fixed.
PERMANENT = frozenset(
    {
        EnvironmentProviderErrorCategory.INVALID,
        EnvironmentProviderErrorCategory.UNSUPPORTED,
        EnvironmentProviderErrorCategory.MISSING,
        EnvironmentProviderErrorCategory.DENIED,
        EnvironmentProviderErrorCategory.CONFLICT,
    }
)
_CERTAINTY: dict[EnvironmentProviderOutcomeCertainty, Certainty] = {
    EnvironmentProviderOutcomeCertainty.NOT_DISPATCHED: "not_dispatched",
    EnvironmentProviderOutcomeCertainty.KNOWN: "known",
    EnvironmentProviderOutcomeCertainty.UNKNOWN: "unknown",
}


def desktop_in_use(environment_id: SQLColumnExpression[str] | str) -> ColumnElement[bool]:
    """A desktop reservation, viewer or pending handback holds this native target under any alias."""
    from a13n_service.runs.environments.desktop.identity import TARGET_FIELDS
    from a13n_service.runs.environments.desktop.tables import (
        DesktopBlockedRow,
        DesktopControlRow,
        DesktopViewerRow,
    )

    held = aliased(EnvironmentRow)
    candidate = aliased(EnvironmentRow)

    same_target = (
        held.handle["state"]["provider_key"].astext == candidate.handle["state"]["provider_key"].astext
    ) & or_(
        *(
            (held.handle["state"]["provider_key"].astext == provider)
            & (held.handle["state"]["state"][field].astext == candidate.handle["state"]["state"][field].astext)
            for provider, field in TARGET_FIELDS.items()
        )
    )
    holds_desktop = (
        exists().where(DesktopControlRow.environment_id == held.id, DesktopControlRow.control != "automation")
        | exists().where(
            DesktopViewerRow.environment_id == held.id, DesktopViewerRow.expires_at > func.clock_timestamp()
        )
        # Keep the target until delivery/incorporation resolves eligibility or TTL.
        | exists().where(
            DesktopBlockedRow.mount["environment_id"].astext == held.id,
            DesktopBlockedRow.suppressed.is_(False),
            DesktopBlockedRow.expires_at > func.clock_timestamp(),
            or_(
                DesktopBlockedRow.entry_id.is_(None),
                exists().where(
                    InboxEntryRow.id == DesktopBlockedRow.entry_id,
                    InboxEntryRow.status.in_(["pending", "assigned"]),
                ),
            ),
        )
    )
    return exists(
        select(held.id)
        .join(candidate, same_target)
        .where(candidate.id == environment_id, holds_desktop)
        .correlate_except(held, candidate)
    )


def in_use(
    environment_id: SQLColumnExpression[str] | str,
    *,
    excluding_run_id: str | None = None,
    excluding_execution_id: str | None = None,
    preserve_sessions: bool = False,
) -> ColumnElement[bool]:
    """An active Run/tool holds this instance, or a desktop context holds its native target."""
    tool = ToolExecutionRow
    exclude_tool = true()
    if excluding_execution_id is not None:
        exclude_tool = tool.id != excluding_execution_id
        if preserve_sessions:
            # A tool that recorded native dispatch evidence still needs its exact Session.
            exclude_tool |= tool.shell.is_not(None)
    return (
        exists().where(
            text("runs.status IN ('accepted', 'running')"),
            RunRow.id != excluding_run_id if excluding_run_id is not None else true(),
            RunRow.environment_mounts.contains(
                func.jsonb_build_array(func.jsonb_build_object("environment_id", environment_id))
            ),
        )
        | exists().where(
            tool.completed_at.is_(None),
            exclude_tool,
            tool.environment_mounts.contains(
                func.jsonb_build_array(func.jsonb_build_object("environment_id", environment_id))
            ),
        )
        | (waiting_session(environment_id) if preserve_sessions else False)
        | desktop_in_use(environment_id)
    )


def waiting_session(environment_id: SQLColumnExpression[str] | str) -> ColumnElement[bool]:
    """Only a current waiting continuation with a retained native Session holds the target."""
    binding = ThreadSessionBindingRow
    return exists(
        select(RunRow.id)
        .join(ThreadRow, ThreadRow.last_run_id == RunRow.id)
        .join(binding, binding.thread_id == ThreadRow.id)
        .where(
            RunRow.status == "waiting",
            ThreadRow.archived_at.is_(None),
            binding.environment_id == environment_id,
            binding.head["session"]["status"].as_string().in_(("active", "retiring")),
            RunRow.environment_mounts.contains(
                func.jsonb_build_array(
                    func.jsonb_build_object("environment_id", environment_id, "session_binding", binding.name)
                )
            ),
        )
    )


def mounted(environment_id: SQLColumnExpression[str] | str) -> ColumnElement[bool]:
    """Whether some thread's desired mounts name the instance."""
    return exists().where(ThreadEnvironmentRow.environment_id == environment_id)


async def latest_replacement(session: AsyncSession, workspace_id: str, environment_id: str) -> str:
    """Serialize with other reservations before following the unique successor links, including tombstones."""
    await lock_reservations(session, workspace_id)
    chain = select(EnvironmentRow.id).where(EnvironmentRow.id == environment_id).cte("chain", recursive=True)
    chain = chain.union_all(select(EnvironmentRow.id).join(chain, EnvironmentRow.replaces_environment_id == chain.c.id))
    return (await session.scalars(select(chain.c.id).where(~superseded(chain.c.id)))).one()


async def begin(
    session: AsyncSession,
    environment: EnvironmentRow,
    phase: Phase,
    *,
    environment_hooks: tuple[tuple[str, EnvironmentLifecycleHook], ...] = (),
    delete_reason: DeleteReason = "explicit",
    verify_envd_replacement: bool = False,
) -> None:
    """Start a new operation. The caller holds the row lock and has proved the previous one can no longer act."""
    envd_upgrade_owner: Literal["unobserved"] | EnvdOwner | None = None
    if phase in {"creating", "starting"} and environment.handle is not None:
        handle = Handle.model_validate(environment.handle)
        if handle.recipe.get("envd_management") == "managed":
            if phase == "starting":
                if verify_envd_replacement:
                    envd_upgrade_owner = "unobserved"
                elif environment.status == "starting":
                    # An explicit retry can be the first successful verification of an earlier replacement.
                    envd_upgrade_owner = OperationProgress.model_validate(
                        environment.operation_progress or {}
                    ).envd_upgrade_owner
            environment.handle = handle.model_copy(
                update={
                    "envd_target_version": handle.envd_target_version
                    or envd_policy.selected_version(handle.envd_version)
                }
            ).model_dump(mode="json")
    hook_active = (
        phase in {"stopping", "deleting"}
        and environment.status == "ready"
        and any(_matches_hook(environment, phase, app_id, hook) for app_id, hook in environment_hooks)
    )
    environment.operation_progress = (
        OperationProgress(
            hook_active=hook_active,
            delete_reason=delete_reason if phase == "deleting" else None,
            envd_upgrade_owner=envd_upgrade_owner,
        ).model_dump(mode="json", exclude_defaults=True)
        if hook_active or phase == "deleting" or envd_upgrade_owner is not None
        else None
    )
    environment.status = phase
    environment.generation += 1
    environment.operation_id = new_object_id("envoper")
    current = await now(session)
    environment.operation_started_at = current
    if phase in {"creating", "starting"} and environment.reclamation is not None:
        environment.preparation_deadline = current + timedelta(seconds=environment.reclamation["preparation_seconds"])
        environment.preparation_failed_at = None
    environment.operation_deadline = environment.next_operation_at = None
    environment.operation_unsettled = False
    environment.lease_owner = environment.lease_token_hash = environment.lease_expires_at = None
    environment.failure = environment.renew_at = environment.expires_at = None


def supports(definition: EnvironmentManagementDefinition, phase: Literal["stopping", "deleting"]) -> bool:
    """Whether the type can take its instances through `phase`; an instance begun in any other would stick in it."""
    return definition.supports_stop if phase == "stopping" else definition.supports_destroy


def settled(environment: EnvironmentRow) -> bool:
    """Whether the outstanding operation provably can no longer take effect, so a different one may replace it:
    nobody holds or silently lost its claim, and its last call did not end with an unknown outcome."""
    failure = environment.failure
    return (
        environment.lease_owner is None
        and not environment.operation_unsettled
        and (failure is None or failure["certainty"] != "unknown")
    )


def settled_clause() -> ColumnElement[bool]:
    """SQL form of `settled` for maintenance candidate selection before its bounded batch."""
    return (
        EnvironmentRow.lease_owner.is_(None)
        & EnvironmentRow.operation_unsettled.is_(False)
        & or_(EnvironmentRow.failure.is_(None), EnvironmentRow.failure["certainty"].astext != "unknown")
    )


def terminal_preparation_clause() -> ColumnElement[bool]:
    """Settled create/start failures that maintenance must leave for explicit retry or retirement."""
    from a13n_service.runs.environments.daytona_snapshots import DaytonaDesktopSnapshotRow
    from a13n_service.runs.environments.e2b_templates import E2BDesktopTemplateRow
    from a13n_service.runs.environments.modal_images import ModalDesktopImageRow
    from a13n_service.runs.environments.vercel_snapshots import VercelDesktopSnapshotRow

    handle = EnvironmentRow.handle
    recipe = handle["recipe"]
    envd = recipe["execution"].astext.in_(("envd_http", "envd_ws"))
    provider = EnvironmentRow.provider_identity["type"].astext
    vercel_snapshot = handle["vercel_desktop_snapshot"].astext
    snapshot = recipe["snapshot"].astext
    failed_builds = [
        (recipe[setting].astext == "auto")
        & exists(select(build.id).where(build.id == handle[key].astext, build.phase == "failed"))
        for setting, key, build in (
            ("template", "e2b_desktop_template", E2BDesktopTemplateRow),
            ("image", "modal_desktop_image", ModalDesktopImageRow),
            ("snapshot", "daytona_desktop_snapshot", DaytonaDesktopSnapshotRow),
            ("snapshot", "vercel_desktop_snapshot", VercelDesktopSnapshotRow),
        )
    ]
    return (
        EnvironmentRow.status.in_(("creating", "starting"))
        & settled_clause()
        & or_(
            EnvironmentRow.preparation_failed_at.is_not(None),
            EnvironmentRow.failure["code"].astext.in_(("envd_upgrade_failed", "envd_startup_failed")),
            (EnvironmentRow.status == "creating")
            & EnvironmentRow.failure["permanent"].as_boolean()
            & or_(
                envd & or_(provider == "sprites", (provider == "e2b") & (recipe["preparation"].astext == "headless")),
                envd & (provider == "vercel") & or_(snapshot.is_(None), snapshot == "auto") & vercel_snapshot.is_(None),
                vercel_snapshot.is_not(None) & snapshot.is_distinct_from("auto"),
                *failed_builds,
            ),
        )
    ).is_(True)


async def lock_reservations(session: AsyncSession, workspace_id: str) -> None:
    """The workspace's reservation lock. It serializes reservations, so concurrent ones cannot pass the managed
    count together or choose different successors. No transaction that locks an instance exclusively reserves, so
    new use, which share-locks instances, may reserve before or after locking them without a cycle."""
    await advisory_lock(session, "environments", workspace_id)


async def reserve(
    session: AsyncSession,
    principal: Principal,
    scope: WorkspaceScope,
    template_id: str,
    *,
    limit: int,
    name: str | None = None,
    replaces: EnvironmentRow | None = None,
    recipe_overrides: dict | None = None,
    idle_policy: IdlePolicy | None = None,
    provenance: AppProvenance | None = None,
    registry: Registry | None = None,
    activation: AppActivation | None = None,
) -> EnvironmentRow:
    """A new workspace-managed instance in `reserved`, from an enabled template of an enabled provider the principal
    may run. A replacement takes the slot of the locked, confirmed-lost end of its chain. Other reservations
    need a free slot. Nothing external exists until create is dispatched."""
    template = await resolve_template(session, principal, scope, template_id)
    provider = await resolve_provider(
        session,
        principal,
        EnvironmentProviderRow,
        scope,
        template.provider_id,
        registry=registry,
        activation=activation,
    )
    if replaces is not None:
        idle_policy = IdlePolicy.model_validate(replaces.idle_policy) if replaces.idle_policy is not None else None
        recipe_overrides = replaces.recipe_overrides
        if recipe_overrides and replaces.provider_id != template.provider_id:
            raise conflict("environment", replaces.id, "environment_template_moved")
    elif idle_policy is not None and template.config.reclamation is not None:
        raise invalid("idle_policy", "The selected template uses reclamation")
    if recipe_overrides and "volumes" in recipe_overrides:
        volume_key = {"boxd": "disk_id", "daytona": "volume_id", "modal": "volume_name"}.get(provider.type)
        if volume_key is None:
            raise invalid("recipe_overrides.volumes", "Volumes require a boxd, Daytona, or Modal template")
        if any(volume_key not in mount for mount in recipe_overrides["volumes"]):
            raise invalid("recipe_overrides.volumes", f"Volumes for {provider.type} require {volume_key}")
        if provider.type == "boxd" and template.config.recipe.get("from_snapshot") and recipe_overrides["volumes"]:
            raise invalid(
                "recipe_overrides.volumes", "boxd cannot attach disks when creating a machine from a snapshot"
            )
    if recipe_overrides and "volume_mounts" in recipe_overrides and provider.type != "e2b":
        raise invalid("recipe_overrides.volume_mounts", "Volume mounts require an E2B template")
    return await _reserve(
        session,
        principal,
        scope,
        limit=limit,
        provider_id=provider.id,
        template_id=template.id,
        accepted_recipe=template.config.recipe | (recipe_overrides or {}),
        recipe_overrides=recipe_overrides,
        name=name or template.name,
        idle_policy=idle_policy,
        reclamation=template.config.reclamation if idle_policy is None else None,
        replaces=replaces,
        provenance=provenance,
    )


async def reserve_inline(
    session: AsyncSession,
    principal: Principal,
    scope: WorkspaceScope,
    source: InlineEnvironmentCreate | EnvironmentRow,
    *,
    registry: Registry,
    limit: int,
    activation: AppActivation | None = None,
) -> EnvironmentRow:
    if isinstance(source, EnvironmentRow):
        # Automatic recovery reuses already authorized settings; no caller supplies a new recipe.
        assert source.provider_id is not None and source.template_id is None and source.accepted_recipe is not None
        await resolve_provider(
            session,
            principal,
            EnvironmentProviderRow,
            scope,
            source.provider_id,
            registry=registry,
            activation=activation,
        )
        return await _reserve(
            session,
            principal,
            scope,
            limit=limit,
            provider_id=source.provider_id,
            accepted_recipe=source.accepted_recipe,
            name=source.name,
            idle_policy=IdlePolicy.model_validate(source.idle_policy) if source.idle_policy is not None else None,
            reclamation=Reclamation.model_validate(source.reclamation) if source.reclamation is not None else None,
            replaces=source,
        )
    provider = await resolve_provider(
        session,
        principal,
        EnvironmentProviderRow,
        scope,
        source.provider_id,
        verb="write",
        registry=registry,
        activation=activation,
    )
    definition = registry.get("environment", provider.type)
    try:
        validated = definition.environment_model.model_validate(source.recipe)
    except ValidationError as error:
        raise invalid("recipe", f"invalid for {provider.type}: {rejection_reason(error)}") from None
    idle_policy, reclamation = source.idle_policy, source.reclamation
    if idle_policy is not None and reclamation is not None:
        raise invalid("idle_policy", "Choose either idle timers or reclamation")
    if provider.type == "kubernetes":
        if idle_policy is not None:
            raise invalid("idle_policy", "Kubernetes environments use reclamation")
        reclamation = reclamation or Reclamation()
    elif idle_policy is None and reclamation is None:
        idle_policy = IdlePolicy()
    if reclamation is not None and not definition.supports_destroy:
        raise invalid("reclamation", "This provider cannot destroy instances")
    return await _reserve(
        session,
        principal,
        scope,
        limit=limit,
        provider_id=provider.id,
        accepted_recipe=validated.model_dump(mode="json", exclude_unset=True),
        name=source.name,
        idle_policy=idle_policy,
        reclamation=reclamation,
    )


async def _reserve(
    session: AsyncSession,
    principal: Principal,
    scope: WorkspaceScope,
    *,
    limit: int,
    provider_id: str,
    accepted_recipe: dict[str, JsonValue],
    name: str,
    idle_policy: IdlePolicy | None,
    reclamation: Reclamation | None,
    template_id: str | None = None,
    recipe_overrides: dict | None = None,
    replaces: EnvironmentRow | None = None,
    provenance: AppProvenance | None = None,
) -> EnvironmentRow:
    await lock_reservations(session, scope.workspace_id)
    # A confirmed loss still holds a slot. Idle deletion has already returned its slot to the workspace.
    if replaces is None or replaces.status == "deleted":
        held = await session.scalar(
            select(func.count())
            .select_from(EnvironmentRow)
            .where(
                EnvironmentRow.workspace_id == scope.workspace_id,
                EnvironmentRow.kind == "managed",
                EnvironmentRow.status != "deleted",
                ~superseded(EnvironmentRow.id),
                ~manual_cloudflare_provider(EnvironmentRow.provider_id),
            )
        )
        if (held or 0) >= limit:
            raise conflict("workspace", scope.workspace_id, "environment_limit", limit=limit)
    environment = EnvironmentRow(
        id=new_object_id("env"),
        replaces_environment_id=replaces.id if replaces is not None else None,
        app_id=replaces.app_id if replaces is not None else provenance.app_id if provenance else None,
        app_context=replaces.app_context if replaces is not None else provenance.app_context if provenance else None,
        organization_id=scope.organization_id,
        workspace_id=scope.workspace_id,
        provider_id=provider_id,
        template_id=template_id,
        accepted_recipe=accepted_recipe,
        recipe_overrides=recipe_overrides,
        name=name,
        generation=0,
        status="reserved",
        idle_policy=idle_policy.model_dump(mode="json") if idle_policy is not None else None,
        reclamation=reclamation.model_dump(mode="json") if reclamation is not None else None,
        created_by_id=principal.id,
    )
    session.add(environment)
    await session.flush()
    return environment


@dataclass(frozen=True, slots=True)
class Fault:
    """A refused or failed call, before publication binds it to its operation."""

    code: str
    message: str
    certainty: Certainty
    permanent: bool = False


@dataclass(frozen=True, slots=True)
class HookPlan:
    organization_id: str
    workspace_id: str
    app_id: str | None
    app_context: dict[str, str] | None
    replaces_environment_id: str | None
    callbacks: tuple[tuple[str, EnvironmentLifecycleHook], ...]
    outbound_device_id: str | None


_HOOK_PHASES: dict[Phase, LifecyclePhase] = {
    "creating": "after_create",
    "starting": "after_start",
    "stopping": "before_stop",
    "deleting": "before_delete",
}
HOOK_CLEANUP_SECONDS = 10.0


@dataclass(frozen=True, slots=True)
class Operation:
    """One claimed dispatch of an instance's outstanding operation."""

    environment_id: str
    phase: Phase
    generation: int
    operation_id: str
    token: str = field(repr=False)
    target: Target
    # An earlier dispatch may have taken effect, so failing before this one dispatches settles nothing.
    unresolved: bool
    seconds: float
    dispatch_before: float
    # The provider credential's version now, and whether it changed since that credential last reached the instance.
    credential_version: str | None
    credential_changed: bool
    hooks: HookPlan | None = None
    provider_completed: bool = False
    envd_version: str | None = None
    envd_upgrade_owner: Literal["unobserved"] | EnvdOwner | None = None
    metrics: MetricsLaunch | None = field(default=None, repr=False)
    e2b_desktop_template: str | None = None
    modal_desktop_image: str | None = None
    daytona_desktop_snapshot: str | None = None
    vercel_desktop_snapshot: str | None = None


@dataclass(frozen=True, slots=True)
class Outcome:
    state: EnvironmentState | None
    fault: Fault | None = None
    pending: bool = False
    retry_after_seconds: float = 2
    settled: bool = True
    hook_abort: bool = False
    interrupted: bool = False
    envd_owner_after: EnvdOwner | None = None
    envd_update_deferred: bool = False


# A confirmed loss is permanent for this instance ID.
LOST = Fault(
    ENVIRONMENT_LOST,
    "The sandbox no longer exists at its provider",
    "known",
    permanent=True,
)
# The provider no longer shows the instance, but a credential written since it last did may belong to another account.
UNSEEN = Fault(
    "provider_credential_changed",
    "The provider's credential changed since it last reached this sandbox, and the new one does not see it",
    "known",
)


def confirmed_loss(environment: EnvironmentRow) -> bool:
    failure = environment.failure
    progress = environment.operation_progress or {}
    return (
        settled(environment)
        and not progress.get("provider_completed")
        and not progress.get("hook_blocked")
        and environment.kind == "managed"
        and environment.owner_principal_id is None
        and environment.status not in {"deleting", "deleted"}
        and failure is not None
        and failure["code"] == LOST.code
        and failure["certainty"] == "known"
        and failure["permanent"]
    )


def lost(credential_changed: bool) -> Fault:
    """What a provider that no longer shows the instance proves: that it is lost, unless its credential changed."""
    return UNSEEN if credential_changed else LOST


def reached_with(handle: Handle, provider: ResolvedProvider) -> tuple[str | None, bool]:
    """The provider credential's version, and whether it changed since a credential last reached the instance."""
    version = credential_version(provider)
    return version, handle.credential_version not in {None, version}


def record_failure(environment: EnvironmentRow, fault: Fault, at: datetime, *, unresolved: bool) -> None:
    certainty: Certainty = "unknown" if unresolved and fault.certainty == "not_dispatched" else fault.certainty
    if certainty == "known":
        environment.operation_unsettled = False
    environment.failure = EnvironmentFailure(
        code=fault.code,
        message=fault.message,
        certainty=certainty,
        # An unknown outcome is never final: the same operation can still confirm it.
        permanent=fault.permanent and certainty != "unknown",
        operation_id=environment.operation_id,
        at=at,
    ).model_dump(mode="json")
    if environment.reclamation is not None and environment.status in {"creating", "starting"}:
        if (
            fault.permanent
            and certainty != "unknown"
            and environment.preparation_failed_at is None
            and environment.last_used_at is None
        ):
            environment.preparation_failed_at = at


def preparation_expired(environment: EnvironmentRow, current: datetime) -> bool:
    """A preparation deadline refuses publication but never settles an ambiguous native operation."""
    if (
        environment.status not in {"creating", "starting"}
        or environment.preparation_deadline is None
        or environment.preparation_deadline > current
    ):
        return False
    if settled(environment):
        if environment.preparation_failed_at is None:
            record_failure(
                environment,
                Fault(
                    "environment_preparation_timeout",
                    "The environment did not become ready before its preparation deadline",
                    "known",
                    permanent=True,
                ),
                current,
                unresolved=False,
            )
        return True
    return False


async def _refusal(
    session: AsyncSession, runtime: Runtime, environment: EnvironmentRow, provider: ResolvedProvider
) -> Fault | None:
    """Why this dispatch may not proceed, if it may not; the first one freezes what the instance is built from."""
    try:
        identity = provider_identity(runtime.registry, provider)
    except ServiceError as error:
        # A missing registration suspends dispatch without making preparation terminal.
        registered = provider.type in runtime.registry.environments
        return Fault("environment_provider_unavailable", error.message, "not_dispatched", permanent=registered)
    if environment.status in {"creating", "starting"} and not provider.enabled:
        return Fault("environment_provider_disabled", "The environment provider is disabled", "not_dispatched", True)
    if environment.handle is None:
        accepted = environment.accepted_recipe
        if environment.template_id is not None:
            template = await read_template(session, environment.template_id)
            if not template.enabled:
                return Fault("environment_template_disabled", "The template is disabled", "not_dispatched", True)
            if template.provider_id != environment.provider_id:
                message = "The template moved to another provider after this reservation; reserve a new environment"
                return Fault("environment_template_moved", message, "not_dispatched", permanent=True)
            if accepted is None:  # Reservations accepted before recipe snapshots.
                accepted = template.config.recipe | (environment.recipe_overrides or {})
        assert accepted is not None
        definition = runtime.registry.get("environment", provider.type)
        # Freeze effective defaults too: rebuilding an adapter after an upgrade must use the same recipe.
        try:
            recipe = definition.validate_environment(accepted)
            if environment.status == "creating":
                await launch.freeze(
                    session,
                    runtime.keys,
                    environment,
                    supported=definition.metrics_launch is not None and definition.metrics_launch(recipe),
                )
        except (EnvironmentProviderError, ServiceError) as error:
            return fault_of(error, dispatched=False)
        preparation = None
        if provider.type == "e2b" and getattr(recipe, "template", None) == "auto":
            from a13n_service.runs.environments.e2b_templates import bind

            try:
                preparation = await bind(runtime, session, environment, provider)
            except (EnvironmentProviderError, ServiceError) as error:
                return fault_of(error, dispatched=False)
        modal_preparation = None
        if isinstance(recipe, ModalRecipe) and recipe.image == "auto":
            from a13n_service.runs.environments.modal_images import bind

            try:
                modal_preparation = await bind(
                    runtime,
                    session,
                    environment,
                    provider,
                    profile="desktop" if recipe.desktop else "headless",
                    base_image=recipe.base_image,
                )
            except (EnvironmentProviderError, ServiceError) as error:
                return fault_of(error, dispatched=False)
        daytona_preparation = None
        if isinstance(recipe, DaytonaRecipe) and recipe.snapshot == "auto":
            from a13n_service.runs.environments.daytona_snapshots import bind

            try:
                daytona_preparation = await bind(
                    runtime,
                    session,
                    environment,
                    provider,
                    profile="desktop" if recipe.desktop else "headless",
                    base_image=recipe.base_image,
                )
            except (EnvironmentProviderError, ServiceError) as error:
                return fault_of(error, dispatched=False)
        # New Vercel automatic recipes prepare their final persistent target.
        # Saved snapshot-build handles below remain readable for reconciliation/cleanup.
        vercel_preparation = None
        from a13n_service.runs.environments import outbound

        try:
            binding = outbound.freeze(runtime, environment) if getattr(recipe, "execution", None) == "envd_ws" else None
        except ServiceError as error:
            return fault_of(error, dispatched=False)
        if provider.type == "kubernetes":
            bootstrap.freeze(runtime.keys, environment)
        environment.handle = Handle(
            recipe=recipe.model_dump(mode="json"),
            envd_target_version=envd_policy.selected_version(None) if envd_policy.managed(recipe) else None,
            outbound=binding,
            e2b_desktop_template=preparation,
            modal_desktop_image=modal_preparation,
            daytona_desktop_snapshot=daytona_preparation,
            vercel_desktop_snapshot=vercel_preparation,
        ).model_dump(mode="json")
        environment.provider_identity = identity
    elif environment.provider_identity != identity:
        message = "The provider now points at another account or endpoint; restore it or delete this environment"
        return Fault("provider_identity_changed", message, "not_dispatched", permanent=True)
    return None


def _matches_hook(environment: EnvironmentRow, phase: Phase, app_id: str, hook: EnvironmentLifecycleHook) -> bool:
    return hook.phase == _HOOK_PHASES[phase] and (hook.scope == "organization" or app_id == environment.app_id)


async def _plan_hooks(
    runtime: Runtime,
    session: AsyncSession,
    environment: EnvironmentRow,
    phase: Phase,
    provider: ResolvedProvider,
    handle: Handle,
    progress: OperationProgress,
) -> HookPlan | None:
    if not provider.enabled:
        return None
    if phase in {"stopping", "deleting"} and (not progress.hook_active or handle.state is None):
        return None
    callbacks = tuple(
        (app_id, hook)
        for app_id, hook in runtime.environment_hooks
        if app_id not in progress.hooks_completed and _matches_hook(environment, phase, app_id, hook)
    )
    if not callbacks:
        return None
    settings = await session.scalar(
        select(OrganizationRow.settings)
        .join(WorkspaceRow, WorkspaceRow.organization_id == OrganizationRow.id)
        .where(
            OrganizationRow.id == environment.organization_id,
            WorkspaceRow.id == environment.workspace_id,
            WorkspaceRow.archived_at.is_(None),
        )
    )
    if settings is None:
        return None
    enabled = set(app_policy(settings).enabled)
    callbacks = tuple((app_id, hook) for app_id, hook in callbacks if app_id in enabled)
    if not callbacks:
        return None
    return HookPlan(
        environment.organization_id,
        environment.workspace_id,
        environment.app_id,
        environment.app_context,
        environment.replaces_environment_id,
        callbacks,
        handle.outbound.device_id if handle.outbound else None,
    )


async def claim(runtime: Runtime, environment_id: str, *, owner: str) -> Operation | None:
    """Claim the outstanding operation unless nobody needs to or someone else holds it."""
    async with transaction(runtime.storage) as session:
        environment = await lock(session, EnvironmentRow, environment_id)
        return await claim_locked(runtime, session, environment, owner=owner)


async def claim_locked(
    runtime: Runtime,
    session: AsyncSession,
    environment: EnvironmentRow | None,
    *,
    owner: str,
    provider: ResolvedProvider | None = None,
) -> Operation | None:
    """Claim under the caller's row lock, allowing begin and first claim to commit together."""
    seconds = runtime.settings.environments.operation_seconds
    phase = None if environment is None else _PHASES.get(environment.status)
    if environment is None or phase is None or environment.operation_id is None:
        return None
    progress = OperationProgress.model_validate(environment.operation_progress or {})
    if progress.hook_blocked:
        return None
    # Anchor before sampling database time so the local budget cannot outlast the durable lease.
    claimed_at = monotonic()
    current = await now(session)
    if environment.next_operation_at is not None and environment.next_operation_at > current:
        return None
    if environment.lease_expires_at is not None and environment.lease_expires_at > current:
        return None
    if phase == "starting" and confirmed_loss(environment):
        # Older instances can lack failed-retention settings. Retire a settled lost start through the
        # same preparation-failure path so maintenance never dispatches it against the old handle again.
        environment.preparation_failed_at = environment.preparation_failed_at or current
        return None
    if preparation_expired(environment, current):
        return None
    failure = environment.failure or {}
    if (
        phase in {"creating", "starting"}
        and (failure or environment.preparation_failed_at is not None)
        and settled(environment)
        and await session.scalar(select(terminal_preparation_clause()).where(EnvironmentRow.id == environment.id))
    ):
        return None
    assert environment.provider_id is not None, "only managed instances have operations"
    if failure.get("code") == MANUAL_CLOUDFLARE_UNSUPPORTED:
        return None
    pre_hook = phase in {"stopping", "deleting"}
    pre_hook_only = progress.hook_active and pre_hook
    unresolved = not settled(environment) and not pre_hook_only
    # Maintenance acts for no principal and must still stop and destroy instances of a disabled provider.
    try:
        if provider is None:
            provider = await read_provider(session, EnvironmentProviderRow, environment.provider_id)
            if phase in {"creating", "starting"} and not unresolved and not progress.provider_completed:
                await require_provider_access(
                    session, runtime.registry, environment.organization_id, "environment", provider.type
                )
    except ServiceError as error:
        if error.code == "disabled" and "app_id" in error.details:
            return None  # Park new supplier work until the organization re-enables the App.
        if error.details.get("reason") != MANUAL_CLOUDFLARE_UNSUPPORTED:
            raise
        fault = Fault(MANUAL_CLOUDFLARE_UNSUPPORTED, error.message, "not_dispatched", permanent=True)
    else:
        fault = await _refusal(session, runtime, environment, provider)
    if fault is not None:
        environment.lease_owner = environment.lease_token_hash = environment.lease_expires_at = None
        record_failure(environment, fault, current, unresolved=unresolved)
        return None
    assert provider is not None
    token = secrets.token_urlsafe(32)
    handle = Handle.model_validate(environment.handle)
    hooks = await _plan_hooks(runtime, session, environment, phase, provider, handle, progress)
    budget = sum(hook.timeout + HOOK_CLEANUP_SECONDS for _, hook in hooks.callbacks) if hooks else 0
    hook_active = hooks is not None and (pre_hook or progress.provider_completed)
    if progress.hook_active != hook_active:
        progress.hook_active = hook_active
        environment.operation_progress = progress.model_dump(mode="json", exclude_defaults=True) or None
    deadline = current + timedelta(seconds=seconds + budget)
    environment.operation_deadline = deadline
    environment.lease_owner, environment.lease_token_hash = owner, secret_hash(token)
    environment.lease_expires_at = deadline + timedelta(seconds=PUBLISH_SECONDS)
    version, changed = reached_with(handle, provider)
    from a13n_service.runs.environments import outbound

    return Operation(
        environment_id=environment.id,
        phase=phase,
        generation=environment.generation,
        operation_id=environment.operation_id,
        token=token,
        target=replace(
            managed_target(runtime.keys, environment, provider, handle),
            websocket=outbound.restore(runtime, environment, handle.outbound)
            if handle.outbound and phase in {"creating", "starting"}
            else None,
        ),
        unresolved=unresolved,
        seconds=seconds,
        dispatch_before=claimed_at + seconds + budget,
        hooks=hooks,
        provider_completed=progress.provider_completed,
        credential_version=version,
        credential_changed=changed,
        metrics=launch.restore(runtime.keys, environment) if phase == "creating" else None,
        envd_version=handle.envd_target_version if phase in {"creating", "starting"} else None,
        envd_upgrade_owner=progress.envd_upgrade_owner,
        e2b_desktop_template=handle.e2b_desktop_template,
        modal_desktop_image=handle.modal_desktop_image,
        daytona_desktop_snapshot=handle.daytona_desktop_snapshot,
        vercel_desktop_snapshot=handle.vercel_desktop_snapshot,
    )


async def _call(provider: EnvironmentProvider, operation: Operation) -> ManagementResult:
    target = operation.target
    match operation.phase:
        case "creating":
            return await provider.create(
                dict(target.recipe),
                environment_id=target.environment_id,
                operation_id=operation.operation_id,
                state=target.state,
                **({"metrics": operation.metrics} if operation.metrics is not None else {}),
            )
        case "starting":
            return await provider.start(
                dict(target.recipe),
                environment_id=target.environment_id,
                operation_id=operation.operation_id,
                state=target.state,
            )
        case "stopping":
            return await provider.stop(
                dict(target.recipe),
                environment_id=target.environment_id,
                operation_id=operation.operation_id,
                state=target.state,
            )
        case "deleting":
            return await provider.destroy(
                dict(target.recipe),
                environment_id=target.environment_id,
                operation_id=operation.operation_id,
                state=target.state,
            )


def public_message(error: EnvironmentProviderError) -> str:
    """The safe message with the Provider and its code and, when a schema refused the input, the fields and the
    schema's reasons, never the input or upstream text."""
    origin = ", ".join(part for part in (error.context.provider_key, error.code) if part)
    message = f"{error.safe_projection().message.removesuffix('.')} ({origin})"
    if isinstance(error.__cause__, ValidationError):
        return f"{message}: {rejection_reason(error.__cause__)}."
    return f"{message}."


def fault_of(error: Exception, *, dispatched: bool) -> Fault:
    if isinstance(error, TimeoutError) and (failure := cancelled_management_failure(error)) is not None:
        error = failure
    if isinstance(error, EnvironmentProviderError):
        certainty = _CERTAINTY[error.certainty]
        permanent = certainty != "unknown" and error.category in PERMANENT
        return Fault(error.code, public_message(error), certainty, permanent)
    if isinstance(error, ServiceError):
        return Fault("environment_provider_unavailable", error.message, "not_dispatched", permanent=True)
    certainty: Certainty = "unknown" if dispatched else "not_dispatched"
    if isinstance(error, TimeoutError):
        return Fault("environment_operation_timeout", "The provider did not answer before the deadline", certainty)
    code = error.code if isinstance(error, OperationError) else "environment_operation_failed"
    return Fault(code, "The provider operation failed", certainty)


def _owns(environment: EnvironmentRow | None, operation: Operation) -> bool:
    return (
        environment is not None
        and environment.generation == operation.generation
        and environment.status == operation.phase
        and environment.operation_id == operation.operation_id
        and environment.lease_token_hash is not None
        and hmac.compare_digest(environment.lease_token_hash, secret_hash(operation.token))
    )


async def _hook_progress(
    runtime: Runtime,
    operation: Operation,
    *,
    active: bool | None = None,
    completed_app: str | None = None,
    provider_receipt: Outcome | None = None,
) -> bool:
    async with transaction(runtime.storage) as session:
        environment = await lock(session, EnvironmentRow, operation.environment_id)
        if (
            environment is None
            or not _owns(environment, operation)
            or (environment.lease_expires_at is None or environment.lease_expires_at <= await now(session))
        ):
            return False
        progress = OperationProgress.model_validate(environment.operation_progress or {})
        if active is not None:
            progress.hook_active = active
        if completed_app is not None:
            progress.hooks_completed = (*progress.hooks_completed, completed_app)
        if provider_receipt is not None:
            await _retire_old_envd_owner(session, environment, progress, provider_receipt)
            handle = Handle.model_validate(environment.handle)
            environment.handle = handle.model_copy(
                update={
                    "state": provider_receipt.state,
                    "credential_version": operation.credential_version,
                }
            ).model_dump(mode="json")
            progress.provider_completed = progress.hook_active = True
            environment.operation_unsettled = False
        environment.operation_progress = progress.model_dump(mode="json", exclude_defaults=True) or None
        return True


async def _execute_hooks(runtime: Runtime, operation: Operation, state: EnvironmentState | None) -> Outcome | None:
    plan = operation.hooks
    if plan is None:
        return None
    caller = LifecycleCaller(
        operation_id=operation.operation_id, generation=operation.generation, token=operation.token
    )
    phase = _HOOK_PHASES[operation.phase]
    for index, (app_id, hook) in enumerate(plan.callbacks, start=1):
        remaining = operation.dispatch_before - monotonic()
        if remaining <= 0:
            return Outcome(state, pending=True, settled=True)
        execution = None

        async def call(hook: EnvironmentLifecycleHook = hook, app_id: str = app_id) -> None:
            nonlocal execution
            target = replace(operation.target, state=state)
            assert isinstance(target.account, ResolvedProvider)
            definition = runtime.registry.get("environment", target.account.type)
            directory = definition.describe_environment(
                definition.validate_environment(target.recipe)
            ).working_directory
            if plan.outbound_device_id is not None:
                connector = RoutedTarget(
                    operation.environment_id,
                    plan.outbound_device_id,
                    directory,
                    "lifecycle",
                    state,
                ).connector(runtime, caller, None)
            else:
                connector = await execution_connector(runtime, target)
            execution = await connector.open()
            await hook.run(
                EnvironmentHookContext(
                    app_id,
                    phase,
                    plan.organization_id,
                    plan.workspace_id,
                    operation.environment_id,
                    plan.app_id,
                    dict(plan.app_context) if plan.app_context is not None else None,
                    plan.replaces_environment_id,
                    operation.operation_id,
                    operation.generation,
                    directory,
                    execution,
                )
            )

        try:
            succeeded = await invoke(
                call,
                app_id=app_id,
                phase=phase,
                timeout=min(hook.timeout, remaining),
                target_id=operation.environment_id,
                abortable=operation.phase != "deleting",
            )
        except EnvironmentHookAbort as error:
            return Outcome(state, Fault(error.code, error.message, "known", error.permanent), hook_abort=True)
        finally:
            if execution is not None:
                await close(execution)
        if monotonic() >= operation.dispatch_before:
            return Outcome(state, pending=True, settled=True)
        last_pre_hook = operation.phase in {"stopping", "deleting"} and index == len(plan.callbacks)
        if (succeeded or last_pre_hook) and not await _hook_progress(
            runtime, operation, active=False if last_pre_hook else None, completed_app=app_id if succeeded else None
        ):
            return Outcome(state, pending=True)
    return None


async def perform(runtime: Runtime, operation: Operation) -> Outcome:
    if operation.phase in {"stopping", "deleting"}:
        blocked = await _execute_hooks(runtime, operation, operation.target.state)
        if blocked is not None:
            return blocked
    result = (
        Outcome(operation.target.state) if operation.provider_completed else await _perform_provider(runtime, operation)
    )
    if (
        operation.phase not in {"creating", "starting"}
        or result.pending
        or result.fault
        or result.envd_update_deferred
        or operation.hooks is None
    ):
        return result
    if not operation.provider_completed and not await _hook_progress(runtime, operation, provider_receipt=result):
        return Outcome(result.state, pending=True)
    return await _execute_hooks(runtime, operation, result.state) or result


async def _observe_envd_owner(provider: EnvironmentProvider, target: Target) -> EnvdOwner | None:
    try:
        with anyio.fail_after(5):
            return await provider.managed_envd_owner(
                dict(target.recipe), environment_id=target.environment_id, state=target.state
            )
    except EnvironmentProviderError as error:
        if error.category == EnvironmentProviderErrorCategory.MISSING:
            raise
        return None
    except (OperationError, ServiceError, TimeoutError):
        return None


async def _save_envd_owner_before(runtime: Runtime, operation: Operation, owner: EnvdOwner | None) -> Outcome | None:
    """Keep the first observation through provider polls and lost replies."""
    async with transaction(runtime.storage) as session:
        environment = await lock(session, EnvironmentRow, operation.environment_id)
        if (
            environment is None
            or not _owns(environment, operation)
            or environment.lease_expires_at is None
            or environment.lease_expires_at <= await now(session)
        ):
            return Outcome(operation.target.state, pending=True)
        if owner is None or await has_native_session(session, environment.id, other_than=owner):
            return Outcome(operation.target.state, envd_update_deferred=True)
        progress = OperationProgress.model_validate(environment.operation_progress or {})
        progress.envd_upgrade_owner = owner
        environment.operation_progress = progress.model_dump(mode="json", exclude_defaults=True)
        return None


async def _retire_old_envd_owner(
    session: AsyncSession, environment: EnvironmentRow, progress: OperationProgress, outcome: Outcome
) -> None:
    before, after = progress.envd_upgrade_owner, outcome.envd_owner_after
    if (
        isinstance(before, EnvdOwner)
        and after is not None
        and before.target_id == after.target_id
        and before.device_id == after.device_id
        and before.generation != after.generation
    ):
        # The managed target's runtime directory has one native owner. Fresh, authenticated scopes
        # on both sides of this operation fence the precise old incarnation, even across job reentry.
        await retire_envd_owner(session, environment.id, before)


async def _perform_provider(runtime: Runtime, operation: Operation) -> Outcome:
    """One bounded provider call for the claimed phase, with no database session held."""
    provider: EnvironmentProvider | None = None
    dispatched = False
    try:
        with anyio.fail_after(operation.seconds):
            if operation.e2b_desktop_template is not None and operation.target.recipe.get("template") == "auto":
                if operation.phase == "deleting":
                    # Preparation never allocated a sandbox. Its private base remains a reusable account asset.
                    return Outcome(None)
                if operation.phase == "creating":
                    from a13n_service.runs.environments.e2b_templates import prepare

                    assert isinstance(operation.target.account, ResolvedProvider)
                    template = await prepare(runtime, operation.e2b_desktop_template, operation.target.account)
                    if template is None:
                        return Outcome(None, pending=True)
                    operation = await _pin_e2b_template(runtime, operation, template)
            if operation.modal_desktop_image is not None and operation.target.recipe.get("image") == "auto":
                if operation.phase == "deleting":
                    return Outcome(None)
                if operation.phase == "creating":
                    from a13n_service.runs.environments.modal_images import prepare

                    assert isinstance(operation.target.account, ResolvedProvider)
                    image = await prepare(runtime, operation.modal_desktop_image, operation.target.account)
                    if image is None:
                        return Outcome(None, pending=True)
                    await _pin_modal_image(runtime, operation, image)
                    # Persist first; the next claim gets a full operation deadline for sandbox startup.
                    return Outcome(None, pending=True)
            if operation.daytona_desktop_snapshot is not None and operation.target.recipe.get("snapshot") == "auto":
                if operation.phase == "deleting":
                    return Outcome(None)
                if operation.phase == "creating":
                    from a13n_service.runs.environments.daytona_snapshots import prepare

                    assert isinstance(operation.target.account, ResolvedProvider)
                    snapshot = await prepare(runtime, operation.daytona_desktop_snapshot, operation.target.account)
                    if snapshot is None:
                        return Outcome(None, pending=True)
                    await _pin_daytona_snapshot(runtime, operation, snapshot)
                    # Persist first; the next claim gets a full operation deadline for sandbox startup.
                    return Outcome(None, pending=True)
            if operation.vercel_desktop_snapshot is not None and operation.target.recipe.get("snapshot") == "auto":
                if operation.phase == "deleting":
                    from a13n_service.runs.environments.vercel_snapshots import cancel

                    assert isinstance(operation.target.account, ResolvedProvider)
                    done = await cancel(
                        runtime, operation.vercel_desktop_snapshot, operation.target.account, operation.environment_id
                    )
                    return Outcome(None, pending=not done)
                if operation.phase == "creating":
                    from a13n_service.runs.environments.vercel_snapshots import prepare

                    assert isinstance(operation.target.account, ResolvedProvider)
                    snapshot = await prepare(runtime, operation.vercel_desktop_snapshot, operation.target.account)
                    if snapshot is None:
                        return Outcome(None, pending=True)
                    await _pin_vercel_snapshot(runtime, operation, snapshot)
                    # Persist first; the next claim gets a full operation deadline for sandbox startup.
                    return Outcome(None, pending=True)
            if operation.metrics is not None:
                endpoint = operation.metrics.environment.get("OTEL_EXPORTER_OTLP_METRICS_ENDPOINT")
                if endpoint is not None:
                    await runtime.endpoint_policy.validate(endpoint)
            provider = await open_provider(runtime, operation.target)
            owner_before = operation.envd_upgrade_owner
            if owner_before == "unobserved":
                owner_before = await _observe_envd_owner(provider, operation.target)
                if (blocked := await _save_envd_owner_before(runtime, operation, owner_before)) is not None:
                    return blocked
            if operation.envd_version is not None:
                provider.configure_envd_version(operation.envd_version)
            dispatched = True
            result = await _call(provider, operation)
            if isinstance(result, Pending):
                return Outcome(
                    result.state, pending=True, retry_after_seconds=result.retry_after_seconds, settled=result.settled
                )
            state = result.state if isinstance(result, Completed) else result
            if owner_before is not None:
                owner_after = await _observe_envd_owner(provider, replace(operation.target, state=state))
                if (
                    owner_after is None
                    or owner_after.target_id != owner_before.target_id
                    or owner_after.device_id != owner_before.device_id
                ):
                    return Outcome(state, pending=True)
                return Outcome(state, envd_owner_after=owner_after)
            return Outcome(state)
    except Exception as error:
        if (
            operation.phase == "creating"
            and isinstance(error, EnvironmentProviderError)
            and error.context.provider_key == "sprites"
            and error.code == "sprites_desktop_pending"
        ):
            return Outcome(observed_environment_state(error, operation.target.state), pending=True)
        logger.warning(
            "Environment operation failed",
            extra={
                "environment_id": operation.environment_id,
                "operation_id": operation.operation_id,
                "phase": operation.phase,
                "exception_details": exception_details(error),
            },
        )
        # A known target stays recorded even when a later step failed, so the next dispatcher can recover it.
        fault = (
            lost(operation.credential_changed)
            if operation.phase == "starting"
            and isinstance(error, EnvironmentProviderError)
            and error.category == EnvironmentProviderErrorCategory.MISSING
            else fault_of(error, dispatched=dispatched)
        )
        if (
            (operation.e2b_desktop_template is not None and operation.target.recipe.get("template") == "auto")
            or (operation.modal_desktop_image is not None and operation.target.recipe.get("image") == "auto")
            or (operation.daytona_desktop_snapshot is not None and operation.target.recipe.get("snapshot") == "auto")
            or (operation.vercel_desktop_snapshot is not None and operation.target.recipe.get("snapshot") == "auto")
        ):
            # Build uncertainty is retained by its own ledger; no sandbox allocation was dispatched yet.
            fault = replace(fault, certainty="not_dispatched")
        return Outcome(observed_environment_state(error, operation.target.state), fault)
    finally:
        if provider is not None:
            await close(provider)


async def publish(runtime: Runtime, operation: Operation, outcome: Outcome) -> None:
    """Record the call's outcome if the claim is still current; a superseded dispatcher changes nothing."""
    async with transaction(runtime.storage) as session:
        environment = await lock(session, EnvironmentRow, operation.environment_id)
        if environment is None or not _owns(environment, operation):
            return
        current = await now(session)
        environment.lease_owner = environment.lease_token_hash = environment.lease_expires_at = None
        environment.operation_deadline = environment.next_operation_at = None
        progress = OperationProgress.model_validate(environment.operation_progress or {})
        pre_hook_active = progress.hook_active and operation.phase in {"stopping", "deleting"}
        handle = Handle.model_validate(environment.handle)
        result = (
            "deferred"
            if outcome.envd_update_deferred
            else "pending"
            if outcome.pending
            else "failed"
            if outcome.fault is not None
            else "completed"
        )
        certainty = outcome.fault.certainty if outcome.fault is not None else "none"
        seconds = (
            max(0, (current - environment.operation_started_at).total_seconds())
            if environment.operation_started_at
            else 0
        )
        labels = {"phase": operation.phase, "result": result, "certainty": certainty}

        async def observed() -> None:
            OPERATION_DURATION.record(seconds, labels)

        after_commit(session, observed)
        if outcome.envd_update_deferred:
            # No guest mutation was dispatched. Keep the current binary and let work use the same instance.
            environment.status = "ready"
            environment.operation_id = environment.operation_started_at = None
            environment.operation_progress = None
            environment.handle = handle.model_copy(update={"envd_target_version": None}).model_dump(mode="json")
            environment.last_used_at = current
            return
        if outcome.pending:
            progress.hook_active = pre_hook_active
            environment.operation_progress = progress.model_dump(mode="json", exclude_defaults=True) or None
            environment.next_operation_at = current + timedelta(seconds=outcome.retry_after_seconds)
            environment.operation_unsettled = not outcome.settled
            if outcome.state is not None:
                environment.handle = handle.model_copy(
                    update={"state": outcome.state, "credential_version": operation.credential_version}
                ).model_dump(mode="json")
            environment.failure = None
            preparation_expired(environment, current)
            return
        if outcome.fault is not None:
            progress.hook_blocked = outcome.hook_abort and outcome.fault.permanent
            # Retain the pre-hook carrier between retry attempts, but only a live claim authorizes commands.
            progress.hook_active = pre_hook_active and not progress.hook_blocked
            environment.operation_progress = progress.model_dump(mode="json", exclude_defaults=True) or None
            if not progress.provider_completed:
                environment.handle = handle.model_copy(update={"state": outcome.state}).model_dump(mode="json")
            preparing = (
                (handle.e2b_desktop_template is not None and handle.recipe.get("template") == "auto")
                or (handle.modal_desktop_image is not None and handle.recipe.get("image") == "auto")
                or (handle.daytona_desktop_snapshot is not None and handle.recipe.get("snapshot") == "auto")
                or (handle.vercel_desktop_snapshot is not None and handle.recipe.get("snapshot") == "auto")
            )
            new_loss = outcome.fault is LOST and (environment.failure or {}).get("code") != LOST.code
            fault = replace(outcome.fault, certainty="not_dispatched") if preparing else outcome.fault
            if outcome.interrupted:
                if progress.provider_completed:
                    fault = replace(fault, certainty="known")
                elif pre_hook_active:
                    fault = replace(fault, certainty="not_dispatched")
            record_failure(environment, fault, current, unresolved=operation.unresolved and not preparing)
            preparation_expired(environment, current)
            if fault is LOST:
                if new_loss:
                    publish_event(session, runtime, environment, "lost", reason=LOST.code)
                from a13n_service.runs.environments.desktop.identity import invalidate

                await invalidate(session, handle.state)
                await retire_environment(session, environment.id)
            return
        environment.operation_unsettled = False
        environment.failure = None
        if preparation_expired(environment, current):
            progress.hook_active = False
            environment.operation_progress = progress.model_dump(mode="json", exclude_defaults=True) or None
            environment.handle = handle.model_copy(update={"state": outcome.state}).model_dump(mode="json")
            return
        reached = _REACHES[operation.phase]
        await _retire_old_envd_owner(session, environment, progress, outcome)
        environment.status = reached
        if reached == "ready":
            publish_event(
                session, runtime, environment, "ready", origin="create" if operation.phase == "creating" else "start"
            )
        elif reached == "deleted":
            publish_event(session, runtime, environment, "deleted", reason=progress.delete_reason or "explicit")
        else:
            publish_event(session, runtime, environment, "stopped")
        environment.operation_id = environment.operation_started_at = None
        environment.operation_progress = None
        environment.failure = None
        if operation.phase == "creating" and environment.metrics_application is not None:
            applied = MetricsApplication.model_validate(environment.metrics_application)
            environment.metrics_application = applied.model_copy(update={"applied_at": current}).model_dump(mode="json")
            environment.metrics_launch = None
        if reached == "deleted":
            await bootstrap_snapshots.discard(session, environment.id)
            await retire_environment(session, environment.id)
            environment.retirement_state = None if outcome.state is None else outcome.state.model_dump(mode="json")
            environment.handle = None
            environment.metrics_launch = environment.envd_bootstrap = None
        else:
            update = {"state": outcome.state, "credential_version": operation.credential_version}
            if reached == "ready" and operation.envd_version is not None:
                update.update(envd_version=operation.envd_version, envd_target_version=None)
            environment.handle = handle.model_copy(update=update).model_dump(mode="json")
        if reached == "ready":
            environment.last_used_at = current
            assert environment.provider_identity is not None, "the first claim froze it"
            if runtime.registry.get("environment", environment.provider_identity["type"]).requires_keepalive:
                environment.renew_at = current
        record(
            session,
            WorkspaceScope(environment.organization_id, environment.workspace_id),
            actor_id=None,
            action=f"environment.{reached}",
            target_kind="environment",
            target_id=environment.id,
            details={"operation_id": operation.operation_id},
        )


async def _pin_e2b_template(runtime: Runtime, operation: Operation, template: str) -> Operation:
    """Resolve the frozen preparation before allocation; later retries use this same native identity."""
    async with transaction(runtime.storage) as session:
        row = await lock(session, EnvironmentRow, operation.environment_id)
        if (
            row is None
            or row.generation != operation.generation
            or row.operation_id != operation.operation_id
            or row.lease_token_hash != secret_hash(operation.token)
            or row.status != "creating"
        ):
            raise conflict("environment", operation.environment_id, "operation_superseded")
        handle = Handle.model_validate(row.handle)
        if handle.state is not None or handle.recipe.get("template") not in {"auto", template}:
            raise conflict("environment", row.id, "desktop_template_changed")
        recipe = {**handle.recipe, "template": template}
        row.handle = handle.model_copy(update={"recipe": recipe}).model_dump(mode="json")
    return replace(operation, target=replace(operation.target, recipe=recipe))


async def _pin_modal_image(runtime: Runtime, operation: Operation, image: str) -> Operation:
    """Resolve the frozen preparation before allocation; later retries use this same native identity."""
    async with transaction(runtime.storage) as session:
        row = await lock(session, EnvironmentRow, operation.environment_id)
        if (
            row is None
            or row.generation != operation.generation
            or row.operation_id != operation.operation_id
            or row.lease_token_hash != secret_hash(operation.token)
            or row.status != "creating"
        ):
            raise conflict("environment", operation.environment_id, "operation_superseded")
        handle = Handle.model_validate(row.handle)
        if handle.state is not None or handle.recipe.get("image") not in {"auto", image}:
            raise conflict("environment", row.id, "desktop_image_changed")
        recipe = {**handle.recipe, "image": image}
        recipe.pop("base_image", None)
        row.handle = handle.model_copy(update={"recipe": recipe}).model_dump(mode="json")
    return replace(operation, target=replace(operation.target, recipe=recipe))


async def _pin_daytona_snapshot(runtime: Runtime, operation: Operation, snapshot: str) -> Operation:
    """Resolve the frozen preparation before allocation; later retries use this same native identity."""
    async with transaction(runtime.storage) as session:
        row = await lock(session, EnvironmentRow, operation.environment_id)
        if (
            row is None
            or row.generation != operation.generation
            or row.operation_id != operation.operation_id
            or row.lease_token_hash != secret_hash(operation.token)
            or row.status != "creating"
        ):
            raise conflict("environment", operation.environment_id, "operation_superseded")
        handle = Handle.model_validate(row.handle)
        if handle.state is not None or handle.recipe.get("snapshot") not in {"auto", snapshot}:
            raise conflict("environment", row.id, "desktop_snapshot_changed")
        recipe = {**handle.recipe, "snapshot": snapshot}
        recipe.pop("base_image", None)
        row.handle = handle.model_copy(update={"recipe": recipe}).model_dump(mode="json")
    return replace(operation, target=replace(operation.target, recipe=recipe))


async def _pin_vercel_snapshot(runtime: Runtime, operation: Operation, snapshot: str) -> Operation:
    """Resolve the frozen preparation before allocation; later retries use this same native identity."""
    async with transaction(runtime.storage) as session:
        row = await lock(session, EnvironmentRow, operation.environment_id)
        if (
            row is None
            or row.generation != operation.generation
            or row.operation_id != operation.operation_id
            or row.lease_token_hash != secret_hash(operation.token)
            or row.status != "creating"
        ):
            raise conflict("environment", operation.environment_id, "operation_superseded")
        handle = Handle.model_validate(row.handle)
        if handle.state is not None or handle.recipe.get("snapshot") not in {"auto", snapshot}:
            raise conflict("environment", row.id, "desktop_snapshot_changed")
        recipe = {**handle.recipe, "snapshot": snapshot}
        row.handle = handle.model_copy(update={"recipe": recipe}).model_dump(mode="json")
    return replace(operation, target=replace(operation.target, recipe=recipe))


async def advance(runtime: Runtime, environment_id: str, *, owner: str) -> None:
    """Dispatch the instance's outstanding operation once, unless nobody needs to or someone else is."""
    operation = await claim(runtime, environment_id, owner=owner)
    if operation is None:
        return
    await dispatch(runtime, operation)


async def dispatch(runtime: Runtime, operation: Operation) -> None:
    """Perform a claimed operation here and publish its fenced outcome without retaining a transaction."""
    if monotonic() >= operation.dispatch_before:
        return
    try:
        outcome = await perform(runtime, operation)
    except BaseException as error:
        # Interrupted mid-call: the effect is unknown until the next dispatcher reconciles the same operation.
        interrupted = Fault("environment_operation_interrupted", "The dispatcher stopped mid-call", "unknown")
        with anyio.CancelScope(shield=True), anyio.move_on_after(PUBLISH_SECONDS):
            await publish(
                runtime,
                operation,
                Outcome(observed_environment_state(error, operation.target.state), interrupted, interrupted=True),
            )
        raise
    await publish(runtime, operation, outcome)
