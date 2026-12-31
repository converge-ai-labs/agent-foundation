"""Process-local receipt coordination for root Thread operations."""

from __future__ import annotations

import asyncio
import json
from collections import Counter, OrderedDict
from collections.abc import AsyncGenerator, Awaitable, Callable, Iterable
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from functools import partial
from time import monotonic
from typing import TYPE_CHECKING, Any, Literal
from uuid import uuid4

from a13n_harness import SafeFailure
from a13n_harness.acp import AcpError
from a13n_harness.capabilities.skills import BoundSkillCatalog
from a13n_harness.content import content_items
from a13n_harness.context import AgentContext
from a13n_harness.errors import HarnessError
from a13n_harness.input import RunInputValue
from a13n_harness.usage import RunUsageSummary
from a13n_logging import get_logger
from ag_ui.core import CustomEvent
from anyio import CancelScope, Event, Lock, create_task_group, get_cancelled_exc_class, move_on_after, sleep, to_thread
from anyio.abc import TaskGroup
from pydantic import JsonValue, TypeAdapter, ValidationError
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.exceptions import ModelHTTPError

from a13n_harness_ui.acp_sessions import IDLE_SESSION_LIMIT, AcpCommand, AcpOption, AcpOptionChange
from a13n_harness_ui.app_cards import AppCard, AppCardEvent
from a13n_harness_ui.app_plugin_types import AppIngress
from a13n_harness_ui.bot_models import BOT_THREAD_ID
from a13n_harness_ui.browser_handback import BrowserHandback
from a13n_harness_ui.diagnostics import exception_feedback
from a13n_harness_ui.environment_bindings import EnvironmentSelectionPatch
from a13n_harness_ui.errors import HarnessUiError, RunCoordinationError, StoreConflictError
from a13n_harness_ui.goal import GoalCapability, GoalView, saved_goal
from a13n_harness_ui.interaction_deadline import InteractionDeadline
from a13n_harness_ui.interaction_timeout import timeout_response
from a13n_harness_ui.latency import dispatch_timing, submit_phase
from a13n_harness_ui.live import HarnessUiLiveHub, HarnessUiSummaryHub, RootOperationNotice
from a13n_harness_ui.memory import MemoryOrganizationRun
from a13n_harness_ui.model_accounts.models import MainAccountSelection
from a13n_harness_ui.notification_origin import notification_origin
from a13n_harness_ui.notifications import root_operation_notice
from a13n_harness_ui.observation import UiObservation, finish_operation, record_input, record_output
from a13n_harness_ui.pending_prompt import PendingPrompt, SubmittedPrompt
from a13n_harness_ui.restart import GracefulRestart
from a13n_harness_ui.restart_models import RestartItem
from a13n_harness_ui.root_execution import RootContinuationSelection, RootRunAdmission, RootRunExecutor, RootRunOutcome
from a13n_harness_ui.root_input import RootInputFiles, detach_input
from a13n_harness_ui.root_inputs import InputDelivery, StrictRootInputs
from a13n_harness_ui.schedules.models import Outcome as ScheduleOutcome
from a13n_harness_ui.schedules.models import ScheduleOrigin
from a13n_harness_ui.schedules.repository import ScheduleRepository
from a13n_harness_ui.shutdown import Shutdown
from a13n_harness_ui.storage import ObjectRef, Thread, ThreadConfigurationMutation
from a13n_harness_ui.storage.contracts import COMPUTER_THREAD_ID, ThreadExecution, ThreadRunOutput
from a13n_harness_ui.surfaces import (
    ContinuationSelectionView,
    DecisionDeadlineView,
    EnvironmentOutcomeView,
    FailureView,
    RootActivityState,
    RootActivityView,
    RootControlResult,
    RootExecutionView,
    RootOperationFailureSummary,
    RootOperationStatus,
    RootOperationSummary,
    RootOperationView,
    RootRunOutcomeView,
    RootRunReceipt,
    RunModelOverrides,
    ThreadDeferredResponse,
)
from a13n_harness_ui.thread_branch import EditableInput, editable_input
from a13n_harness_ui.thread_service import MessageBranchSource, MessageRewind
from a13n_harness_ui.tool_executions import ToolExecutions

if TYPE_CHECKING:
    from a13n_harness import HarnessRunStream

    from a13n_harness_ui.acp_execution import AcpTurn
    from a13n_harness_ui.session_mcp import InboundAcpScope

_MAX_WAIT_SECONDS = 60.0
_EDIT_STOP_SECONDS = 8.0
_DELETE_STOP_SECONDS = 10.0
_MAX_VALUE_BYTES = 64 * 1024
_JSON_ADAPTER = TypeAdapter(JsonValue)
_JSON_MAPPING_ADAPTER = TypeAdapter(dict[str, JsonValue])
_RUN_USAGE_ADAPTER = TypeAdapter(RunUsageSummary)
_TERMINAL = frozenset(
    {
        RootOperationStatus.completed,
        RootOperationStatus.suspended,
        RootOperationStatus.failed,
        RootOperationStatus.cancelled,
    }
)


def _post_run_error_details(exc: BaseException) -> list[dict[str, str]]:
    if isinstance(exc, BaseExceptionGroup):
        return [detail for error in exc.exceptions for detail in _post_run_error_details(error)]
    # Gateways can echo input from the prediction reference in the error body.
    message = f"Provider HTTP status {exc.status_code}" if isinstance(exc, ModelHTTPError) else str(exc)
    return [{"error_type": type(exc).__name__, "error_message": " ".join(message.split())[:500]}]


@dataclass(slots=True)
class _RootOperation:
    receipt: RootRunReceipt
    status: RootOperationStatus
    done: Event
    run_recorded: Event | None = None
    scope: CancelScope | None = None
    stream: HarnessRunStream[Any] | None = None
    acp_turn: AcpTurn | None = None
    is_acp: bool = False
    retire_acp_on_release: bool = False
    project_id: str | None = None
    coordinator_thread_id: str | None = None
    input_files: RootInputFiles | None = None
    branch_source: Thread | None = None
    selected_checkpoint: ObjectRef | None = None
    checkpoint_selection_failed: bool = False
    continuing_turn: bool = False
    editable_input: EditableInput | None = None
    composition: ObjectRef | None = None
    run_id: str | None = None
    inbox_items: set[str] = field(default_factory=set)
    started_at: datetime | None = None
    completed_at: datetime | None = None
    outcome: RootRunOutcomeView | None = None
    failure: FailureView | None = None
    cancel_requested: bool = False
    stop_requested: bool = False
    settling: bool = False
    restart: RestartItem | None = None
    goal: GoalView | None = None
    goal_capability: GoalCapability | None = None
    observation_only: bool = False
    preparing_saved: bool = False
    main_account: MainAccountSelection | None = None
    skill_catalog: BoundSkillCatalog | None = None
    strict_inputs: StrictRootInputs | None = None
    schedule_origin: ScheduleOrigin | None = None
    schedule_quiet: bool = False
    schedule_tools_enabled: bool = False
    schedule_ownership: AsyncExitStack = field(default_factory=AsyncExitStack)
    schedule_settlement_view: RootOperationView | None = None


@dataclass(slots=True)
class _InteractionWait:
    response: ThreadDeferredResponse
    expires_at: datetime
    timing: InteractionDeadline
    cancelled: Event
    coordinator_thread_id: str | None = None
    armed: bool = True
    changed: Event = field(default_factory=Event)

    @property
    def deadline(self) -> float:
        return self.timing.deadline

    def wake(self) -> None:
        self.changed.set()
        self.changed = Event()

    def disarm(self) -> None:
        self.armed = False
        self.cancelled.set()
        self.wake()

    def view(self) -> DecisionDeadlineView:
        now = monotonic()
        return DecisionDeadlineView(
            continuation_id=self.response.expected_continuation_id,
            expires_at=self.expires_at,
            server_time=self.timing.server_time(self.expires_at, now),
            can_extend=self.timing.can_extend(now),
        )


@dataclass(slots=True)
class _ThreadFence:
    lock: Lock
    users: int = 0


@dataclass(frozen=True, slots=True)
class MessageEditAdmission:
    reservation: Event
    prepare: Callable[[], Awaitable[MessageRewind]]
    select: Callable[[MessageRewind, ObjectRef, tuple[ThreadExecution, SubmittedPrompt] | None], Awaitable[Thread]]


class RootRunCoordinator:
    """Own App-lifetime root tasks and correlate every control to one receipt.

    State belongs to one event loop. Receipt transitions do not suspend.
    Admission and idle-only mutations fence the same Thread; shutdown drains
    these caller-owned operations before joining the admitted root tasks.
    """

    def __init__(
        self,
        executor: RootRunExecutor,
        *,
        summary_hub: HarnessUiSummaryHub | None = None,
        live_hub: HarnessUiLiveHub | None = None,
        terminal_retention: int = 256,
        observation: UiObservation | None = None,
        touch_thread: Callable[[str], Awaitable[None]] | None = None,
        save_execution: Callable[[str, ThreadExecution, bool, ThreadRunOutput | None], Awaitable[bool]] | None = None,
        interaction_timeouts: bool = False,
        notify: Callable[[str, RootOperationNotice], None] | None = None,
        on_settled: Callable[[str | None, RootOperationView], Awaitable[None]] | None = None,
        has_pending_followups: Callable[[str], Awaitable[bool]] | None = None,
        on_human_admitted: Callable[[RootRunAdmission, RootOperationView], Awaitable[None]] | None = None,
        restart_coordinator: GracefulRestart | None = None,
        on_input_admitted: Callable[[str | None], None] | None = None,
        tool_executions: ToolExecutions | None = None,
        browser_handback: BrowserHandback | None = None,
        schedules: ScheduleRepository | None = None,
    ) -> None:
        if terminal_retention < 1:
            raise ValueError("terminal_retention must be positive")
        self._tool_executions = tool_executions
        self._browser_handback = browser_handback
        self._schedules = schedules
        self.schedule_cleanup: Callable[[str], None] | None = None
        self.schedule_tools: Callable[[RootRunAdmission, bool], tuple[AbstractCapability[AgentContext], ...]] | None = (
            None
        )
        self._observation = observation or UiObservation()
        self._restart = restart_coordinator
        self._executor = executor
        self._acp_prune_lock = Lock()
        self._predictions: dict[str, CancelScope] = {}
        self._touch_thread = touch_thread
        self._save_execution = save_execution
        self._summary_hub = summary_hub
        self._live_hub = live_hub
        self._notify = notify
        self._on_settled = on_settled
        self._has_pending_followups = has_pending_followups
        self._on_human_admitted = on_human_admitted
        self._on_input_admitted = on_input_admitted
        self._lock = Lock()  # Coordinator lifecycle only, never Thread I/O.
        self._thread_fences: dict[str, _ThreadFence] = {}
        self._fences_idle = Event()
        self._fences_idle.set()
        self._operations: dict[str, _RootOperation] = {}
        self._active_by_thread: dict[str, str] = {}
        self._pending_worker_settlements: dict[str, str] = {}
        self._waiting_goals: dict[str, str] = {}
        self._message_edits: dict[str, Event] = {}
        self._deletions: dict[str, Event] = {}
        self._latest_terminal: OrderedDict[str, RootOperationView] = OrderedDict()
        self._terminal_receipts: OrderedDict[str, None] = OrderedDict()
        self._terminal_retention = terminal_retention
        self._task_group_context: Any | None = None
        self._task_group: TaskGroup | None = None
        self._accepting = False
        self._interaction_timeouts = interaction_timeouts
        self._interaction_waits: dict[str, _InteractionWait] = {}

    async def start(self) -> None:
        async with self._lock:
            if self._task_group is not None:
                raise RunCoordinationError("Root coordination is already started.", code="root_coordinator_started")
            context = create_task_group()
            task_group = await context.__aenter__()
            self._task_group_context = context
            self._task_group = task_group
            if self._tool_executions is not None:
                self._tool_executions.start(task_group)
            if self._browser_handback is not None:
                self._browser_handback.start(task_group)
            self._accepting = True

    async def seal_admission(self) -> None:
        """Reject new fence users without waiting for caller-owned captures."""
        async with self._lock:
            self._accepting = False
            self._waiting_goals.clear()
            for thread_id in tuple(self._predictions):
                self.cancel_prediction(thread_id)

    def is_waiting_goal(self, thread_id: str, continuation_id: str) -> bool:
        return self._waiting_goals.get(thread_id) == continuation_id

    def replace_waiting_goal(self, thread_id: str, continuation_id: str) -> None:
        self._waiting_goals[thread_id] = continuation_id

    async def edit_active_goal(
        self,
        thread_id: str,
        objective: str,
        *,
        expected_revision: int,
        expected_goal_id: str | None,
        expected_continuation_id: str | None,
        notify: bool,
    ) -> GoalView | None:
        """Run under the Thread fence shared with admission and inactive mutations."""
        operation = self._active_operation(thread_id)
        if operation is None:
            return None
        if expected_continuation_id is not None:
            raise StoreConflictError("The selected Goal changed. Reload it before saving.", code="goal_edit_conflict")
        if notify:
            raise StoreConflictError("Only a waiting Goal can be notified.", code="goal_edit_conflict")
        if operation.goal_capability is None or operation.settling or operation.cancel_requested:
            raise StoreConflictError("The Goal is changing phase. Reload it before saving.", code="goal_edit_conflict")
        accepted = await operation.goal_capability.edit(
            objective, expected_revision=expected_revision, expected_goal_id=expected_goal_id
        )
        return accepted.public_view()

    def replace_goal_checkpoint(self, thread_id: str, previous: str, replacement: str, *, waiting: bool) -> None:
        if waiting:
            self.replace_waiting_goal(thread_id, replacement)
        pending = self._interaction_waits.get(thread_id)
        if pending is not None and pending.response.expected_continuation_id == previous:
            pending.response = pending.response.model_copy(update={"expected_continuation_id": replacement})
            pending.wake()

    def discard_waiting_goal(self, thread_id: str) -> None:
        self._waiting_goals.pop(thread_id, None)

    def worker_settlement_delivered(self, receipt_id: str) -> None:
        self._pending_worker_settlements.pop(receipt_id, None)

    def has_active_or_settling_workers(self, coordinator_id: str) -> bool:
        # Archived workers cannot start a Run, and archive requires an inactive Thread.
        # Admission captures ownership before registering the active operation.
        return coordinator_id in self._pending_worker_settlements.values() or any(
            self._operations[rid].coordinator_thread_id == coordinator_id for rid in self._active_by_thread.values()
        )

    async def _has_worker_work(self, coordinator_id: str) -> bool:
        def local_work() -> bool:
            return self.has_active_or_settling_workers(coordinator_id) or any(
                wait.armed and wait.coordinator_thread_id == coordinator_id for wait in self._interaction_waits.values()
            )

        if local_work():
            return True
        if self._has_pending_followups is not None:
            # Resolving lifecycle eligibility may read settings. Recheck process-local
            # work in case it changed while that read was in flight.
            return await self._has_pending_followups(coordinator_id) or local_work()
        return False

    async def has_pending_retention_delivery(self, thread_id: str) -> bool:
        """Check queued work without blocking on unrelated active workers."""
        return thread_id in self._pending_worker_settlements.values() or (
            self._has_pending_followups is not None and await self._has_pending_followups(thread_id)
        )

    def cancel_prediction(self, thread_id: str) -> None:
        if (scope := self._predictions.pop(thread_id, None)) is not None:
            scope.cancel()

    async def _run_post_run(
        self,
        scope: CancelScope,
        thread_id: str,
        execution_id: str,
        continuation_id: str | None,
        outcome: RootRunOutcome,
        account: MainAccountSelection | None,
        quiet_followup_from: str | None,
    ) -> None:
        assert outcome.post_run is not None
        try:
            with scope:
                if not scope.cancel_called:
                    await outcome.post_run.run(
                        model_resolver=outcome.post_run_model_resolver(account),
                        usage_reporter=outcome.usage_reporter,
                        metadata={
                            "continuation_id": continuation_id,
                            "execution_id": execution_id,
                            "quiet_completion": outcome.quiet_completion,
                            "quiet_followup_from": quiet_followup_from,
                        },
                    )
        except Exception as exc:
            details = _post_run_error_details(exc)
            get_logger(__name__).info(
                "Root post-run hooks failed",
                extra={
                    "thread_id": thread_id,
                    "execution_id": execution_id,
                    **({"errors": details} if isinstance(exc, BaseExceptionGroup) else details[0]),
                },
            )
        finally:
            if self._predictions.get(thread_id) is scope:
                del self._predictions[thread_id]

    async def stop_admission(self) -> None:
        await self.seal_admission()
        await self.drain_admission()

    async def drain_admission(self) -> None:
        """Join caller-owned captures and mutations after sealing new fence users."""
        await self._fences_idle.wait()
        # A capture already holding a fence can install an interaction as it exits.
        self._cancel_interactions()

    def _cancel_interactions(self) -> None:
        for pending in self._interaction_waits.values():
            pending.disarm()
        self._interaction_waits.clear()

    async def interaction_expiry(self, thread_id: str, continuation_id: str) -> datetime | None:
        """Return only the current process's deadline for this exact continuation."""
        view = self.interaction_deadline(thread_id, continuation_id)
        return view.expires_at if view is not None else None

    def interaction_deadline(self, thread_id: str, continuation_id: str) -> DecisionDeadlineView | None:
        pending = self._interaction_waits.get(thread_id)
        if pending is None or pending.response.expected_continuation_id != continuation_id:
            return None
        return pending.view()

    async def extend_decisions(self, thread_id: str, continuation_id: str) -> DecisionDeadlineView:
        async with self._thread_fence(thread_id):
            pending = self._interaction_waits.get(thread_id)
            if pending is None or pending.response.expected_continuation_id != continuation_id:
                raise RunCoordinationError(
                    "This decision batch has no active deadline.", code="thread_interaction_stale"
                )
            now = monotonic()
            if now >= pending.deadline:
                raise RunCoordinationError("The interaction deadline has elapsed.", code="thread_interaction_expired")
            previous = pending.deadline
            changed = pending.timing.extend(now)
            if changed:
                pending.expires_at += timedelta(seconds=pending.deadline - previous)
                pending.wake()
            view = pending.view()
        if changed and self._summary_hub is not None:
            await self._summary_hub.publish(kind="thread", root_thread_id=thread_id, thread_id=thread_id)
        return view

    async def active_thread_ids(self) -> tuple[str, ...]:
        """Snapshot all preparing, running and cancelling roots in this App."""

        return tuple(self._active_by_thread)

    def busy_thread_ids(
        self, thread_ids: Iterable[str], *, ignore_deletion: Event | None = None, include_admission: bool = False
    ) -> frozenset[str]:
        """Return blocked roots, optionally including in-progress admission before registration."""

        return frozenset(
            thread_id
            for thread_id in thread_ids
            if thread_id in self._active_by_thread
            or thread_id in self._message_edits
            or (include_admission and thread_id in self._thread_fences)
            or (thread_id in self._deletions and self._deletions[thread_id] is not ignore_deletion)
        )

    async def cancel_threads(self, thread_ids: Iterable[str]) -> tuple[Event, ...]:
        """Request cooperative cancellation concurrently for active root operations on the given Threads."""
        receipt_ids: list[str] = []
        done_events: list[Event] = []
        for thread_id in thread_ids:
            receipt_id = self._active_by_thread.get(thread_id)
            if receipt_id is None:
                continue
            operation = self._operations.get(receipt_id)
            if operation is None:
                continue
            receipt_ids.append(receipt_id)
            done_events.append(operation.done)
        if receipt_ids:
            async with create_task_group() as group:
                for receipt_id in receipt_ids:
                    group.start_soon(self.cancel, receipt_id)
        return tuple(done_events)

    async def active_count(self) -> int:
        """Return the number of process-local active root operations."""

        return len(self._active_by_thread)

    async def close(self, *, timeout_seconds: float, shutdown: Shutdown | None = None) -> None:
        if timeout_seconds < 0:
            raise ValueError("timeout_seconds must be nonnegative")
        context = self._task_group_context
        task_group = self._task_group
        if task_group is not None:
            task_group.cancel_scope.shield = True
        active: tuple[_RootOperation, ...] = ()
        # The group's own failure cancellation is not blocked by its shield.
        # Leave this inner scope before exiting the manually entered task group.
        with CancelScope(shield=True):
            await self.stop_admission()
            active = tuple(
                self._operations[receipt_id]
                for receipt_id in self._active_by_thread.values()
                if receipt_id in self._operations
            )
            for operation in active:
                await self._request_cancel(operation)
        if context is None or task_group is None:
            return
        with shutdown.grace() if shutdown is not None else move_on_after(timeout_seconds, shield=True) as grace:
            for operation in active:
                await operation.done.wait()
        if grace.cancel_called:
            task_group.cancel_scope.cancel()
        try:
            # Structured ownership requires the join before the App closes its store.
            # The timeout bounds graceful drain before cooperative cancellation; it
            # cannot forcibly preempt trusted Python code that shields cancellation.
            await context.__aexit__(None, None, None)
        finally:
            with CancelScope(shield=True):
                async with self._lock:
                    self._task_group_context = None
                    self._task_group = None
                    self._active_by_thread.clear()

    @asynccontextmanager
    async def _thread_fence(self, thread_id: str) -> AsyncGenerator[None]:
        if not self._accepting:
            raise RunCoordinationError("Root coordination is not accepting work.", code="app_stopping")
        if not self._thread_fences:
            self._fences_idle = Event()
        entry = self._thread_fences.get(thread_id)
        if entry is None:
            entry = self._thread_fences[thread_id] = _ThreadFence(Lock())
        entry.users += 1
        try:
            async with entry.lock:
                yield
        finally:
            # A cancelled waiter still owns a reference to this exact lock.
            # Retire it only after the last holder/waiter has left.
            entry.users -= 1
            if entry.users == 0:
                del self._thread_fences[thread_id]
                if not self._thread_fences:
                    self._fences_idle.set()

    @asynccontextmanager
    async def require_inactive(
        self,
        thread_id: str,
        *,
        clear_interaction: bool = True,
        deletion_reservation: Event | None = None,
        conflict_message: str | None = None,
    ) -> AsyncGenerator[None]:
        """Serialize an idle-only mutation against root admission for one Thread."""

        async with self._thread_fence(thread_id):
            if (
                thread_id in self._active_by_thread
                or thread_id in self._message_edits
                or self._deletions.get(thread_id) is not deletion_reservation
            ):
                raise RunCoordinationError(
                    conflict_message
                    or "Wait for the active root operation or message edit to finish before changing this Thread.",
                    code="thread_run_active",
                )
            yield
            if clear_interaction and (pending := self._interaction_waits.pop(thread_id, None)) is not None:
                pending.disarm()

    def discard_interaction(self, thread_id: str, digest: str) -> None:
        pending = self._interaction_waits.get(thread_id)
        if pending is not None and pending.response.expected_continuation_id == digest:
            self._interaction_waits.pop(thread_id)
            pending.disarm()

    @asynccontextmanager
    async def configuration_fence(self, thread_id: str) -> AsyncGenerator[None]:
        """Allow an active Run; serialize the head update with admission and deletion."""
        async with self._thread_fence(thread_id):
            if thread_id in self._deletions or thread_id in self._message_edits:
                raise RunCoordinationError("This Thread is being deleted or edited.", code="thread_run_active")
            yield

    async def configuration_committed(self, thread_id: str, *, uses_acp: bool) -> None:
        """Call under the Thread fence, after committing the new configuration."""
        active = self._active_operation(thread_id)
        if active is not None:
            if uses_acp or active.is_acp:
                active.retire_acp_on_release = True
        elif uses_acp:
            await self._retire_acp_configuration(thread_id)

    async def _retire_acp_configuration(self, thread_id: str) -> None:
        try:
            await self._executor.acp_sessions.retire(thread_id)
        except Exception as error:
            get_logger(__name__).warning(
                "Could not retire ACP session after Thread configuration changed",
                extra={"thread_id": thread_id, "error_type": type(error).__name__},
            )

    async def _active_acp_options(self, thread_id: str) -> tuple[AcpOption, ...]:
        active = self._active_operation(thread_id)
        if active is None or not active.is_acp or active.retire_acp_on_release:
            return ()
        scope = await self._executor.acp_configuration_scope(thread_id)
        if scope is None or self._active_operation(thread_id) is not active or active.retire_acp_on_release:
            return ()
        return self._executor.acp_sessions.options(thread_id, scope=scope)

    async def acp_commands(self, thread_id: str) -> tuple[AcpCommand, ...]:
        async with self._thread_fence(thread_id):
            active = self._active_operation(thread_id)
            if active is not None and (not active.is_acp or active.retire_acp_on_release):
                return ()
            return await self._executor.acp_commands(thread_id, allow_saved=active is None)

    async def acp_options(self, thread_id: str, change: AcpOptionChange | None) -> tuple[AcpOption, ...]:
        if change is None:
            if thread_id in self._active_by_thread:
                return await self._active_acp_options(thread_id)
            return await self._executor.prepare_acp_options(thread_id, None)
        async with self.require_inactive(thread_id, clear_interaction=False):
            options = await self._executor.prepare_acp_options(thread_id, change)
        if options:
            await self._prune_idle_acp(keep=thread_id)
        return options

    async def prepare_inbound_acp(
        self,
        thread_id: str,
        scope: InboundAcpScope,
        change: AcpOptionChange | None = None,
    ) -> tuple[AcpOption, ...]:
        async with self.require_inactive(thread_id, clear_interaction=False):
            return await self._executor.prepare_acp_options(thread_id, change, inbound=scope)

    async def cached_inbound_acp_options(self, thread_id: str, scope: InboundAcpScope) -> tuple[AcpOption, ...]:
        return await self._executor.prepare_acp_options(thread_id, None, inbound=scope, cached=True)

    async def cached_inbound_acp_commands(self, thread_id: str, scope: InboundAcpScope) -> tuple[AcpCommand, ...]:
        return await self._executor.cached_inbound_acp_commands(thread_id, scope)

    async def maintain_acp_sessions(self) -> None:
        while self._accepting:
            await sleep(15)
            self._executor.prune_side_prefixes()
            await self._prune_idle_acp()

    async def _prune_idle_acp(self, *, keep: str | None = None) -> None:
        if not self._accepting or self._acp_prune_lock.locked():
            return
        async with self._acp_prune_lock:
            sessions = self._executor.acp_sessions
            await sessions.prune_idle_previews()
            candidates = sessions.idle_candidates()
            disconnected = dict.fromkeys(sessions.disconnected_candidates())
            remaining = len(candidates)
            for thread_id in (*disconnected, *candidates):
                if not self._accepting:
                    return
                lost = thread_id in disconnected
                force = remaining > IDLE_SESSION_LIMIT
                if not lost:
                    if thread_id == keep:
                        continue
                    if not force and not sessions.idle_expired(thread_id):
                        break
                    remaining -= 1
                if (
                    thread_id in self._thread_fences
                    or thread_id in self._active_by_thread
                    or thread_id in self._message_edits
                    or thread_id in self._deletions
                    or (not lost and thread_id in self._interaction_waits)
                ):
                    continue
                # The fence pins admission, option writes and clear-context while
                # checking the durable state and retiring this idle resident.
                try:
                    async with self._thread_fence(thread_id):
                        if lost:
                            await sessions.retire_idle(thread_id)
                        else:
                            await self._executor.retire_idle_acp(thread_id, force=force)
                except Exception:
                    get_logger(__name__).warning("Could not retire idle ACP session: %s", thread_id, exc_info=True)

    @asynccontextmanager
    async def message_branch_source(self, thread_id: str) -> AsyncGenerator[MessageBranchSource | None]:
        """Pin admission while resolving historical and current input boundaries."""
        async with self._thread_fence(thread_id):
            yield self._message_branch_source(thread_id)

    def _message_branch_source(self, thread_id: str) -> MessageBranchSource | None:
        receipt = self._active_by_thread.get(thread_id)
        if receipt is None:
            return None
        operation = self._operations[receipt]
        assert operation.branch_source is not None
        return MessageBranchSource(
            operation.branch_source, receipt, operation.continuing_turn, operation.editable_input, operation.run_id
        )

    @asynccontextmanager
    async def reserve_message_edit(self, thread_id: str) -> AsyncGenerator[tuple[MessageBranchSource | None, Event]]:
        # A reservation excludes competing admissions and idle mutations while
        # the selected Run settles. The fence itself is released before Stop.
        async with self._thread_fence(thread_id):
            if thread_id in self._message_edits or thread_id in self._deletions:
                raise RunCoordinationError(
                    "This Thread already has a pending message edit or deletion.", code="thread_run_active"
                )
            reservation = self._message_edits[thread_id] = Event()
            source = self._message_branch_source(thread_id)
        try:
            yield source, reservation
        finally:
            del self._message_edits[thread_id]
            reservation.set()

    @asynccontextmanager
    async def reserve_deletion(self, thread_ids: Iterable[str]) -> AsyncGenerator[Event]:
        """Exclude new admissions, edits, and follow-ups across target roots while stopping for deletion."""
        ordered = tuple(sorted(set(thread_ids)))
        reservation = Event()
        async with AsyncExitStack() as fences:
            for root_id in ordered:
                await fences.enter_async_context(self._thread_fence(root_id))
            for root_id in ordered:
                if root_id in self._message_edits or root_id in self._deletions:
                    raise RunCoordinationError(
                        "Wait for the active message edit or deletion to finish before deleting.",
                        code="thread_run_active",
                    )
            for root_id in ordered:
                self._deletions[root_id] = reservation
        try:
            yield reservation
        finally:
            for root_id in ordered:
                if self._deletions.get(root_id) is reservation:
                    del self._deletions[root_id]
            reservation.set()

    async def wait_for_message_edit(self, thread_id: str) -> bool:
        """Wait once for an existing admission reservation to publish its successor or release the slot."""
        reservation = self._message_edits.get(thread_id)
        if reservation is None:
            return False
        await reservation.wait()
        return True

    async def stop_for_message_edit(self, receipt_id: str) -> ObjectRef | None:
        """Only stop the captured receipt, outside the admission fence."""
        operation = self._operations.get(receipt_id)
        if operation is None:
            raise RunCoordinationError("Conversation history changed. Reopen the message.", code="thread_branch_stale")
        with move_on_after(_EDIT_STOP_SECONDS):
            await self.cancel(receipt_id)
            await operation.done.wait()
        if not operation.done.is_set():
            raise RunCoordinationError(
                "The active run did not stop in time. Your edit was not applied.", code="thread_edit_stop_timeout"
            )
        if operation.checkpoint_selection_failed or (
            operation.failure is not None and operation.failure.code == "execution_status_save_failed"
        ):
            raise RunCoordinationError(
                "The active run could not settle safely. Your edit was not applied.", code="thread_edit_stop_failed"
            )
        assert operation.branch_source is not None
        return operation.selected_checkpoint or operation.branch_source.continuation

    def settled_message_checkpoint(self, thread_id: str, receipt_id: str) -> ObjectRef | None:
        operation = self._operations.get(receipt_id)
        if (
            operation is None
            or operation.receipt.thread_id != thread_id
            or not operation.done.is_set()
            or operation.checkpoint_selection_failed
        ):
            return None
        return operation.selected_checkpoint

    async def submit_prompt(
        self,
        *,
        thread_id: str,
        prompt: RunInputValue | None = None,
        environment: EnvironmentSelectionPatch | None = None,
        mutation: ThreadConfigurationMutation | None = None,
        model_overrides: RunModelOverrides | None = None,
        touch: bool = False,
        goal: GoalView | None = None,
        reject_waiting_goal: bool = False,
        prepare_prompt: Callable[[], Awaitable[RunInputValue]] | None = None,
        human_input: bool = False,
        reject_deferred: bool = False,
        authorize: Callable[[], Awaitable[None]] | None = None,
        bot_input: bool = False,
        task_input: bool = False,
        strict_inputs: StrictRootInputs | None = None,
        run_capabilities: tuple[AbstractCapability[AgentContext], ...] = (),
        inbound_acp: InboundAcpScope | None = None,
        on_admitted: Callable[[RootRunReceipt], None] | None = None,
        retain_run: bool = False,
        edit: MessageEditAdmission | None = None,
        ingress: AppIngress | None = None,
        schedule_origin: ScheduleOrigin | None = None,
        inherit_interactive_schedules: bool = False,
        submitted_prompt: SubmittedPrompt | None = None,
        retry_of: str | None = None,
    ) -> RootRunReceipt:
        if thread_id == COMPUTER_THREAD_ID:
            raise RunCoordinationError("Use the Live Computer workbench.", code="computer_thread_reserved")
        if thread_id == BOT_THREAD_ID and not (human_input or bot_input):
            raise RunCoordinationError("Bot accepts only user, heartbeat or Connector input.", code="bot_wake_rejected")
        if (prompt is None) == (prepare_prompt is None):
            raise ValueError("Provide either a prompt or deferred prompt preparation.")
        return await self._submit(
            thread_id=thread_id,
            prompt=detach_input(prompt) if prompt is not None else None,
            response=None,
            environment=environment,
            mutation=mutation,
            model_overrides=model_overrides,
            touch=touch,
            goal=goal,
            reject_waiting_goal=reject_waiting_goal or goal is not None,
            prepare_prompt=prepare_prompt,
            human_input=human_input,
            task_input=task_input,
            reject_deferred=reject_deferred,
            authorize=authorize,
            strict_inputs=strict_inputs,
            run_capabilities=run_capabilities,
            inbound_acp=inbound_acp,
            on_admitted=on_admitted,
            retain_run=retain_run,
            edit=edit,
            ingress=ingress if ingress is not None or human_input else "system",
            schedule_origin=schedule_origin,
            inherit_interactive_schedules=inherit_interactive_schedules,
            submitted_prompt=submitted_prompt,
            retry_of=retry_of,
        )

    async def submit_compaction(
        self,
        *,
        thread_id: str,
        instruction: str,
        inbound_acp: InboundAcpScope,
        run_capabilities: tuple[AbstractCapability[AgentContext], ...],
        on_admitted: Callable[[RootRunReceipt], None],
        authorize: Callable[[], Awaitable[None]],
    ) -> RootRunReceipt:
        return await self._submit(
            thread_id=thread_id,
            prompt=None,
            response=None,
            mutation=None,
            model_overrides=None,
            touch=False,
            compact_instruction=instruction,
            inbound_acp=inbound_acp,
            environment=inbound_acp.environment,
            run_capabilities=run_capabilities,
            on_admitted=on_admitted,
            authorize=authorize,
            reject_deferred=True,
            reject_waiting_goal=True,
        )

    async def submit_organization(self, thread_id: str, organization: MemoryOrganizationRun) -> RootRunReceipt:
        """Internal-only admission; the organizer owns eligibility and the scope lock."""
        return await self._submit(
            thread_id=thread_id,
            prompt=organization.prompt,
            response=None,
            mutation=None,
            model_overrides=None,
            touch=False,
            organization=organization,
        )

    async def submit_response(
        self,
        *,
        thread_id: str,
        response: ThreadDeferredResponse,
        mutation: ThreadConfigurationMutation | None = None,
        model_overrides: RunModelOverrides | None = None,
        touch: bool = False,
        run_capabilities: tuple[AbstractCapability[AgentContext], ...] = (),
        inbound_acp: InboundAcpScope | None = None,
        on_admitted: Callable[[RootRunReceipt], None] | None = None,
        authorize: Callable[[], Awaitable[None]] | None = None,
    ) -> RootRunReceipt:
        return await self._submit(
            thread_id=thread_id,
            prompt=None,
            response=response.model_copy(deep=True),
            mutation=mutation,
            model_overrides=model_overrides,
            touch=touch,
            environment=inbound_acp.environment if inbound_acp else None,
            run_capabilities=run_capabilities,
            inbound_acp=inbound_acp,
            on_admitted=on_admitted,
            authorize=authorize,
        )

    async def resume_restart(self, item: RestartItem) -> RootRunReceipt:
        return await self._submit(
            thread_id=item.thread_id,
            prompt=None,
            response=None,
            mutation=None,
            model_overrides=None,
            touch=False,
            restart=item,
        )

    async def _submit(
        self,
        *,
        thread_id: str,
        prompt: RunInputValue | None,
        response: ThreadDeferredResponse | None,
        mutation: ThreadConfigurationMutation | None,
        model_overrides: RunModelOverrides | None,
        touch: bool,
        timeout: _InteractionWait | None = None,
        restart: RestartItem | None = None,
        environment: EnvironmentSelectionPatch | None = None,
        goal: GoalView | None = None,
        reject_waiting_goal: bool = False,
        prepare_prompt: Callable[[], Awaitable[RunInputValue]] | None = None,
        human_input: bool = False,
        task_input: bool = False,
        organization: MemoryOrganizationRun | None = None,
        ingress: AppIngress | None = None,
        reject_deferred: bool = False,
        authorize: Callable[[], Awaitable[None]] | None = None,
        strict_inputs: StrictRootInputs | None = None,
        run_capabilities: tuple[AbstractCapability[AgentContext], ...] = (),
        inbound_acp: InboundAcpScope | None = None,
        on_admitted: Callable[[RootRunReceipt], None] | None = None,
        retain_run: bool = False,
        edit: MessageEditAdmission | None = None,
        schedule_origin: ScheduleOrigin | None = None,
        inherit_interactive_schedules: bool = False,
        compact_instruction: str | None = None,
        submitted_prompt: SubmittedPrompt | None = None,
        retry_of: str | None = None,
    ) -> RootRunReceipt:
        now = datetime.now(UTC)
        receipt = RootRunReceipt(
            receipt_id=f"receipt-{uuid4().hex}",
            thread_id=thread_id,
            submitted_at=now,
        )
        operation = _RootOperation(
            receipt=receipt,
            status=RootOperationStatus.preparing,
            done=Event(),
            run_recorded=Event() if retain_run else None,
            restart=restart,
            goal=goal,
            observation_only=organization is not None,
        )
        async with AsyncExitStack() as fence_stack, AsyncExitStack() as schedule_ownership:
            with submit_phase("fence"):
                await fence_stack.enter_async_context(self._thread_fence(thread_id))
            if self._restart is not None:
                if restart is None:
                    self._restart.require_input()
            if not self._accepting or self._task_group is None:
                raise RunCoordinationError("Root coordination is not accepting work.", code="app_stopping")
            if (
                thread_id in self._active_by_thread
                or thread_id in self._deletions
                or self._message_edits.get(thread_id) is not (edit.reservation if edit is not None else None)
            ):
                raise RunCoordinationError(
                    "This Thread already has an active root operation or message edit.",
                    code="thread_run_active",
                )
            pending = self._interaction_waits.get(thread_id)
            if timeout is not None:
                if pending is not timeout:
                    raise RunCoordinationError(
                        "The interaction is no longer pending.", code="thread_deferred_not_pending"
                    )
                if monotonic() < timeout.deadline:
                    raise RunCoordinationError("The interaction deadline moved.", code="thread_interaction_extended")
                # An inactive Goal edit may have replaced this response's selected head.
                response = timeout.response
            matching = pending is not None and (
                prompt is not None
                or prepare_prompt is not None
                or (
                    response is not None
                    and pending.response.expected_continuation_id == response.expected_continuation_id
                )
            )
            if (
                edit is None
                and pending is not None
                and matching
                and timeout is None
                and monotonic() >= pending.deadline
            ):
                raise RunCoordinationError("The interaction deadline has elapsed.", code="thread_interaction_expired")
            with CancelScope(shield=True):
                if schedule_origin is not None and (
                    pending is not None
                    or (self._has_pending_followups is not None and await self._has_pending_followups(thread_id))
                    or (self._schedules is not None and await self._schedules.has_pending_question(thread_id))
                ):
                    raise RunCoordinationError("Wait for the existing work to settle.", code="schedule_busy")
                waiting_digest = self._waiting_goals.get(thread_id)
                if (
                    reject_waiting_goal
                    and waiting_digest is not None
                    and await self._executor.is_selected_waiting_goal(thread_id, waiting_digest)
                ):
                    raise RunCoordinationError(
                        "End the waiting Goal before starting Goal or Worktree mode.", code="goal_mode_conflict"
                    )
                if prepare_prompt is not None:
                    with submit_phase("prepare"):
                        prompt = detach_input(await prepare_prompt())
                if touch and self._touch_thread is not None:
                    try:
                        with submit_phase("touch"):
                            await self._touch_thread(thread_id)
                    except HarnessUiError:
                        raise
                    except Exception as exc:
                        # Preserve typed admission failures for callers that have
                        # already created a durable Thread and must return its ID.
                        raise RunCoordinationError(
                            "Could not update Thread navigation recency; work was not admitted.",
                            code="thread_touch_failed",
                        ) from exc
                rewind = await edit.prepare() if edit is not None else None
                with submit_phase("capture"):
                    admission = await self._executor.capture(
                        thread_id=thread_id,
                        prompt=prompt,
                        response=response,
                        restart=restart,
                        mutation=mutation,
                        model_overrides=None if model_overrides is None else model_overrides.model_copy(deep=True),
                        environment=environment,
                        organization=organization,
                        ingress=ingress,
                        rewind=rewind,
                        **({"compact_instruction": compact_instruction} if compact_instruction is not None else {}),
                    )
                if human_input or task_input:
                    admission = replace(admission, task_input=True)
                # Additional source authority must survive lock, touch and capture
                # waits. Nothing suspends between this guard and registration.
                if authorize is not None:
                    await authorize()
                if strict_inputs is not None or run_capabilities or inbound_acp is not None:
                    admission = replace(
                        admission,
                        strict_inputs=strict_inputs,
                        run_capabilities=run_capabilities,
                        inbound_acp=inbound_acp,
                    )
                    operation.strict_inputs = strict_inputs
                if reject_deferred and (admission.response is not None or admission.deferred_resume is not None):
                    raise RunCoordinationError(
                        "A lifecycle notice cannot answer pending decisions.", code="thread_deferred_pending"
                    )
                reference = admission.thread.continuation
                resume_receipt = None
                resume_digest = None
                if (
                    self._schedules is not None
                    and schedule_origin is None
                    and (admission.deferred_resume is not None or restart is not None)
                ):
                    saved = admission.thread.last_execution
                    if reference is not None:
                        resume_digest = reference.logical_digest
                        schedule_origin = await self._schedules.suspended_origin(thread_id, resume_digest)
                        if (
                            schedule_origin is None
                            and restart is None
                            and saved is not None
                            and saved.schedule_origin is not None
                            and saved.status in {"suspended", "running"}
                        ):
                            raise RunCoordinationError(
                                "Wait for the scheduled decision to settle.", code="schedule_busy"
                            )
                    if restart is not None and schedule_origin is None and saved is not None and saved.schedule_origin:
                        if restart.run_id != saved.run_id:
                            raise RunCoordinationError(
                                "The scheduled restart receipt changed.", code="restart_conflict"
                            )
                        schedule_origin = saved.schedule_origin
                        resume_receipt = saved.execution_id
                if retry_of is not None and (authorize is not None or schedule_origin is not None):
                    raise RunCoordinationError(
                        "This prompt is no longer eligible for Retry.", code="pending_prompt_stale"
                    )
                if schedule_origin is not None:
                    if ingress in {"guest_prompt", "app"} or admission.published.value.app_ingress in {
                        "guest_prompt",
                        "app",
                    }:
                        raise RunCoordinationError(
                            "The owner must resolve this scheduled decision.", code="schedule_busy"
                        )
                    if self._schedules is None:
                        raise RunCoordinationError("Schedule execution is unavailable.", code="schedule_unavailable")
                    if (
                        admission.published.value.coordinator_thread_id is not None
                        or admission.published.value.root.source_kind in {"live", "memory", "app"}
                    ):
                        raise RunCoordinationError(
                            "This Thread cannot run a Schedule.", code="schedule_target_ineligible"
                        )
                    read_model = admission.thread.read_model
                    if (
                        reject_waiting_goal
                        and read_model is not None
                        and read_model.goal is not None
                        and read_model.goal.status == "waiting"
                    ):
                        raise RunCoordinationError(
                            "End the waiting Goal before running this Schedule.", code="goal_mode_conflict"
                        )
                    if not await schedule_ownership.enter_async_context(
                        self._schedules.execution_lock(schedule_origin.schedule_id)
                    ):
                        raise RunCoordinationError("This Schedule has an active receipt.", code="schedule_busy")
                    await self._schedules.admit(
                        schedule_origin,
                        thread_id=thread_id,
                        receipt_id=receipt.receipt_id,
                        now=now,
                        digest=resume_digest,
                        restart_receipt=resume_receipt,
                    )
                    operation.schedule_origin = schedule_origin
                    admission = replace(
                        admission,
                        schedule_origin=schedule_origin,
                        schedule_receipt_id=receipt.receipt_id,
                        task_input=False,
                    )
                    if self._summary_hub is not None:
                        self._summary_hub.publish_nowait(
                            kind="schedule",
                            schedule_id=schedule_origin.schedule_id,
                            occurrence_id=schedule_origin.occurrence_id,
                        )
                if self.schedule_tools is not None:
                    interactive = (
                        (
                            admission.interactive_schedules
                            if admission.deferred_resume is not None
                            or restart is not None
                            or inherit_interactive_schedules
                            else human_input
                        )
                        and admission.schedule_origin is None
                        and ingress not in {"guest_prompt", "app"}
                    )
                    tools = self.schedule_tools(admission, interactive)
                    # Save only authority granted to this exact admission, not the type of its next input.
                    admission = replace(admission, interactive_schedules=bool(tools) and interactive)
                    if tools:
                        operation.schedule_tools_enabled = True
                        admission = replace(admission, run_capabilities=(*admission.run_capabilities, *tools))
                if (
                    prompt is not None
                    and not reject_waiting_goal
                    and admission.published.value.role == "coordinator"
                    and reference is not None
                    and self.is_waiting_goal(thread_id, reference.logical_digest)
                ):
                    previous_goal = saved_goal(admission.previous_state)
                    if previous_goal is not None and previous_goal.status == "waiting":
                        operation.goal = previous_goal.model_copy(update={"status": "working"})
                operation.continuing_turn = admission.prompt is None or admission.response is not None
                if human_input and admission.prompt is not None and not operation.continuing_turn:
                    operation.editable_input = editable_input(content_items(admission.prompt))
                operation.composition = admission.published.reference
                operation.project_id = admission.published.value.project_id
                operation.is_acp = admission.published.value.root.source_kind == "acp_agent"
                operation.coordinator_thread_id = admission.published.value.coordinator_thread_id

                # Browser Send commits the authored input and its preparing receipt
                # together. Other entry points retain their existing authority boundary.
                durable = None
                if submitted_prompt is not None and authorize is None and schedule_origin is None:
                    payload = submitted_prompt.model_copy(
                        update={
                            "had_deferred_decisions": admission.response is not None
                            or admission.deferred_resume is not None
                        }
                    )
                    durable = (self._execution_snapshot(operation), payload)
                if edit is not None and rewind is not None:
                    selected = await edit.select(rewind, admission.published.reference, durable)
                    admission = replace(admission, thread=selected)
                    reference = selected.continuation
                    if pending is not None:
                        self._interaction_waits.pop(thread_id, None)
                        pending.disarm()
                        pending = None
                elif durable is not None:
                    await self._executor.admit_pending_prompt(admission.thread, *durable, retry_of=retry_of)
                if durable is not None:
                    operation.preparing_saved = True
                    admission = replace(
                        admission,
                        pending_prompt=PendingPrompt(
                            receipt.receipt_id, reference.logical_digest if reference is not None else None, durable[1]
                        ),
                    )
                operation.branch_source = admission.thread
                if (
                    pending is not None
                    and admission.response is not None
                    and admission.response.expected_continuation_id == pending.response.expected_continuation_id
                ):
                    self._interaction_waits.pop(thread_id)
                    pending.disarm()
                if self._restart is not None and self._restart.enabled and admission.restart_eligible:
                    self._restart.register(thread_id)
                self._operations[receipt.receipt_id] = operation
                self.cancel_prediction(thread_id)
                self.discard_waiting_goal(thread_id)
                self._active_by_thread[thread_id] = receipt.receipt_id
                if human_input and self._browser_handback is not None:
                    self._browser_handback.user_input(thread_id)
                self._task_group.start_soon(self._run_operation, operation, admission, monotonic())
                operation.schedule_ownership = schedule_ownership.pop_all()
                # Hand the receipt to hosts that must stop this exact operation
                # if the submitting request is cancelled during publication.
                if on_admitted is not None:
                    try:
                        on_admitted(receipt.model_copy(deep=True))
                    except Exception:
                        get_logger(__name__).warning(
                            "Could not hand off accepted root receipt %s", receipt.receipt_id, exc_info=True
                        )
                if prompt is not None and self._on_input_admitted is not None and organization is None:
                    try:
                        self._on_input_admitted(admission.published.value.project_id)
                    except Exception:
                        get_logger(__name__).warning("Could not offer memory maintenance opportunity")
                if human_input and self._on_human_admitted is not None:
                    self._task_group.start_soon(self._notify_human_admitted, admission, _view(operation))
        await self._publish_change(operation, coordinator_activity_changed=True)
        return receipt.model_copy(deep=True)

    async def _notify_human_admitted(self, admission: RootRunAdmission, operation: RootOperationView) -> None:
        if self._on_human_admitted is None or not self._accepting:
            return
        try:
            await self._on_human_admitted(admission, operation)
        except Exception:
            # Admission already succeeded. Notification cannot reject or replay it.
            get_logger(__name__).warning("Could not process human admission notification", exc_info=True)

    async def get(self, receipt_id: str, *, guest: bool = False) -> RootOperationView:
        operation = self._operations.get(receipt_id)
        if operation is None:
            raise RunCoordinationError("Root receipt does not exist in this App.", code="root_receipt_missing")
        return _view(operation, guest=guest)

    async def recorded_run_id(self, receipt_id: str, *, timeout_seconds: float) -> str | None:
        """Wait for the exact receipt to acquire a durable Run identity, not for its result."""
        operation = self._operations.get(receipt_id)
        if operation is None or operation.run_recorded is None:
            return None
        with move_on_after(timeout_seconds):
            await operation.run_recorded.wait()
            return operation.run_id
        return None

    def _active_operation(self, thread_id: str) -> _RootOperation | None:
        receipt_id = self._active_by_thread.get(thread_id)
        return None if receipt_id is None else self._operations.get(receipt_id)

    async def active(self, thread_id: str, *, guest: bool = False) -> RootOperationView | None:
        operation = self._active_operation(thread_id)
        return None if operation is None else _view(operation, guest=guest)

    def is_acp_operation(self, receipt_id: str) -> bool:
        """Use the admission's captured Agent, including before the ACP turn exists."""
        operation = self._operations.get(receipt_id)
        return operation is not None and operation.is_acp

    def followup_target(self, thread_id: str) -> str | None:
        """Return the receipt eligible to own buffered follow-ups without yielding."""
        operation = self._active_operation(thread_id)
        if (
            not self._accepting
            or operation is None
            or operation.stop_requested
            or operation.cancel_requested
            or (operation.status in _TERMINAL and operation.status is not RootOperationStatus.completed)
        ):
            return None
        # A completed operation can still hold the admission slot; its settlement hook will flush.
        return operation.receipt.receipt_id

    def followup_completed(self, receipt_id: str) -> bool:
        """Check successful settlement for this exact receipt, including an explicit Stop in progress."""
        operation = self._operations.get(receipt_id)
        return (
            operation is not None
            and operation.status is RootOperationStatus.completed
            and not operation.stop_requested
            and not operation.cancel_requested
            and self._active_by_thread.get(operation.receipt.thread_id) != receipt_id
        )

    async def emit_app_card(self, card: AppCard) -> None:
        operation = self._active_operation(card.anchor.thread_id)
        if (
            operation is None
            or operation.stream is None
            or operation.status is not RootOperationStatus.running
            or operation.run_id != card.anchor.run_id
            or operation.settling
        ):
            raise RunCoordinationError("App cards require the selected active Run.", code="app_card_run_unavailable")
        await operation.stream.context.events.emit(AppCardEvent(card=card.model_copy(deep=True)))

    def register_inbox_item(self, thread_id: str, run_id: str, item_id: str) -> None:
        operation = self._active_operation(thread_id)
        if operation is not None and operation.status is RootOperationStatus.running and operation.run_id == run_id:
            operation.inbox_items.add(item_id)

    def active_inbox_run(self, thread_id: str, item_id: str) -> str | None:
        operation = self._active_operation(thread_id)
        if (
            operation is not None
            and operation.status is RootOperationStatus.running
            and item_id in operation.inbox_items
        ):
            return operation.run_id
        return None

    async def activity(self, thread_id: str) -> RootActivityView:
        return (await self.activities((thread_id,)))[thread_id]

    async def activities(self, thread_ids: tuple[str, ...]) -> dict[str, RootActivityView]:
        result: dict[str, RootActivityView] = {}
        for thread_id in thread_ids:
            receipt_id = self._active_by_thread.get(thread_id)
            operation = None if receipt_id is None else self._operations.get(receipt_id)
            if operation is None:
                result[thread_id] = RootActivityView(state=RootActivityState.inactive)
            elif operation.status is RootOperationStatus.preparing:
                result[thread_id] = RootActivityView(
                    state=RootActivityState.preparing,
                    receipt_id=operation.receipt.receipt_id,
                    available_actions=("wait",) if operation.observation_only else ("wait", "cancel"),
                )
            else:
                result[thread_id] = RootActivityView(
                    state=RootActivityState.running,
                    receipt_id=operation.receipt.receipt_id,
                    run_id=operation.run_id,
                    available_actions=_running_actions(operation),
                )
        return result

    async def latest(self, thread_id: str) -> RootOperationView | None:
        value = self._latest_terminal.get(thread_id)
        return None if value is None else value.model_copy(deep=True)

    async def latest_summaries(self, thread_ids: tuple[str, ...]) -> dict[str, RootOperationSummary]:
        return {
            thread_id: RootOperationSummary(
                receipt=value.receipt.model_copy(),
                status=value.status,
                started_at=value.started_at,
                completed_at=value.completed_at,
                failure=None
                if value.failure is None
                else RootOperationFailureSummary(code=value.failure.code, message=value.failure.message),
                main_account=None if value.main_account is None else value.main_account.model_copy(deep=True),
            )
            for thread_id in thread_ids
            if (value := self._latest_terminal.get(thread_id)) is not None
        }

    async def wait(
        self,
        receipt_id: str,
        *,
        timeout_seconds: float | None = None,
    ) -> RootOperationView:
        if timeout_seconds is not None and not 0 <= timeout_seconds <= _MAX_WAIT_SECONDS:
            raise RunCoordinationError("Root wait timeout is outside supported bounds.", code="root_wait_invalid")
        operation = self._operations.get(receipt_id)
        if operation is None:
            raise RunCoordinationError("Root receipt does not exist in this App.", code="root_receipt_missing")
        done = operation.done
        if timeout_seconds is None:
            await done.wait()
        elif timeout_seconds > 0:
            with move_on_after(timeout_seconds):
                await done.wait()
        return await self.get(receipt_id)

    async def steer(
        self,
        *,
        receipt_id: str,
        message: RunInputValue,
        immediate: bool = False,
        allow_acp_interrupt: bool = True,
        allow_acp_queue: bool = True,
        guest: bool = False,
        touch: bool = False,
        authorize: Callable[[], Awaitable[None]] | None = None,
        before_accept: Callable[[], None] | None = None,
        worker_settlement_id: str | None = None,
        before_remote_offer: Callable[[], Awaitable[None]] | None = None,
        restore_unoffered: Callable[[], Awaitable[None]] | None = None,
    ) -> RootControlResult:
        message = detach_input(message)
        operation = self._operations.get(receipt_id)
        if operation is None:
            raise RunCoordinationError("Root receipt does not exist in this App.", code="root_receipt_missing")
        stream = operation.stream if operation.status is RootOperationStatus.running else None
        input_files = operation.input_files
        if stream is None or operation.cancel_requested or (guest and operation.schedule_tools_enabled):
            return RootControlResult(receipt_id=receipt_id, accepted=False)

        acp_turn = operation.acp_turn
        settlement_owner: str | None = None

        def check_active() -> None:
            nonlocal settlement_owner
            if operation.cancel_requested or operation.status is not RootOperationStatus.running:
                raise RunCoordinationError("The root operation is no longer accepting input.", code="root_not_running")
            if before_accept is not None:
                before_accept()
            if acp_turn is None and worker_settlement_id is not None and settlement_owner is None:
                # The Native queue enqueues without yielding after this hook. Transfer here,
                # before the receiving model can consume the input during enqueue event delivery.
                settlement_owner = self._pending_worker_settlements.pop(worker_settlement_id, None)

        if acp_turn is not None and not allow_acp_queue and not acp_turn.can_steer_native:
            # A follow-up Run prepares its own input; don't retain attachments for an offer we won't make.
            return RootControlResult(receipt_id=receipt_id, accepted=False)

        try:
            prepared = await input_files.prepare(message, stream.context.environment) if input_files else message
            if self._restart is not None:
                self._restart.require_input()
            if authorize is not None:
                await authorize()
            if acp_turn is not None:
                check_active()
                delivery = await acp_turn.steer(
                    prepared,
                    immediate=immediate and allow_acp_interrupt,
                    allow_acp_queue=allow_acp_queue,
                    before_remote_offer=before_remote_offer,
                    restore_unoffered=restore_unoffered,
                )
                if delivery != "accepted":
                    return RootControlResult(
                        receipt_id=receipt_id, accepted=False, delivery="unknown" if delivery == "unknown" else None
                    )
                enqueue_id = None
                if worker_settlement_id is not None:
                    self.worker_settlement_delivered(worker_settlement_id)
            else:
                enqueue_id = await stream.steer(
                    prepared, immediate=immediate, best_effort=True, before_accept=check_active
                )
        except Exception:
            if worker_settlement_id is not None and settlement_owner is not None:
                self._pending_worker_settlements[worker_settlement_id] = settlement_owner
            return RootControlResult(receipt_id=receipt_id, accepted=False)
        if touch and self._touch_thread is not None:
            # Input is already enqueued: a recency failure must not report rejection
            # and invite the caller to submit the same steering twice.
            with CancelScope(shield=True):
                try:
                    await self._touch_thread(operation.receipt.thread_id)
                except Exception:
                    get_logger(__name__).warning(
                        "Could not update Thread recency after accepted steering", exc_info=True
                    )
            await self._publish_change(operation)
        return RootControlResult(receipt_id=receipt_id, accepted=True, enqueue_id=enqueue_id)

    async def steer_strict(
        self,
        receipt_id: str,
        *,
        input_id: str,
        prepare: Callable[[str], Awaitable[RunInputValue]],
        notify: bool = True,
    ) -> InputDelivery:
        operation = self._operations.get(receipt_id)
        if operation is None or (inputs := operation.strict_inputs) is None:
            return "not_delivered"
        if (existing := inputs.steers.get(input_id)) is not None:
            return await asyncio.shield(existing.completion)
        stream = operation.stream
        if stream is None or operation.status is not RootOperationStatus.running or operation.cancel_requested:
            return "not_delivered"
        if (offer := inputs.offer(input_id, notify=notify)) is None:
            return "not_delivered"

        def check_active() -> None:
            if operation.cancel_requested or operation.status is not RootOperationStatus.running or inputs.closed:
                raise RunCoordinationError("The root operation is no longer accepting input.", code="root_not_running")
            if self._restart is not None:
                self._restart.require_input()
            offer.offered = True

        async def before_remote_offer() -> None:
            check_active()

        try:
            message = await prepare(offer.native_id)
            if operation.acp_turn is not None:
                result = await self.steer(
                    receipt_id=receipt_id,
                    message=message,
                    immediate=False,
                    allow_acp_queue=False,
                    before_remote_offer=before_remote_offer,
                )
                delivery: InputDelivery = "accepted" if result.accepted else result.delivery or "not_delivered"
                inputs.settle_steer(input_id, delivery)
                return await asyncio.shield(offer.completion)
            if operation.input_files is not None:
                message = await operation.input_files.prepare(message, stream.context.environment)
            await stream.steer(
                message,
                input_id=offer.native_id,
                immediate=True,
                best_effort=True,
                before_accept=check_active,
            )
        except Exception:
            if not offer.offered:
                offer.settle("not_delivered")
            # After entering the native queue, only the checkpoint or joined
            # terminal cut can determine delivery; never reoffer this ID.
        return await asyncio.shield(offer.completion)

    async def cancel(self, receipt_id: str) -> RootControlResult:
        operation = self._operations.get(receipt_id)
        if operation is None:
            raise RunCoordinationError("Root receipt does not exist in this App.", code="root_receipt_missing")
        if operation.settling or operation.status in _TERMINAL:
            return RootControlResult(receipt_id=receipt_id, accepted=False)
        # Stop excludes new follow-ups before waiting for durable restart invalidation.
        operation.stop_requested = True
        if operation.acp_turn is not None:
            operation.acp_turn.request_stop()
        if self._browser_handback is not None:
            self._browser_handback.suppress(operation.receipt.thread_id)
        if self._restart is not None:
            # Acknowledged Stop must outlive a process kill during cancellation.
            await self._restart.invalidate(operation.receipt.thread_id, suppress=True)
            self._restart.active.pop(operation.receipt.thread_id, None)
            self._restart.signal()
        if operation.settling:
            return RootControlResult(receipt_id=receipt_id, accepted=False)
        await self._request_cancel(operation)
        return RootControlResult(receipt_id=receipt_id, accepted=True)

    async def _goal_changed(self, operation: _RootOperation, goal: GoalView) -> None:
        operation.goal = goal
        await self._publish_change(operation)

    async def _request_cancel(self, operation: _RootOperation) -> None:
        if operation.settling or operation.cancel_requested:
            return
        operation.cancel_requested = True
        if operation.acp_turn is not None and self._task_group is not None:
            with move_on_after(1, shield=True):
                try:
                    if await operation.acp_turn.stop():
                        self._task_group.start_soon(self._finish_acp_stop, operation)
                        return
                except (AcpError, ConnectionError):
                    pass
        if operation.scope is not None:
            operation.scope.cancel()

    @staticmethod
    async def _finish_acp_stop(operation: _RootOperation) -> None:
        # Give the protocol response time to commit partial output and session state.
        with move_on_after(3):
            await operation.done.wait()
        if operation.scope is not None:
            operation.scope.cancel()

    async def _run_operation(
        self,
        operation: _RootOperation,
        admission: RootRunAdmission,
        scheduled_at: float,
    ) -> None:
        async with operation.schedule_ownership:
            with (
                dispatch_timing(scheduled_at),
                notification_origin(admission.published.value.origin_browser_id),
                self._observation.operation(
                    "root", thread_id=operation.receipt.thread_id, operation_id=operation.receipt.receipt_id
                ) as span,
            ):
                record_input(
                    admission.prompt if admission.response is None else admission.response,
                    kind="prompt" if admission.response is None else "deferred_response",
                )
                if operation.schedule_origin is None:
                    await self._execute_operation(operation, admission)
                else:
                    async with create_task_group() as group:
                        group.start_soon(self._watch_schedule_stop, operation)
                        await self._execute_operation(operation, admission)
                        group.cancel_scope.cancel()
                record_output(
                    operation.outcome.execution.output if operation.outcome is not None else None,
                    status=operation.status.value,
                )
                finish_operation(
                    span,
                    status=operation.status.value,
                    run_id=operation.run_id,
                    error_code=operation.failure.code if operation.failure is not None else None,
                )

    async def _watch_schedule_stop(self, operation: _RootOperation) -> None:
        origin = operation.schedule_origin
        assert origin is not None and self._schedules is not None
        receipt_id = operation.receipt.receipt_id
        while not operation.settling and not operation.cancel_requested:
            try:
                if await self._schedules.stop_requested(origin, receipt_id):
                    await self.cancel(receipt_id)
                    return
            except Exception:
                get_logger(__name__).exception("Could not check Schedule stop intent: %s", receipt_id)
            await sleep(1)

    async def _execute_operation(
        self,
        operation: _RootOperation,
        admission: RootRunAdmission,
    ) -> None:
        scope = CancelScope()
        operation.scope = scope
        cancel_requested = operation.cancel_requested
        outcome: RootRunOutcome | None = None
        failure: FailureView | None = None
        cancelled = False
        cancelled_class = get_cancelled_exc_class()

        async def on_stream(
            stream: HarnessRunStream[Any], input_files: RootInputFiles | None = None, acp_turn: AcpTurn | None = None
        ) -> None:
            receipt_id = operation.receipt.receipt_id
            if acp_turn is None:
                await self._running(receipt_id, stream, input_files)
            else:
                await self._running(receipt_id, stream, input_files, acp_turn=acp_turn)

        def on_checkpoint(selection: RootContinuationSelection) -> None:
            if selection.status == "selected":
                operation.selected_checkpoint = selection.reference
                operation.checkpoint_selection_failed = False
            elif selection.status == "failed":
                operation.checkpoint_selection_failed = True

        try:
            # Other entry points register without a storage await after their
            # authority check. Save even a pre-start cancellation on those paths.
            if not operation.preparing_saved:
                with CancelScope(shield=True):
                    await self._persist_execution(operation)
            with scope:
                if cancel_requested:
                    scope.cancel()
                else:
                    outcome = await self._executor.execute(
                        admission,
                        goal=operation.goal,
                        on_goal=lambda value: self._goal_changed(operation, value),
                        on_goal_ready=lambda capability: setattr(operation, "goal_capability", capability),
                        should_wait_for_workers=(lambda: self._has_worker_work(operation.receipt.thread_id))
                        if admission.published.value.role == "coordinator"
                        else None,
                        on_main_account=lambda value: self._main_account_changed(operation, value),
                        on_skill_catalog=lambda value: self._skill_catalog_resolved(operation, value),
                        on_stream=on_stream,
                        on_checkpoint=on_checkpoint,
                    )
            if outcome is None:
                cancelled = True
        except cancelled_class:
            cancelled = True
        except BaseException as exc:
            if isinstance(exc, HarnessUiError):
                failure = _exception_failure(exc, code="root_operation_failed")
            elif isinstance(exc, AcpError):
                failure = FailureView(code=exc.code, message=str(exc))
            elif operation.acp_turn is not None and isinstance(exc, ConnectionError):
                failure = FailureView(code="acp_session_unavailable", message="The external ACP session disconnected.")
            else:
                with CancelScope(shield=True):
                    feedback = await to_thread.run_sync(
                        partial(
                            exception_feedback,
                            exc,
                            thread_id=operation.receipt.thread_id,
                            run_id=operation.run_id,
                            phase="root_operation",
                        )
                    )
                    failure = (
                        _exception_failure(exc, code="root_operation_failed", feedback=feedback)
                        if isinstance(exc, HarnessError)
                        else FailureView(
                            code="root_operation_failed", message=f"Unexpected {type(exc).__name__}.\n{feedback}"
                        )
                    )
        operation.settling = True
        if operation.schedule_origin is not None:
            operation.schedule_settlement_view = _view(operation)
        with CancelScope(shield=True):
            # Completion is navigation-worthy, unlike streamed progress. Persist it
            # before releasing waiters/publishing the terminal view, outside the lock.
            operation.schedule_quiet = (
                operation.schedule_origin is not None and outcome is not None and outcome.quiet_completion
            )
            if self._touch_thread is not None and not operation.schedule_quiet:
                try:
                    await self._touch_thread(operation.receipt.thread_id)
                except Exception:
                    get_logger(__name__).exception("Could not touch completed Thread: %s", operation.receipt.thread_id)
            if cancelled or (operation.cancel_requested and failure is None):
                operation.status = RootOperationStatus.cancelled
            elif failure is not None:
                operation.status = RootOperationStatus.failed
                operation.failure = failure
            else:
                assert outcome is not None
                projected = _outcome(outcome)
                operation.outcome = projected
                operation.status = _terminal_status(outcome, projected)
            operation.inbox_items.clear()
            if (
                operation.goal is not None
                and operation.goal.active
                and operation.status
                in {
                    RootOperationStatus.failed,
                    RootOperationStatus.cancelled,
                }
            ):
                operation.goal = operation.goal.model_copy(
                    update={
                        "status": "cancelled" if operation.status is RootOperationStatus.cancelled else "error",
                    }
                )
            operation.completed_at = datetime.now(UTC)
            try:
                await self._persist_execution(operation)
            except Exception:
                # Keep the last durable active record as unknown, never claim a saved
                # success. Storage failure must not strand waiters or crash other roots.
                get_logger(__name__).exception("Could not save root execution: %s", operation.receipt.thread_id)
                operation.status = RootOperationStatus.failed
                operation.failure = FailureView(
                    code="execution_status_save_failed",
                    message="Could not save the execution outcome. Inspect the saved conversation before retrying.",
                )
            else:
                try:
                    await self._settle_schedule(operation)
                except Exception:
                    get_logger(__name__).exception(
                        "Could not settle scheduled occurrence: %s", operation.receipt.receipt_id
                    )
            operation.scope = None
            operation.stream = None
            operation.acp_turn = None
            thread_id = operation.receipt.thread_id
            operation.schedule_settlement_view = None
            self._latest_terminal.pop(thread_id, None)
            self._latest_terminal[thread_id] = _view(operation)
            while len(self._latest_terminal) > self._terminal_retention:
                self._latest_terminal.popitem(last=False)
            receipt_id = operation.receipt.receipt_id
            if outcome is not None and outcome.continuation.status == "selected":
                pending = self._interaction_waits.get(thread_id)
                reference = outcome.continuation.reference
                if (
                    pending is not None
                    and reference is not None
                    and (pending.response.expected_continuation_id != reference.logical_digest)
                ):
                    self._interaction_waits.pop(thread_id)
                    pending.disarm()
            if operation.status is RootOperationStatus.suspended and outcome is not None:
                self._start_interaction(operation, outcome)
            if self._restart is not None and self._restart.enabled and admission.restart_eligible:
                self._restart.finished(operation.receipt.thread_id, failed=failure is not None)
                try:
                    await self._restart.invalidate(operation.receipt.thread_id)
                except Exception as exc:
                    # Terminal execution and selected-checkpoint checks also
                    # fence recovery. Failed retirement must not strand waiters.
                    get_logger(__name__).warning(
                        "Could not retire root recovery boundary",
                        extra={"thread_id": thread_id, "error_type": type(exc).__name__},
                    )
            # Retirement can wait for another root's durable candidate write.
            # Keep this Thread's admission slot through retirement, so cleanup
            # cannot remove a newly registered successor or its boundary.
            if self._active_by_thread.get(thread_id) == operation.receipt.receipt_id:
                if operation.retire_acp_on_release:
                    await self._retire_acp_configuration(thread_id)
                if self._accepting and not operation.observation_only:
                    owner = operation.coordinator_thread_id
                    if owner is not None and self._on_settled is not None:
                        self._pending_worker_settlements[receipt_id] = owner
                    if (
                        admission.published.value.role == "coordinator"
                        and operation.status is RootOperationStatus.completed
                        and not operation.stop_requested
                        and outcome is not None
                        and outcome.continuation.status == "selected"
                        and (reference := outcome.continuation.reference) is not None
                        and outcome.result.state is not None
                        and (final_goal := saved_goal(outcome.result.state)) is not None
                        and final_goal.status == "waiting"
                    ):
                        self._waiting_goals[thread_id] = reference.logical_digest
                self._active_by_thread.pop(thread_id, None)
            if (
                self._accepting
                and self._task_group is not None
                and not operation.observation_only
                and outcome is not None
                and outcome.post_run is not None
            ):
                reference = outcome.continuation.reference
                previous = admission.thread
                quiet_followup_from = (
                    previous.continuation.logical_digest
                    if outcome.quiet_completion
                    and operation.schedule_origin is None
                    and thread_id != BOT_THREAD_ID
                    and previous.completion is not None
                    and previous.continuation is not None
                    else None
                )
                scope = self._predictions[thread_id] = CancelScope()
                self._task_group.start_soon(
                    self._run_post_run,
                    scope,
                    thread_id,
                    operation.receipt.receipt_id,
                    reference.logical_digest if reference is not None else None,
                    outcome,
                    operation.main_account,
                    quiet_followup_from,
                )
            if operation.strict_inputs is not None:
                operation.strict_inputs.close(uncertain=outcome is None or outcome.continuation.status != "selected")
                operation.strict_inputs = None
            await operation.schedule_ownership.aclose()
            operation.done.set()
            if operation.run_recorded is not None:
                operation.run_recorded.set()
            if self._tool_executions is not None:
                self._tool_executions.run_settled(thread_id)
            if self._browser_handback is not None:
                self._browser_handback.retry(thread_id)
            # Notify only after the Host has settled execution and continuation selection.
            # Projection and delivery are best effort, never part of execution success.
            notice = None
            if not (
                operation.status is RootOperationStatus.completed
                and (
                    thread_id == BOT_THREAD_ID
                    or admission.published.value.coordinator_thread_id is not None
                    or (outcome is not None and outcome.quiet_completion)
                )
            ):
                try:
                    notice = root_operation_notice(
                        _view(operation),
                        output=None
                        if outcome is None
                        else (
                            outcome.result.output if isinstance(outcome.result.output, str) else outcome.visible_reply
                        ),
                        deferred=outcome.result.deferred if outcome is not None else None,
                    )
                except Exception:
                    pass
            try:
                await self._publish_change(
                    operation,
                    notice=None if operation.observation_only else notice,
                    coordinator_activity_changed=True,
                )
                if self._on_settled is not None and self._accepting and not operation.observation_only:
                    try:
                        await self._on_settled(admission.published.value.project_id, _view(operation))
                    except Exception:
                        get_logger(__name__).warning(
                            "Could not deliver root operation notification: %s",
                            operation.receipt.receipt_id,
                            exc_info=True,
                        )
            finally:
                self.worker_settlement_delivered(receipt_id)
                # The callback uses the exact terminal receipt to resolve cross-Thread follow-ups.
                self._terminal_receipts[receipt_id] = None
                while len(self._terminal_receipts) > self._terminal_retention:
                    expired_receipt, _ = self._terminal_receipts.popitem(last=False)
                    self._operations.pop(expired_receipt, None)

    def _start_interaction(self, operation: _RootOperation, outcome: RootRunOutcome) -> None:
        """Arm without yielding after successful continuation selection and settlement."""
        if operation.receipt.thread_id == BOT_THREAD_ID:
            return
        if self._restart is not None and (self._restart.requested or self._restart.restoring):
            return
        if not self._interaction_timeouts or not self._accepting or self._task_group is None:
            return
        reference, requests = outcome.continuation.reference, outcome.result.deferred
        if reference is None or requests is None or not (requests.calls or requests.approvals):
            return
        thread_id = operation.receipt.thread_id
        previous = self._interaction_waits.pop(thread_id, None)
        if previous is not None:
            previous.disarm()
        try:
            response = timeout_response(reference.logical_digest, requests)
        except ValueError:
            get_logger(__name__).warning("Interaction timeout unavailable: thread_id=%s", thread_id)
            return
        seconds = outcome.interaction_timeout_seconds
        pending = _InteractionWait(
            response=response,
            expires_at=datetime.now(UTC) + timedelta(seconds=seconds),
            timing=InteractionDeadline.start(monotonic(), seconds),
            cancelled=Event(),
            coordinator_thread_id=operation.coordinator_thread_id,
        )
        self._interaction_waits[thread_id] = pending
        self._task_group.start_soon(self._expire_interaction, thread_id, pending)

    async def _expire_interaction(self, thread_id: str, pending: _InteractionWait) -> None:
        try:
            await self._wait_for_interaction_deadline(thread_id, pending)
        finally:
            # The entry can still identify the saved decisions when timeout admission
            # fails. Only an armed timer can keep its owner's Goal waiting.
            pending.armed = False

    async def _wait_for_interaction_deadline(self, thread_id: str, pending: _InteractionWait) -> None:
        while not pending.cancelled.is_set():
            remaining = pending.deadline - monotonic()
            if remaining > 0:
                with move_on_after(remaining):
                    await pending.changed.wait()
                continue
            # An unrelated admission can still be preparing (and may fail). Wait
            # for it without retrying an admitted timeout response or holding a lock.
            if not self._accepting or self._interaction_waits.get(thread_id) is not pending:
                return
            active_id = self._active_by_thread.get(thread_id)
            active = self._operations.get(active_id) if active_id is not None else None
            if active is not None:
                await active.done.wait()
                continue
            if (reservation := self._message_edits.get(thread_id)) is not None:
                await reservation.wait()
                continue
            if (deletion := self._deletions.get(thread_id)) is not None:
                await deletion.wait()
                continue
            try:
                await self._submit(
                    thread_id=thread_id,
                    prompt=None,
                    response=None,
                    mutation=None,
                    model_overrides=None,
                    touch=False,
                    timeout=pending,
                )
            except RunCoordinationError as exc:
                if exc.code in {"thread_run_active", "thread_interaction_extended"}:
                    continue
                return
            return

    async def composition_reference(self, receipt_id: str) -> ObjectRef | None:
        operation = self._operations.get(receipt_id)
        if operation is None:
            raise RunCoordinationError("Root receipt does not exist in this App.", code="root_receipt_missing")
        return operation.composition

    async def _running(
        self,
        receipt_id: str,
        stream: HarnessRunStream[Any],
        input_files: RootInputFiles | None = None,
        acp_turn: AcpTurn | None = None,
    ) -> None:
        operation = self._operations.get(receipt_id)
        if operation is None or operation.status is not RootOperationStatus.preparing:
            raise RunCoordinationError(
                "The root receipt is no longer current.",
                code="thread_run_admission_invalid",
            )
        operation.stream = stream
        operation.acp_turn = acp_turn
        if acp_turn is not None:
            acp_turn.on_ready = lambda: self._publish_change(operation, ready=True)
        operation.input_files = input_files
        operation.run_id = stream.run_id
        operation.started_at = datetime.now(UTC)
        operation.status = RootOperationStatus.running
        cancel_requested = operation.cancel_requested
        await self._persist_execution(operation)
        await self._publish_change(operation)
        if not cancel_requested and self._tool_executions is not None:
            self._tool_executions.retry(operation.receipt.thread_id)
        if not operation.cancel_requested and self._browser_handback is not None:
            self._browser_handback.retry(operation.receipt.thread_id)

    def _skill_catalog_resolved(self, operation: _RootOperation, value: BoundSkillCatalog) -> None:
        operation.skill_catalog = value.model_copy(deep=True)

    def skill_catalog(self, receipt_id: str) -> BoundSkillCatalog | None:
        """Return only the producer-frozen catalog retained by this exact operation."""
        operation = self._operations.get(receipt_id)
        if operation is None:
            raise RunCoordinationError("Root receipt does not exist in this App.", code="root_receipt_missing")
        return None if operation.skill_catalog is None else operation.skill_catalog.model_copy(deep=True)

    async def _main_account_changed(self, operation: _RootOperation, value: MainAccountSelection) -> None:
        previous = operation.main_account
        if previous is not None and previous.account_id == value.account_id and previous.model_id == value.model_id:
            return
        operation.main_account = value
        await self._persist_execution(operation)
        await self._publish_change(operation)

    @staticmethod
    def _execution_snapshot(operation: _RootOperation) -> ThreadExecution:
        failure = operation.failure
        if failure is None and operation.outcome is not None:
            failure = operation.outcome.execution.failure or operation.outcome.continuation.failure
        if failure is None and operation.status is RootOperationStatus.failed:
            failure = FailureView(code="root_operation_failed", message="The root operation did not complete.")
        return ThreadExecution(
            main_account=operation.main_account,
            schedule_origin=operation.schedule_origin,
            schedule_quiet=operation.schedule_quiet,
            execution_id=operation.receipt.receipt_id,
            status=operation.status.value,
            submitted_at=operation.receipt.submitted_at,
            started_at=operation.started_at,
            completed_at=operation.completed_at,
            run_id=operation.run_id,
            error_code=failure.code if failure is not None else None,
            error_message=failure.message[:4096] if failure is not None else None,
        )

    async def _persist_execution(self, operation: _RootOperation) -> None:
        if self._save_execution is None:
            return
        retained = operation.run_recorded is not None or operation.schedule_origin is not None
        output = None
        if retained and operation.status is RootOperationStatus.completed and operation.outcome is not None:
            execution = operation.outcome.execution
            output = ThreadRunOutput(output=execution.output, output_omitted=execution.output_omitted)
        saved = await self._save_execution(
            operation.receipt.thread_id, self._execution_snapshot(operation), retained, output
        )
        if saved and operation.run_id is not None and operation.run_recorded is not None:
            operation.run_recorded.set()

    async def _settle_schedule(self, operation: _RootOperation) -> None:
        origin = operation.schedule_origin
        if origin is None or self._schedules is None:
            return
        outcome: ScheduleOutcome
        if operation.status is RootOperationStatus.completed:
            outcome = "quiet" if operation.schedule_quiet else "succeeded"
        elif operation.status is RootOperationStatus.suspended:
            outcome = "suspended"
        elif operation.status is RootOperationStatus.cancelled:
            handoff = self._restart.finalized.get(operation.receipt.thread_id) if self._restart is not None else None
            if handoff is not None and handoff.run_id == operation.run_id:
                # Startup verifies the selected checkpoint and adopts this exact receipt before ticking.
                return
            outcome = "cancelled"
        else:
            outcome = "failed"
        assert operation.completed_at is not None
        projected = operation.outcome
        failure = operation.failure or (
            projected.execution.failure or projected.continuation.failure if projected else None
        )
        await self._schedules.settle(
            origin,
            receipt_id=operation.receipt.receipt_id,
            outcome=outcome,
            now=operation.completed_at,
            run_id=operation.run_id,
            digest=projected.continuation.continuation_id if projected else None,
            error_code=failure.code if failure else None,
            error_message=failure.message[:4096] if failure else None,
        )
        if self.schedule_cleanup is not None and outcome != "suspended":
            self.schedule_cleanup(origin.schedule_id)
        if self._summary_hub is not None:
            self._summary_hub.publish_nowait(
                kind="schedule", schedule_id=origin.schedule_id, occurrence_id=origin.occurrence_id
            )

    async def _publish_change(
        self,
        operation: _RootOperation,
        *,
        notice: RootOperationNotice | None = None,
        ready: bool = False,
        coordinator_activity_changed: bool = False,
    ) -> None:
        if notice is not None:
            notice = notice.model_copy(
                update={
                    "project_id": operation.project_id,
                    "schedule_origin": (
                        operation.schedule_origin
                        if operation.schedule_origin is not None
                        and operation.branch_source is not None
                        and operation.branch_source.schedule_id is not None
                        else None
                    ),
                }
            )
        if notice is not None and self._notify is not None:
            try:
                self._notify(operation.receipt.thread_id, notice)
            except Exception:
                pass  # Optional delivery cannot change execution settlement.
        if (
            self._live_hub is not None
            and not operation.observation_only
            and operation.run_id is not None
            and (ready or operation.status not in (RootOperationStatus.preparing, RootOperationStatus.running))
        ):
            try:
                await self._live_hub.publish(
                    run_kind="root",
                    root_thread_id=operation.receipt.thread_id,
                    parent_thread_id=None,
                    thread_id=operation.receipt.thread_id,
                    run_id=operation.run_id,
                    events=(
                        CustomEvent(
                            name="a13n.harness_ui.root_ready" if ready else "a13n.harness_ui.root_settled",
                            value={
                                "receipt_id": operation.receipt.receipt_id,
                                "status": operation.status.value,
                            },
                        ),
                    ),
                )
            except Exception:
                pass
        if self._summary_hub is None:
            return
        try:
            await self._summary_hub.publish(
                kind="root_operation",
                root_thread_id=operation.receipt.thread_id,
                thread_id=operation.receipt.thread_id,
                notice=notice,
            )
            if operation.status is not RootOperationStatus.preparing:
                await self._summary_hub.publish(
                    kind="thread",
                    root_thread_id=operation.receipt.thread_id,
                    thread_id=operation.receipt.thread_id,
                )
            if coordinator_activity_changed and operation.coordinator_thread_id is not None:
                await self._summary_hub.publish(
                    kind="thread",
                    root_thread_id=operation.coordinator_thread_id,
                    thread_id=operation.coordinator_thread_id,
                )
        except Exception:
            return


def _running_actions(operation: _RootOperation) -> tuple[Literal["wait", "steer", "cancel"], ...]:
    if operation.observation_only:
        return ("wait",)
    if operation.acp_turn is not None and not operation.acp_turn.accepting_steer:
        return ("wait", "cancel")
    return ("wait", "steer", "cancel")


def _view(operation: _RootOperation, *, guest: bool = False) -> RootOperationView:
    if operation.schedule_settlement_view is not None:
        return (
            _guest_operation(operation.schedule_settlement_view, operation)
            if guest
            else operation.schedule_settlement_view
        )
    if operation.status is RootOperationStatus.preparing:
        actions: tuple[Literal["wait", "steer", "cancel"], ...] = ("wait", "cancel")
    elif operation.status is RootOperationStatus.running:
        actions = _running_actions(operation)
    else:
        actions = ()
    view = RootOperationView(
        schedule_origin=operation.schedule_origin,
        receipt=operation.receipt,
        status=operation.status,
        run_id=operation.run_id,
        started_at=operation.started_at,
        completed_at=operation.completed_at,
        outcome=operation.outcome,
        failure=operation.failure,
        goal=operation.goal,
        main_account=operation.main_account,
        available_actions=tuple(action for action in actions if action == "wait")
        if operation.observation_only
        else actions,
    ).model_copy(deep=True)
    return _guest_operation(view, operation) if guest else view


def _guest_operation(view: RootOperationView, operation: _RootOperation) -> RootOperationView:
    return view.model_copy(
        update={
            "schedule_origin": None,
            "available_actions": tuple(
                action
                for action in view.available_actions
                if action == "wait" or (action == "steer" and not operation.schedule_tools_enabled)
            ),
        }
    )


def _terminal_status(outcome: RootRunOutcome, projected: RootRunOutcomeView) -> RootOperationStatus:
    status = outcome.result.status
    if status == "cancelled":
        return RootOperationStatus.cancelled
    if status == "failed" or projected.continuation.status == "failed":
        return RootOperationStatus.failed
    if status == "suspended" and projected.continuation.status == "selected":
        return RootOperationStatus.suspended
    if status == "completed" and projected.continuation.status == "selected":
        return RootOperationStatus.completed
    return RootOperationStatus.failed


def _outcome(value: RootRunOutcome) -> RootRunOutcomeView:
    output, output_omitted = _bounded_json(value.result.output)
    usage = _json_mapping(_RUN_USAGE_ADAPTER.dump_python(value.result.usage, mode="json"))
    continuation_failure = (
        None
        if value.continuation.error is None
        else _exception_failure(value.continuation.error, code="continuation_selection_failed")
    )
    publications = Counter(item.status for item in value.environment.state_publications)
    cleanup_failures = tuple(
        _exception_failure(item, code="environment_cleanup_failed") for item in value.environment.cleanup_errors
    )
    return RootRunOutcomeView(
        execution=RootExecutionView(
            status=value.result.status,
            output=output,
            output_omitted=output_omitted,
            failure=None if value.result.failure is None else _safe_failure(value.result.failure),
            usage=usage,
        ),
        continuation=ContinuationSelectionView(
            status=value.continuation.status,
            continuation_id=(
                None if value.continuation.reference is None else value.continuation.reference.logical_digest
            ),
            failure=continuation_failure,
        ),
        environment=EnvironmentOutcomeView(
            unchanged=publications["unchanged"],
            published=publications["published"],
            failed=publications["failed"],
            cleanup_failures=cleanup_failures,
        ),
        composition_id=value.composition.logical_digest,
    )


def _safe_failure(value: SafeFailure) -> FailureView:
    return FailureView(
        code=value.code[:256],
        message=_bounded_message(value.message),
        details=_json_mapping(value.details),
        retry_hint=value.retry_hint,
    )


def _exception_failure(value: BaseException, *, code: str, feedback: str = "") -> FailureView:
    if isinstance(value, (HarnessUiError, HarnessError)):
        return FailureView(
            code=value.code[:256],
            message=_bounded_message(str(value), suffix=f"\n{feedback}" if feedback else ""),
            details=_json_mapping(value.details),
            retry_hint=value.retry_hint if isinstance(value, HarnessError) else None,
        )
    return FailureView(code=code, message=_bounded_message(str(value) or type(value).__name__))


def _bounded_message(value: str, *, suffix: str = "") -> str:
    # Reserve room for diagnostic feedback before truncating the error text.
    budget = 32 * 1024 - len(suffix)
    if len(value) <= budget:
        return value + suffix
    marker = "\n...[message truncated]"
    return value[: budget - len(marker)] + marker + suffix


def _bounded_json(value: object) -> tuple[JsonValue | None, bool]:
    try:
        projected = _JSON_ADAPTER.validate_python(value)
        encoded = json.dumps(projected, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    except (TypeError, ValueError, ValidationError):
        return None, True
    if len(encoded) > _MAX_VALUE_BYTES:
        return None, True
    return projected, False


def _json_mapping(value: object) -> dict[str, JsonValue] | None:
    try:
        projected = _JSON_MAPPING_ADAPTER.validate_python(value)
        encoded = json.dumps(projected, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    except (TypeError, ValueError, ValidationError):
        return None
    if len(encoded) > _MAX_VALUE_BYTES:
        return None
    return projected


__all__ = ["RootRunCoordinator"]
