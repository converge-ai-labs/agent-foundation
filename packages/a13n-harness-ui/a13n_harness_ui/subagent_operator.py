"""App-owned persistent asynchronous subagent execution."""

from __future__ import annotations

import base64
import json
import math
import re
from collections import OrderedDict
from collections.abc import AsyncGenerator, Awaitable, Callable, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from functools import cached_property, partial, wraps
from types import CoroutineType
from typing import TYPE_CHECKING, Any, Literal
from uuid import uuid4
from weakref import WeakValueDictionary

from a13n_harness import (
    AgentIdentityRef,
    AgentInstanceContext,
    DeferredToolRequests,
    DeferredToolResume,
    HarnessRunResult,
    HarnessRunResultEvent,
    HarnessState,
    RunBindings,
    SafeFailure,
)
from a13n_harness import __version__ as harness_version
from a13n_harness.capabilities import (
    AsyncDelegateRequest,
    AsyncExecutionView,
    AsyncResumeRequest,
    SubagentActivitySnapshot,
    SubagentCancelRequest,
    SubagentCancelResult,
    SubagentDelegationPlan,
    SubagentExecutionView,
    SubagentInfoRequest,
    SubagentInfoResult,
    SubagentOperator,
    SubagentOperatorContext,
    SubagentSteerRequest,
    SubagentSteerResult,
    SubagentToolCallContext,
    SubagentToolCallSnapshot,
    SubagentWaitRequest,
    SubagentWaitResult,
)
from a13n_harness.content import ContentItem, content_items
from a13n_harness.content import ContentMetadata as HarnessContentMetadata
from a13n_harness.environment.models import EnvironmentError
from a13n_harness.execution_identity import format_execution_header
from a13n_harness.input import RunInputValue
from a13n_harness.pricing import get_current_pricing_catalog
from a13n_harness.usage import UsageSnapshot, intersect_usage_limits
from a13n_logging import get_logger
from a13n_stream_protocol import ContentMetadata, HarnessAguiStreamObserver
from ag_ui.core import Event as AguiEvent
from ag_ui.core.events import (
    CustomEvent,
    ReasoningMessageContentEvent,
    ReasoningMessageEndEvent,
    ReasoningMessageStartEvent,
    RunErrorEvent,
    TextMessageContentEvent,
    TextMessageEndEvent,
    TextMessageStartEvent,
    ToolCallArgsEvent,
    ToolCallEndEvent,
    ToolCallResultEvent,
    ToolCallStartEvent,
)
from anyio import CancelScope, Event, Lock, create_task_group, get_cancelled_exc_class, move_on_after, to_thread
from anyio.abc import TaskGroup
from opentelemetry.trace import Span
from pydantic import JsonValue, TypeAdapter, ValidationError
from pydantic_ai import ToolDenied
from pydantic_ai.exceptions import ToolFailed
from pydantic_ai.tools import DeferredToolApprovalResult, DeferredToolResults
from pydantic_ai.usage import UsageLimits
from sqlalchemy.exc import OperationalError

from a13n_harness_ui.background_input import background_input
from a13n_harness_ui.capability_runtime import production_run_bindings
from a13n_harness_ui.composition import (
    PACKAGE_PROMPT_REVISION,
    PACKAGE_SYSTEM_PROMPT,
    CompositionAcceptanceService,
    PublishedRunComposition,
    ResolvedAgentNode,
    ResolvedRunComposition,
    ResolvedSubagent,
    RunCompositionService,
    ThreadCompositionSelection,
)
from a13n_harness_ui.diagnostics import exception_feedback
from a13n_harness_ui.environment_runtime import EnvironmentRunPlan, EnvironmentRunService
from a13n_harness_ui.errors import (
    ConfigurationError,
    EnvironmentLifecycleError,
    HarnessUiError,
    RunCoordinationError,
    StoreConflictError,
    StoreError,
)
from a13n_harness_ui.external_context import ExternalContext
from a13n_harness_ui.live import ChildLiveOrigin, HarnessUiLiveHub, HarnessUiSummaryHub
from a13n_harness_ui.mcp_apps.models import METADATA_KEY, AppReference
from a13n_harness_ui.model_runtime import SubscriptionSource
from a13n_harness_ui.model_thinking import ThinkingSelection, summarize_thinking
from a13n_harness_ui.observation import (
    UiObservation,
    finish_operation,
    record_configuration,
    record_input,
    record_output,
    record_skill_event,
)
from a13n_harness_ui.restart import GracefulRestart, RestartPauseCapability
from a13n_harness_ui.restart_models import RestartItem
from a13n_harness_ui.root_checkpoint import RootCheckpointCapability
from a13n_harness_ui.shutdown import Shutdown
from a13n_harness_ui.storage import (
    AgentResourceSource,
    ChildExecutionHead,
    CompactChildActivity,
    CompactChildDisplay,
    LocalStore,
    MarkdownSubagentSource,
    ObjectKind,
    ObjectRef,
    StoredChildCheckpoint,
    StoredThreadInitialState,
    Thread,
    ThreadConfiguration,
)
from a13n_harness_ui.storage.checkpoint_lock import checkpoint_lock
from a13n_harness_ui.storage.child_display import child_history, child_outcome_answer
from a13n_harness_ui.storage.continuations import write_display_payload
from a13n_harness_ui.storage.contracts import (
    DynamicAgentSource,
    StoredChildAuthority,
    StoredDeferredInput,
    StoredPrincipal,
)
from a13n_harness_ui.storage.database import is_sqlite_busy
from a13n_harness_ui.storage.display import DisplayArchive
from a13n_harness_ui.storage.repositories import ChildCompletionGuard
from a13n_harness_ui.storage.tool_executions import execution_composition, state_completion_ids
from a13n_harness_ui.surfaces import (
    ChildActivityView,
    ChildExecutionModel,
    ChildExecutionPage,
    ChildExecutionView,
    ChildToolCallView,
    FailureView,
    SurfaceModel,
)
from a13n_harness_ui.thread_files import ThreadFiles
from a13n_harness_ui.tool_executions import ToolExecutions
from a13n_harness_ui.tool_images import ToolImageCollector

if TYPE_CHECKING:
    from a13n_harness import HarnessRunStream
    from a13n_harness.builder import SubagentIdentityPolicy

    from a13n_harness_ui.composition.reconstruction import AgentReconstructor, ReconstructedAgent
    from a13n_harness_ui.mcp_apps.snapshots import AppSnapshots

_JSON_ADAPTER = TypeAdapter(JsonValue)
_MAX_WAIT_SECONDS = 180.0
_DEFAULT_WAIT_SECONDS = 30.0
_MAX_ACTIVITY_TEXT = 32 * 1024
_MAX_DISPLAY_ACTIVITIES = 512
_MAX_TOOL_VALUE_TEXT = 8 * 1024
_PARENT_CONTROL_TOOLS = frozenset(
    {
        "delegate",
        "resume_subagent",
        "spawn_subagent",
        "subagent_info",
        "wait_subagent",
        "steer_subagent",
        "cancel_subagent",
    }
)

_MAX_FAILURE_CODE = 256
_MAX_FAILURE_MESSAGE = 32 * 1024
_MAX_FAILURE_DETAILS_BYTES = 64 * 1024
_SENSITIVE_FIELD_NAMES = frozenset(
    {
        "access_token",
        "api_key",
        "authorization",
        "bearer_token",
        "client_secret",
        "credential",
        "password",
        "private_key",
        "refresh_token",
        "secret",
        "token",
    }
)
_BEARER_VALUE = re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]+")
_SENSITIVE_ASSIGNMENT = re.compile(
    r"(?i)\b(api[-_]?key|access[-_]?token|authorization|bearer[-_]?token|client[-_]?secret|credential|"
    r"password|private[-_]?key|refresh[-_]?token|secret|token)(\s*[:=]\s*)"
    r"(?:\"[^\"]*\"|'[^']*'|[^\s,;&]+)"
)


@dataclass(frozen=True, slots=True)
class _ChildIdentity:
    name: str
    definition_id: str
    source: Literal["declared", "host"]
    model: ChildExecutionModel


def _identity_key(head: ChildExecutionHead) -> tuple[str, str, ObjectRef]:
    return head.parent_thread_id, head.child_thread_id, head.run_composition


@dataclass(frozen=True, slots=True)
class ParentRunScope:
    """Exact active parent correlation and immutable composition authority."""

    thread_id: str
    root_thread_id: str
    parent_thread_id: str | None
    run_id: str
    instance: AgentInstanceContext
    composition: ResolvedRunComposition
    composition_ref: ObjectRef | None = None
    external_context: ExternalContext = field(default_factory=ExternalContext, repr=False)

    @property
    def agent_instance_id(self) -> str:
        return self.instance.agent_instance_id


class _ChildCursor(SurfaceModel):
    version: Literal["1"] = "1"
    parent_thread_id: str
    created_at: datetime
    execution_id: str
    # Only latest-segment pages, which order running segments first, set this.
    running: bool | None = None


@dataclass(slots=True)
class _ActiveSegment:
    execution_id: str
    parent_thread_id: str
    stream: HarnessRunStream[Any]
    done: Event
    display: CompactChildDisplay
    root_thread_id: str = ""
    prepared: _PreparedSegment | None = None
    checkpoint: ObjectRef | None = None
    run_checkpoint: ObjectRef | None = None
    checkpoint_run_id: str | None = None
    cleanup_succeeded: bool = False
    status: Literal["running", "cancelling", "succeeded", "cancelled", "failed"] = "running"
    settlement_lock: Lock = field(default_factory=Lock)


@dataclass(frozen=True, slots=True)
class _PreparedSegment:
    head: ChildExecutionHead
    scope: ParentRunScope
    composition: ResolvedRunComposition
    reconstructed: ReconstructedAgent
    input: RunInputValue | None
    usage_limits: UsageLimits | None
    identity: AgentIdentityRef
    state: HarnessState
    environment: EnvironmentRunPlan
    stream: HarnessRunStream[Any]
    external_context: ExternalContext
    agent_instance_id: str
    display: CompactChildDisplay
    tool_call: SubagentToolCallContext | None = None


@dataclass(frozen=True, slots=True)
class _CompletionContinuation:
    execution_id: str
    scope: ParentRunScope
    identity: AgentIdentityRef
    usage_limits: UsageLimits | None
    configuration_version: int


class _SubagentRequestError(RunCoordinationError):
    """A caller can correct the requested child operation without ending its Run."""


def _subagent_tool[**P, T](function: Callable[P, Awaitable[T]]) -> Callable[P, CoroutineType[Any, Any, T]]:
    @wraps(function)
    async def wrapped(*args: P.args, **kwargs: P.kwargs) -> T:
        try:
            return await function(*args, **kwargs)
        except _SubagentRequestError as exc:
            raise ToolFailed(f"{exc.code}: {exc}") from exc

    return wrapped


class HarnessUiSubagentOperator(SubagentOperator):
    """Persist child Threads and run each delegate or resume as an owned segment."""

    def __init__(
        self,
        *,
        store: LocalStore,
        configurations: CompositionAcceptanceService,
        compositions: RunCompositionService,
        agent_reconstructor: Callable[[], AgentReconstructor],
        environment_service: EnvironmentRunService,
        subscription_sources: Mapping[str, SubscriptionSource] | None = None,
        live_hub: HarnessUiLiveHub | None = None,
        summary_hub: HarnessUiSummaryHub | None = None,
        cleanup_timeout_seconds: float = 30.0,
        observation: UiObservation | None = None,
        restart_coordinator: GracefulRestart | None = None,
        thread_files: ThreadFiles | None = None,
        mcp_apps: AppSnapshots | None = None,
        tool_executions: ToolExecutions | None = None,
        unattended: bool = False,
    ) -> None:
        self._unattended = unattended
        self._tool_executions = tool_executions
        self._thread_files = thread_files
        self._mcp_apps = mcp_apps
        self._observation = observation or UiObservation()
        self._restart = restart_coordinator
        self._store = store
        self._configurations = configurations
        self._compositions = compositions
        self._agent_reconstructor = agent_reconstructor
        self._environments = environment_service
        self._subscription_sources = dict(subscription_sources or {})
        self._live_hub = live_hub
        self._summary_hub = summary_hub
        self._cleanup_timeout_seconds = cleanup_timeout_seconds
        self._lock = Lock()
        self._admission_locks: WeakValueDictionary[str, Lock] = WeakValueDictionary()
        self._parents: dict[tuple[str, str, str], ParentRunScope] = {}
        self._active: dict[str, _ActiveSegment] = {}
        self._completion_continuations: dict[str, _CompletionContinuation] = {}
        self._execution_identities: OrderedDict[tuple[str, str, ObjectRef], _ChildIdentity] = OrderedDict()
        self._changed = Event()
        self._task_group_context: Any | None = None
        self._task_group: TaskGroup | None = None
        self._accepting = False
        if tool_executions is not None:
            tool_executions.settled = self._release_completion_continuation

    @cached_property
    def _agents(self) -> AgentReconstructor:
        return self._agent_reconstructor()

    def _release_completion_continuation(self, thread_id: str) -> None:
        """Release authority once the segment and automatic wakes settle.

        This synchronous check shares the active/scheduled lifecycle with admission.
        """
        retained = self._completion_continuations.get(thread_id)
        if retained is None or retained.execution_id in self._active:
            return
        if self._tool_executions is not None and self._tool_executions.has_pending_work(thread_id):
            return
        del self._completion_continuations[thread_id]

    def replace_subscription_sources(self, sources: Mapping[str, SubscriptionSource]) -> None:
        """Use newly discovered stores for future child reconstructions."""
        self._subscription_sources = dict(sources)

    async def start(self) -> None:
        """Open the App-owned task lifetime and begin accepting child work."""

        async with self._lock:
            if self._task_group is not None:
                raise RunCoordinationError(
                    "The subagent operator is already started.", code="subagent_operator_started"
                )
            context = create_task_group()
            task_group = await context.__aenter__()
            self._task_group_context = context
            self._task_group = task_group
            self._accepting = True

    async def stop_admission(self) -> None:
        """Reject new parent and child admissions while retaining owned segments."""

        async with self._lock:
            self._accepting = False

    async def close(self, *, timeout_seconds: float = 30.0, shutdown: Shutdown | None = None) -> None:
        """Stop admission, request cancellation, and bound process-local cleanup."""

        if timeout_seconds < 0:
            raise ValueError("timeout_seconds must be nonnegative")
        context = self._task_group_context
        task_group = self._task_group
        if task_group is not None:
            task_group.cancel_scope.shield = True
        active: tuple[_ActiveSegment, ...] = ()
        # Shield preparation even when this group's own task has failed.
        # The shield must end before the task group's cancel scope is exited.
        with CancelScope(shield=True):
            async with self._lock:
                self._accepting = False
                active = tuple(self._active.values())
            for segment in active:
                segment.stream.cancel()
        if context is None or task_group is None:
            return

        with shutdown.grace() if shutdown is not None else move_on_after(timeout_seconds, shield=True) as grace:
            for segment in active:
                await segment.done.wait()
        if grace.cancel_called:
            task_group.cancel_scope.cancel()
        try:
            # Do not abandon children that can still write through the App-owned store.
            # The timeout is a graceful-cancellation bound, not forced Python preemption.
            await context.__aexit__(None, None, None)
        finally:
            with CancelScope(shield=True):
                for segment in active:
                    if not segment.done.is_set():
                        head = await self._store.child_executions.get(segment.execution_id)
                        if head is not None and head.status == "running":
                            await self._lose_after_acceptance(
                                segment.execution_id,
                                expected_checkpoint=head.selected_checkpoint,
                            )
                async with self._lock:
                    self._task_group_context = None
                    self._task_group = None
                    self._parents.clear()
                    self._active.clear()
                    self._completion_continuations.clear()
                    self._signal_change_locked()

    @asynccontextmanager
    async def bind_parent_run(
        self,
        *,
        thread_id: str,
        run_id: str,
        instance: AgentInstanceContext,
        composition: ResolvedRunComposition,
        composition_ref: ObjectRef | None = None,
        external_context: ExternalContext | None = None,
    ) -> AsyncGenerator[None]:
        """Authorize operator calls from one exact currently active Harness Run."""

        if not isinstance(instance, AgentInstanceContext):
            raise TypeError("instance must be an AgentInstanceContext")
        if not isinstance(composition, ResolvedRunComposition):
            raise TypeError("composition must be a ResolvedRunComposition")
        if composition.thread_id != thread_id:
            raise RunCoordinationError(
                "The parent composition belongs to another Thread.",
                code="subagent_parent_scope_invalid",
            )
        thread = await self._store.threads.get(thread_id)
        if thread is None:
            raise RunCoordinationError("The parent Thread is unavailable.", code="subagent_parent_scope_invalid")
        key = (thread_id, run_id, instance.agent_instance_id)
        root_thread_id = await self._root_thread_id(thread)
        scope = ParentRunScope(
            thread_id=thread_id,
            root_thread_id=root_thread_id,
            parent_thread_id=thread.parent_thread_id,
            run_id=run_id,
            instance=instance,
            composition=composition,
            composition_ref=composition_ref,
            external_context=(external_context or ExternalContext()).model_copy(deep=True),
        )
        async with self._lock:
            self._require_started_locked()
            if key in self._parents:
                raise RunCoordinationError(
                    "The parent Harness Run is already registered.",
                    code="subagent_parent_active",
                )
            self._parents[key] = scope
        try:
            yield
        finally:
            with CancelScope(shield=True):
                async with self._lock:
                    self._parents.pop(key, None)

    @_subagent_tool
    async def delegate(
        self,
        plan: SubagentDelegationPlan,
        request: AsyncDelegateRequest,
        *,
        tool_call: SubagentToolCallContext | None = None,
    ) -> AsyncExecutionView:
        scope = await self._require_parent(plan.parent)
        parent_root = scope.composition.require_native_root()
        edge = _require_edge(parent_root, request.subagent_name)
        policy = scope.composition.agent_creation
        try:
            policy.select_model(edge.definition.model.model_id, subagent_parent_model=parent_root.model.model_id)
        except ConfigurationError as exc:
            raise _SubagentRequestError(str(exc), code=exc.code) from exc
        if (
            request.subagent_name != plan.child.declaration.name
            or plan.child.definition.definition_id != _definition_id(edge.definition)
        ):
            raise RunCoordinationError("The child admission was retargeted.", code="subagent_plan_invalid")

        async with self._admission(scope):
            state = HarnessState.new()
            composition = await self._compositions.derive_child(
                parent=scope.composition,
                root=edge.definition,
                thread_id=state.thread_id,
                root_thread_id=scope.root_thread_id,
            )
            return await self._prepare_child(
                scope=scope,
                composition=composition,
                state=state,
                subagent_name=request.subagent_name,
                input=plan.context.input,
                identity_policy=plan.child.declaration.identity,
                usage_limits=plan.usage_limits,
                tool_call=tool_call,
            )

    @asynccontextmanager
    async def _admission(self, scope: ParentRunScope) -> AsyncGenerator[None]:
        lock = self._admission_locks.get(scope.root_thread_id)
        if lock is None:
            lock = Lock()
            self._admission_locks[scope.root_thread_id] = lock
        async with lock:
            async with self._lock:
                self._require_started_locked()
                running = sum(item.root_thread_id == scope.root_thread_id for item in self._active.values())
            if running >= scope.composition.subagents.max_concurrent:
                raise _SubagentRequestError(
                    "The conversation has reached subagents.max_concurrent; wait for a child to finish before starting another.",
                    code="subagent_concurrency_limit",
                )
            yield

    async def _prepare_child(
        self,
        *,
        scope: ParentRunScope,
        composition: ResolvedRunComposition,
        state: HarnessState,
        subagent_name: str,
        input: RunInputValue,
        identity_policy: SubagentIdentityPolicy,
        usage_limits: UsageLimits | None,
        tool_call: SubagentToolCallContext | None = None,
    ) -> AsyncExecutionView:
        from a13n_harness.builder import derive_child_identity

        reconstructed = await self._reconstruct_child(composition)
        initial = await self._store.objects.publish_model(
            object_kind=ObjectKind.thread_initial_state,
            value=StoredThreadInitialState(harness_state=state, created_at=datetime.now(UTC)),
        )
        await self._store.threads.create(
            thread_id=state.thread_id,
            parent_thread_id=scope.thread_id,
            configuration=_initial_child_configuration(composition),
            initial_state=initial.ref,
            title=subagent_name,
        )
        await self._store.threads.replace_external_context(state.thread_id, scope.external_context)
        # Preparation publishes binding state against this Thread, before execution is admitted.
        published = await self._compositions.save(await self._environments.admit(composition))
        environment = await self._environments.prepare(published.value)

        execution_id = _public_id("execution")
        agent_instance_id = _public_id("agent")
        identity = derive_child_identity(
            scope.instance.identity,
            reconstructed.executable.definition.definition_id,
            identity_policy,
        )
        usage_limits = intersect_usage_limits(
            usage_limits,
            reconstructed.executable.definition_usage_limits(),
        )
        stream, external_context = await self._new_stream(
            reconstructed=reconstructed,
            input=input,
            usage_limits=usage_limits,
            identity=identity,
            state=state,
            environment=environment,
            execution_id=execution_id,
            parent=scope,
            agent_instance_id=agent_instance_id,
        )
        head = await self._store.child_executions.create(
            execution_id=execution_id,
            parent_thread_id=scope.thread_id,
            child_thread_id=state.thread_id,
            child_run_id=stream.run_id,
            run_composition=published.reference,
        )
        prepared = _PreparedSegment(
            head=head,
            scope=scope,
            composition=published.value,
            reconstructed=reconstructed,
            input=input,
            usage_limits=usage_limits,
            identity=identity,
            state=state,
            environment=environment,
            stream=stream,
            external_context=external_context,
            agent_instance_id=agent_instance_id,
            display=CompactChildDisplay(),
            tool_call=tool_call,
        )
        try:
            await self._start_segment(prepared)
        except BaseException:
            await self._lose_after_acceptance(head.execution_id, expected_checkpoint=None)
            raise
        await self._publish_summary(head)
        return _async_view(
            head,
            subagent_name=subagent_name,
            child_definition_id=reconstructed.executable.definition.definition_id,
            source=_execution_source(published.value.require_native_root()),
        )

    @_subagent_tool
    async def spawn(
        self,
        context: SubagentOperatorContext,
        *,
        name: str,
        prompt: str,
        model: str | None = None,
        thinking: ThinkingSelection | None = None,
    ) -> AsyncExecutionView:
        from a13n_harness.builder import SubagentIdentityPolicy

        scope = await self._require_parent(context)
        if not scope.composition.subagents.dynamic.enabled:
            raise _SubagentRequestError(
                "Dynamic subagent creation is disabled in Settings > Agents.",
                code="dynamic_subagents_disabled",
            )
        parent_root = scope.composition.require_native_root()
        try:
            recipe = await self._configurations.creation_model(
                scope.composition, model, thinking, subagent_parent_model=parent_root.model.model_id
            )
        except HarnessUiError as exc:
            raise _SubagentRequestError(str(exc), code=exc.code) from exc
        state = HarnessState.new()
        root = parent_root.model_copy(
            update={
                "source_kind": "dynamic",
                "source_id": _public_id("dynamic"),
                "roster_name": name,
                # Bot and Live carry their coordinator role in the system prompt.
                # A dynamic child gets only the role-neutral package prompt.
                "system_prompt": (PACKAGE_SYSTEM_PROMPT,),
                "instructions": (),
                "model": recipe,
                "children": (),
                "tools": None
                if parent_root.tools is None
                else tuple(tool for tool in parent_root.tools if tool not in _PARENT_CONTROL_TOOLS),
            }
        )
        async with self._admission(scope):
            composition = await self._compositions.derive_child(
                parent=scope.composition,
                root=root,
                thread_id=state.thread_id,
                root_thread_id=scope.root_thread_id,
                package_prompt_revision=PACKAGE_PROMPT_REVISION,
            )
            return await self._prepare_child(
                scope=scope,
                composition=composition,
                state=state,
                subagent_name=name,
                input=prompt,
                identity_policy=SubagentIdentityPolicy(),
                usage_limits=None,
            )

    @_subagent_tool
    async def resume_host(
        self,
        context: SubagentOperatorContext,
        request: AsyncResumeRequest,
        *,
        tool_call: SubagentToolCallContext | None = None,
    ) -> AsyncExecutionView:
        from a13n_harness.builder import SubagentIdentityPolicy, derive_child_identity

        scope = await self._require_parent(context)
        previous = await self._require_execution(scope, request.execution_id)
        _require_child_detail(previous)
        composition = await self._store.objects.read_model(previous.run_composition, ResolvedRunComposition)
        if composition.root.source_kind != "dynamic" or not previous.resumable:
            raise _SubagentRequestError("The Host-defined child is not resumable.", code="subagent_resume_incompatible")
        identity = derive_child_identity(
            scope.instance.identity, _definition_id(composition.root), SubagentIdentityPolicy()
        )
        return await self._resume_child(
            scope=scope, previous=previous, input=request.prompt, identity=identity, usage_limits=None
        )

    async def send_parent_message(self, execution_id: str, message: str) -> dict[str, bool]:
        head = await self._store.child_executions.get(execution_id)
        if head is None:
            raise ToolFailed("This child execution is no longer active.")
        name = (await self._execution_identity(head)).name
        text = format_execution_header("Subagent message", name, execution_id, head.status)
        text += "\nReply with steer_subagent while this child is running.\n\n" + message
        if self._task_group is None:
            raise ToolFailed("The App is stopping.")
        self._task_group.start_soon(self._deliver_parent, head.parent_thread_id, text, (execution_id,))
        return {"accepted": True}

    async def _deliver_parent(self, thread_id: str, text: str, execution_ids: tuple[str, ...]) -> None:
        try:
            parent = await self._store.threads.get(thread_id)
            if parent is not None and parent.parent_thread_id is not None:
                head = await self._store.child_executions.latest_for_child(thread_id)
                if head is not None and await self._active_segment(head) is not None:
                    await self.steer_execution(
                        parent_thread_id=head.parent_thread_id,
                        execution_id=head.execution_id,
                        message=background_input(text, execution_ids, source="async_subagent"),
                        immediate=False,
                    )
            elif self._tool_executions is not None:
                # Keep process-local notification admission ordered with the
                # maintenance writer's protected busy snapshot.
                async with self._lock:
                    self._tool_executions.offer_subagent_input(thread_id, text, execution_ids)
        except Exception:
            get_logger(__name__).warning("Could not deliver subagent input: %s", thread_id, exc_info=True)

    @_subagent_tool
    async def info(
        self,
        context: SubagentOperatorContext,
        request: SubagentInfoRequest,
        *,
        tool_call: SubagentToolCallContext | None = None,
    ) -> SubagentInfoResult:
        scope = await self._require_parent(context)
        return await self.inspect_executions(
            parent_thread_id=scope.thread_id,
            execution_id=request.execution_id,
            execution_offset=request.execution_offset,
            execution_limit=request.execution_limit,
            require_detail=tool_call is not None and tool_call.tool_name == "resume_subagent",
        )

    async def reminder(self, parent_thread_id: str) -> list[dict[str, str]]:
        heads = await self._store.child_executions.attention_for_parent(parent_thread_id, limit=21)
        values = []
        for head in heads:
            name = (await self._execution_identity(head)).name
            values.append({"name": name, "execution_id": head.execution_id, "state": head.status})
        return values

    async def inspect_executions(
        self,
        *,
        parent_thread_id: str,
        execution_id: str | None = None,
        execution_offset: int = 0,
        execution_limit: int = 20,
        require_detail: bool = False,
    ) -> SubagentInfoResult:
        """Return detached saved child execution projections for one parent Thread."""

        if execution_id is not None:
            head = await self._require_execution_for_parent(parent_thread_id, execution_id)
            if require_detail:
                _require_child_detail(head)
            return SubagentInfoResult(
                executions=(await self._execution_view(head),),
                execution_offset=0,
                total=1,
            )
        heads, total = await self._store.child_executions.list_for_parent(
            parent_thread_id,
            offset=execution_offset,
            limit=execution_limit,
        )
        views = tuple([await self._execution_view(head) for head in heads])
        next_offset = execution_offset + len(views)
        return SubagentInfoResult(
            executions=views,
            execution_offset=execution_offset,
            total=total,
            next_offset=next_offset if next_offset < total else None,
        )

    @asynccontextmanager
    async def guard_execution_admission(self) -> AsyncGenerator[frozenset[str]]:
        """Keep the active snapshot stable while an idle family is deleted."""
        async with self._lock:
            yield frozenset(self._active)

    async def active_execution_ids(self) -> frozenset[str]:
        """Return a detached snapshot of locally owned active child executions."""

        async with self._lock:
            return frozenset(self._active)

    async def active_thread_ids(self) -> frozenset[str]:
        """Return the child Threads using local scratch in active executions."""
        async with self._lock:
            return frozenset(entry.stream.thread_id for entry in self._active.values())

    async def cancel_for_roots(
        self, root_thread_ids: frozenset[str], family_thread_ids: frozenset[str] = frozenset()
    ) -> tuple[Event, ...]:
        """Request cooperative cancellation for active child segments owned by the given roots."""
        async with self._lock:
            matching = tuple(
                segment
                for segment in self._active.values()
                if segment.root_thread_id in root_thread_ids
                or segment.parent_thread_id in family_thread_ids
                or (segment.prepared is not None and segment.prepared.head.child_thread_id in family_thread_ids)
            )
        for segment in matching:
            async with segment.settlement_lock:
                if segment.status == "running":
                    segment.status = "cancelling"
                    if self._restart is not None and segment.prepared is not None:
                        self._restart.active.pop(segment.prepared.head.child_thread_id, None)
                        self._restart.signal()
                    segment.stream.cancel()
        return tuple(segment.done for segment in matching)

    async def has_active_for_roots(
        self, root_thread_ids: frozenset[str], family_thread_ids: frozenset[str] = frozenset()
    ) -> bool:
        """Return whether any locally owned active child segment belongs to the given roots."""
        async with self._lock:
            return any(
                segment.root_thread_id in root_thread_ids
                or segment.parent_thread_id in family_thread_ids
                or (segment.prepared is not None and segment.prepared.head.child_thread_id in family_thread_ids)
                for segment in self._active.values()
            )

    async def query_child_executions(
        self,
        *,
        parent_thread_id: str,
        execution_id: str | None = None,
        cursor: str | None = None,
        limit: int = 20,
        latest: bool = False,
    ) -> ChildExecutionPage:
        """Query saved child executions without requiring a live parent Run.

        History pages list every segment oldest first. ``latest`` pages list each
        child conversation's latest segment, running first, then newest first.
        """

        if not 1 <= limit <= 100:
            raise RunCoordinationError("Child execution page is invalid.", code="child_page_invalid")
        if execution_id is not None:
            if cursor is not None:
                raise RunCoordinationError(
                    "A child cursor cannot be combined with one execution ID.",
                    code="child_cursor_invalid",
                )
            head = await self._require_execution_for_parent(parent_thread_id, execution_id)
            return ChildExecutionPage(
                executions=(await self._execution_projection(head, include_activity=True),),
                total=1,
            )
        decoded = None if cursor is None else _decode_child_cursor(cursor)
        if decoded is not None and (
            decoded.parent_thread_id != parent_thread_id or (decoded.running is not None) != latest
        ):
            raise RunCoordinationError(
                "Child cursor belongs to another parent Thread or page order.",
                code="child_cursor_mismatch",
            )
        if latest:
            heads, total = await self._store.child_executions.latest_page_for_parent(
                parent_thread_id,
                after=None
                if decoded is None or decoded.running is None
                else (decoded.running, decoded.created_at, decoded.execution_id),
                limit=limit + 1,
            )
        else:
            heads, total = await self._store.child_executions.page_for_parent(
                parent_thread_id,
                after=None if decoded is None else (decoded.created_at, decoded.execution_id),
                limit=limit + 1,
            )
        visible = heads[:limit]
        parent = await self._store.threads.get(parent_thread_id)
        if parent is None:
            raise RunCoordinationError("Parent Thread does not exist.", code="thread_missing")
        root_thread_id = await self._root_thread_id(parent)
        # Keep hits used by this page alive across concurrent LRU eviction.
        identities = {
            key: identity
            for head in visible
            if (identity := self._execution_identities.get(key := _identity_key(head))) is not None
        }
        for key in identities:
            self._execution_identities.move_to_end(key)
        first_by_child = await self._store.child_executions.first_for_children(
            head.child_thread_id for head in visible if _identity_key(head) not in identities
        )
        compositions: dict[ObjectRef, ResolvedRunComposition] = {}
        projections = []
        for head in visible:
            identity = identities.get(_identity_key(head))
            if identity is None:
                identity = await self._execution_identity(
                    head, first_by_child=first_by_child, compositions=compositions
                )
            projections.append(await self._execution_projection(head, root_thread_id=root_thread_id, identity=identity))
        next_cursor = None
        if len(heads) > limit:
            last = visible[-1]
            next_cursor = _encode_child_cursor(
                _ChildCursor(
                    parent_thread_id=parent_thread_id,
                    created_at=last.created_at,
                    execution_id=last.execution_id,
                    running=last.status == "running" if latest else None,
                )
            )
        return ChildExecutionPage(
            executions=tuple(projections),
            total=total,
            next_cursor=next_cursor,
        )

    async def wait_child_executions(
        self,
        *,
        parent_thread_id: str,
        execution_id: str | None = None,
        cursor: str | None = None,
        limit: int = 20,
        timeout_seconds: float | None = None,
    ) -> ChildExecutionPage:
        """Wait only for matching locally owned segments, then return saved state."""

        timeout = _wait_timeout(timeout_seconds)
        page = await self.query_child_executions(
            parent_thread_id=parent_thread_id,
            execution_id=execution_id,
            cursor=cursor,
            limit=limit,
        )
        async with self._lock:
            active_ids = frozenset(self._active)
            changed = self._changed
        if any(item.local_status == "active" and item.execution_id in active_ids for item in page.executions):
            if self._restart is not None:
                await self._restart.wait_child(changed, timeout)
            else:
                with move_on_after(timeout):
                    await changed.wait()
            return await self.query_child_executions(
                parent_thread_id=parent_thread_id,
                execution_id=execution_id,
                cursor=cursor,
                limit=limit,
            )
        return page

    @_subagent_tool
    async def wait(
        self,
        context: SubagentOperatorContext,
        request: SubagentWaitRequest,
        *,
        tool_call: SubagentToolCallContext | None = None,
    ) -> SubagentWaitResult:
        del tool_call
        scope = await self._require_parent(context)
        return await self.wait_executions(
            parent_thread_id=scope.thread_id,
            execution_id=request.execution_id,
            execution_offset=request.execution_offset,
            execution_limit=request.execution_limit,
            timeout_seconds=request.timeout_seconds,
        )

    async def wait_executions(
        self,
        *,
        parent_thread_id: str,
        execution_id: str | None = None,
        execution_offset: int = 0,
        execution_limit: int = 20,
        timeout_seconds: float | None = None,
    ) -> SubagentWaitResult:
        """Bound waiting to locally owned segments and return detached projections."""

        timeout = _wait_timeout(timeout_seconds)
        if execution_id is not None:
            head = await self._require_execution_for_parent(parent_thread_id, execution_id)
            if head.status == "running":
                event = await self._wait_event(head.execution_id)
                if self._restart is not None:
                    await self._restart.wait_child(event, timeout)
                else:
                    with move_on_after(timeout):
                        await event.wait()
            refreshed = await self._require_execution_for_parent(parent_thread_id, execution_id)
            return SubagentWaitResult(
                executions=(await self._execution_view(refreshed),),
                execution_offset=0,
                total=1,
            )

        heads, _total = await self._store.child_executions.list_for_parent(
            parent_thread_id,
            offset=execution_offset,
            limit=execution_limit,
        )
        async with self._lock:
            active_ids = frozenset(self._active)
            changed = self._changed
        if any(head.status == "running" and head.execution_id in active_ids for head in heads):
            if self._restart is not None:
                await self._restart.wait_child(changed, timeout)
            else:
                with move_on_after(timeout):
                    await changed.wait()
        info = await self.inspect_executions(
            parent_thread_id=parent_thread_id,
            execution_offset=execution_offset,
            execution_limit=execution_limit,
        )
        return SubagentWaitResult(**info.model_dump(mode="python"))

    @_subagent_tool
    async def steer(
        self,
        context: SubagentOperatorContext,
        request: SubagentSteerRequest,
        *,
        tool_call: SubagentToolCallContext | None = None,
    ) -> SubagentSteerResult:
        del tool_call
        scope = await self._require_parent(context)
        return await self.steer_execution(
            parent_thread_id=scope.thread_id,
            execution_id=request.execution_id,
            message=_parent_input(request.message),
            immediate=request.immediate,
        )

    async def steer_execution(
        self,
        *,
        parent_thread_id: str,
        execution_id: str,
        message: RunInputValue,
        immediate: bool = False,
        before_accept: Callable[[], None] | None = None,
    ) -> SubagentSteerResult:
        """Steer a locally owned segment scoped to its saved parent relationship."""

        head = await self._require_execution_for_parent(parent_thread_id, execution_id)
        active = await self._active_segment(head)
        if active is None:
            return SubagentSteerResult(execution_id=execution_id, accepted=False)
        try:
            if self._restart is not None:
                self._restart.require_input()

            def check_active() -> None:
                if active.status != "running":
                    raise RunCoordinationError("The child execution is stopping.", code="subagent_not_active")
                if before_accept is not None:
                    before_accept()

            enqueue_id = await active.stream.steer(
                message, immediate=immediate, best_effort=True, before_accept=check_active
            )
        except Exception:
            return SubagentSteerResult(execution_id=execution_id, accepted=False)
        return SubagentSteerResult(
            execution_id=execution_id,
            accepted=True,
            enqueue_id=enqueue_id,
        )

    @_subagent_tool
    async def cancel(
        self,
        context: SubagentOperatorContext,
        request: SubagentCancelRequest,
        *,
        tool_call: SubagentToolCallContext | None = None,
    ) -> SubagentCancelResult:
        del tool_call
        scope = await self._require_parent(context)
        return await self.cancel_execution(
            parent_thread_id=scope.thread_id,
            execution_id=request.execution_id,
        )

    async def cancel_execution(
        self,
        *,
        parent_thread_id: str,
        execution_id: str,
    ) -> SubagentCancelResult:
        """Cancel a locally owned segment scoped to its saved parent relationship."""

        head = await self._require_execution_for_parent(parent_thread_id, execution_id)
        active = await self._active_segment(head)
        if active is None:
            return SubagentCancelResult(
                execution_id=execution_id,
                accepted=False,
                status=head.status,
            )
        async with active.settlement_lock:
            head = await self._require_execution_for_parent(parent_thread_id, execution_id)
            if head.status != "running":
                return SubagentCancelResult(execution_id=execution_id, accepted=False, status=head.status)
            active.status = "cancelling"
            if self._restart is not None:
                self._restart.active.pop(head.child_thread_id, None)
                self._restart.signal()
            active.stream.cancel()
            return SubagentCancelResult(
                execution_id=execution_id,
                accepted=True,
                status="running",
            )

    @_subagent_tool
    async def resume(
        self,
        plan: SubagentDelegationPlan,
        request: AsyncResumeRequest,
        *,
        tool_call: SubagentToolCallContext | None = None,
    ) -> AsyncExecutionView:
        from a13n_harness.builder import derive_child_identity

        scope = await self._require_parent(plan.parent)
        previous = await self._require_execution(scope, request.execution_id)
        _require_child_detail(previous)
        subagent_name = (await self._execution_identity(previous)).name
        _require_edge(scope.composition.require_native_root(), subagent_name)
        if subagent_name != plan.child.declaration.name or not previous.resumable:
            raise _SubagentRequestError(
                "The retained child execution is not resumable from this roster edge.",
                code="subagent_resume_incompatible",
            )
        identity = derive_child_identity(
            scope.instance.identity, plan.child.definition.definition_id, plan.child.declaration.identity
        )
        return await self._resume_child(
            scope=scope,
            previous=previous,
            input=plan.context.input,
            identity=identity,
            usage_limits=plan.usage_limits,
            tool_call=tool_call,
        )

    async def _restore_completion_continuation(self, thread_id: str) -> _CompletionContinuation | None:
        previous = await self._store.child_executions.latest_for_child(thread_id)
        if previous is None or not previous.resumable:
            return None
        checkpoint = await self._read_checkpoint(previous)
        authority = checkpoint.authority
        parent = await self._store.threads.get(previous.parent_thread_id)
        if authority is None or parent is None:
            return None
        composition = await self._store.objects.read_model(authority.parent_composition, ResolvedRunComposition)
        retained = _CompletionContinuation(
            execution_id=previous.execution_id,
            scope=ParentRunScope(
                thread_id=parent.thread_id,
                root_thread_id=await self._root_thread_id(parent),
                parent_thread_id=parent.parent_thread_id,
                run_id=authority.parent_run_id,
                instance=AgentInstanceContext(
                    identity=AgentIdentityRef(
                        issuer=authority.parent_identity.issuer,
                        subject=authority.parent_identity.subject,
                        **authority.parent_identity.claims,
                    ),
                    agent_instance_id=_public_id("agent"),
                ),
                composition=composition,
                composition_ref=authority.parent_composition,
            ),
            identity=AgentIdentityRef(
                issuer=authority.identity.issuer, subject=authority.identity.subject, **authority.identity.claims
            ),
            usage_limits=None
            if authority.usage_limits is None
            else TypeAdapter(UsageLimits).validate_python(authority.usage_limits),
            configuration_version=authority.configuration_version,
        )
        return self._completion_continuations.setdefault(thread_id, retained)

    async def deliver_tool_completion(
        self, thread_id: str, prompt: RunInputValue, *, before_accept: Callable[[], None] | None = None
    ) -> bool:
        """Continue the exact child lane without admitting a root or impersonating a parent Run."""
        if not self._accepting:
            return False
        retained = self._completion_continuations.get(thread_id)
        if retained is None:
            retained = await self._restore_completion_continuation(thread_id)
        if retained is None:
            return False
        previous = await self._require_execution_for_parent(retained.scope.thread_id, retained.execution_id)
        active = await self._active_segment(previous)
        if active is not None:
            result = await self.steer_execution(
                parent_thread_id=previous.parent_thread_id,
                execution_id=previous.execution_id,
                message=prompt,
                immediate=False,
                before_accept=before_accept,
            )
            return result.accepted
        if not previous.resumable:
            return False
        parent = await self._store.threads.get(previous.parent_thread_id)
        child = await self._require_child_thread(previous)
        source = await self._configurations.current()
        owner_version = retained.scope.composition.coordinator_configuration_version
        owner = None
        if owner_version is not None:
            owner_id = retained.scope.composition.coordinator_thread_id
            owner = await self._store.threads.get(owner_id) if owner_id is not None else None
        # Automatic continuation uses the admitted delegation ceiling. Changed
        # authority requires an explicit parent resume with a newly resolved plan.
        if (
            parent is None
            or parent.archived
            or parent.configuration.version != retained.scope.composition.thread_configuration_version
            or child.configuration.version != retained.configuration_version
            or (owner.configuration.version if owner is not None else None) != owner_version
            or source is None
            or source.source_digest != retained.scope.composition.generation_digest
        ):
            return False
        try:
            await self._resume_child(
                scope=retained.scope,
                previous=previous,
                input=prompt,
                identity=retained.identity,
                usage_limits=retained.usage_limits,
                before_accept=before_accept,
                automatic_completion=ChildCompletionGuard(
                    generation_digest=retained.scope.composition.generation_digest,
                    parent_configuration_version=retained.scope.composition.thread_configuration_version,
                    coordinator_configuration_version=owner_version,
                    child_configuration_version=retained.configuration_version,
                ),
            )
        except StoreConflictError as exc:
            if exc.code != "tool_completion_authority_changed":
                raise
            return False
        except (EnvironmentError, EnvironmentLifecycleError) as exc:
            if exc.code != "envd_session_conflict":
                raise
            return False
        return True

    async def _resume_child(
        self,
        *,
        scope: ParentRunScope,
        previous: ChildExecutionHead,
        input: RunInputValue,
        identity: AgentIdentityRef,
        usage_limits: UsageLimits | None,
        before_accept: Callable[[], None] | None = None,
        automatic_completion: ChildCompletionGuard | None = None,
        tool_call: SubagentToolCallContext | None = None,
    ) -> AsyncExecutionView:
        async with self._admission(scope):
            subagent_name = (await self._execution_identity(previous)).name
            checkpoint = await self._read_checkpoint(previous)
            if not checkpoint.terminal or checkpoint.deferred_requests is not None:
                raise _SubagentRequestError(
                    "The selected child checkpoint is not terminal.",
                    code="subagent_resume_incompatible",
                )
            thread = await self._require_child_thread(previous)
            if automatic_completion is None:
                composition = await self._resolve_child_resume(scope, previous, thread)
            else:
                composition = await self._store.objects.read_model(previous.run_composition, ResolvedRunComposition)
            reconstructed = await self._reconstruct_child(composition, memory_positions=checkpoint.memory_cursors)
            if automatic_completion is None:
                published = await self._compositions.save(await self._environments.admit(composition))
            else:
                published = PublishedRunComposition(value=composition, reference=previous.run_composition)
            environment = await self._environments.prepare(published.value)
            execution_id = _public_id("execution")
            agent_instance_id = _public_id("agent")
            usage_limits = intersect_usage_limits(usage_limits, reconstructed.executable.definition_usage_limits())
            accepted = checkpoint.accepted_input.recover() if checkpoint.accepted_input is not None else None
            stream, external_context = await self._new_stream(
                reconstructed=reconstructed,
                input=input,
                deferred_resume=accepted,
                task_input=automatic_completion is None,
                usage_limits=usage_limits,
                identity=identity,
                state=checkpoint.harness_state,
                environment=environment,
                execution_id=execution_id,
                parent=scope,
                agent_instance_id=agent_instance_id,
            )
            if before_accept is not None:
                before_accept()
            try:
                head = await self._store.child_executions.resume(
                    previous_execution_id=previous.execution_id,
                    execution_id=execution_id,
                    child_run_id=stream.run_id,
                    run_composition=published.reference,
                    automatic_completion=automatic_completion,
                )
            except StoreConflictError as exc:
                if exc.code not in {"child_execution_already_resumed", "subagent_detail_expired"}:
                    raise
                raise _SubagentRequestError(str(exc), code=exc.code) from exc
            prepared = _PreparedSegment(
                head=head,
                scope=scope,
                composition=published.value,
                reconstructed=reconstructed,
                input=input,
                usage_limits=usage_limits,
                identity=identity,
                state=checkpoint.harness_state,
                environment=environment,
                stream=stream,
                external_context=external_context,
                agent_instance_id=agent_instance_id,
                display=checkpoint.display,
                tool_call=tool_call,
            )
            try:
                await self._start_segment(prepared)
            except BaseException:
                await self._lose_after_acceptance(head.execution_id, expected_checkpoint=None)
                raise
            await self._publish_summary(head)
            return _async_view(
                head,
                subagent_name=subagent_name,
                child_definition_id=reconstructed.executable.definition.definition_id,
                source=_execution_source(published.value.require_native_root()),
            )

    async def _resolve_child_resume(
        self, scope: ParentRunScope, previous: ChildExecutionHead, thread: Thread
    ) -> ResolvedRunComposition:
        source = await self._configurations.load(scope.composition.generation_digest)
        retained_root = None
        if thread.configuration.agent_source.kind == "dynamic":
            retained = await self._store.objects.read_model(previous.run_composition, ResolvedRunComposition)
            retained_root = retained.require_native_root()
        return await self._compositions.resolve_child_resume(
            source,
            _selection(thread.thread_id, thread.configuration),
            parent=scope.composition,
            dynamic_node=retained_root,
            root_thread_id=scope.root_thread_id,
        )

    async def _reconstruct_child(
        self, composition: ResolvedRunComposition, *, memory_positions: Mapping[str, str | None] | None = None
    ) -> ReconstructedAgent:
        pricing_catalog = await to_thread.run_sync(get_current_pricing_catalog)
        return self._agents.reconstruct(
            composition,
            pricing_catalog=pricing_catalog,
            memory_positions=memory_positions,
            subagent_operator=self,
            subagent=True,
            subscription_sources=self._subscription_sources,
            root_capabilities=self._checkpoint_capabilities(composition.thread_id),
        )

    async def cancel_restart(self, thread_id: str) -> None:
        async with self._lock:
            active = tuple(entry for entry in self._active.values() if entry.stream.thread_id == thread_id)
        for entry in active:
            entry.stream.cancel()
            await entry.done.wait()

    async def resume_restart(self, item: RestartItem, batch_id: str) -> tuple[str, str]:
        """Reconstruct only a consumed, exact restart checkpoint; no active parent is fabricated."""
        assert item.execution_id is not None and item.parent_thread_id is not None
        if (
            item.parent_composition is None
            or item.identity is None
            or item.parent_identity is None
            or item.parent_run_id is None
        ):
            raise RunCoordinationError("The child handoff is incomplete.", code="restart_incompatible")
        previous = await self._require_execution_for_parent(item.parent_thread_id, item.execution_id)
        if previous.selected_checkpoint != item.checkpoint:
            raise RunCoordinationError("The child handoff checkpoint changed.", code="restart_conflict")
        checkpoint = await self._read_checkpoint(previous)
        if checkpoint.deferred_requests is not None:
            raise RunCoordinationError("A child handoff contains deferred requests.", code="restart_incompatible")
        composition = await self._store.objects.read_model(item.composition, ResolvedRunComposition)
        parent_composition = await self._store.objects.read_model(item.parent_composition, ResolvedRunComposition)
        parent_thread = await self._store.threads.get(item.parent_thread_id)
        if parent_thread is None:
            raise RunCoordinationError("The child parent is missing.", code="restart_incompatible")
        identity = AgentIdentityRef(issuer=item.identity.issuer, subject=item.identity.subject, **item.identity.claims)
        parent_identity = AgentIdentityRef(
            issuer=item.parent_identity.issuer, subject=item.parent_identity.subject, **item.parent_identity.claims
        )
        scope = ParentRunScope(
            thread_id=item.parent_thread_id,
            root_thread_id=item.root_thread_id,
            parent_thread_id=parent_thread.parent_thread_id,
            run_id=item.parent_run_id,
            instance=AgentInstanceContext(identity=parent_identity, agent_instance_id=_public_id("agent")),
            composition=parent_composition,
            composition_ref=item.parent_composition,
        )
        reconstructed = await self._reconstruct_child(composition, memory_positions=checkpoint.memory_cursors)
        environment = await self._environments.prepare(composition)
        execution_id, agent_instance_id = _public_id("execution"), _public_id("agent")
        limits = None if item.usage_limits is None else TypeAdapter(UsageLimits).validate_python(item.usage_limits)
        accepted = checkpoint.accepted_input.recover() if checkpoint.accepted_input is not None else None
        restored = await self._store.usage.restore(thread_id=item.thread_id, state=checkpoint.harness_state)
        stream, external_context = await self._new_stream(
            reconstructed=reconstructed,
            input=None,
            deferred_resume=accepted,
            usage_limits=limits,
            identity=identity,
            state=restored,
            resume_usage=UsageSnapshot.from_state(restored) is not None,
            environment=environment,
            execution_id=execution_id,
            parent=scope,
            agent_instance_id=agent_instance_id,
        )
        head = await self._store.child_executions.resume(
            previous_execution_id=previous.execution_id,
            execution_id=execution_id,
            child_run_id=stream.run_id,
            run_composition=item.composition,
            restart_batch_id=batch_id,
        )
        prepared = _PreparedSegment(
            head=head,
            scope=scope,
            composition=composition,
            reconstructed=reconstructed,
            input=None,
            usage_limits=limits,
            identity=identity,
            state=checkpoint.harness_state,
            environment=environment,
            stream=stream,
            external_context=external_context,
            agent_instance_id=agent_instance_id,
            display=checkpoint.display,
        )
        await self._start_segment(prepared)
        return execution_id, stream.run_id

    def _checkpoint_capabilities(self, thread_id: str):
        return (
            RootCheckpointCapability(partial(self._save_request_checkpoint, thread_id)),
            *((RestartPauseCapability(self._restart, thread_id),) if self._restart is not None else ()),
        )

    async def _save_request_checkpoint(self, thread_id: str, state: HarnessState) -> str:
        async with self._lock:
            active = next((entry for entry in self._active.values() if entry.stream.thread_id == thread_id), None)
        if active is None or active.prepared is None:
            raise RunCoordinationError("Child checkpoint has no active execution.", code="subagent_not_active")
        prepared = active.prepared
        run_id = active.stream.run_id
        superseded = active.run_checkpoint if active.checkpoint_run_id == run_id else None
        reference = await self._publish_checkpoint(
            prepared=prepared,
            run_id=run_id,
            state=state,
            deferred_requests=None,
            display=active.display.model_copy(update={"final_answer": None}),
            terminal=False,
            expected=active.checkpoint,
            accepted=active.stream.pending_deferred_input,
            superseded=superseded,
            memory_positions=prepared.reconstructed.memory_cursors.snapshot(),
        )
        active.checkpoint = active.run_checkpoint = reference
        active.checkpoint_run_id = run_id
        if self._summary_hub is not None:
            await self._summary_hub.publish(
                kind="thread", thread_id=thread_id, root_thread_id=prepared.scope.root_thread_id
            )
        return reference.logical_digest

    async def _remove_superseded_checkpoint(self, head: ChildExecutionHead, superseded: ObjectRef | None) -> None:
        if superseded is None:
            return
        try:
            async with checkpoint_lock(self._store.layout.root, head.child_thread_id):
                current = await self._store.child_executions.get(head.execution_id)
                if current is not None and current.selected_checkpoint != superseded:
                    await self._store.objects.remove(superseded)
        except Exception:
            get_logger(__name__).warning("Could not remove superseded child checkpoint", exc_info=True)

    async def _new_stream(
        self,
        *,
        reconstructed: ReconstructedAgent,
        input: RunInputValue | None,
        usage_limits: UsageLimits | None,
        identity: AgentIdentityRef,
        state: HarnessState,
        environment: EnvironmentRunPlan,
        execution_id: str,
        parent: ParentRunScope,
        agent_instance_id: str,
        deferred_resume: DeferredToolResume | None = None,
        resume_usage: bool = False,
        task_input: bool = False,
    ) -> tuple[HarnessRunStream[Any], ExternalContext]:
        external_context = await self._store.threads.external_context(state.thread_id)
        bindings = RunBindings(
            metadata=external_context.metadata,
            request_context=external_context.request_context(),
            tool_execution=self._tool_executions.runtime if self._tool_executions is not None else None,
            codeact_state=self._tool_executions.state(state.thread_id) if self._tool_executions is not None else None,
            configuration=reconstructed.run_configuration,
            task_summary_reminder=reconstructed.task_summary_reminder(initial_input=task_input),
            instance=AgentInstanceContext(
                identity=identity,
                agent_instance_id=agent_instance_id,
                parent_agent_instance_id=parent.agent_instance_id,
                delegation_id=execution_id,
                actor="a13n-harness-ui.subagent",
                host_refs={"thread_id": state.thread_id},
            ),
            environment=environment.runtime,
            instruction_reference_root=environment.instruction_reference_root,
            deferred_tools_supported=False,
            unattended=self._unattended,
            tool_result_directory=environment.tool_result_directory,
            model_resolver=reconstructed.model_resolver.fresh(),
            usage_reporter=self._store.usage.reporter(state.thread_id, reconstructed.model_resolver.configured_models),
            file_media_understanding=reconstructed.file_media_understanding(state.thread_id),
        )
        bindings = production_run_bindings(
            bindings,
            reconstructed.definition_capability_ids,
            web=reconstructed.fresh_web_binding(),
            data_root=self._store.settings.data_root,
            thread_id=state.thread_id,
            object_store_policy=self._store.settings.object_store,
        )
        stream = reconstructed.executable.stream(
            _parent_input(input)
            if input is not None and (deferred_resume is None or deferred_resume.recovery)
            else None,
            bindings=bindings,
            previous_state=state,
            resume_usage=resume_usage,
            deferred_resume=deferred_resume,
            usage_limits=usage_limits,
        )
        return stream, external_context

    async def _start_segment(self, prepared: _PreparedSegment) -> None:
        done = Event()
        active = _ActiveSegment(
            execution_id=prepared.head.execution_id,
            parent_thread_id=prepared.head.parent_thread_id,
            root_thread_id=prepared.scope.root_thread_id,
            stream=prepared.stream,
            done=done,
            display=prepared.display,
            prepared=prepared,
        )
        async with self._lock:
            self._require_started_locked()
            task_group = self._task_group
            assert task_group is not None
            previous = self._completion_continuations.get(prepared.state.thread_id)
            self._completion_continuations[prepared.state.thread_id] = _CompletionContinuation(
                execution_id=prepared.head.execution_id,
                scope=prepared.scope,
                identity=prepared.identity,
                usage_limits=prepared.usage_limits,
                configuration_version=prepared.composition.thread_configuration_version,
            )
            self._active[prepared.head.execution_id] = active
            if self._restart is not None:
                self._restart.register(
                    prepared.state.thread_id, prepared.head.execution_id, root_thread_id=prepared.scope.root_thread_id
                )
            try:
                task_group.start_soon(self._run_segment, prepared, active)
            except BaseException:
                self._active.pop(prepared.head.execution_id, None)
                if self._restart is not None:
                    self._restart.finished(prepared.state.thread_id)
                if previous is None:
                    self._completion_continuations.pop(prepared.state.thread_id, None)
                else:
                    self._completion_continuations[prepared.state.thread_id] = previous
                done.set()
                raise
        # Publish admission before returning to the parent tool. Child model
        # output can start after the parent turn has already completed.
        await self._publish_live(prepared, (CustomEvent(name="a13n.harness-ui.child_admitted", value={}),))

    async def _run_segment(self, prepared: _PreparedSegment, active: _ActiveSegment) -> None:
        with self._observation.operation(
            "subagent",
            thread_id=prepared.state.thread_id,
            operation_id=prepared.head.execution_id,
            linked=True,
            root_thread_id=prepared.scope.root_thread_id,
            parent_thread_id=prepared.head.parent_thread_id,
            subagent_role=prepared.composition.root.roster_name,
            segment_index=prepared.head.segment_index,
            resumed_from_execution_id=prepared.head.resumed_from,
        ) as span:
            record_configuration(prepared.composition, prepared.reconstructed.definition_capability_ids)
            record_input(prepared.input, kind="resume" if prepared.head.resumed_from is not None else "delegation")
            try:
                await self._execute_segment(prepared, active, span)
            except OperationalError as exc:
                if not is_sqlite_busy(exc):
                    raise
                # A failed settlement leaves the saved head without local ownership.
                # Never cancel sibling Runs because this child could not persist.
                get_logger(__name__).warning(
                    "Child execution storage unavailable: %s", prepared.head.execution_id, exc_info=True
                )

    async def _execute_segment(self, prepared: _PreparedSegment, active: _ActiveSegment, span: Span) -> None:
        current = prepared
        try:
            while True:
                active.prepared = current
                result, display, terminal_events = await self._consume_run(current, active)
                if await self._finish_restart(current, active, active.checkpoint):
                    return
                if result.status == "suspended":
                    state = result.state
                    deferred = result.deferred
                    assert state is not None and deferred is not None
                    active.checkpoint = await self._publish_checkpoint(
                        prepared=current,
                        memory_positions=current.reconstructed.memory_cursors.snapshot(),
                        run_id=result.run_id,
                        state=state,
                        deferred_requests=deferred,
                        display=display,
                        terminal=False,
                        expected=active.checkpoint,
                        superseded=active.run_checkpoint,
                    )
                    active.run_checkpoint = None
                    next_environment = await self._environments.prepare(current.composition)
                    accepted = _deny_deferred(deferred)
                    next_stream, external_context = await self._new_stream(
                        reconstructed=current.reconstructed,
                        input=current.input,
                        usage_limits=current.usage_limits,
                        identity=current.identity,
                        state=state,
                        environment=next_environment,
                        execution_id=current.head.execution_id,
                        parent=current.scope,
                        agent_instance_id=current.agent_instance_id,
                        deferred_resume=accepted,
                    )
                    async with self._lock:
                        retained = self._active.get(current.head.execution_id)
                        if retained is not None:
                            if retained.status == "cancelling":
                                next_stream.cancel()
                            retained.stream = next_stream
                            retained.display = display
                            self._signal_change_locked()
                    current = _PreparedSegment(
                        head=current.head,
                        scope=current.scope,
                        composition=current.composition,
                        reconstructed=current.reconstructed,
                        input=current.input,
                        usage_limits=current.usage_limits,
                        identity=current.identity,
                        state=state,
                        environment=next_environment,
                        stream=next_stream,
                        external_context=external_context,
                        agent_instance_id=current.agent_instance_id,
                        display=display,
                        tool_call=current.tool_call,
                    )
                    continue
                record_output(result.output, status=result.status)
                durable_events = await self._finish_result(
                    current,
                    result,
                    display,
                    active.checkpoint,
                    terminal_events,
                    active=active,
                    accepted=current.stream.pending_deferred_input,
                    memory_positions=current.reconstructed.memory_cursors.snapshot(),
                )
                await self._publish_summary(current.head)
                await self._publish_live(current, durable_events)
                terminal_error = next((event for event in durable_events if isinstance(event, RunErrorEvent)), None)
                finish_operation(
                    span,
                    status="failed" if result.status == "completed" and terminal_error is not None else result.status,
                    run_id=result.run_id,
                    error_code=terminal_error.code if terminal_error is not None else None,
                )
                return
        except OperationalError:
            raise
        except BaseException as exc:
            if active.status not in {"running", "cancelling"} and isinstance(exc, get_cancelled_exc_class()):
                # Cancellation after settlement cannot change the durable outcome.
                raise
            finish_operation(
                span,
                status="lost" if isinstance(exc, get_cancelled_exc_class()) else "failed",
                run_id=current.stream.run_id,
                error_code="subagent_execution_failed",
            )
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            with CancelScope(shield=True):
                if await self._finish_restart(current, active, active.checkpoint):
                    return
                checkpoint: ObjectRef | None = None
                try:
                    state = await current.stream.export_state()
                    checkpoint = await self._publish_checkpoint_object(
                        prepared=current,
                        memory_positions=current.reconstructed.memory_cursors.snapshot(),
                        run_id=current.stream.run_id,
                        state=state,
                        deferred_requests=None,
                        accepted=current.stream.pending_deferred_input,
                        display=active.display,
                        terminal=True,
                    )
                except Exception as checkpoint_error:
                    get_logger(__name__).error(
                        "Child recovery checkpoint failed: execution_id=%s exception_type=%s",
                        current.head.execution_id,
                        type(checkpoint_error).__name__,
                    )
                if isinstance(exc, get_cancelled_exc_class()):
                    if await self._lose_after_acceptance(
                        current.head.execution_id,
                        expected_checkpoint=active.checkpoint,
                        checkpoint=checkpoint,
                    ):
                        failure = SafeFailure(code="subagent_execution_lost", message="The child execution was lost.")
                    else:
                        failure = None
                else:
                    failure = await self._fail_after_acceptance(
                        current.head.execution_id,
                        exc,
                        expected_checkpoint=active.checkpoint,
                        checkpoint=checkpoint,
                    )
                if failure is not None:
                    await self._publish_live(current, (_child_run_error(current.head, current.stream.run_id, failure),))
        finally:
            with CancelScope(shield=True):
                try:
                    head = await self._store.child_executions.get(current.head.execution_id)
                    if head is not None and head.status != "running":
                        name = (await self._execution_identity(head)).name
                        text = format_execution_header("Subagent result", name, head.execution_id, head.status)
                        if head.resumable:
                            text += "\nReply with resume_subagent."
                        body = None
                        if head.status == "succeeded":
                            body = (await self._read_checkpoint(head)).display.final_answer
                        elif head.status in {"failed", "lost"} and head.failure is not None:
                            failure = _surface_failure(head.failure)
                            body = f"{failure.code}: {failure.message}"
                        if body:
                            text += "\n\n" + body
                        await self._deliver_parent(head.parent_thread_id, text, (head.execution_id,))
                except Exception:
                    get_logger(__name__).warning(
                        "Could not deliver subagent result: %s", current.head.execution_id, exc_info=True
                    )
                finally:
                    await self._remove_superseded_checkpoint(current.head, active.run_checkpoint)
                    async with self._lock:
                        self._active.pop(current.head.execution_id, None)
                        if self._tool_executions is not None:
                            self._tool_executions.run_settled(current.state.thread_id)
                        self._release_completion_continuation(current.state.thread_id)
                        if self._restart is not None:
                            self._restart.finished(current.state.thread_id)
                        active.done.set()
                        self._signal_change_locked()
                    # Persisted terminal status precedes cleanup; publish again only
                    # after process-local activity is no longer observable as active.
                    await self._publish_summary(current.head)

    async def _finish_restart(
        self,
        prepared: _PreparedSegment,
        active: _ActiveSegment,
        expected: ObjectRef | None,
    ) -> bool:
        restart_coordinator = self._restart
        state = restart_coordinator.saved_state(prepared.state.thread_id) if restart_coordinator is not None else None
        if state is None or not active.cleanup_succeeded:
            return False
        assert restart_coordinator is not None
        checkpoint = await self._publish_checkpoint_object(
            prepared=prepared,
            memory_positions=prepared.reconstructed.memory_cursors.snapshot(),
            run_id=prepared.stream.run_id,
            state=state,
            deferred_requests=None,
            accepted=prepared.stream.pending_deferred_input,
            display=active.display,
            terminal=True,
        )
        await self._store.child_executions.finish(
            execution_id=prepared.head.execution_id,
            status="cancelled",
            expected_checkpoint=expected,
            checkpoint=checkpoint,
            failure=SafeFailure(code="graceful_restart", message="Paused for a graceful restart."),
        )
        parent_composition = await self._store.objects.publish_model(
            object_kind=ObjectKind.run_composition,
            value=prepared.scope.composition,
        )
        restart_coordinator.saved(
            RestartItem(
                thread_id=prepared.state.thread_id,
                root_thread_id=prepared.scope.root_thread_id,
                parent_thread_id=prepared.scope.thread_id,
                execution_id=prepared.head.execution_id,
                run_id=prepared.stream.run_id,
                composition=prepared.head.run_composition,
                checkpoint=checkpoint,
                parent_composition=parent_composition.ref,
                parent_run_id=prepared.scope.run_id,
                identity=StoredPrincipal(
                    issuer=prepared.identity.issuer,
                    subject=prepared.identity.subject,
                    claims=dict(prepared.identity.claims),
                ),
                parent_identity=StoredPrincipal(
                    issuer=prepared.scope.instance.identity.issuer,
                    subject=prepared.scope.instance.identity.subject,
                    claims=dict(prepared.scope.instance.identity.claims),
                ),
                usage_limits=None if prepared.usage_limits is None else asdict(prepared.usage_limits),
            )
        )
        return True

    async def _consume_run(
        self,
        prepared: _PreparedSegment,
        active: _ActiveSegment,
    ) -> tuple[HarnessRunResult[Any], CompactChildDisplay, tuple[AguiEvent, ...]]:
        observer = HarnessAguiStreamObserver(retain_events=False)
        tool_images = ToolImageCollector(
            run_id=prepared.stream.run_id, thread_id=prepared.state.thread_id, files=self._thread_files
        )
        compactor = _DisplayCompactor(prepared.display)
        result: HarnessRunResult[Any] | None = None
        terminal_events: tuple[AguiEvent, ...] = ()
        run_error: BaseException | None = None
        try:
            instance = AgentInstanceContext(
                identity=prepared.identity,
                agent_instance_id=prepared.agent_instance_id,
                parent_agent_instance_id=prepared.scope.agent_instance_id,
                delegation_id=prepared.head.execution_id,
                actor="a13n-harness-ui.subagent",
                host_refs={"thread_id": prepared.state.thread_id},
            )
            async with self.bind_parent_run(
                thread_id=prepared.stream.thread_id,
                run_id=prepared.stream.run_id,
                instance=instance,
                composition=prepared.composition,
                composition_ref=prepared.head.run_composition,
                external_context=prepared.external_context,
            ):
                with execution_composition(prepared.head.run_composition):
                    async with prepared.stream as stream:
                        async for item in stream:
                            record_skill_event(item)
                            await self._store.usage.observe(thread_id=prepared.state.thread_id, item=item)
                            image_events = await tool_images.observe(item)
                            app_events = (
                                await self._mcp_apps.observe(
                                    item,
                                    thread_id=prepared.state.thread_id,
                                    run_id=stream.run_id,
                                    context=stream.context,
                                )
                                if self._mcp_apps is not None
                                else ()
                            )
                            events = (*observer.observe(item), *image_events, *app_events)
                            if compactor.observe(events):
                                active.display = compactor.snapshot()
                            if isinstance(item, HarnessRunResultEvent):
                                # Completion remains fenced by cleanup and checkpoint
                                # publication in _finish_result; token delivery is not
                                # evidence of a saved child outcome.
                                result = item.result
                                terminal_events = events
                            else:
                                await self._publish_live(prepared, events)
        except BaseException as exc:
            run_error = exc

        if self._mcp_apps is not None:
            self._mcp_apps.finish_run(prepared.stream.context)
        finalization_error: BaseException | None = None
        with CancelScope(shield=True):
            try:
                finalized = prepared.environment.finalization
                active.cleanup_succeeded = not finalized.cleanup_errors and all(
                    publication.status != "failed" for publication in finalized.state_publications
                )
                if not active.cleanup_succeeded:
                    finalization_error = RunCoordinationError(
                        "Child Environment cleanup or state publication failed.",
                        code="subagent_finalization_failed",
                    )
            except BaseException as exc:
                finalization_error = exc
        if run_error is not None:
            if finalization_error is not None:
                run_error.add_note(f"Environment finalization also failed: {finalization_error!r}")
            raise run_error
        if finalization_error is not None:
            raise finalization_error
        if result is None:
            raise RunCoordinationError("Child Harness Run produced no result.", code="subagent_result_missing")
        if result.failure is not None and prepared.stream.diagnostic_error is not None:
            feedback = await to_thread.run_sync(
                partial(
                    exception_feedback,
                    prepared.stream.diagnostic_error,
                    thread_id=prepared.stream.thread_id,
                    run_id=prepared.stream.run_id,
                    phase="child_execution",
                )
            )
            result = result.replace(
                failure=result.failure.model_copy(update={"message": f"{result.failure.message}\n{feedback}"})
            )
        return result, compactor.snapshot(), terminal_events

    async def _finish_result(
        self,
        prepared: _PreparedSegment,
        result: HarnessRunResult[Any],
        display: CompactChildDisplay,
        expected: ObjectRef | None,
        terminal_events: tuple[AguiEvent, ...],
        *,
        active: _ActiveSegment,
        accepted: DeferredToolResume | None = None,
        memory_positions: Mapping[str, str | None] | None = None,
    ) -> tuple[AguiEvent, ...]:
        head = prepared.head
        if result.status == "completed":
            state = result.state
            assert state is not None
            terminal_display = _with_completion(display, initial=prepared.display, output=result.output)
            try:
                checkpoint = await self._publish_checkpoint_object(
                    prepared=prepared,
                    memory_positions=memory_positions,
                    run_id=result.run_id,
                    state=state,
                    deferred_requests=None,
                    accepted=accepted,
                    display=terminal_display,
                    terminal=True,
                )
                # Stop remains admissible while the checkpoint is being written.
                # Serialize its acceptance with the final durable state selection.
                completions = await to_thread.run_sync(state_completion_ids, state)
                async with active.settlement_lock:
                    status = "cancelled" if active.status == "cancelling" else "succeeded"
                    await self._store.child_executions.finish(
                        execution_id=head.execution_id,
                        status=status,
                        expected_checkpoint=expected,
                        checkpoint=checkpoint,
                        child_run_id=result.run_id,
                        tool_completions=completions,
                    )
                    active.status = status
            except OperationalError:
                raise
            except BaseException as exc:
                failure = await self._fail_terminal_persistence(
                    head.execution_id,
                    exc,
                    expected_checkpoint=expected,
                )
                return (_child_run_error(head, result.run_id, failure),)
            if self._tool_executions is not None:
                await self._tool_executions.mark_state_persisted(head.child_thread_id, state)
            return terminal_events

        if result.status == "failed":
            failure = result.failure or SafeFailure(code="subagent_failed", message="The child execution failed.")
            terminal_display = _with_failure(display, failure)
            await self._finish_non_success(
                prepared=prepared,
                result=result,
                display=terminal_display,
                active=active,
                status="failed",
                failure=failure,
                expected=expected,
                accepted=accepted,
                memory_positions=memory_positions,
            )
            return terminal_events

        if result.status == "cancelled":
            terminal_display = _with_completion(display, initial=prepared.display, output=None)
            await self._finish_non_success(
                prepared=prepared,
                result=result,
                display=terminal_display,
                active=active,
                status="cancelled",
                failure=None,
                expected=expected,
                accepted=accepted,
                memory_positions=memory_positions,
            )
            return terminal_events

        raise RunCoordinationError(
            "A deferred child result escaped denial continuation.",
            code="subagent_deferred_unresolved",
        )

    async def _finish_non_success(
        self,
        *,
        prepared: _PreparedSegment,
        result: HarnessRunResult[Any],
        display: CompactChildDisplay,
        active: _ActiveSegment,
        status: Literal["failed", "cancelled"],
        failure: SafeFailure | None,
        expected: ObjectRef | None,
        accepted: DeferredToolResume | None = None,
        memory_positions: Mapping[str, str | None] | None = None,
    ) -> None:
        head = prepared.head
        checkpoint: ObjectRef | None = None
        state = result.state
        if state is not None:
            try:
                checkpoint = await self._publish_checkpoint_object(
                    prepared=prepared,
                    memory_positions=memory_positions,
                    run_id=result.run_id,
                    state=state,
                    deferred_requests=None,
                    accepted=accepted,
                    display=display,
                    terminal=True,
                )
            except Exception:
                checkpoint = None
        completions = (
            await to_thread.run_sync(state_completion_ids, state)
            if checkpoint is not None and state is not None
            else ()
        )
        await self._store.child_executions.finish(
            execution_id=head.execution_id,
            status=status,
            expected_checkpoint=expected,
            checkpoint=checkpoint,
            child_run_id=result.run_id,
            failure=failure,
            tool_completions=completions,
        )
        active.status = status
        if checkpoint is not None and state is not None and self._tool_executions is not None:
            await self._tool_executions.mark_state_persisted(head.child_thread_id, state)

    async def _publish_checkpoint(
        self,
        *,
        prepared: _PreparedSegment,
        run_id: str,
        state: HarnessState,
        deferred_requests: DeferredToolRequests | None,
        display: CompactChildDisplay,
        terminal: bool,
        expected: ObjectRef | None,
        memory_positions: Mapping[str, str | None] | None = None,
        superseded: ObjectRef | None = None,
        accepted: DeferredToolResume | None = None,
    ) -> ObjectRef:
        head = prepared.head
        reference = await self._publish_checkpoint_object(
            prepared=prepared,
            memory_positions=memory_positions,
            run_id=run_id,
            state=state,
            deferred_requests=deferred_requests,
            display=display,
            terminal=terminal,
            accepted=accepted,
        )
        completions = await to_thread.run_sync(state_completion_ids, state)
        async with checkpoint_lock(self._store.layout.root, head.child_thread_id):
            await self._store.child_executions.select_checkpoint(
                execution_id=head.execution_id,
                expected=expected,
                checkpoint=reference,
                child_run_id=run_id,
                tool_completions=completions,
            )
        await self._remove_superseded_checkpoint(head, superseded)
        async with self._lock:
            self._signal_change_locked()
        return reference

    async def _publish_checkpoint_object(
        self,
        *,
        prepared: _PreparedSegment,
        run_id: str,
        state: HarnessState,
        deferred_requests: DeferredToolRequests | None,
        display: CompactChildDisplay,
        terminal: bool,
        accepted: DeferredToolResume | None = None,
        memory_positions: Mapping[str, str | None] | None = None,
    ) -> ObjectRef:
        head = prepared.head
        if prepared.scope.composition_ref is not None:
            parent_composition_ref = prepared.scope.composition_ref
        else:
            parent_composition = await self._store.objects.publish_model(
                object_kind=ObjectKind.run_composition, value=prepared.scope.composition
            )
            parent_composition_ref = parent_composition.ref
            object.__setattr__(prepared.scope, "composition_ref", parent_composition_ref)
        authority = StoredChildAuthority(
            parent_composition=parent_composition_ref,
            parent_run_id=prepared.scope.run_id,
            parent_identity=StoredPrincipal(
                issuer=prepared.scope.instance.identity.issuer,
                subject=prepared.scope.instance.identity.subject,
                claims=dict(prepared.scope.instance.identity.claims),
            ),
            identity=StoredPrincipal(
                issuer=prepared.identity.issuer,
                subject=prepared.identity.subject,
                claims=dict(prepared.identity.claims),
            ),
            usage_limits=None if prepared.usage_limits is None else asdict(prepared.usage_limits),
            configuration_version=prepared.composition.thread_configuration_version,
        )
        created_at = datetime.now(UTC)
        display_checkpoint_id = uuid4().hex
        display_ref, _ = await write_display_payload(
            self._store.objects,
            DisplayArchive(tail=child_history(display, run_id, created_at)),
            checkpoint_id=display_checkpoint_id,
        )
        value = StoredChildCheckpoint(
            authority=authority,
            harness_release=harness_version,
            execution_id=head.execution_id,
            child_thread_id=head.child_thread_id,
            child_run_id=run_id,
            segment_index=head.segment_index,
            run_composition=head.run_composition,
            harness_state=state,
            memory_cursors=dict(memory_positions or {}),
            accepted_input=StoredDeferredInput.capture(accepted, state),
            deferred_requests=deferred_requests,
            display=display,
            display_ref=display_ref,
            display_checkpoint_id=display_checkpoint_id,
            terminal=terminal,
            created_at=created_at,
        )
        return (
            await self._store.objects.publish_model(
                object_kind=ObjectKind.child_checkpoint,
                value=value,
            )
        ).ref

    async def _fail_terminal_persistence(
        self,
        execution_id: str,
        exc: BaseException,
        *,
        expected_checkpoint: ObjectRef | None,
    ) -> SafeFailure:
        failure = _safe_failure(exc, fallback_code="subagent_checkpoint_failed")
        try:
            await self._store.child_executions.finish(
                execution_id=execution_id,
                status="failed",
                expected_checkpoint=expected_checkpoint,
                checkpoint=None,
                failure=failure,
            )
        except StoreError:
            pass
        return failure

    async def _fail_after_acceptance(
        self,
        execution_id: str,
        exc: BaseException,
        *,
        expected_checkpoint: ObjectRef | None,
        checkpoint: ObjectRef | None = None,
    ) -> SafeFailure | None:
        failure = _safe_failure(exc, fallback_code="subagent_execution_failed")
        try:
            await self._store.child_executions.finish(
                execution_id=execution_id,
                status="failed",
                expected_checkpoint=expected_checkpoint,
                checkpoint=checkpoint,
                failure=failure,
            )
        except StoreError:
            return None
        await self._publish_summary_by_execution(execution_id)
        return failure

    async def _lose_after_acceptance(
        self,
        execution_id: str,
        *,
        expected_checkpoint: ObjectRef | None,
        checkpoint: ObjectRef | None = None,
    ) -> bool:
        try:
            await self._store.child_executions.finish(
                execution_id=execution_id,
                status="lost",
                expected_checkpoint=expected_checkpoint,
                checkpoint=checkpoint,
            )
        except StoreError:
            return False
        await self._publish_summary_by_execution(execution_id)
        return True

    async def _publish_summary_by_execution(self, execution_id: str) -> None:
        head = await self._store.child_executions.get(execution_id)
        if head is not None:
            await self._publish_summary(head)

    async def _publish_summary(self, head: ChildExecutionHead) -> None:
        if self._summary_hub is None:
            return
        try:
            child = await self._store.threads.get(head.child_thread_id)
            if child is None:
                return
            await self._summary_hub.publish(
                kind="child_execution",
                root_thread_id=await self._root_thread_id(child),
                thread_id=head.child_thread_id,
                execution_id=head.execution_id,
            )
        except Exception:
            return

    async def _publish_live(
        self,
        prepared: _PreparedSegment,
        events: Sequence[AguiEvent],
    ) -> None:
        if self._live_hub is None or not events:
            return
        try:
            await self._live_hub.publish(
                run_kind="child",
                root_thread_id=prepared.scope.root_thread_id,
                parent_thread_id=prepared.head.parent_thread_id,
                thread_id=prepared.stream.thread_id,
                run_id=prepared.stream.run_id,
                execution_id=prepared.head.execution_id,
                child_origin=ChildLiveOrigin(
                    parent_run_id=prepared.scope.run_id,
                    tool_call_id=prepared.tool_call.tool_call_id if prepared.tool_call else None,
                    tool_name=prepared.tool_call.tool_name if prepared.tool_call else None,
                ),
                events=events,
            )
        except Exception:
            return

    async def _require_parent(self, context: SubagentOperatorContext) -> ParentRunScope:
        host_thread_id = context.host_refs.get("thread_id")
        if host_thread_id != context.parent_thread_id:
            raise RunCoordinationError(
                "The subagent parent correlation is invalid.",
                code="subagent_parent_scope_invalid",
            )
        key = (
            context.parent_thread_id,
            context.parent_run_id,
            context.parent_agent_instance_id,
        )
        async with self._lock:
            self._require_started_locked()
            scope = self._parents.get(key)
        if scope is None:
            raise RunCoordinationError(
                "The subagent request is outside the active parent Run.",
                code="subagent_parent_scope_invalid",
            )
        return scope

    async def _require_execution(
        self,
        scope: ParentRunScope,
        execution_id: str,
    ) -> ChildExecutionHead:
        return await self._require_execution_for_parent(scope.thread_id, execution_id)

    async def _require_execution_for_parent(
        self,
        parent_thread_id: str,
        execution_id: str,
    ) -> ChildExecutionHead:
        head = await self._store.child_executions.get(execution_id)
        if head is None or head.parent_thread_id != parent_thread_id:
            raise _SubagentRequestError(
                "The child execution is unavailable in this parent scope.",
                code="subagent_execution_unavailable",
            )
        return head

    async def _require_child_thread(self, head: ChildExecutionHead) -> Thread:
        thread = await self._store.threads.get(head.child_thread_id)
        if thread is None or thread.parent_thread_id != head.parent_thread_id:
            raise RunCoordinationError(
                "The retained child Thread is unavailable.",
                code="subagent_execution_unavailable",
            )
        return thread

    async def _read_checkpoint(self, head: ChildExecutionHead) -> StoredChildCheckpoint:
        _require_child_detail(head)
        reference = head.selected_checkpoint
        if reference is None:
            raise _SubagentRequestError(
                "The child execution has no selected checkpoint.",
                code="subagent_checkpoint_missing",
            )
        try:
            checkpoint = await self._store.read_child_checkpoint(head)
        except StoreConflictError:
            current = await self._store.child_executions.get(head.execution_id)
            if current is not None:
                _require_child_detail(current)
            raise
        if (
            checkpoint.execution_id != head.execution_id
            or checkpoint.child_thread_id != head.child_thread_id
            or checkpoint.child_run_id != head.child_run_id
            or checkpoint.segment_index != head.segment_index
            or checkpoint.run_composition != head.run_composition
        ):
            raise RunCoordinationError(
                "The selected child checkpoint is incompatible with its execution head.",
                code="subagent_checkpoint_incompatible",
            )
        return checkpoint

    async def _root_thread_id(self, thread: Thread) -> str:
        current = thread
        seen: set[str] = set()
        while current.parent_thread_id is not None:
            if current.thread_id in seen:
                raise RunCoordinationError(
                    "The Thread parent lineage contains a cycle.",
                    code="subagent_parent_scope_invalid",
                )
            seen.add(current.thread_id)
            parent = await self._store.threads.get(current.parent_thread_id)
            if parent is None:
                raise RunCoordinationError(
                    "The Thread parent lineage is incomplete.",
                    code="subagent_parent_scope_invalid",
                )
            current = parent
        return current.thread_id

    async def _execution_identity(
        self,
        head: ChildExecutionHead,
        *,
        first_by_child: dict[str, ChildExecutionHead] | None = None,
        compositions: dict[ObjectRef, ResolvedRunComposition] | None = None,
    ) -> _ChildIdentity:
        key = _identity_key(head)
        if (identity := self._execution_identities.get(key)) is not None:
            self._execution_identities.move_to_end(key)
            return identity
        first = (
            await self._store.child_executions.first_for_child(head.child_thread_id)
            if first_by_child is None
            else first_by_child.get(head.child_thread_id)
        )
        if first is None or first.parent_thread_id != head.parent_thread_id:
            raise RunCoordinationError(
                "The child execution lineage is incomplete.",
                code="subagent_execution_unavailable",
            )

        async def read(ref: ObjectRef) -> ResolvedRunComposition:
            if compositions is None:
                return await self._store.objects.read_model(ref, ResolvedRunComposition)
            if (composition := compositions.get(ref)) is None:
                composition = compositions[ref] = await self._store.objects.read_model(ref, ResolvedRunComposition)
            return composition

        initial = await read(first.run_composition)
        current = initial if head.run_composition == first.run_composition else await read(head.run_composition)
        if initial.thread_id != head.child_thread_id or current.thread_id != head.child_thread_id:
            raise RunCoordinationError(
                "The child composition belongs to another Thread.",
                code="subagent_execution_unavailable",
            )
        root = current.require_native_root()
        model = root.model
        model_name = await self._store.configurations.resource_name(current.generation_digest, "model", model.model_id)
        identity = _ChildIdentity(
            initial.root.roster_name,
            _definition_id(root),
            _execution_source(root),
            ChildExecutionModel(
                name=model_name or model.model_id,
                identity=model.base_model or model.route,
                thinking=summarize_thinking(model.route, model.settings),
            ),
        )
        self._execution_identities[key] = identity
        if len(self._execution_identities) > 256:
            self._execution_identities.popitem(last=False)
        return identity

    async def _execution_projection(
        self,
        head: ChildExecutionHead,
        *,
        root_thread_id: str | None = None,
        include_activity: bool = False,
        identity: _ChildIdentity | None = None,
    ) -> ChildExecutionView:
        if identity is None:
            identity = await self._execution_identity(head)
        activity = None
        display = None
        if include_activity:
            display = await self._execution_display(head)
            view = await self._execution_view(head, display=display)
            activity = _surface_activity(view.activity or SubagentActivitySnapshot(sequence=0), display)
        if root_thread_id is None:
            root_thread_id = await self._root_thread_id(await self._require_child_thread(head))
        async with self._lock:
            active = self._active.get(head.execution_id)
        locally_active = head.status == "running" and active is not None
        return ChildExecutionView(
            model=identity.model,
            execution_id=head.execution_id,
            root_thread_id=root_thread_id,
            parent_thread_id=head.parent_thread_id,
            child_thread_id=head.child_thread_id,
            child_run_id=head.child_run_id,
            segment_index=head.segment_index,
            composition_id=head.run_composition.logical_digest,
            subagent_name=identity.name,
            child_definition_id=identity.definition_id,
            persisted_status=head.status,
            local_status="active" if locally_active else "unavailable",
            resumed_from=head.resumed_from,
            failure=None if head.failure is None else _surface_failure(head.failure),
            resumable=head.resumable,
            detail_expired=head.detail_expired,
            activity=activity,
            mcp_apps=display.mcp_apps if display is not None else head.outcome.mcp_apps if head.outcome else (),
            available_actions=("wait", "steer", "cancel") if locally_active else (),
            created_at=head.created_at,
            updated_at=head.updated_at,
            completed_at=head.completed_at,
        )

    async def retains_mcp_app(self, reference: AppReference, *, parent_thread_id: str) -> bool:
        """Only retained live/selected child displays grant presentation access."""
        after = None
        while True:
            heads, _ = await self._store.child_executions.page_for_parent(parent_thread_id, after=after, limit=100)
            for head in heads:
                if head.child_thread_id == reference.thread_id:
                    apps = head.outcome.mcp_apps if head.outcome else (await self._execution_display(head)).mcp_apps
                    if reference in apps:
                        return True
            if len(heads) < 100:
                return False
            after = (heads[-1].created_at, heads[-1].execution_id)

    async def _execution_display(self, head: ChildExecutionHead) -> CompactChildDisplay:
        async with self._lock:
            active = self._active.get(head.execution_id)
            display = active.display if active is not None else None
        if display is not None:
            return display
        if head.selected_checkpoint is not None:
            try:
                return (await self._read_checkpoint(head)).display
            except _SubagentRequestError as exc:
                if exc.code != "subagent_detail_expired":
                    raise
                current = await self._store.child_executions.get(head.execution_id)
                if current is not None:
                    head = current
        if head.outcome is None:
            return CompactChildDisplay()
        answer = await child_outcome_answer(self._store.objects, head.outcome.display, head.execution_id)
        display = CompactChildDisplay(mcp_apps=head.outcome.mcp_apps)
        if head.failure is not None:
            display = _with_failure(display, head.failure)
        return _with_completion(display, initial=CompactChildDisplay(), output=answer)

    async def _execution_view(
        self, head: ChildExecutionHead, *, display: CompactChildDisplay | None = None
    ) -> SubagentExecutionView:
        identity = await self._execution_identity(head)
        if display is None:
            display = await self._execution_display(head)
        failure: JsonValue = None if head.failure is None else head.failure.model_dump(mode="json")
        if head.status == "running" and await self._active_segment(head) is None:
            # Keep the persisted observation, while telling native callers the
            # same ownership fact exposed by the App's child query projection.
            failure = {
                "code": "subagent_execution_unavailable",
                "message": "This saved execution has no active owner in this App and was not restarted. "
                "Its saved running status does not establish liveness. Inspect retained results and external "
                "effects before retrying work.",
            }
        return SubagentExecutionView(
            source=identity.source,
            execution_id=head.execution_id,
            subagent_name=identity.name,
            child_definition_id=identity.definition_id,
            status=head.status,
            resumed_from=head.resumed_from,
            failure=failure,
            resumable=head.resumable,
            thread_id=head.child_thread_id,
            child_run_id=head.child_run_id,
            segment_index=head.segment_index,
            input=None,
            activity=_activity_snapshot(display),
            output=(
                {
                    "detail_expired": True,
                    "root_thread_id": head.outcome.root_thread_id,
                    "parent_thread_id": head.parent_thread_id,
                    "saved_output": {
                        "producing_thread_id": head.child_thread_id,
                        "source_id": head.outcome.checkpoint_digest,
                        "location": {"kind": "child_text", "execution_id": head.execution_id, "activity": None},
                    }
                    if display.final_answer is not None
                    else None,
                }
                if head.outcome is not None
                else None
            ),
        )

    async def _wait_event(self, execution_id: str) -> Event:
        async with self._lock:
            active = self._active.get(execution_id)
            if active is not None:
                return active.done
            event = Event()
            event.set()
            return event

    async def _active_segment(self, head: ChildExecutionHead) -> _ActiveSegment | None:
        if head.status != "running":
            return None
        async with self._lock:
            return self._active.get(head.execution_id)

    def _require_started_locked(self) -> None:
        if not self._accepting or self._task_group is None:
            raise RunCoordinationError(
                "The subagent operator is not accepting work.",
                code="subagent_operator_unavailable",
            )

    def _signal_change_locked(self) -> None:
        self._changed.set()
        self._changed = Event()


class _DisplayCompactor:
    """Retain only bounded closed AG-UI activity."""

    def __init__(self, initial: CompactChildDisplay) -> None:
        self._activities = list(initial.activities)
        self._apps = {item.app_id: item for item in initial.mcp_apps}
        self._final_answer = initial.final_answer
        self._text: dict[tuple[str | None, str], str] = {}
        self._reasoning: dict[tuple[str | None, str], str] = {}
        self._tool_names: dict[tuple[str | None, str], str] = {}
        self._tool_arguments: dict[tuple[str | None, str], str] = {}
        self._tool_results: dict[tuple[str | None, str], str] = {}
        self._tool_parts: dict[tuple[str | None, str], tuple[dict[str, JsonValue], ...]] = {}
        self._tool_ended: set[tuple[str | None, str]] = set()

    def observe(self, events: Sequence[AguiEvent]) -> bool:
        dirty = False
        for event in events:
            metadata = ContentMetadata.from_native(event.metadata)
            extra = event.model_extra or {}
            fields = event.__dict__
            role = fields.get("role") or extra.get("role")
            if not metadata.display or role == "user":
                continue
            raw_scope = fields.get("subagent_run_id") or extra.get("subagent_run_id") or extra.get("subagentRunId")
            scope = raw_scope if isinstance(raw_scope, str) else None
            if isinstance(event, CustomEvent) and event.name == METADATA_KEY:
                value = event.value
                if isinstance(value, dict) and isinstance(value.get("event"), dict):
                    for item in value["event"].get("apps", []):
                        reference = AppReference.model_validate(item, strict=False)
                        self._apps[reference.app_id] = reference
                        dirty = True
                    while len(self._apps) > 128:
                        del self._apps[next(iter(self._apps))]
            elif isinstance(event, TextMessageStartEvent):
                self._text[(scope, event.message_id)] = ""
            elif isinstance(event, TextMessageContentEvent):
                message_key = (scope, event.message_id)
                self._text[message_key] = _append_bounded(self._text.get(message_key, ""), event.delta)
            elif isinstance(event, TextMessageEndEvent):
                text = self._text.pop((scope, event.message_id), "")
                if text:
                    self._append(CompactChildActivity(kind="text", text=text, subagent_run_id=scope))
                    dirty = True
            elif isinstance(event, ReasoningMessageStartEvent):
                self._reasoning[(scope, event.message_id)] = ""
            elif isinstance(event, ReasoningMessageContentEvent):
                message_key = (scope, event.message_id)
                self._reasoning[message_key] = _append_bounded(
                    self._reasoning.get(message_key, ""),
                    event.delta,
                )
            elif isinstance(event, ReasoningMessageEndEvent):
                text = self._reasoning.pop((scope, event.message_id), "")
                if text:
                    self._append(CompactChildActivity(kind="thinking", text=text, subagent_run_id=scope))
                    dirty = True
            elif isinstance(event, ToolCallStartEvent):
                self._tool_names[(scope, event.tool_call_id)] = event.tool_call_name
            elif isinstance(event, ToolCallArgsEvent):
                tool_key = (scope, event.tool_call_id)
                self._tool_arguments[tool_key] = _append_bounded(
                    self._tool_arguments.get(tool_key, ""),
                    event.delta,
                    limit=_MAX_TOOL_VALUE_TEXT,
                )
            elif isinstance(event, ToolCallResultEvent):
                tool_key = (scope, event.tool_call_id)
                if isinstance(event.content, str):
                    self._tool_results[tool_key] = event.content[:_MAX_TOOL_VALUE_TEXT]
                else:
                    parts = tuple(part.model_dump(mode="json", by_alias=True) for part in event.content)
                    if len(json.dumps(parts)) <= _MAX_TOOL_VALUE_TEXT:
                        self._tool_parts[tool_key] = parts
                    self._tool_results[tool_key] = ""
                if tool_key in self._tool_ended:
                    dirty |= self._finish_tool(tool_key)
            elif isinstance(event, ToolCallEndEvent):
                tool_key = (scope, event.tool_call_id)
                self._tool_ended.add(tool_key)
                if tool_key in self._tool_results:
                    dirty |= self._finish_tool(tool_key)
        return dirty

    def snapshot(self) -> CompactChildDisplay:
        return CompactChildDisplay(
            activities=tuple(self._activities[-_MAX_DISPLAY_ACTIVITIES:]),
            mcp_apps=tuple(self._apps.values()),
            final_answer=self._final_answer,
        )

    def _finish_tool(self, tool_call_id: tuple[str | None, str]) -> bool:
        name = self._tool_names.pop(tool_call_id, None)
        self._tool_ended.discard(tool_call_id)
        if name is None:
            return False
        self._append(
            CompactChildActivity(
                kind="tool",
                tool_name=name[:128],
                tool_call_id=tool_call_id[1] if tool_call_id[0] is None and 0 < len(tool_call_id[1]) <= 512 else None,
                arguments=_safe_json(self._tool_arguments.pop(tool_call_id, None)),
                result=_safe_json(self._tool_results.pop(tool_call_id, None)),
                content_parts=self._tool_parts.pop(tool_call_id, ()),
                subagent_run_id=tool_call_id[0],
            )
        )
        return True

    def _append(self, activity: CompactChildActivity) -> None:
        self._activities.append(activity)
        if len(self._activities) > _MAX_DISPLAY_ACTIVITIES:
            del self._activities[: len(self._activities) - _MAX_DISPLAY_ACTIVITIES]


def _require_child_detail(head: ChildExecutionHead) -> None:
    if head.detail_expired:
        raise _SubagentRequestError(
            "The child execution detail has expired. Inspect its saved outcome or delegate a new child.",
            code="subagent_detail_expired",
        )


def _require_edge(parent: ResolvedAgentNode, name: str) -> ResolvedSubagent:
    for edge in parent.children:
        if edge.name == name:
            return edge
    raise RunCoordinationError(
        "The selected child is absent from the parent composition.",
        code="subagent_plan_invalid",
    )


def _initial_child_configuration(composition: ResolvedRunComposition) -> ThreadConfiguration:
    root = composition.root
    match root.source_kind:
        case "agent":
            source = AgentResourceSource(id=root.source_id)
        case "markdown":
            source = MarkdownSubagentSource(id=root.source_id)
        case "dynamic":
            source = DynamicAgentSource(id=root.source_id)
        case _:
            raise ValueError("Invalid child Agent source")
    return ThreadConfiguration(
        version=1,
        project_id=composition.project_id,
        local_roots=composition.project_roots,
        agent_source=source,
        environment_profile_id=composition.environment_profile.profile_id,
        environment_bindings=tuple(item.selection for item in composition.environment_bindings),
        default_environment=composition.default_environment,
        browser_bindings=composition.browser_bindings,
        harness_plugin_ids=tuple(item.plugin_id for item in root.harness_plugins),
        environment_run_extension_ids=tuple(item.extension_id for item in composition.environment_run_extensions),
        mcp_server_ids=tuple(item.server_id for item in root.mcp_servers if item.generic_selected),
    )


def _selection(thread_id: str, configuration: ThreadConfiguration) -> ThreadCompositionSelection:
    source = configuration.agent_source
    assert source.kind not in ("memory", "computer")
    return ThreadCompositionSelection(
        thread_id=thread_id,
        version=configuration.version,
        project_id=configuration.project_id,
        local_roots=configuration.local_roots,
        agent_source_kind=source.kind,
        agent_source_id=source.id,
        default_model_id=configuration.default_model_id,
        environment_profile_id=configuration.environment_profile_id,
        environment_bindings=configuration.environment_bindings,
        default_environment=configuration.default_environment,
        browser_bindings=configuration.browser_bindings,
        harness_plugin_ids=configuration.harness_plugin_ids,
        environment_run_extension_ids=configuration.environment_run_extension_ids,
        mcp_server_ids=configuration.mcp_server_ids,
    )


def _execution_source(node: ResolvedAgentNode) -> Literal["declared", "host"]:
    return "host" if node.source_kind == "dynamic" else "declared"


def _definition_id(node: ResolvedAgentNode) -> str:
    return f"a13n-harness-ui:{node.source_kind}:{node.source_id}"


def _public_id(kind: str) -> str:
    return f"{kind}-{uuid4().hex[:20]}"


def _async_view(
    head: ChildExecutionHead,
    *,
    subagent_name: str,
    child_definition_id: str,
    source: Literal["declared", "host"] = "declared",
) -> AsyncExecutionView:
    return AsyncExecutionView(
        source=source,
        execution_id=head.execution_id,
        subagent_name=subagent_name,
        child_definition_id=child_definition_id,
        status=head.status,
        resumed_from=head.resumed_from,
        failure=None if head.failure is None else head.failure.model_dump(mode="json"),
        resumable=head.resumable,
        thread_id=head.child_thread_id,
        child_run_id=head.child_run_id,
        segment_index=head.segment_index,
    )


def _deny_deferred(requests: DeferredToolRequests) -> DeferredToolResume:
    calls: dict[str, Any] = {
        request.tool_call_id: ToolFailed("Deferred interaction is unavailable to an asynchronous child execution.")
        for request in (entry.target_call for entry in requests.calls)
    }
    approvals: dict[str, bool | DeferredToolApprovalResult] = {
        request.tool_call_id: ToolDenied("Approval is unavailable to an asynchronous child execution.")
        for request in (entry.target_call for entry in requests.approvals)
    }
    return DeferredToolResume(
        requests=requests,
        results=DeferredToolResults(calls=calls, approvals=approvals),
    )


def _last_reply(display: CompactChildDisplay) -> CompactChildActivity | None:
    return next(
        (item for item in reversed(display.activities) if item.kind == "text" and item.subagent_run_id is None), None
    )


def _with_completion(
    display: CompactChildDisplay, *, initial: CompactChildDisplay, output: object
) -> CompactChildDisplay:
    activities = list(display.activities)
    final_answer = display.final_answer
    if isinstance(output, str) and output:
        final_answer = output
        text = _append_bounded("", output)
        last_reply = _last_reply(display)
        # The compactor retains prior activity objects; a previous segment's
        # final text is not evidence that this segment streamed an answer.
        if last_reply is None or last_reply is _last_reply(initial) or last_reply.text != text:
            activities.append(CompactChildActivity(kind="text", text=text))
    activities.append(CompactChildActivity(kind="completion"))
    return display.model_copy(
        update={"activities": tuple(activities[-_MAX_DISPLAY_ACTIVITIES:]), "final_answer": final_answer}
    )


def _with_failure(display: CompactChildDisplay, failure: SafeFailure) -> CompactChildDisplay:
    # Keep the original SafeFailure for settlement; only the compact display
    # uses the existing explicitly marked failure preview.
    activities = [*display.activities, CompactChildActivity(kind="failure", text=_surface_failure(failure).message)]
    return display.model_copy(update={"activities": tuple(activities[-_MAX_DISPLAY_ACTIVITIES:])})


def _activity_snapshot(display: CompactChildDisplay) -> SubagentActivitySnapshot | None:
    if not display.activities:
        return None
    previews = [activity.text for activity in display.activities if activity.kind in {"text", "thinking", "failure"}]
    output_preview = "\n\n".join(text for text in previews if text)[-_MAX_ACTIVITY_TEXT:]
    tools = [activity for activity in display.activities if activity.kind == "tool"][-20:]
    tool_calls = tuple(
        SubagentToolCallSnapshot(
            tool_call_id=f"tool-{index + 1}",
            tool_name=activity.tool_name or "unknown",
            status="success",
            arguments=activity.arguments,
            result=activity.result,
        )
        for index, activity in enumerate(tools)
    )
    return SubagentActivitySnapshot(
        sequence=len(display.activities),
        output_preview=output_preview,
        output_truncated=sum(len(text or "") for text in previews) > len(output_preview),
        recent_tool_calls=tool_calls,
        dropped_tool_calls=max(
            0,
            len([item for item in display.activities if item.kind == "tool"]) - len(tools),
        ),
    )


def _append_bounded(current: str, delta: str, *, limit: int = _MAX_ACTIVITY_TEXT) -> str:
    value = current + delta
    return value if len(value) <= limit else value[-limit:]


def _safe_json(value: str | None) -> JsonValue | None:
    if value is None:
        return None
    try:
        parsed = json.loads(value)
    except ValueError:
        parsed = _redact_text(value)
    try:
        validated = _JSON_ADAPTER.validate_python(parsed)
    except ValueError:
        return _redact_text(str(parsed))[:_MAX_TOOL_VALUE_TEXT]
    return _redact_json(validated)


def _redact_json(value: JsonValue) -> JsonValue:
    if isinstance(value, dict):
        return {key: "[REDACTED]" if _is_sensitive_key(key) else _redact_json(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_redact_json(item) for item in value]
    if isinstance(value, str):
        return _redact_text(value)
    return value


def _is_sensitive_key(key: str) -> bool:
    normalized = key.lower().replace("-", "_")
    return normalized in _SENSITIVE_FIELD_NAMES or normalized.endswith("_token") or normalized.endswith("_secret")


def _redact_text(value: str) -> str:
    without_bearer = _BEARER_VALUE.sub("Bearer [REDACTED]", value)
    return _SENSITIVE_ASSIGNMENT.sub(
        lambda match: f'{match.group(1)}{match.group(2)}"[REDACTED]"',
        without_bearer,
    )


def _child_run_error(
    head: ChildExecutionHead,
    run_id: str,
    failure: SafeFailure,
) -> RunErrorEvent:
    now = datetime.now(UTC)
    return RunErrorEvent(
        timestamp=int(now.timestamp() * 1000),
        raw_event={
            "thread_id": head.child_thread_id,
            "run_id": run_id,
            "status": "failed",
            "failure": failure.model_dump(mode="json"),
        },
        message=failure.message,
        code=failure.code,
    )


def _encode_child_cursor(value: _ChildCursor) -> str:
    return base64.urlsafe_b64encode(value.model_dump_json().encode("utf-8")).decode("ascii").rstrip("=")


def _decode_child_cursor(value: str) -> _ChildCursor:
    if not value or len(value) > 4096:
        raise RunCoordinationError("Child cursor is invalid.", code="child_cursor_invalid")
    padded = value + "=" * (-len(value) % 4)
    payload = base64.b64decode(padded, altchars=b"-_", validate=True)
    return _ChildCursor.model_validate_json(payload, strict=True)


def _surface_activity(value: SubagentActivitySnapshot, display: CompactChildDisplay) -> ChildActivityView:
    tools = [item for item in display.activities if item.kind == "tool"][-20:]
    return ChildActivityView(
        sequence=value.sequence,
        output_preview=value.output_preview,
        output_truncated=value.output_truncated,
        active_tool_calls=tuple(_surface_tool_call(item) for item in value.active_tool_calls),
        recent_tool_calls=tuple(
            _surface_tool_call(item).model_copy(
                update={
                    "content_parts": activity.content_parts,
                    "subagent_run_id": activity.subagent_run_id,
                }
            )
            for item, activity in zip(value.recent_tool_calls, tools, strict=True)
        ),
        dropped_tool_calls=value.dropped_tool_calls,
    )


def _surface_tool_call(value: SubagentToolCallSnapshot) -> ChildToolCallView:
    return ChildToolCallView(
        tool_call_id=value.tool_call_id,
        tool_name=value.tool_name,
        status=value.status,
        arguments=value.arguments,
        result=value.result,
    )


def _surface_failure(value: SafeFailure) -> FailureView:
    message = value.message
    if len(message) > _MAX_FAILURE_MESSAGE:
        message = message[: _MAX_FAILURE_MESSAGE - 23] + "\n...[message truncated]"
    return FailureView(
        code=value.code[:_MAX_FAILURE_CODE],
        message=message,
        details=_bounded_failure_details(value.details),
        retry_hint=value.retry_hint,
    )


def _bounded_failure_details(value: object) -> dict[str, JsonValue] | None:
    try:
        details = _JSON_ADAPTER.validate_python(value)
        if not isinstance(details, dict):
            return None
        encoded = json.dumps(details, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    except (TypeError, ValueError, ValidationError):
        return None
    return details if len(encoded) <= _MAX_FAILURE_DETAILS_BYTES else None


def _wait_timeout(value: float | None) -> float:
    if value is None:
        return _DEFAULT_WAIT_SECONDS
    if not math.isfinite(value) or value < 0:
        raise _SubagentRequestError(
            "Child wait timeout must be a finite non-negative number.",
            code="child_wait_invalid",
        )
    return min(value, _MAX_WAIT_SECONDS)


def _safe_failure(exc: BaseException, *, fallback_code: str) -> SafeFailure:
    code = exc.code if isinstance(exc, HarnessUiError) else fallback_code
    message = _redact_text(str(exc).strip()) or "The asynchronous child execution failed."
    return SafeFailure(code=code[:128], message=message[:4096])


def _parent_input(value: RunInputValue) -> RunInputValue:
    return tuple(
        item
        if (item.metadata.model_extra or {}).get("a13n.steering-source")
        else ContentItem(
            item.value,
            HarnessContentMetadata.model_validate(
                {**item.metadata.model_dump(), "a13n.steering-source": "parent_agent"}
            ),
        )
        for item in content_items(value)
    )


__all__ = ["HarnessUiSubagentOperator", "ParentRunScope"]
