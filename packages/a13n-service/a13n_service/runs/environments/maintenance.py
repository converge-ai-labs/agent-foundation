"""Two sweeps: `maintain_environments` applies the current idle policies and continues every unfinished operation;
`renew_environments` renews the ready sandboxes that end unless renewed.

Each maintenance pass begins stop and delete operations for managed instances past their effective idle thresholds,
then dispatches a bounded batch of outstanding operations whose claim is free or expired. Idle deletion detaches
mounts except shared replacement primaries, which keep their link for the next acceptance. It revisits failed operations at its fixed interval with the same operation ID; it never invents a new
one. Renewal has its own sweep, so a slow lifecycle call never delays it.
"""

from collections.abc import Awaitable, Callable
from datetime import datetime
from functools import partial
from typing import Literal

import anyio
from a13n_logging import exception_details, get_logger
from sqlalchemy import ColumnElement, Integer, Select, SQLColumnExpression, and_, case, delete, func, or_, select, text

from a13n_service.infra.audit import record
from a13n_service.infra.db import transaction
from a13n_service.infra.ids import new_object_id
from a13n_service.infra.sweeps import Sweep, item
from a13n_service.resources.environment_instances.access import superseded
from a13n_service.resources.environment_templates.service import idle_past
from a13n_service.resources.providers.service import MANUAL_CLOUDFLARE_UNSUPPORTED, manual_cloudflare_provider
from a13n_service.resources.providers.tables import EnvironmentProviderRow
from a13n_service.runs.environments import bootstrap_snapshots, vercel_snapshots
from a13n_service.runs.environments.egress.storage import retire_environment
from a13n_service.runs.environments.events import publish_after_commit as publish_event
from a13n_service.runs.environments.lifecycle import (
    HOOK_CLEANUP_SECONDS,
    LOST,
    PHASES,
    advance,
    begin,
    confirmed_loss,
    in_use,
    mounted,
    settled,
    settled_clause,
    supports,
)
from a13n_service.runs.environments.mounts import PRIMARY
from a13n_service.runs.environments.renewal import renew
from a13n_service.runs.environments.tables import OPERATIONS, EnvironmentRow, ThreadEnvironmentRow
from a13n_service.runs.runtime import Runtime
from a13n_service.runs.tables import ThreadRow
from a13n_service.settings import PUBLISH_SECONDS
from a13n_service.tenancy.authorize import WorkspaceScope

logger = get_logger(__name__)


def _has_registered_provider(runtime: Runtime) -> ColumnElement[bool]:
    return (
        select(EnvironmentProviderRow.id)
        .where(
            EnvironmentProviderRow.id == EnvironmentRow.provider_id,
            EnvironmentProviderRow.type.in_(tuple(runtime.registry.environments)),
        )
        .exists()
    )


async def maintain_environments(runtime: Runtime, *, owner: str) -> None:
    """One maintenance pass; `owner` names this process in the claims it takes."""
    batch = runtime.settings.environments.batch
    await _retire_idle(runtime, "deleting", batch)
    await _retire_idle(runtime, "stopping", batch)
    due = select(EnvironmentRow.id).where(
        # Literal, so the partial index on unfinished operations applies.
        text(f"environments.status IN {OPERATIONS}"),
        EnvironmentRow.operation_progress["hook_blocked"].as_boolean().is_not(True),
        # Keep historical outcomes, but this provider cannot dispatch or reconcile them anymore.
        EnvironmentRow.failure["code"].astext.is_distinct_from(MANUAL_CLOUDFLARE_UNSUPPORTED),
        # Record the initial refusal; revisit the operation when its provider is registered again.
        or_(
            EnvironmentRow.failure["code"].astext.is_distinct_from("environment_provider_unavailable"),
            _has_registered_provider(runtime),
        ),
        # Settled preparation failures wait for retirement, not another dispatch.
        # Exclude them before LIMIT so retained/debug-held failures cannot starve other work.
        or_(
            EnvironmentRow.status.not_in(("creating", "starting")),
            EnvironmentRow.preparation_failed_at.is_(None),
            ~settled_clause(),
        ),
        # Settled guest startup/upgrade jobs need explicit retry, including instances without
        # failed-initial-preparation retention. Omit them before the bounded candidate scan.
        or_(
            EnvironmentRow.status.not_in(("creating", "starting")),
            EnvironmentRow.failure["code"].astext.not_in(("envd_upgrade_failed", "envd_startup_failed")).is_not(False),
            ~settled_clause(),
        ),
        or_(EnvironmentRow.lease_expires_at.is_(None), EnvironmentRow.lease_expires_at < func.now()),
        or_(EnvironmentRow.next_operation_at.is_(None), EnvironmentRow.next_operation_at <= func.now()),
    )
    await _each(
        runtime,
        due.order_by(EnvironmentRow.updated_at),
        partial(advance, runtime, owner=owner),
        "maintain_environments",
    )
    await _each(runtime, vercel_snapshots.orphaned(), partial(vercel_snapshots.drain, runtime), "maintain_environments")


async def renew_environments(runtime: Runtime) -> None:
    """One renewal pass: the due renewals, most urgent first."""
    due = (
        select(EnvironmentRow.id)
        .where(EnvironmentRow.renew_at <= func.now(), _has_registered_provider(runtime))
        .order_by(EnvironmentRow.renew_at)
    )
    await _each(runtime, due, partial(renew, runtime), "renew_environments")


def _idle_past(
    since: SQLColumnExpression[datetime], policy: Literal["stop_after_seconds", "delete_after_seconds"]
) -> ColumnElement[bool]:
    # An explicit null disables that timer; only an absent instance policy inherits.
    seconds = EnvironmentRow.idle_policy[policy].astext.cast(Integer)
    return case(
        (
            EnvironmentRow.idle_policy.is_not(None),
            since < func.clock_timestamp() - func.make_interval(0, 0, 0, 0, 0, 0, seconds),
        ),
        else_=idle_past(EnvironmentRow.template_id, since, policy),
    )


async def _retire_idle(runtime: Runtime, phase: Literal["stopping", "deleting"], batch: int) -> None:
    """Begin idle stops or deletes; active use and mounts are rechecked with fresh statements under each lock."""
    since = func.coalesce(EnvironmentRow.last_used_at, EnvironmentRow.created_at)
    capable = [definition.type for definition in runtime.registry.environments.values() if supports(definition, phase)]
    if phase == "stopping":
        conditions = [
            EnvironmentRow.status == "ready",
            EnvironmentRow.reclamation.is_(None),
            _idle_past(since, "stop_after_seconds"),
            # Stopping would clear the permanent failure that refuses its use, such as a lost sandbox's.
            or_(EnvironmentRow.failure.is_(None), ~EnvironmentRow.failure["permanent"].as_boolean()),
        ]
    else:
        idle_seconds = EnvironmentRow.reclamation["idle_delete_seconds"].astext.cast(Integer)
        retention = EnvironmentRow.reclamation["failed_retention_seconds"].astext.cast(Integer)
        replaced = superseded(EnvironmentRow.id)
        lost = EnvironmentRow.failure.contains({"code": LOST.code, "certainty": LOST.certainty, "permanent": True})
        conditions = [
            EnvironmentRow.status.not_in(("deleting", "deleted")),
            # Preserve the binding even before the first sharer chooses whether to recover.
            ~mounted(EnvironmentRow.id) | (lost.is_not(True) & ~replaced),
            or_(
                and_(replaced, settled_clause()),
                and_(
                    EnvironmentRow.status.in_(("reserved", "ready", "stopped")),
                    or_(
                        and_(
                            EnvironmentRow.reclamation.is_(None),
                            _idle_past(since, "delete_after_seconds"),
                        ),
                        since < func.clock_timestamp() - func.make_interval(0, 0, 0, 0, 0, 0, idle_seconds),
                    ),
                ),
                and_(
                    EnvironmentRow.status.in_(("creating", "starting")),
                    EnvironmentRow.preparation_failed_at
                    < func.clock_timestamp() - func.make_interval(0, 0, 0, 0, 0, 0, retention),
                    settled_clause(),
                ),
            ),
        ]
    idle = (
        select(EnvironmentRow)
        .where(
            text("environments.kind = 'managed'"),
            ~manual_cloudflare_provider(EnvironmentRow.provider_id),
            or_(
                EnvironmentRow.provider_identity.is_(None),
                EnvironmentRow.provider_identity["type"].astext.in_(capable),
            ),
            ~in_use(EnvironmentRow.id),
            or_(EnvironmentRow.debug_hold_until.is_(None), EnvironmentRow.debug_hold_until <= func.clock_timestamp()),
            *conditions,
        )
        .order_by(since)
        .limit(batch)
    )
    async with transaction(runtime.storage) as session:
        # These bounded scans run frequently. Compiling the correlated use checks costs more than an idle pass.
        await session.execute(text("SET LOCAL jit = off"))
        threads: set[str] = set()
        if phase == "deleting":
            # The threads whose mounts go with an instance precede it in the lock order. Neither lock waits: an
            # instance that a thread locked elsewhere mounts is left to a later pass.
            mounting = select(ThreadEnvironmentRow.thread_id).where(
                ThreadEnvironmentRow.environment_id.in_(idle.with_only_columns(EnvironmentRow.id))
            )
            threads = set(
                await session.scalars(
                    select(ThreadRow.id)
                    .where(ThreadRow.id.in_(mounting))
                    .order_by(ThreadRow.id)
                    .with_for_update(skip_locked=True)
                )
            )
        for environment in (await session.scalars(idle.with_for_update(skip_locked=True))).all():
            if await session.scalar(select(in_use(environment.id))):
                continue
            if environment.status in PHASES and not settled(environment):
                continue
            reason = "preparation_failed" if environment.preparation_failed_at is not None else "idle"
            if phase == "deleting":
                mounts = ThreadEnvironmentRow.environment_id == environment.id
                mounting = set(await session.scalars(select(ThreadEnvironmentRow.thread_id).where(mounts)))
                if not mounting <= threads or (mounting and confirmed_loss(environment)):
                    continue
                if await session.scalar(select(superseded(environment.id))):
                    if mounting:
                        continue
                    reason = "replaced"
                environment.retired_for_idle = reason == "idle"
                if environment.retired_for_idle and environment.replaces_environment_id is not None:
                    # Keep the shared primary binding so both early and late sharers can find the next successor.
                    mounts = mounts & (ThreadEnvironmentRow.name != PRIMARY)
                await session.execute(delete(ThreadEnvironmentRow).where(mounts))
            if environment.provider_identity is None:
                await retire_environment(session, environment.id)
                environment.status = "deleted"
                await bootstrap_snapshots.discard(session, environment.id)
                environment.operation_id = environment.operation_started_at = environment.operation_deadline = None
                environment.next_operation_at = None
                environment.operation_unsettled = False
                environment.operation_progress = None
                publish_event(session, runtime, environment, "deleted", reason=reason)
            else:
                await begin(
                    session, environment, phase, environment_hooks=runtime.environment_hooks, delete_reason=reason
                )
            record(
                session,
                WorkspaceScope(environment.organization_id, environment.workspace_id),
                actor_id=None,
                action="environment.stop" if phase == "stopping" else "environment.delete",
                target_kind="environment",
                target_id=environment.id,
                details={"reason": reason},
            )


async def _each(runtime: Runtime, due: Select[tuple[str]], call: Callable[[str], Awaitable[None]], sweep: str) -> None:
    """Call `call` concurrently for at most `environments.batch` of the `due` instances; a failure is logged."""
    async with transaction(runtime.storage) as session:
        environment_ids = list(await session.scalars(due.limit(runtime.settings.environments.batch)))
    async with anyio.create_task_group() as group:
        for environment_id in environment_ids:
            group.start_soon(_logged, call, environment_id, sweep)


async def _logged(call: Callable[[str], Awaitable[None]], environment_id: str, sweep: str) -> None:
    try:
        with item(sweep):
            await call(environment_id)
    except Exception as error:
        logger.warning(
            "Environment maintenance call failed",
            extra={
                "environment_id": environment_id,
                "error_type": type(error).__name__,
                "exception_details": exception_details(error),
            },
        )


def maintenance_sweep(runtime: Runtime) -> Sweep:
    settings = runtime.settings.environments
    owner = new_object_id("ctl")
    hook_budget = sum(hook.timeout + HOOK_CLEANUP_SECONDS for _, hook in runtime.environment_hooks)
    return Sweep(
        name="maintain_environments",
        every=settings.scan_seconds,
        run=partial(maintain_environments, runtime, owner=owner),
        # Two claims' worth: the dispatched calls are bounded by their deadlines and publication.
        timeout=(settings.operation_seconds + hook_budget) * 2 + 30,
    )


def renewal_sweep(runtime: Runtime) -> Sweep:
    settings = runtime.settings.environments
    return Sweep(
        name="renew_environments",
        every=settings.scan_seconds,
        run=partial(renew_environments, runtime),
        # One claim's worth: the dispatched renewals are bounded by their deadline and publication.
        timeout=settings.renewal_seconds + PUBLISH_SECONDS + 30,
    )
