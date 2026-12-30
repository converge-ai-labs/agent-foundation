"""Browser admission and leased page/inventory serialization."""

import asyncio
from dataclasses import dataclass, field, replace
from datetime import datetime

import anyio
from a13n_harness import RunConfiguration
from a13n_harness.capabilities.browser import BrowserError, BrowserHumanControl, BrowserRuntimeChanged
from a13n_harness.tool_execution import current_execution
from a13n_logging import get_logger
from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from a13n_service.app_plugins import AppActivation
from a13n_service.infra.db import now, transaction
from a13n_service.infra.errors import conflict
from a13n_service.infra.ids import new_object_id
from a13n_service.resources.agents import stored
from a13n_service.runs.attempts import Lease
from a13n_service.runs.browsers import lifecycle
from a13n_service.runs.browsers.schemas import BrowserBinding
from a13n_service.runs.browsers.tables import BrowserBlockedRow, BrowserOperationRow, BrowserRow, BrowserSelectionRow
from a13n_service.runs.runtime import Runtime
from a13n_service.runs.schemas import RunOptions
from a13n_service.runs.tables import AttemptRow, RunRow, ToolExecutionRow
from a13n_service.runs.tool_executions.authority import lock_owner
from a13n_service.tenancy.authorize import ExecutionAuthority, WorkspaceScope

logger = get_logger(__name__)

GUIDANCE = (
    "The browser is under human control. This call did not execute. "
    "A handback notice is registered for this Thread if control returns with verified availability. "
    "Cancellation before viewer grant suppresses that notice. Continue unrelated work or finish the turn; "
    "do not poll or retry. After handback, observe afresh and decide the next action."
)


@dataclass(frozen=True)
class Permit:
    id: str
    browser_id: str
    generation: int
    episode: int
    geometry_revision: int
    epoch: int
    provider_id: str | None
    selected_id: str | None
    configuration: RunConfiguration
    activation: AppActivation = field(default_factory=AppActivation)


async def admit(
    runtime: Runtime,
    lease: Lease,
    binding: BrowserBinding,
    *,
    inventory: bool = True,
    register_blocked: bool = True,
    browser_wide: bool = False,
    expected_generation: int | None = None,
) -> Permit:
    permit: Permit | None = None
    try:
        async with transaction(runtime.storage) as session:
            run, row, current = await checked(session, runtime, lease, binding)
            if row.control != "automation":
                if not register_blocked:
                    raise BrowserHumanControl(GUIDANCE)
                await register(session, row, run)
            else:
                if expected_generation is not None and expected_generation != row.generation:
                    raise BrowserRuntimeChanged("Browser runtime changed.")
                if row.status == "stopping":
                    raise BrowserError("The browser is stopping. No call was dispatched.")
                selection = await session.get(BrowserSelectionRow, (row.id, lease.thread_id))
                selected_id = (
                    selection.target_id if selection is not None and selection.generation == row.generation else None
                )
                if not inventory and selected_id is None:
                    raise BrowserError("No selected page. List tabs, then explicitly select or open a tab.")
                target_id = None if inventory or browser_wide else selected_id
                pending = (
                    select(BrowserOperationRow.id)
                    .join(RunRow, RunRow.id == BrowserOperationRow.run_id)
                    .join(AttemptRow, AttemptRow.id == BrowserOperationRow.attempt_id)
                    .outerjoin(ToolExecutionRow, ToolExecutionRow.id == BrowserOperationRow.execution_id)
                    .where(
                        BrowserOperationRow.browser_id == row.id,
                        BrowserOperationRow.settled_at.is_(None),
                        BrowserOperationRow.generation == row.generation,
                        or_(
                            and_(
                                BrowserOperationRow.execution_id.is_(None),
                                RunRow.current_attempt_id == AttemptRow.id,
                                RunRow.status == "running",
                                AttemptRow.status.in_(("leased", "running")),
                                AttemptRow.lease_expires_at > current,
                            ),
                            and_(
                                ToolExecutionRow.completed_at.is_(None),
                                ToolExecutionRow.lease_expires_at > current,
                            ),
                        ),
                    )
                )
                if target_id is not None:
                    pending = pending.where(
                        or_(
                            BrowserOperationRow.target_id.is_(None),
                            BrowserOperationRow.target_id == target_id,
                            RunRow.thread_id == lease.thread_id,
                        )
                    )
                if await session.scalar(pending.limit(1)) is not None:
                    raise BrowserError(
                        "Another browser operation is in progress for this target. No call was dispatched."
                    )
                row.last_used_at = current
                row.observation_epoch += 1
                permit = Permit(
                    new_object_id("bop"),
                    row.id,
                    row.generation,
                    row.episode,
                    row.geometry_revision,
                    row.observation_epoch,
                    row.provider_id,
                    selected_id,
                    stored.require(RunOptions, run.options, kind="run", id=run.id).configuration or RunConfiguration(),
                    stored.require(AppActivation, run.app_activation, kind="run", id=run.id),
                )
                execution = current_execution()
                session.add(
                    BrowserOperationRow(
                        id=permit.id,
                        browser_id=row.id,
                        run_id=run.id,
                        attempt_id=lease.attempt_id,
                        execution_id=execution.execution_id if execution is not None else None,
                        generation=row.generation,
                        target_id=target_id,
                    )
                )
    except asyncio.CancelledError:
        if permit is not None:
            # Cancellation at transaction exit can leave a committed permit that the caller never received.
            await settle(runtime, permit, commit_fence=True, cancelling=True)
        raise
    # The registration must commit before the native capability returns its guidance.
    if permit is None:
        raise BrowserHumanControl(GUIDANCE)
    return permit


async def checked(
    session: AsyncSession, runtime: Runtime, lease: Lease, binding: BrowserBinding
) -> tuple[RunRow, BrowserRow, datetime]:
    """Check current execution authority and binding under the handback arbitration lock."""
    await lifecycle.lock_owners(session, (lease.thread_id,))
    run, principal = await lock_owner(session, runtime, lease)
    if binding.model_dump(mode="json") not in run.frozen_browser_bindings:
        raise conflict("browser", binding.browser_id, "browser_binding_changed")
    row = await lifecycle.find(session, lease.workspace_id, binding.browser_id, lock=True)
    lifecycle.usable(row)
    await lifecycle.authorize_use(
        session,
        principal,
        row,
        WorkspaceScope(lease.organization_id, lease.workspace_id),
        authority=ExecutionAuthority.model_validate(run.authority),
        registry=runtime.registry,
        activation=stored.require(AppActivation, run.app_activation, kind="run", id=run.id),
    )
    current = await now(session)
    if row.expires_at is not None and row.expires_at <= current:
        raise conflict("browser", row.id, "browser_expired")
    return run, row, current


async def register(session: AsyncSession, row: BrowserRow, run: RunRow) -> None:
    """Coalesce explicit requests and blocked calls under the caller-held Browser lock."""
    registration = await session.scalar(
        select(BrowserBlockedRow).where(
            BrowserBlockedRow.browser_id == row.id,
            BrowserBlockedRow.generation == row.generation,
            BrowserBlockedRow.episode == row.episode,
            BrowserBlockedRow.thread_id == run.thread_id,
        )
    )
    if registration is not None and registration.suppressed:
        # New intent gets new provenance; queued hints still name the retired identity.
        await session.delete(registration)
        await session.flush()
        registration = None
    if registration is None:
        session.add(
            BrowserBlockedRow(
                id=new_object_id("bblock"),
                browser_id=row.id,
                thread_id=run.thread_id,
                run_id=run.id,
                generation=row.generation,
                episode=row.episode,
                expires_at=None,
            )
        )


async def availability(runtime: Runtime, lease: Lease, binding: BrowserBinding, *, notify: bool = False) -> str:
    """Inspect without provisioning or page access; optionally register atomically with handback."""
    async with transaction(runtime.storage) as session:
        run, row, _ = await checked(session, runtime, lease, binding)
        if notify:
            from a13n_service.runs.browsers.context import browser_features

            if not browser_features(runtime, row).takeover:
                raise BrowserError("The selected browser does not support human control. No reminder was registered.")
        if row.status in {"stopping", "stopped"}:
            raise BrowserError("Browser runtime is unavailable. Handback cannot repair it.")
        if row.control != "automation":
            if notify:
                await register(session, row, run)
            return "takeover"
        return "available" if row.status == "ready" else "not_ready"


async def prepare(runtime: Runtime, lease: Lease, permit: Permit) -> Permit:
    """Publish supplier work only after CallCheck succeeds, atomically with the permit's generation."""
    async with transaction(runtime.storage) as session:
        await lifecycle.lock_owners(session, (lease.thread_id,))
        run, principal = await lock_owner(session, runtime, lease)
        row = await lifecycle.find(session, lease.workspace_id, permit.browser_id, lock=True)
        lifecycle.usable(row)
        if row.generation != permit.generation:
            raise BrowserRuntimeChanged("Browser runtime changed.")
        await lifecycle.authorize_use(
            session,
            principal,
            row,
            WorkspaceScope(lease.organization_id, lease.workspace_id),
            authority=ExecutionAuthority.model_validate(run.authority),
            registry=runtime.registry,
            activation=stored.require(AppActivation, run.app_activation, kind="run", id=run.id),
        )
        operation = await session.get_one(BrowserOperationRow, permit.id, with_for_update=True)
        if operation.settled_at is not None:
            raise BrowserError("Browser operation is no longer admitted.")
        await lifecycle.prepare_intent(session, row)
        operation.generation = row.generation
        return replace(
            permit,
            generation=row.generation,
            epoch=row.observation_epoch,
            selected_id=permit.selected_id if row.generation == permit.generation else None,
        )


async def recheck(runtime: Runtime, lease: Lease, binding: BrowserBinding, permit: Permit) -> None:
    async with transaction(runtime.storage) as session:
        run, row, _ = await checked(session, runtime, lease, binding)
        blocked = row.control != "automation"
        if blocked:
            await register(session, row, run)
        elif row.generation != permit.generation or row.episode != permit.episode:
            raise BrowserRuntimeChanged("Browser runtime or control episode changed.")
    if blocked:
        raise BrowserHumanControl(GUIDANCE)


async def settle(runtime: Runtime, permit: Permit, *, commit_fence: bool = False, cancelling: bool = False) -> None:
    """Release execution serialization without making any claim about the remote outcome."""

    async def persist() -> None:
        async with transaction(runtime.storage) as session:
            if commit_fence:
                # Wait for the admission transaction to release its Browser lock before looking up the permit.
                await session.get(BrowserRow, permit.browser_id, with_for_update=True)
            row = await session.get(BrowserOperationRow, permit.id, with_for_update=True)
            if row is not None and row.settled_at is None:
                row.settled_at = await now(session)

    # A raw Task.cancel() can still interrupt an AnyIO shield. Keep joining the same settlement task.
    cancelled: asyncio.CancelledError | None = None
    with anyio.CancelScope(shield=True):
        cleanup = asyncio.create_task(persist())
        try:
            while not cleanup.done():
                try:
                    await asyncio.shield(cleanup)
                except asyncio.CancelledError as error:
                    if cancelled is None:
                        cancelled = error
            cleanup.result()
        except Exception as error:
            if not cancelling and cancelled is None:
                raise
            logger.warning(
                "Browser permit settlement failed during cancellation", extra={"error_type": type(error).__name__}
            )
    if cancelled is not None and not cancelling:
        raise cancelled
