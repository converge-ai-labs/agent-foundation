"""Executable Agents and the canonical Harness run stream."""

from __future__ import annotations

import asyncio
import re
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable, Mapping, Sequence
from contextlib import aclosing
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import UTC, datetime
from traceback import walk_tb
from typing import TYPE_CHECKING, Any, cast
from uuid import uuid4

from a13n_logging import get_logger
from anyio import CancelScope
from opentelemetry.trace import StatusCode
from pydantic import JsonValue, TypeAdapter, ValidationError
from pydantic_ai import ToolFailed
from pydantic_ai.agent import AgentRunEvents
from pydantic_ai.agent.spec import AgentSpec
from pydantic_ai.exceptions import (
    AgentRunError,
    ModelAPIError,
    ModelAuthenticationError,
    ModelConnectionError,
    ModelContextWindowExceededError,
    ModelFeatureUnsupportedError,
    ModelHTTPError,
    ModelNotFoundError,
    ModelQuotaExceededError,
    ModelRequestRejectedError,
    ModelRequestTimeout,
    ModelRetry,
    ModelSchemaTooComplexError,
    OutputRetriesExceeded,
    OutputTokenLimitExceeded,
    RunCancelled,
    ToolRetriesExceeded,
    ToolRetryError,
    UnexpectedModelBehavior,
    UsageLimitExceeded,
    UserError,
)
from pydantic_ai.messages import (
    AgentStreamEvent,
    EnqueuedMessagesEvent,
    FunctionToolResultEvent,
    ModelMessage,
    ModelRequest,
    ModelResponse,
    OutputToolResultEvent,
    SystemPromptPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models import ModelResolutionContext
from pydantic_ai.run import AgentRunResult, AgentRunResultEvent
from pydantic_ai.tools import DeferredToolRequests
from pydantic_ai.usage import RunUsage, UsageLimits

from a13n_harness._capability_contract import _validate_capability_source
from a13n_harness._context_recovery import CONTEXT_RECOVERY_STATE_ID, ContextRecoveryState, record_outcome
from a13n_harness._output_contract import _business_output_contains_deferred_value
from a13n_harness.capabilities.context import HANDOFF_CAPABILITY_ID
from a13n_harness.capabilities.producer import ProducerCaptureCapability
from a13n_harness.capabilities.steering import (
    SteeringBridge,
    steering_input_ids,
)
from a13n_harness.compaction import COMPACTION_CAPABILITY_ID, CompactionResult, _CompactionState, _prepare_compaction
from a13n_harness.content import (
    content_items,
    merge_request_history,
    native_content,
    replace_request_parts,
    request_parts,
)
from a13n_harness.context import (
    AgentContext,
    RunBindings,
    _CapabilityProvenance,
)
from a13n_harness.environment._session_notifications import envd_session_notifications
from a13n_harness.environment.models import EnvironmentError
from a13n_harness.environment.mounts import EnvironmentChange
from a13n_harness.environment.providers import BoundEnvironment
from a13n_harness.environment.sources import EnvironmentEntry, normalize_environment_inputs
from a13n_harness.errors import (
    HarnessError,
    PluginError,
    RetryHint,
    RunCleanupError,
    RunError,
    StateError,
)
from a13n_harness.events import (
    AgentStreamEventProtocol,
    EnvironmentChangedPayload,
    HarnessEvent,
    HarnessEventEmitter,
    HarnessExtensionEvent,
    HarnessRunResultEvent,
    HarnessStreamEvent,
    ModelRetryScheduledPayload,
    RunStartedPayload,
    _ChildEventForwarder,
    _RunEventEmitter,
    enqueued_input_events,
)
from a13n_harness.fork import _PREFIX_CAPTURE_ID, ForkedAgent, PostRunSession, _PrefixCapture
from a13n_harness.input import (
    RunInputFactory,
    RunInputValue,
    RunPreparationContext,
    SemanticRunInput,
    normalize_input,
)
from a13n_harness.observation import (
    _LogicalRunObservation,
    observe_operation,
    observe_output,
    observe_phase,
    record_span_metadata,
)
from a13n_harness.plugins import (
    AbstractHarnessPlugin,
    BoundPluginContext,
    PluginRunExchange,
    PluginRunNext,
    bind_run_plugins,
)
from a13n_harness.recovery import (
    InterruptedResponseTracker,
    ToolRecoveryMode,
    ToolRecoveryPlan,
    is_recoverable_model_failure,
    normalize_interrupted_history,
    prepare_tool_recovery,
)
from a13n_harness.result import HarnessRunResult, SafeFailure, _MessageSnapshot
from a13n_harness.spec import AgentSpec as HarnessAgentSpec
from a13n_harness.spec import _default_usage_limits
from a13n_harness.state import AgentContextState, HarnessState, encode_messages
from a13n_harness.storage import RunStorage
from a13n_harness.tools.client_output import ClientOutputRequested, client_output_identities
from a13n_harness.tools.deferred import (
    DeferredInputState,
    DeferredToolCall,
    DeferredToolResume,
    preflight_deferred_resume,
)
from a13n_harness.tools.deferred import (
    DeferredToolRequests as HarnessDeferredToolRequests,
)
from a13n_harness.usage import RunUsageLedger, RunUsageSummary, UsageRecord, UsageSnapshot

if TYPE_CHECKING:
    from a13n_harness.execution import ExecutableAgent


_EXTENSION_EVENT_ADAPTER = TypeAdapter(HarnessExtensionEvent)
_IMMEDIATE_STEERING_WAIT_SECONDS = 5.0
_FAILURE_IDENTIFIER = re.compile(r"[A-Za-z0-9_.:/-]{1,64}")


def _failure_identifier(value: object) -> str | None:
    return value if isinstance(value, str) and _FAILURE_IDENTIFIER.fullmatch(value) else None


def _tool_retry_cause(error: BaseException) -> ToolRetryError | None:
    cause = error.__cause__
    if isinstance(error, UnexpectedModelBehavior) and not isinstance(error, ModelAPIError):
        if isinstance(cause, ToolRetryError):
            return cause
    return None


def _report_model_failure(
    error: BaseException, *, thread_id: str, run_id: str, retrying: bool = False
) -> dict[str, JsonValue]:
    """Keep actionable structure without logging provider bodies or exception payloads."""
    details: dict[str, JsonValue] = {"exception_type": type(error).__name__}
    if isinstance(error, ModelHTTPError) and isinstance(error.status_code, int):
        details["status_code"] = error.status_code
    if isinstance(error, ModelAPIError):
        if isinstance(error.in_stream, bool):
            details["in_stream"] = error.in_stream
        if (error_type := _failure_identifier(error.provider_error_type)) is not None:
            details["provider_error_type"] = error_type
        if (code := _failure_identifier(error.provider_error_code)) is not None:
            details["provider_error_code"] = code
    if isinstance(error, ModelConnectionError) and error.phase in ("pool", "connect", "write", "read"):
        details["transport_phase"] = error.phase
    if isinstance(error, ModelRequestTimeout) and error.setting in ("request_timeout", "first_event_timeout"):
        details["timeout_setting"] = error.setting
    if isinstance(error, ModelFeatureUnsupportedError) and (feature := _failure_identifier(error.feature)) is not None:
        details["feature"] = feature
    tool_name = None
    if isinstance(error, ToolRetriesExceeded | OutputRetriesExceeded):
        # An unknown tool name is model-authored text, not a registered identifier.
        if error.last_cause != "unknown_tool":
            tool_name = _failure_identifier(error.tool_name)
    elif (cause := _tool_retry_cause(error)) is not None and isinstance(cause.tool_retry, ToolReturnPart):
        tool_name = _failure_identifier(cause.tool_retry.tool_name)
    if tool_name is not None:
        details["tool_name"] = tool_name

    locations: list[str] = []
    current: BaseException | None = error
    seen: set[int] = set()
    while current is not None and id(current) not in seen and len(seen) < 8:
        seen.add(id(current))
        locations.append(type(current).__name__)
        for frame, line in list(walk_tb(current.__traceback__))[-32:]:
            locations.append(f"  {frame.f_code.co_filename}:{line} in {frame.f_code.co_name}")
        current = current.__cause__ or (None if current.__suppress_context__ else current.__context__)
    logger = get_logger(__name__)
    log = logger.debug if retrying else logger.warning
    log(
        "Model execution interrupted: thread_id=%s run_id=%s details=%s\n%s",
        thread_id,
        run_id,
        details,
        "\n".join(locations),
    )
    return details


def _terminal_agent_failure(
    error: BaseException, details: Mapping[str, JsonValue], *, model_failure: bool
) -> tuple[str, RetryHint]:
    if isinstance(error, ModelAuthenticationError):
        return "The model provider rejected authentication or authorization.", "dependency_change"
    if isinstance(error, ModelNotFoundError):
        return "The model provider could not find the configured model or endpoint.", "dependency_change"
    if isinstance(error, ModelQuotaExceededError):
        return "The model provider quota or billing limit was exceeded.", "dependency_change"
    if isinstance(error, ModelFeatureUnsupportedError):
        return "The selected model does not support a requested feature.", "dependency_change"
    if isinstance(error, ModelSchemaTooComplexError):
        return "The model provider rejected the request schema as too complex.", "none"
    if isinstance(error, ModelContextWindowExceededError):
        return "The request exceeded the model's context window.", "none"
    if isinstance(error, ModelRequestRejectedError):
        return (
            "The model provider rejected the request. This can happen with unsupported settings or provider "
            "incompatibilities. You can continue the conversation in a new Run after adjusting model settings "
            "or switching models.",
            "none",
        )
    if isinstance(error, OutputRetriesExceeded):
        return "Output validation reached its retry limit. The Run stopped.", "none"
    cause = _tool_retry_cause(error)
    if isinstance(error, ToolRetriesExceeded) or (cause is not None and isinstance(cause.tool_retry, ToolReturnPart)):
        tool_name = details.get("tool_name")
        tool = f"Tool '{tool_name}'" if isinstance(tool_name, str) else "A tool"
        return f"{tool} reached its validation retry limit. The Run stopped.", "none"
    if cause is not None or (
        not model_failure
        and isinstance(error, UnexpectedModelBehavior)
        and not isinstance(error, ModelAPIError)
        and isinstance(error.__cause__, (ValidationError, ModelRetry))
    ):
        return "Tool or output validation reached its retry limit. The Run stopped.", "none"
    return "Agent execution failed.", "dependency_change"


@dataclass(slots=True)
class _EnvironmentChangeDrain:
    requested: asyncio.Event = field(default_factory=asyncio.Event)
    drained: asyncio.Event = field(default_factory=asyncio.Event)
    terminal_sequence: int | None = None


def _consume_finished_task(task: asyncio.Task[Any]) -> None:
    if not task.cancelled():
        task.exception()


async def _stop_environment_event_task(task: asyncio.Task[None]) -> None:
    if not task.done():
        task.cancel()
    try:
        done, pending = await asyncio.wait((task,), timeout=5.0)
    except BaseException:
        if not task.done():
            task.add_done_callback(_consume_finished_task)
        raise
    if pending:
        task.add_done_callback(_consume_finished_task)
        raise RunError(
            "Environment change event adapter did not stop before cleanup deadline.",
            code="event_adapter_cleanup_timeout",
        )
    if task in done and not task.cancelled():
        task.result()


async def _emit_environment_change_events(
    context: AgentContext,
    drain: _EnvironmentChangeDrain,
) -> None:
    """Adapt the run-local Environment journal through the logical terminal fence."""
    environment = context.environment
    cursor = 0
    while True:
        terminal_sequence = drain.terminal_sequence
        if terminal_sequence is not None and cursor >= terminal_sequence:
            drain.drained.set()
            return

        read_task = asyncio.create_task(environment._read_changes(after_sequence=cursor, wait=True))
        terminal_task = asyncio.create_task(drain.requested.wait())
        try:
            done, _ = await asyncio.wait({read_task, terminal_task}, return_when=asyncio.FIRST_COMPLETED)
            if terminal_task in done:
                if not read_task.done():
                    read_task.cancel()
                    await asyncio.gather(read_task, return_exceptions=True)
                changes = await environment._read_changes(after_sequence=cursor, wait=False)
            else:
                changes = read_task.result()
        except EnvironmentError as exc:
            if exc.code == "environment_closed":
                terminal_sequence = drain.terminal_sequence
                if terminal_sequence is not None and cursor >= terminal_sequence:
                    drain.drained.set()
                return
            raise
        finally:
            for task in (read_task, terminal_task):
                if not task.done():
                    task.cancel()
            await asyncio.gather(read_task, terminal_task, return_exceptions=True)

        for change in changes:
            try:
                await context.events.emit(_environment_change_event(change))
            except RunError as exc:
                if exc.code in {"event_emitter_closed", "event_consumer_stopped"}:
                    return
                raise
            cursor = change.sequence


def _environment_change_event(change: EnvironmentChange) -> HarnessExtensionEvent:
    payload = EnvironmentChangedPayload(
        sequence=change.sequence,
        kind=change.kind,
        status=change.status,
        name=change.name,
        previous_default=change.previous_default,
        current_default=change.current_default,
    )
    return HarnessExtensionEvent(kind="context", payload=payload.model_dump(mode="json"))


def _normalize_toolset_instructions(agent: AgentSpec) -> bool:
    if isinstance(agent, HarnessAgentSpec):
        return agent.toolset_instructions
    return True


def _usage_limits_from_spec(agent: AgentSpec) -> UsageLimits:
    if isinstance(agent, HarnessAgentSpec):
        return deepcopy(agent.usage_limits)
    return _default_usage_limits()


def _usage_limit_details(limits: UsageLimits) -> dict[str, JsonValue]:
    configured: dict[str, JsonValue] = {
        "request_limit": limits.request_limit,
        "tool_calls_limit": limits.tool_calls_limit,
        "input_tokens_limit": limits.input_tokens_limit,
        "output_tokens_limit": limits.output_tokens_limit,
        "total_tokens_limit": limits.total_tokens_limit,
        "per_request_input_tokens_limit": limits.per_request_input_tokens_limit,
        "cost_limit": str(limits.cost_limit) if limits.cost_limit is not None else None,
    }
    return {"configured_limits": {name: value for name, value in configured.items() if value is not None}}


def _reconcile_system_prompt(
    messages: Sequence[ModelMessage],
    system_prompt: Sequence[str],
) -> tuple[ModelMessage, ...]:
    if not messages or (isinstance(messages[-1], ModelResponse) and messages[-1].state == "suspended"):
        return tuple(messages)

    reconciled = list(messages)
    for index, message in enumerate(reconciled):
        if not isinstance(message, ModelRequest):
            continue
        parts = request_parts(message)
        # Native construction places definition-owned static prompts at the front.
        # Later prompts belong to conversation history, including capability nudges.
        prefix_end = 0
        for part, _ in parts:
            if (
                not isinstance(part, SystemPromptPart)
                or part.dynamic_ref is not None
                or part.scope != "conversation"
                or part.metadata is not None
            ):
                break
            prefix_end += 1
        parts = [*[(SystemPromptPart(content=block), None) for block in system_prompt], *parts[prefix_end:]]
        if tuple(part for part, _ in parts) != tuple(message.parts):
            reconciled[index] = replace_request_parts(message, parts)
        break
    return tuple(reconciled)


def _retains_attempt_tail(messages: Sequence[ModelMessage], attempt_history: Sequence[ModelMessage]) -> bool:
    """An unchanged tail at the original boundary belongs to the imported history, even after native binding."""
    return bool(messages) and len(messages) == len(attempt_history) and messages[-1] == attempt_history[-1]


class HarnessRunStream[OutputT](AsyncIterator[HarnessStreamEvent[OutputT]]):
    """Own one logical Run: preparation, plugin streaming, native attempts, and teardown."""

    def __init__(
        self,
        *,
        executable: ExecutableAgent[OutputT],
        input: RunInputValue | None = None,
        input_factory: RunInputFactory | None = None,
        environment: EnvironmentEntry | None = None,
        environments: Mapping[str, EnvironmentEntry] | None = None,
        default_environment: str | None = None,
        bindings: RunBindings | None = None,
        previous_state: HarnessState | None = None,
        compaction_result: CompactionResult | None = None,
        resume_usage: bool = False,
        tool_recovery: ToolRecoveryMode = "declared",
        deferred_resume: DeferredToolResume | None = None,
        usage: RunUsage | None = None,
        usage_limits: UsageLimits | None = None,
    ) -> None:
        if tool_recovery not in {"declared", "never", "always"}:
            raise ValueError("tool_recovery must be 'declared', 'never', or 'always'")
        if input is not None and input_factory is not None:
            raise RunError("input and input_factory are mutually exclusive.", code="input_source_conflict")
        if bindings is not None and not isinstance(bindings, RunBindings):
            raise RunError("bindings must be a RunBindings value.", code="run_bindings_invalid")
        bindings = bindings if bindings is not None else RunBindings.embedded()
        environment_binding = normalize_environment_inputs(
            environment=environment,
            environments=environments,
            default_environment=default_environment,
            advanced_binding=bindings.environment,
        )
        run_reserved_capability_ids = _validate_capability_source(bindings.capabilities, source="run")
        if deferred_resume is not None:
            deferred_resume = preflight_deferred_resume(deferred_resume, previous_state=previous_state)
        usage_limits = deepcopy(usage_limits) if usage_limits is not None else executable.definition_usage_limits()
        self._executable = executable
        self._result_output_adapter = executable._output_adapter
        self._input = input
        self._input_factory = input_factory
        self._bindings = bindings
        self._environment_runtime = environment_binding
        self._previous_state = previous_state._detached_copy() if previous_state is not None else HarnessState.new()
        self.thread_id = self._previous_state.thread_id
        self._usage_snapshot = UsageSnapshot.from_state(self._previous_state) if resume_usage else None
        if resume_usage and self._usage_snapshot is None:
            raise StateError("Accounting resume requires usage state.", code="usage_state_missing")
        self.run_id = f"run-{uuid4().hex}"
        raw_history = self._previous_state.message_history_json
        eager_history = (
            self._previous_state.message_history
            if not isinstance(raw_history, bytes) or len(raw_history) <= 32768
            else None
        )
        self._initial_history: tuple[ModelMessage, ...] = eager_history or ()
        self._initial_history_loaded = eager_history is not None
        self._compaction_result = compaction_result
        self._tool_recovery_mode: ToolRecoveryMode = tool_recovery
        self._accepted_deferred_resume = deferred_resume
        self._deferred_input = DeferredInputState(deferred_resume)
        self._deferred_resume = (
            deferred_resume if deferred_resume is not None and not deferred_resume.recovery else None
        )
        self._run_reserved_capability_ids = run_reserved_capability_ids
        self._usage = usage if usage is not None else RunUsage()
        self._usage_limits = usage_limits

        # Environment and plugin scopes belong to the logical Run, not a native attempt.
        self._environment_ready: asyncio.Future[BoundEnvironment] | None = None
        self._environment_close_requested = asyncio.Event()
        self._environment_lifecycle_task: asyncio.Task[None] | None = None
        self._environment_ready_delivered = False
        self._context: AgentContext | None = None
        self._envd_session_replacements: list[str] = []
        self._run_plugins: tuple[AbstractHarnessPlugin, ...] = ()
        self._post_run: PostRunSession | None = None
        self._prefix_capture = (
            _PrefixCapture()
            if any(type(plugin).post_run is not AbstractHarnessPlugin.post_run for plugin in executable._plugins)
            else None
        )
        self._exchange: PluginRunExchange | None = None
        self._run_attachments_closed = False
        self._attachments_retained = False

        # Native attempts update the complete live history while sharing usage and cancellation.
        self._attempt_events: AgentRunEvents[OutputT | DeferredToolRequests] | None = None
        self._latest_messages: tuple[ModelMessage, ...] = self._initial_history
        self._new_message_index = len(self._latest_messages)
        self._cancel_event = asyncio.Event()
        self._preempt_requested = False

        self._emitter = _RunEventEmitter(self.thread_id, self.run_id, observer=self._bindings.producer_observer)
        self._environment_change_drain = _EnvironmentChangeDrain()
        self._environment_event_task: asyncio.Task[None] | None = None
        self._execution_task: asyncio.Task[HarnessRunResult[OutputT]] | None = None
        self._event_next_task: asyncio.Task[HarnessExtensionEvent | HarnessEvent] | None = None
        self._logical_events_started = False
        self._started_event_delivered = False
        self._source_sequence = 0
        self._public_sequence = 0
        self._last_public_child_sequence_by_run: dict[str, int] = {}

        # Validation, shutdown checkpointing, and successful delivery are distinct boundaries.
        self._validated_outcome: HarnessRunResult[OutputT] | None = None
        self._pending_result: HarnessRunResult[OutputT] | None = None
        self._terminal_close_task: asyncio.Task[None] | None = None
        self._delivered_result: HarnessRunResult[OutputT] | None = None
        self._shutdown_state: HarnessState | None = None
        self._shutdown_state_error: BaseException | None = None
        self._source_cleanup_failures: list[BaseException] = []
        self._diagnostic_error: BaseException | None = None

        self._entered = False
        self._consumer_claimed = False
        self._reading_next = False
        self._closed = False
        self._steering_stopped = asyncio.Event()
        self._observation: _LogicalRunObservation | None = None

    @property
    def context(self) -> AgentContext:
        """Return the fresh run context after stream entry."""
        if self._context is None:
            raise RunError("The stream is not entered.", code="run_not_active")
        return self._context

    @property
    def pending_deferred_input(self) -> DeferredToolResume | None:
        """Detached accepted facts not yet incorporated by this Run.

        Read alongside the current canonical checkpoint, never an older snapshot.
        Consumption is reconciled before history transformations and stays retired.
        The value remains available after stream shutdown for terminal publication.
        """
        pending = self._deferred_input.pending
        return (
            None
            if pending is None
            else DeferredToolResume(pending.requests, pending.results, recovery=pending.recovery)
        )

    @property
    def result(self) -> HarnessRunResult[OutputT] | None:
        """Return the terminal result only after its result event was delivered."""
        return self._delivered_result

    @property
    def post_run(self) -> PostRunSession | None:
        """Return the post-run session after terminal delivery and resource cleanup."""
        return self._post_run

    @property
    def outcome(self) -> HarnessRunResult[OutputT] | None:
        """Return the last validated candidate after shutdown, not a success receipt.

        Unlike result, this is also available when cleanup or consumer cancellation
        prevents terminal delivery. Hosts must preserve state and deferred requests
        together while keeping the original execution/cleanup failure authoritative.
        """
        return self._validated_outcome if self._closed else None

    @property
    def diagnostic_error(self) -> BaseException | None:
        """Return the terminal exception for private Host diagnostics, never serialization."""
        return self._diagnostic_error

    @property
    def usage(self) -> RunUsageSummary:
        """Return a detached run-local usage summary."""
        return self.context.usage_attribution.summary(tool_calls=self._usage.tool_calls)

    @property
    def usage_records(self) -> tuple[UsageRecord, ...]:
        return self.context.usage_records

    def _bind_parent_event_forwarder(self, parent: HarnessEventEmitter) -> _ChildEventForwarder:
        """Bind this exact stream as a validated child of one active parent emitter."""
        if not isinstance(parent, _RunEventEmitter):
            raise RunError("Inline child parent emitter is invalid.", code="child_event_invalid")
        return parent.bind_child(self._emitter)

    async def __aenter__(self) -> HarnessRunStream[OutputT]:
        with envd_session_notifications(self._notify_session_replaced):
            return await self._prepare()

    async def _notify_session_replaced(self, session_id: str) -> None:
        if self._steering_stopped.is_set():
            return
        if self._context is not None and self._context._steering.active:
            await self._context._steering.notify_session_replaced(session_id)
        else:
            # Startup precedes native binding. Only this Run's first active
            # attempt receives these hints; they are never checkpointed.
            self._envd_session_replacements.append(session_id)

    async def _prepare(self) -> HarnessRunStream[OutputT]:
        if self._entered:
            raise RunError("HarnessRunStream cannot be entered more than once.", code="run_stream_reused")
        self._entered = True
        self._observation = self._executable._observation.start_run(
            thread_id=self.thread_id,
            run_id=self.run_id,
            instance=self._bindings.instance,
            observation_context=self._bindings.observation,
        )
        activation = (
            self._observation.activate() if self._observation is not None else _LogicalRunObservation.suppress()
        )
        try:
            with observe_phase("prepare") as phase:
                record_span_metadata(
                    phase,
                    {
                        "prepare.input_factory": self._input_factory is not None,
                        "prepare.deferred_resume": self._deferred_resume is not None,
                        "prepare.plugin_count": len(self._executable._plugins),
                    },
                )
                phase.set_attribute("a13n.phase.step", "environment")
                self._environment_ready = asyncio.get_running_loop().create_future()
                # This task outlives preparation and also owns Environment teardown.
                # Keep its ambient parent at Run scope, not an already-ended prepare span.
                environment_activation = (
                    self._observation.activate() if self._observation is not None else _LogicalRunObservation.suppress()
                )
                try:
                    self._environment_lifecycle_task = asyncio.create_task(self._run_environment_lifecycle())
                finally:
                    _LogicalRunObservation.deactivate(environment_activation)
                environment = await asyncio.shield(self._environment_ready)
                self._environment_ready_delivered = True
                phase.set_attribute("a13n.phase.step", "input")
                preparation = RunPreparationContext(
                    run_id=self.run_id,
                    instance=self._bindings.instance,
                    environment=environment,
                    metadata=self._bindings.metadata,
                )
                input_value = self._input
                if self._input_factory is not None:
                    try:
                        input_value = await self._input_factory(preparation)
                    except Exception as exc:
                        raise RunError("Run input factory failed.", code="input_factory_failed") from exc
                semantic_input = normalize_input(input_value)
                if self._observation is not None:
                    self._observation.record_input(
                        semantic_input.value,
                        kind="deferred_response" if self._deferred_resume is not None else "prompt",
                    )
                phase.set_attribute("a13n.phase.step", "context")
                if not self._initial_history_loaded:
                    self._initial_history = await asyncio.to_thread(lambda: self._previous_state.message_history)
                    self._latest_messages = self._initial_history
                    self._new_message_index = len(self._latest_messages)
                    self._initial_history_loaded = True
                context = await self._create_context(environment)
                self._context = context
                context._tool_executions.owner = self._environment_lifecycle_task
                phase.set_attribute("a13n.phase.step", "plugins")
                run_plugins = await bind_run_plugins(self._executable._plugins, context)
                exchange = PluginRunExchange(
                    input=semantic_input,
                    context=context,
                    _state_exporter=self.export_state,
                )
                self._run_plugins = run_plugins
                self._exchange = exchange
                record_span_metadata(
                    phase,
                    {
                        "phase.status": "completed",
                        "prepare.capability_count": len(self._executable.definition.capabilities),
                    },
                )
                observe_output(
                    phase,
                    {"environment_bound": True, "context_ready": True, "plugin_count": len(run_plugins)},
                    status="prepared",
                )
                return self
        except asyncio.CancelledError as exc:
            await self._close_resources(outcome=None, cancellation=exc)
            raise
        except BaseException as exc:
            await self._close_resources(outcome=None, failure=exc)
            raise
        finally:
            _LogicalRunObservation.deactivate(activation)

    async def _create_context(self, environment: BoundEnvironment) -> AgentContext:
        bindings = self._bindings
        agent_spec = self._executable.definition.agent
        plugin_context = BoundPluginContext(self._executable.plugin_activation)
        storage = RunStorage(bindings.state_store)
        context_state = AgentContextState(await storage.resolve_context(self._previous_state.agent_context_state))
        usage_attribution = RunUsageLedger(
            run_id=self.run_id,
            instance=bindings.instance,
            events=self._emitter,
            reporter=bindings.usage_reporter,
            limits=self._usage_limits,
            baseline=self._usage,
            thread_id=self.thread_id,
            state=context_state,
            snapshot=self._usage_snapshot,
        )
        # Native tool admission must include restored calls, while the explicit
        # Host baseline remains disjoint from the Context-owned accounting scope.
        if self._usage_snapshot is not None:
            self._usage.tool_calls += self._usage_snapshot.tool_calls
        usage_attribution.cost_capability = bindings._inherited_model_cost or self._executable._model_cost
        await usage_attribution.save()
        if bindings.codeact_state is not None:
            from a13n_harness.codeact.state import CODEACT_STATE_ID, CODEACT_STATE_VERSION, CodeActStoredValues

            stored_values = await context_state.read(
                CODEACT_STATE_ID, CodeActStoredValues, version=CODEACT_STATE_VERSION
            )
            await bindings.codeact_state.initialize(self.thread_id, stored_values or CodeActStoredValues())
        return AgentContext(
            run_id=self.run_id,
            thread_id=self._previous_state.thread_id,
            instance=bindings.instance,
            configuration=bindings.configuration,
            media_endpoint_policy=bindings.media_endpoint_policy,
            state=context_state,
            environment=environment,
            model_resolver=bindings.model_resolver,
            model_characteristics=(
                agent_spec.model_characteristics if isinstance(agent_spec, HarnessAgentSpec) else None
            ),
            _envd_session_replacements=self._envd_session_replacements,
            _model_inference=self._executable._model_inference,
            toolset_instructions=(
                bindings.toolset_instructions
                if bindings.toolset_instructions is not None
                else _normalize_toolset_instructions(agent_spec)
            ),
            _toolset_instructions_override=bindings.toolset_instructions,
            instruction_reference_root=bindings.instruction_reference_root,
            model_context=bindings.model_context,
            task_summary_reminder=bindings.task_summary_reminder,
            model_call_check=bindings.model_call_check,
            usage_reporter=bindings.usage_reporter,
            _inherited_model_cost=bindings._inherited_model_cost,
            plugins=plugin_context,
            subagents=self._executable.subagents,
            events=self._emitter,
            usage_attribution=usage_attribution,
            deferred_resume=self._deferred_resume,
            _deferred_input=self._deferred_input,
            deferred_tools_supported=bindings.deferred_tools_supported and not bindings.unattended,
            unattended=bindings.unattended,
            _tool_recovery=(ToolRecoveryPlan(self._tool_recovery_mode, ()) if self._deferred_resume is None else None),
            _storage=storage,
            _state_extensions=dict(self._previous_state.model_extra or {}),
            metadata=bindings.metadata,
            request_context=bindings.request_context,
            _steering=SteeringBridge(
                context_state,
                run_id=self.run_id,
                # Overflow recovery compacts even without a compaction Capability, so it needs the ledger too.
                retain_inputs=self._executable.definition.context_recovery.enabled
                or bool(
                    {COMPACTION_CAPABILITY_ID, HANDOFF_CAPABILITY_ID}
                    & self._executable._definition_reserved_capability_ids
                ),
                events=self._emitter,
                delivered=self._emitter.observe_input,
            ),
            browser_backend=bindings.browser_backend,
            browser_bindings=bindings.browser_bindings,
            web=bindings.web,
            object_store=bindings.object_store,
            document_converter=bindings.document_converter,
            file_media_understanding=bindings.file_media_understanding,
            skill_selection=bindings.skill_selection,
            task_state=bindings.task_state,
            tool_execution=bindings.tool_execution,
            codeact_state=bindings.codeact_state,
            working_state_observer=bindings.working_state_observer,
            prefix_observer=bindings.prefix_observer,
            client_toolsets=bindings.client_toolsets,
            tool_result_directory=bindings.tool_result_directory,
            shell_output_directory=bindings.shell_output_directory,
            context_recovery_scope_id=bindings.context_recovery_scope_id,
            retained_history_directory=bindings.retained_history_directory,
            _capability_provenance=_CapabilityProvenance(
                definition_ids=self._executable._definition_reserved_capability_ids,
                run_ids=(
                    self._run_reserved_capability_ids | {_PREFIX_CAPTURE_ID}
                    if self._prefix_capture is not None
                    else self._run_reserved_capability_ids
                ),
            ),
        )

    async def _run_environment_lifecycle(self) -> None:
        ready = self._environment_ready
        assert ready is not None
        try:
            async with self._environment_runtime.bind(
                thread_id=self._previous_state.thread_id,
                run_id=self.run_id,
                instance=self._bindings.instance,
                host_refs=self._bindings.instance.host_refs,
            ) as environment:
                await self._environment_runtime._activate()
                if not ready.done():
                    ready.set_result(environment)
                await self._environment_close_requested.wait()
                if self._attachments_retained:
                    assert self._context is not None
                    await self._context._tool_executions.drain()
                    await self._close_run_attachments()
        except asyncio.CancelledError:
            if not ready.done():
                ready.cancel()
            raise
        except BaseException as exc:
            if not ready.done():
                ready.set_exception(exc)
                return
            raise

    async def _close_environment_lifecycle(self) -> None:
        task = self._environment_lifecycle_task
        if self._attachments_retained:
            self._environment_close_requested.set()
            return
        self._environment_lifecycle_task = None
        if task is None:
            return

        abort_entry = not self._environment_ready_delivered
        if abort_entry:
            ready = self._environment_ready
            if ready is not None and not ready.done():
                ready.cancel()
            if not task.done():
                task.cancel()
        else:
            self._environment_close_requested.set()

        pending_cancellation: asyncio.CancelledError | None = None
        current_task = asyncio.current_task()
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError as exc:
                if current_task is not None and current_task.cancelling():
                    pending_cancellation = pending_cancellation or exc
                    if abort_entry and not task.done():
                        task.cancel()
                continue

        lifecycle_error: BaseException | None = None
        if task.cancelled():
            if not abort_entry:
                lifecycle_error = asyncio.CancelledError("Environment lifecycle was cancelled during cleanup.")
        else:
            lifecycle_error = task.exception()
        if pending_cancellation is not None:
            if lifecycle_error is not None:
                pending_cancellation.add_note(f"Environment lifecycle cleanup also failed: {lifecycle_error!r}")
            raise pending_cancellation
        if lifecycle_error is not None:
            raise lifecycle_error

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: object,
    ) -> None:
        del exc_type, traceback
        activation = (
            self._observation.activate() if self._observation is not None else _LogicalRunObservation.suppress()
        )
        try:
            if self._terminal_close_task is not None:
                await self._terminal_close_task
            elif not self._closed:
                cancellation = exc_value if isinstance(exc_value, asyncio.CancelledError) else None
                failure = exc_value if isinstance(exc_value, BaseException) else None
                await self._close_resources(
                    outcome=self._validated_outcome,
                    cancellation=cancellation,
                    failure=failure,
                )
        finally:
            _LogicalRunObservation.deactivate(activation)

    def __aiter__(self) -> HarnessRunStream[OutputT]:
        if not self._entered or self._closed:
            raise RunError("The stream is not active.", code="run_not_active")
        if self._consumer_claimed:
            raise RunError("HarnessRunStream has exactly one consumer.", code="run_stream_reused")
        self._consumer_claimed = True
        return self

    async def __anext__(self) -> HarnessStreamEvent[OutputT]:
        if not self._entered or self._delivered_result is not None or (self._closed and self._pending_result is None):
            raise StopAsyncIteration
        if self._reading_next:
            raise RunError(
                "Concurrent iteration of HarnessRunStream is not supported.",
                code="run_stream_concurrent_next",
            )
        self._reading_next = True
        activation = (
            self._observation.activate() if self._observation is not None else _LogicalRunObservation.suppress()
        )
        try:
            return await self._next_item()
        finally:
            _LogicalRunObservation.deactivate(activation)
            self._reading_next = False

    async def _next_item(self) -> HarnessStreamEvent[OutputT]:
        assert self._exchange is not None
        try:
            if not self._started_event_delivered:
                self._started_event_delivered = True
                self._start_logical_event_mux()
                started = HarnessExtensionEvent(kind="lifecycle", payload=RunStartedPayload().model_dump())
                self._emitter.observe(started)
                return HarnessEvent(
                    thread_id=self.thread_id,
                    run_id=self.run_id,
                    sequence=self._next_public_sequence(),
                    occurred_at=datetime.now(UTC),
                    event=started,
                )
            if self._pending_result is None:
                while True:
                    execution = self._execution_task
                    assert execution is not None
                    if self._event_next_task is not None and self._event_next_task.done():
                        item = self._event_next_task.result()
                        self._event_next_task = None
                        return self._normalize_public_event(item)
                    if execution.done():
                        # No producers remain after successful execution's terminal fence.
                        # Retire the outstanding get before testing the queue for emptiness.
                        await self._cancel_event_next_task()
                        if not self._emitter.empty():
                            return self._normalize_public_event(self._emitter.get_nowait())
                        self._execution_task = None
                        result = execution.result()
                        self._emitter.close()
                        self._pending_result = result
                        self._terminal_close_task = asyncio.create_task(self._close_resources(outcome=result))
                        break
                    if self._event_next_task is None:
                        self._event_next_task = asyncio.create_task(self._emitter.next())
                    wait_for: set[asyncio.Task[Any]] = {self._event_next_task, execution}
                    lifecycle = self._environment_lifecycle_task
                    adapter = self._environment_event_task
                    if lifecycle is not None:
                        wait_for.add(lifecycle)
                    if adapter is not None and self._environment_change_drain.terminal_sequence is None:
                        wait_for.add(adapter)
                    done, _ = await asyncio.wait(wait_for, return_when=asyncio.FIRST_COMPLETED)
                    if lifecycle is not None and lifecycle in done:
                        self._environment_lifecycle_task = None
                        if not lifecycle.cancelled():
                            lifecycle.result()
                        raise RunError(
                            "Environment lifecycle stopped before logical run cleanup.",
                            code="environment_lifecycle_stopped",
                        )
                    if adapter is not None and adapter in done:
                        adapter.result()
                        if self._environment_change_drain.terminal_sequence is None:
                            raise RunError(
                                "Environment change event adapter stopped before the terminal fence.",
                                code="event_adapter_stopped",
                            )

            close_task = self._terminal_close_task
            assert close_task is not None
            try:
                await close_task
            finally:
                # A settled task's failure has now been delivered to this consumer.
                # Context exit must not deliver it again if the caller handles it.
                if close_task.done():
                    self._terminal_close_task = None
            result = self._pending_result
            self._pending_result = None
            self._delivered_result = result
            if result.status != "cancelled":
                self._prepare_post_run(result)
            return HarnessRunResultEvent(
                thread_id=self.thread_id,
                run_id=self.run_id,
                sequence=self._next_public_sequence(),
                occurred_at=datetime.now(UTC),
                result=result,
            )
        except StopAsyncIteration as exc:
            error = PluginError(
                "Plugin middleware ended without a result candidate.",
                code="plugin_result_missing",
            )
            error.__cause__ = exc
            await self._raise_after_failure(error)
        except asyncio.CancelledError as exc:
            if self._terminal_close_task is not None:
                try:
                    await self._terminal_close_task
                except BaseException as cleanup:
                    exc.add_note(f"Harness cleanup also failed: {cleanup!r}")
                raise
            await self._close_resources(outcome=self._validated_outcome, cancellation=exc, failure=exc)
            raise
        except RunCleanupError as exc:
            if self._closed:
                raise
            await self._raise_after_failure(exc)
        except BaseException as exc:
            await self._raise_after_failure(exc)
        raise AssertionError("unreachable")

    def _start_logical_event_mux(self) -> None:
        if self._logical_events_started:
            return
        self._logical_events_started = True
        self._emitter.start_consuming()
        self._environment_event_task = asyncio.create_task(
            _emit_environment_change_events(self.context, self._environment_change_drain)
        )
        self._execution_task = asyncio.create_task(self._execute())

    def _install_terminal_fence(self) -> None:
        drain = self._environment_change_drain
        if drain.terminal_sequence is not None:
            return
        if not self.context._tool_executions.retained:
            self._environment_runtime._begin_close()
        drain.terminal_sequence = self.context.environment._change_sequence
        drain.requested.set()

    async def _execute(self) -> HarnessRunResult[OutputT]:
        """Own plugin and native scopes independently of bounded public consumption."""
        assert self._exchange is not None
        try:
            with envd_session_notifications(self._notify_session_replaced):
                result = await self._call_plugin(0, self._exchange)
        finally:
            self._steering_stopped.set()
            self._envd_session_replacements.clear()
        self._install_terminal_fence()
        if result.status in {"failed", "cancelled"}:
            await self.context.usage_attribution._flush_cleanup()
        else:
            await self.context.usage_attribution._flush(reason="terminal")
        result = self._record_inner_candidate(result)
        adapter = self._environment_event_task
        if adapter is not None:
            try:
                await asyncio.wait_for(asyncio.shield(adapter), timeout=5.0)
            except TimeoutError as exc:
                raise RunError(
                    "Environment change event adapter did not drain before cleanup deadline.",
                    code="event_adapter_cleanup_timeout",
                ) from exc
        return result

    async def _stop_execution(self, *, cancel: bool = True) -> None:
        task = self._execution_task
        self._execution_task = None
        if task is None:
            return
        if cancel and not task.done():
            task.cancel()
        pending_cancellation: asyncio.CancelledError | None = None
        current_task = asyncio.current_task()
        # Do not translate AnyIO's repeated scope cancellation into repeated
        # Task.cancel() calls that pierce the producer's shielded cleanup.
        # A new explicit caller cancellation still reaches plugin cleanup.
        with CancelScope(shield=True):
            while not task.done():
                try:
                    await asyncio.shield(task)
                except asyncio.CancelledError as exc:
                    if current_task is not None and current_task.cancelling():
                        pending_cancellation = pending_cancellation or exc
                        if not task.done():
                            task.cancel()
                    continue
        if not task.cancelled():
            error = task.exception()
            if error is not None:
                self._source_cleanup_failures.append(error)
        if pending_cancellation is not None:
            raise pending_cancellation

    async def _cancel_event_next_task(self) -> None:
        task = self._event_next_task
        self._event_next_task = None
        if task is not None:
            if not task.done():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    def _normalize_public_event(self, item: Any) -> HarnessEvent:
        if isinstance(item, HarnessExtensionEvent):
            item = HarnessEvent(
                thread_id=self.thread_id,
                run_id=self.run_id,
                sequence=0,
                occurred_at=datetime.now(UTC),
                event=item,
            )
        if not isinstance(item, HarnessEvent) or item.sequence < 0:
            raise PluginError("Plugin emitted an invalid stream item.", code="plugin_event_invalid")
        event = item.event
        if isinstance(event, HarnessExtensionEvent):
            if (
                item.run_id == self.run_id
                and event.kind == "lifecycle"
                and isinstance(event.payload, dict)
                and event.payload.get("type") == "run_started"
            ):
                raise PluginError("Run start is owned by Harness.", code="plugin_event_invalid")
            try:
                event = _EXTENSION_EVENT_ADAPTER.validate_python(event.model_dump(), strict=True)
            except ValidationError as exc:
                raise PluginError(
                    "Plugin emitted an invalid Harness event.",
                    code="plugin_event_invalid",
                ) from exc
        elif (
            not isinstance(event, AgentStreamEventProtocol)
            or not isinstance(event.event_kind, str)
            or not event.event_kind.strip()
        ):
            raise PluginError(
                "Plugin emitted an invalid Harness event.",
                code="plugin_event_invalid",
            )
        provenance = self._emitter.take_child_provenance(item)
        if provenance is not None and (item.thread_id != provenance.thread_id or item.run_id != provenance.run_id):
            raise PluginError(
                "Plugin changed forwarded child event provenance.",
                code="plugin_event_run_mismatch",
            )
        if provenance is not None and item.sequence != provenance.sequence:
            raise PluginError(
                "Plugin changed forwarded child event sequence.",
                code="plugin_event_sequence_invalid",
            )
        if item.run_id != self.run_id:
            if provenance is None or not self._emitter.is_registered_child(item.run_id, item.thread_id):
                raise PluginError(
                    "Plugin emitted an event for an unregistered child run.",
                    code="plugin_event_run_mismatch",
                )
            previous = self._last_public_child_sequence_by_run.get(item.run_id)
            if previous is not None and item.sequence <= previous:
                raise PluginError(
                    "Plugin emitted an out-of-order child event.",
                    code="plugin_event_sequence_invalid",
                )
            self._last_public_child_sequence_by_run[item.run_id] = item.sequence
            return HarnessEvent(
                thread_id=item.thread_id,
                run_id=item.run_id,
                sequence=item.sequence,
                occurred_at=item.occurred_at,
                event=event,
            )
        return HarnessEvent(
            thread_id=self.thread_id,
            run_id=self.run_id,
            sequence=self._next_public_sequence(),
            occurred_at=datetime.now(UTC),
            event=event,
        )

    async def _raise_after_failure(self, failure: BaseException) -> None:
        """Close a failed stream and retain an already validated inner outcome."""
        outcome = self._validated_outcome
        try:
            await self._close_resources(outcome=outcome, failure=failure)
        except RunCleanupError as cleanup_error:
            if outcome is None:
                raise
            raise RunCleanupError(
                "Harness run failed after producing an outcome and cleanup also failed.",
                outcome=outcome,
                causes=(failure, *cleanup_error.causes),
            ) from failure
        if outcome is not None:
            raise RunCleanupError(
                "Harness run failed after producing an outcome.",
                outcome=outcome,
                causes=(failure,),
            ) from failure
        raise failure

    def cancel(self) -> None:
        """Request native Pydantic AI cancellation, including before Agent start."""
        if self._delivered_result is not None or self._closed:
            return
        self._cancel_event.set()
        self._steering_stopped.set()
        if self._attempt_events is not None:
            self._attempt_events.cancel()

    async def steer(
        self,
        input: RunInputValue,
        *,
        input_id: str | None = None,
        immediate: bool = False,
        best_effort: bool = False,
        before_accept: Callable[[], None] | None = None,
    ) -> str:
        """Deliver one user steering value through native Pydantic enqueue.

        `input_id` is the host's identity for the value; it is recorded on the delivered request, where
        `steering_input_ids` reads it back from exported state. Immediate steering waits up to five
        seconds for native readiness and unsupported calls, without accepting input while waiting.
        With `best_effort=True`, accept ordinary queued input when immediate handoff is unavailable.
        This option only affects immediate steering; it does not suppress input or lifecycle errors.
        `before_accept` runs synchronously under the native queue lock; raising rejects the input.
        """
        if not self._entered or self._closed or self._context is None:
            raise RunError("The run is not active.", code="run_not_active")
        context = self._context
        if not immediate:

            def check_active() -> None:
                if self._steering_stopped.is_set():
                    raise RunError("The run is not active.", code="run_not_active")
                if before_accept is not None:
                    before_accept()

            return await context._steering.steer(input, input_id=input_id, before_accept=check_active)
        if context.tool_execution is None and not best_effort:
            raise RunError(
                "Immediate steering requires a Host-bound ToolExecutionRuntime; ordinary steering remains available.",
                code="tool_execution_unbound",
            )
        # Detach caller-owned content once, before any readiness wait or retry.
        normalized = deepcopy(normalize_input(input))
        assert normalized.value is not None
        waiting = asyncio.timeout(_IMMEDIATE_STEERING_WAIT_SECONDS)

        def check_handoff() -> None:
            if before_accept is not None:
                before_accept()
            if self._steering_stopped.is_set():
                raise RunError("The run is not active.", code="run_not_active")
            if context._tool_executions.unsupported_calls and not best_effort:
                raise RunError(
                    "An active tool does not support immediate handoff; ordinary steering remains available.",
                    code="tool_handoff_unsupported",
                )

        def request_handoff() -> bool:
            # Acceptance and this decision share the bridge lock, without yielding.
            waiting.reschedule(None)
            if context.tool_execution is None or context._tool_executions.unsupported_calls:
                return False
            if self._preempt_requested:
                return True
            if self._cancel_event.is_set():
                return False
            if context._steering.model_active:
                self._preempt_requested = True
                context._steering.pause()
                if self._attempt_events is not None:
                    self._attempt_events.cancel()
            else:
                # Review, preparation and native tool-result integration stay in
                # the same attempt. Later admissions in this batch see this too.
                context._tool_executions.handoff_requested.set()
            return True

        try:
            async with waiting:
                while True:
                    if self._steering_stopped.is_set():
                        raise RunError("The run is not active.", code="run_not_active")
                    try:
                        # Recheck under the bridge lock: readiness can change after notification.
                        return await context._steering.steer(
                            normalized.value,
                            input_id=input_id,
                            before_accept=check_handoff,
                            after_accept=request_handoff,
                        )
                    except RunError as exc:
                        if exc.code == "tool_handoff_unsupported":
                            ready = context._tool_executions.handoff_ready
                        elif exc.code == "run_not_active":
                            ready = context._steering.ready
                        else:
                            raise
                    await self._wait_for_steering(ready)
        except TimeoutError as exc:
            if not waiting.expired():
                raise
            raise RunError(
                "Immediate steering did not become ready within five seconds; input was not accepted.",
                code="steering_timeout",
            ) from exc

    async def _wait_for_steering(self, ready: asyncio.Event) -> None:
        """Wait outside the acceptance lock, waking promptly when the Run stops."""
        ready_task = asyncio.create_task(ready.wait())
        stopped_task = asyncio.create_task(self._steering_stopped.wait())
        try:
            await asyncio.wait((ready_task, stopped_task), return_when=asyncio.FIRST_COMPLETED)
        finally:
            ready_task.cancel()
            stopped_task.cancel()
            await asyncio.gather(ready_task, stopped_task, return_exceptions=True)

    async def export_state(self) -> HarnessState:
        """Export active state or the detached checkpoint retained before shutdown."""
        if self._closed:
            if self._shutdown_state is not None:
                return self._shutdown_state._detached_copy()
            raise StateError(
                "No complete shutdown checkpoint is available.", code="run_state_unavailable"
            ) from self._shutdown_state_error
        if not self._entered or self._context is None:
            raise StateError("The run is not active.", code="run_not_active")
        self._refresh_live_messages()
        return await self._context.export_state(self._latest_messages)

    def _prepare_post_run(self, result: HarnessRunResult[OutputT]) -> None:
        capture = self._prefix_capture
        plugins = tuple(
            plugin for plugin in self._run_plugins if type(plugin).post_run is not AbstractHarnessPlugin.post_run
        )
        if not plugins:
            return
        executable, context = self._executable, self.context
        self._post_run = PostRunSession(
            agent=ForkedAgent(
                executable.definition,
                capture.prefix if capture is not None else None,
                ModelResolutionContext(agent=executable._agent, deps=context),
                executable._model_inference,
                context.usage_attribution.cost_capability or executable._model_cost,
            ),
            plugins=plugins,
            result=result,
        )

    async def _call_plugin(
        self,
        index: int,
        exchange: PluginRunExchange,
    ) -> HarnessRunResult[OutputT]:
        if index == len(self._run_plugins):
            result = await self._run_native(exchange)
        else:
            plugin = self._run_plugins[index]
            call_next = PluginRunNext[OutputT](lambda value: self._call_plugin(index + 1, value))
            result = await plugin.wrap_run(exchange, call_next)
        if not isinstance(result, HarnessRunResult):
            raise PluginError(
                "Plugin wrap_run must return HarnessRunResult.",
                code="plugin_result_invalid",
            )
        if type(result) is HarnessRunResult and result is self._validated_outcome:
            return result
        validated = self._validate_result_candidate(result)
        self._validated_outcome = validated
        return validated

    async def _run_native(self, exchange: PluginRunExchange) -> HarnessRunResult[OutputT]:
        result: HarnessRunResult[OutputT] | None = None
        async with aclosing(self._run_attempts(exchange)) as source:
            async for item in source:
                if isinstance(item, HarnessRunResult):
                    result = item
                else:
                    # Native producer capture already observed this event before history advanced.
                    await self._emitter._put(item)
        if result is None:
            raise RunError("The native run ended without a result.", code="run_result_missing")
        return result

    async def _normalize_interrupted_history(
        self,
        messages: Sequence[ModelMessage],
        *,
        response_tracker: InterruptedResponseTracker | None,
        close_tool_calls: bool = True,
    ) -> tuple[tuple[ModelMessage, ...], int]:
        self._deferred_input.reconcile(messages)
        executions = self.context._tool_executions
        messages = executions.settle(messages)
        await executions.reconcile(self.context.tool_execution, self.thread_id, messages)
        # Cancellation can bypass native result publication. Publish retained
        # returns at their canonical boundary, once per observation channel.
        for message in messages:
            if not isinstance(message, ModelRequest):
                continue
            for part in message.parts:
                if not isinstance(part, ToolReturnPart) or part.tool_call_id not in executions.returns:
                    continue
                event = FunctionToolResultEvent(part)
                if part.tool_call_id not in executions.observed_returns:
                    self._emitter.observe(event)
                    executions.observed_returns.add(part.tool_call_id)
                if not executions.closing and part.tool_call_id not in executions.streamed_returns:
                    await self._emitter._put(self._adapt_event(event))
        remaining = self._deferred_input.pending
        return normalize_interrupted_history(
            messages,
            response_tracker=response_tracker,
            close_tool_calls=close_tool_calls and remaining is None,
        )

    async def _hydrate_history(
        self, next_request: ModelRequest | None = None
    ) -> tuple[tuple[ModelMessage, ...], _CompactionState | None]:
        context = self.context
        raw_history = self._previous_state.message_history_json
        history = await context._storage.resolve_messages(
            self._initial_history,
            raw_json=raw_history if isinstance(raw_history, bytes) else None,
        )
        marker = None
        if self._compaction_result is not None:
            previous = await context.state.read(COMPACTION_CAPABILITY_ID, _CompactionState, version="1")
            messages, marker = _prepare_compaction(
                self._compaction_result,
                thread_id=self.thread_id,
                messages=history,
                previous=previous,
                exact=self._accepted_deferred_resume is not None,
                next_request=next_request,
            )
            history = tuple(messages)
        return history, marker

    async def _publish_history(self, history: tuple[ModelMessage, ...], marker: _CompactionState | None) -> None:
        # State.write suspends only before mutation. Publish history and recovery
        # without another await so cancellation cannot checkpoint mismatched provenance.
        if marker is not None:
            await self.context.state.write(COMPACTION_CAPABILITY_ID, marker, version="1")
        self._initial_history = history
        self._latest_messages = history
        self._new_message_index = len(history)

    async def _prepare_history(self, current_input: SemanticRunInput) -> None:
        """Jointly restore canonical history and ready work before recovery can rewrite it."""
        context = self.context
        history, marker = await self._hydrate_history(
            ModelRequest(parts=[UserPromptPart(native_content(current_input.value))])
            if self._compaction_result is not None and current_input.value is not None
            else None
        )
        accepted = self._accepted_deferred_resume
        recovery = (
            prepare_tool_recovery(history, self._tool_recovery_mode, accepted)
            if accepted is None or accepted.recovery
            else None
        )
        history = _reconcile_system_prompt(
            recovery.messages if recovery is not None else history, self._executable._system_prompt
        )
        if recovery is not None:
            recovery.messages = history
        await self._publish_history(history, marker)
        if recovery is not None:
            target = context._tool_recovery
            assert target is not None
            target.messages = recovery.messages
            target.pending = recovery.pending
            target.results = recovery.results
            target.retained_requests = recovery.retained_requests

    async def _run_attempts(
        self,
        exchange: PluginRunExchange,
    ) -> AsyncGenerator[HarnessEvent | HarnessRunResult[OutputT]]:
        """Run native Agent attempts and recovery without rebuilding the Run's plugin chain."""
        if exchange.context is not self.context:
            raise PluginError(
                "Plugin middleware replaced the trusted run context.",
                code="plugin_context_replaced",
            )
        if not isinstance(exchange.input, SemanticRunInput):
            raise PluginError("Plugin middleware supplied an invalid input.", code="plugin_input_invalid")
        try:
            current_input = normalize_input(exchange.input.value)
        except HarnessError as exc:
            raise PluginError("Plugin middleware supplied an invalid input.", code="plugin_input_invalid") from exc

        await self._prepare_history(current_input)
        resume = self._deferred_resume
        terminal = next((call for call in resume.requests.calls if call.terminal), None) if resume else None
        if terminal is not None:
            assert resume is not None
            if terminal.target_identity not in client_output_identities(self._executable.definition.output_type):
                yield await self._failed_candidate(
                    code="deferred_surface_mismatch",
                    message="The client output tool no longer matches the accepted call.",
                )
                return
            value = resume.results.calls[terminal.target_call.tool_call_id]
            failed = isinstance(value, ToolFailed)
            part = ToolReturnPart(
                terminal.model_call.tool_name,
                str(value) if failed else value,
                tool_call_id=terminal.model_call.tool_call_id,
                outcome="failed" if failed else "success",
            )
            messages = (*self._initial_history, ModelRequest(parts=[part]))
            self._latest_messages, _ = normalize_interrupted_history(messages, close_pending_tools=True)
            self._deferred_input.reconcile(self._latest_messages)
            event = OutputToolResultEvent(part)
            self._emitter.observe(event)
            yield self._adapt_event(event)
            if failed:
                yield await self._failed_candidate(code="client_output_failed", message=str(value))
            else:
                state = await self.context.export_state(self._latest_messages)
                yield self._record_inner_candidate(
                    HarnessRunResult(
                        thread_id=self.thread_id,
                        run_id=self.run_id,
                        status="completed",
                        output=cast(OutputT, value),
                        state=state,
                        usage=self.context.usage_attribution.summary(tool_calls=self._usage.tool_calls),
                        _messages=await self._snapshot_messages(self._latest_messages, state),
                        _new_message_index=min(self._new_message_index, len(self._latest_messages)),
                    )
                )
            return
        restored_inputs = await exchange.context._steering.prepare(
            restore_retained=self._deferred_resume is not None,
        )

        policy = self._executable.definition.model_recovery
        max_attempts = policy.max_attempts if policy.enabled else 1
        attempt_index = 0
        recovery = exchange.context._model_recovery
        context_recovery = await exchange.context.state.read(
            CONTEXT_RECOVERY_STATE_ID, ContextRecoveryState, version="1"
        )
        recovery.context_recovery_pending = bool(
            context_recovery is not None
            and context_recovery.scope_id == (exchange.context.context_recovery_scope_id or self.run_id)
            and context_recovery.pending
        )
        tool_recovery = exchange.context._tool_recovery
        current_history = tool_recovery.messages if tool_recovery is not None else self._initial_history
        deferred_results = (
            self._deferred_resume.model_results()
            if self._deferred_resume is not None
            else tool_recovery.results
            if tool_recovery is not None
            else None
        )
        if deferred_results is None and restored_inputs:
            incorporated = set(steering_input_ids(current_history))
            current_history = (
                *current_history,
                *(
                    request
                    for request in restored_inputs
                    if not incorporated.intersection(steering_input_ids((request,)))
                ),
            )
        current_history = _reconcile_system_prompt(
            current_history,
            self._executable._system_prompt,
        )
        self._latest_messages = current_history
        await exchange.context._steering.resolve_delivered(current_history)
        await exchange.context._steering.retain_initial(current_input)

        while True:
            current_history = merge_request_history(current_history)
            self._latest_messages = current_history
            await exchange.context._steering.resolve_delivered(current_history)
            retry_error: BaseException | None = None
            undispatched_tool_names: tuple[str, ...] = ()
            recovery.attempt_id = f"model-attempt-{uuid4().hex}"
            exchange.context._model_input.begin(
                recovery.attempt_id,
                tuple(content_items(current_input.value)) if current_input.value is not None else None,
                recovery=attempt_index > 0,
            )
            recovery.request_error = None
            recovery.output_limit_error = None
            response_tracker = InterruptedResponseTracker()
            attempt_token = self._observation.record_model_attempt() if self._observation is not None else None
            capture = self._prefix_capture
            if capture is not None:
                capture.begin(recovery.attempt_id)
            manager = self._executable._agent.run_stream_events(
                native_content(current_input.value) if current_input.value is not None else None,
                message_history=current_history,
                deferred_tool_results=(deferred_results if attempt_index == 0 else None),
                run_id=recovery.attempt_id,
                conversation_id=self.thread_id,
                deps=self.context,
                usage=self._usage,
                usage_limits=self._usage_limits,
                capabilities=(
                    ProducerCaptureCapability(self._emitter, recovery.attempt_id),
                    *self._bindings.capabilities,
                    *((capture,) if capture is not None else ()),
                ),
            )
            try:
                async with manager as events:
                    self._attempt_events = events
                    if self._cancel_event.is_set():
                        events.cancel()
                    try:
                        async for event in events:
                            if isinstance(event, EnqueuedMessagesEvent):
                                await self.context._steering.mark_applied(event.enqueue_id)
                            response_tracker.observe(
                                cast(AgentStreamEvent, event),
                                response_history_count=len(events.all_messages()),
                            )
                            self._refresh_live_messages()
                            if isinstance(event, HarnessEvent):
                                yield event
                                continue
                            if isinstance(event, HarnessExtensionEvent):
                                yield self._adapt_extension_event(event)
                                continue
                            if isinstance(event, AgentRunResultEvent):
                                candidate = await self._native_result_candidate(event.result)
                                yield self._record_inner_candidate(candidate)
                                return
                            yield self._adapt_event(cast(AgentStreamEvent, event))
                            if isinstance(event, EnqueuedMessagesEvent):
                                for observed in enqueued_input_events(event):
                                    yield self._adapt_event(observed)
                    except RunCancelled as exc:
                        if exc.run_id is None:
                            # Native execution has not started; its empty history cannot
                            # replace the complete boundary already held by this Run.
                            raw_messages = self._latest_messages
                            raw_new_message_count = max(0, len(raw_messages) - self._new_message_index)
                        else:
                            raw_messages = exc.all_messages()
                            raw_new_message_count = len(exc.new_messages())
                        messages, _ = await self._normalize_interrupted_history(
                            raw_messages,
                            response_tracker=(
                                None
                                if exc.run_id is None or _retains_attempt_tail(raw_messages, current_history)
                                else response_tracker
                            ),
                        )
                        self._attempt_events = None
                        self._latest_messages = messages
                        if self._preempt_requested and not self._cancel_event.is_set():
                            self._preempt_requested = False
                            current_input = normalize_input(None)
                            current_history = messages
                            attempt_index += 1
                            continue
                        state = await exchange.context.export_state(messages)
                        yield self._record_inner_candidate(
                            HarnessRunResult(
                                thread_id=self.thread_id,
                                run_id=self.run_id,
                                status="cancelled",
                                output=None,
                                state=state,
                                usage=self.usage,
                                _messages=messages,
                                _new_message_index=max(0, len(messages) - raw_new_message_count),
                            )
                        )
                        return
                    except UsageLimitExceeded:
                        self._refresh_live_messages()
                        messages, _ = await self._normalize_interrupted_history(
                            self._latest_messages,
                            response_tracker=response_tracker,
                        )
                        self._attempt_events = None
                        self._latest_messages = messages
                        yield await self._failed_candidate(
                            code="usage_limit_exceeded",
                            message="Run usage limit exceeded.",
                            details=_usage_limit_details(self._usage_limits),
                        )
                        return
                    except ClientOutputRequested as request:
                        messages, _ = await self._normalize_interrupted_history(
                            tuple(events.all_messages()),
                            response_tracker=response_tracker,
                            close_tool_calls=False,
                        )
                        self._latest_messages = messages
                        if not self.context.deferred_tools_supported:
                            yield await self._failed_candidate(
                                code="deferred_tools_unsupported",
                                message="This Host does not support deferred tool requests for this Run.",
                            )
                            return
                        yield self._record_inner_candidate(
                            HarnessRunResult(
                                thread_id=self.thread_id,
                                run_id=self.run_id,
                                status="suspended",
                                output=None,
                                state=await self.context.export_state(messages),
                                suspend_reason="deferred",
                                deferred=HarnessDeferredToolRequests(
                                    calls=[
                                        DeferredToolCall(
                                            request.call,
                                            request.call,
                                            request.identity,
                                        )
                                    ]
                                ),
                                usage=self.context.usage_attribution.summary(tool_calls=self._usage.tool_calls),
                                _messages=messages,
                                _new_message_index=min(self._new_message_index, len(messages)),
                            )
                        )
                        return
                    except Exception as error:
                        self._refresh_live_messages()
                        output_limit = (
                            recovery.request_error is error
                            and recovery.output_limit_error is error
                            and isinstance(error, OutputTokenLimitExceeded)
                        )
                        if output_limit:
                            if self._latest_messages and isinstance(self._latest_messages[-1], ModelResponse):
                                undispatched_tool_names = tuple(
                                    dict.fromkeys(
                                        part.tool_name
                                        for part in self._latest_messages[-1].parts
                                        if isinstance(part, ToolCallPart)
                                        and part.tool_name not in recovery.output_tool_names
                                    )
                                )
                            self._latest_messages = response_tracker.sanitize_output_limit(self._latest_messages)
                        messages, _ = await self._normalize_interrupted_history(
                            self._latest_messages,
                            response_tracker=None if output_limit else response_tracker,
                        )
                        self._attempt_events = None
                        self._latest_messages = messages
                        if self._cancel_event.is_set():
                            state = await exchange.context.export_state(messages)
                            yield self._record_inner_candidate(
                                HarnessRunResult(
                                    thread_id=self.thread_id,
                                    run_id=self.run_id,
                                    status="cancelled",
                                    output=None,
                                    state=state,
                                    usage=self.usage,
                                    _messages=messages,
                                    _new_message_index=min(self._new_message_index, len(messages)),
                                )
                            )
                            return

                        if recovery.context_replacement is not None:
                            replacement = recovery.context_replacement
                            recovery.context_replacement = None
                            current_history = replacement
                            self._latest_messages = replacement
                            self._new_message_index = 0
                            current_input = normalize_input(None)
                            attempt_index += 1
                            continue

                        if isinstance(error, ModelContextWindowExceededError):
                            marker = await exchange.context.state.read(
                                CONTEXT_RECOVERY_STATE_ID, ContextRecoveryState, version="1"
                            )
                            if marker is not None and marker.scope_id == (
                                exchange.context.context_recovery_scope_id or self.run_id
                            ):
                                await record_outcome(exchange.context, "overflow")
                                recovery.context_recovery_pending = False
                                yield await self._failed_candidate(
                                    code="context_recovery_exhausted",
                                    message="The model still exceeded its context window after context recovery. Immediate investigation is required.",
                                    details={**marker.diagnostic, "outcome": "overflow"},
                                    retry_hint="dependency_change",
                                )
                                return

                        model_failure = recovery.request_error is error and not isinstance(error, HarnessError)
                        if not model_failure and not isinstance(error, AgentRunError):
                            raise
                        retryable = (
                            policy.enabled
                            and model_failure
                            and ((output_limit and policy.retry_output_limit) or is_recoverable_model_failure(error))
                        )
                        if retryable:
                            recovery.consecutive_failures += 1
                        retrying = retryable and recovery.consecutive_failures < max_attempts
                        failure_details = _report_model_failure(
                            error, thread_id=self.thread_id, run_id=self.run_id, retrying=retrying
                        )
                        if retrying:
                            retry_error = error
                        else:
                            self._diagnostic_error = error
                            if retryable:
                                code = "model_recovery_exhausted"
                                message = (
                                    f"Model execution could not recover after {max_attempts} consecutive failed attempts. "
                                    "Try continuing the conversation again."
                                )
                                retry_hint: RetryHint = "new_run"
                            else:
                                code = "agent_run_failed"
                                message, retry_hint = _terminal_agent_failure(
                                    error, failure_details, model_failure=model_failure
                                )
                            yield await self._failed_candidate(
                                code=code, message=message, details=failure_details, retry_hint=retry_hint
                            )
                            return
            except BaseException as exc:
                # Pydantic attaches cancellation state only after its event context
                # drains the model task. Capture that committed boundary, not the
                # still-running response observed inside the context.
                cancelled = RunCancelled.from_cancellation(exc)
                if cancelled is not None and cancelled.run_id is not None:
                    self._latest_messages = tuple(cancelled.all_messages())
                else:
                    self._refresh_live_messages()
                self._latest_messages, _ = await self._normalize_interrupted_history(
                    self._latest_messages,
                    response_tracker=(
                        None
                        if isinstance(exc, asyncio.CancelledError)
                        and _retains_attempt_tail(self._latest_messages, current_history)
                        else response_tracker
                    ),
                )
                raise
            finally:
                self._attempt_events = None
                recovery.attempt_id = None
                recovery.request_error = None
                recovery.output_limit_error = None
                if attempt_token is not None:
                    _LogicalRunObservation.reset_model_attempt(attempt_token)

            assert retry_error is not None
            retry_index = recovery.consecutive_failures
            output_limit = isinstance(retry_error, OutputTokenLimitExceeded)
            delay = 0 if output_limit else policy.delay(retry_index)
            retry_event = HarnessExtensionEvent(
                kind="recovery",
                payload=ModelRetryScheduledPayload(
                    attempt=retry_index + 1,
                    max_attempts=max_attempts,
                    delay_seconds=delay,
                    reason="output_token_limit" if output_limit else None,
                ).model_dump(mode="json", exclude_none=True),
            )
            self._emitter.observe(retry_event)
            yield self._adapt_extension_event(retry_event)
            if delay > 0:
                with observe_operation("recovery") as span:
                    record_span_metadata(
                        span,
                        {
                            "recovery.step": "backoff",
                            "recovery.next_attempt": retry_index + 1,
                            "recovery.max_attempts": max_attempts,
                            "recovery.delay_seconds": delay,
                        },
                    )
                    try:
                        await asyncio.wait_for(self._cancel_event.wait(), timeout=delay)
                    except TimeoutError:
                        pass
                    observe_output(span, {"cancel_requested": self._cancel_event.is_set()}, status="wait_finished")
            if self._cancel_event.is_set():
                state = await exchange.context.export_state(self._latest_messages) if self._latest_messages else None
                yield self._record_inner_candidate(
                    HarnessRunResult(
                        thread_id=self.thread_id,
                        run_id=self.run_id,
                        status="cancelled",
                        output=None,
                        state=state,
                        usage=self.usage,
                        _messages=await self._snapshot_messages(self._latest_messages, state),
                        _new_message_index=min(self._new_message_index, len(self._latest_messages)),
                    )
                )
                return
            with observe_operation("recovery") as span:
                record_span_metadata(
                    span,
                    {
                        "recovery.step": "build_prompt",
                        "recovery.next_attempt": retry_index + 1,
                        "recovery.max_attempts": max_attempts,
                        "recovery.history_count": len(self._latest_messages),
                    },
                )
                retry_input = await policy.build_prompt(
                    retry_error,
                    retry_index,
                    self._latest_messages,
                    undispatched_tool_names=undispatched_tool_names,
                )
                observe_output(span, {"retry_input_available": retry_input is not None}, status="prepared")
            current_input = normalize_input(retry_input)
            current_history = self._latest_messages
            attempt_index += 1

    async def _snapshot_messages(
        self, messages: tuple[ModelMessage, ...], state: HarnessState | None
    ) -> tuple[ModelMessage, ...] | _MessageSnapshot:
        if len(messages) <= 16:
            return messages
        if (
            state is not None
            and isinstance(state.message_history_json, bytes)
            and (
                self._context is None
                or self._context._storage.store is None
                or b"a13n.stored" not in state.message_history_json
            )
        ):
            return _MessageSnapshot(state.message_history_json, len(messages))
        encoded = await asyncio.to_thread(encode_messages, messages)
        return _MessageSnapshot(encoded, len(messages))

    async def _native_result_candidate(
        self, result: AgentRunResult[OutputT | DeferredToolRequests]
    ) -> HarnessRunResult[OutputT]:
        """Capture native completion while its attempt and live context are still open."""
        messages = tuple(result.all_messages())
        self._deferred_input.reconcile(messages)
        new_message_index = len(messages) - len(result.new_messages())
        self._latest_messages = messages
        state = await self.context.export_state(messages)
        snapshot = await self._snapshot_messages(messages, state)
        if not isinstance(result.output, DeferredToolRequests):
            return HarnessRunResult(
                thread_id=self.thread_id,
                run_id=self.run_id,
                status="completed",
                output=result.output,
                state=state,
                usage=self.context.usage_attribution.summary(tool_calls=self._usage.tool_calls),
                _messages=snapshot,
                _new_message_index=new_message_index,
            )
        if not self.context.deferred_tools_supported:
            return HarnessRunResult(
                thread_id=self.thread_id,
                run_id=self.run_id,
                status="failed",
                output=None,
                failure=SafeFailure(
                    code="deferred_tools_unsupported",
                    message="This Host does not support deferred tool requests for this Run.",
                ),
                state=state,
                usage=self.context.usage_attribution.summary(tool_calls=self._usage.tool_calls),
                _messages=snapshot,
                _new_message_index=new_message_index,
            )
        deferred = self._deferred_input.export(result.output)
        return HarnessRunResult(
            thread_id=self.thread_id,
            run_id=self.run_id,
            status="suspended",
            output=None,
            deferred=deferred,
            suspend_reason="deferred",
            state=state,
            usage=self.context.usage_attribution.summary(tool_calls=self._usage.tool_calls),
            _messages=snapshot,
            _new_message_index=new_message_index,
        )

    async def _failed_candidate(
        self,
        *,
        code: str,
        message: str,
        details: dict[str, JsonValue] | None = None,
        retry_hint: RetryHint = "dependency_change",
    ) -> HarnessRunResult[OutputT]:
        if self.context._model_recovery.context_recovery_pending:
            await record_outcome(self.context, "failed")
            self.context._model_recovery.context_recovery_pending = False
        state = await self.context.export_state(self._latest_messages)
        snapshot = await self._snapshot_messages(self._latest_messages, state)
        return self._record_inner_candidate(
            HarnessRunResult(
                thread_id=self.thread_id,
                run_id=self.run_id,
                status="failed",
                output=None,
                state=state,
                usage=self.context.usage_attribution.summary(tool_calls=self._usage.tool_calls),
                failure=SafeFailure.model_validate(
                    {
                        "code": code,
                        "message": message,
                        "details": details or {},
                        "retry_hint": retry_hint,
                    }
                ),
                _messages=snapshot,
                _new_message_index=min(self._new_message_index, len(self._latest_messages)),
            )
        )

    def _record_inner_candidate(
        self,
        candidate: HarnessRunResult[OutputT],
    ) -> HarnessRunResult[OutputT]:
        attributed = candidate.replace(
            usage_records=self.context.usage_records,
            usage=self.context.usage_attribution.summary(tool_calls=self._usage.tool_calls),
        )
        validated = self._validate_result_candidate(attributed)
        self._validated_outcome = validated
        return validated

    def _validate_result_candidate(
        self,
        candidate: HarnessRunResult[OutputT],
    ) -> HarnessRunResult[OutputT]:
        if candidate.thread_id != self.thread_id:
            raise PluginError(
                "Plugin result thread_id does not match the active Thread.",
                code="plugin_result_thread_mismatch",
            )
        if candidate.run_id != self.run_id:
            raise PluginError(
                "Plugin result run_id does not match the active run.",
                code="plugin_result_run_mismatch",
            )
        try:
            if type(candidate) is HarnessRunResult:
                # Revalidate result fields without decoding immutable normalized history.
                validated = candidate.replace()
            else:
                # Subclasses may override the public views; normalize and check them.
                messages = candidate.all_messages()
                new_messages = candidate.new_messages()
                new_message_index = len(messages) - len(new_messages)
                if new_message_index < 0 or messages[new_message_index:] != new_messages:
                    raise ValueError("new messages are not a suffix of all messages")
                validated = HarnessRunResult(
                    thread_id=candidate.thread_id,
                    run_id=candidate.run_id,
                    status=candidate.status,
                    output=candidate.output,
                    state=candidate.state,
                    usage=candidate.usage,
                    usage_records=candidate.usage_records,
                    failure=candidate.failure,
                    suspend_reason=candidate.suspend_reason,
                    deferred=candidate.deferred,
                    _messages=messages,
                    _new_message_index=new_message_index,
                )
            if validated.status == "completed":
                output = validated.output
                if _business_output_contains_deferred_value(output):
                    raise ValueError("deferred output must suspend the run")
                self._result_output_adapter.validate_python(output, strict=True)
            validated._output_adapter = self._result_output_adapter
            return validated
        except (TypeError, ValueError, ValidationError) as exc:
            raise PluginError(
                "Plugin emitted an invalid result candidate.",
                code="plugin_result_invalid",
            ) from exc

    def _adapt_event(self, event: AgentStreamEvent) -> HarnessEvent:
        if isinstance(event, FunctionToolResultEvent):
            self.context._tool_executions.streamed_returns.add(event.part.tool_call_id)
        envelope = HarnessEvent(
            thread_id=self.thread_id,
            run_id=self.run_id,
            sequence=self._source_sequence,
            occurred_at=datetime.now(UTC),
            event=event,
        )
        self._source_sequence += 1
        return envelope

    def _adapt_extension_event(self, event: HarnessExtensionEvent) -> HarnessEvent:
        envelope = self._emitter.envelope(event, sequence=self._source_sequence)
        self._source_sequence += 1
        return envelope

    def _next_public_sequence(self) -> int:
        sequence = self._public_sequence
        self._public_sequence += 1
        return sequence

    def _refresh_live_messages(self) -> None:
        events = self._attempt_events
        if events is None:
            return
        try:
            self._latest_messages = tuple(events.all_messages())
        except UserError:
            # Before Pydantic binds the run, imported history remains the latest complete boundary.
            return

    async def _close_resources(
        self,
        *,
        outcome: HarnessRunResult[Any] | None,
        cancellation: asyncio.CancelledError | None = None,
        failure: BaseException | None = None,
    ) -> None:
        if self._closed:
            if cancellation is not None:
                raise cancellation
            return
        self._steering_stopped.set()
        if failure is not None and cancellation is None:
            self._diagnostic_error = failure

        with observe_phase("finalize") as phase:
            fence_failure: BaseException | None = None
            try:
                if self._context is not None:
                    self._context._tool_executions.closing = True
                if self._context is None or not self._context._tool_executions.retained:
                    self._environment_runtime._begin_close()
            except BaseException as exc:
                fence_failure = exc

            current_task = asyncio.current_task()
            causes: list[BaseException] = []

            def capture_cleanup_failure(exc: BaseException) -> None:
                # Stopping a task can re-raise its already observed execution error.
                if exc is not failure and all(exc is not cause for cause in causes):
                    causes.append(exc)

            if fence_failure is not None:
                capture_cleanup_failure(fence_failure)

            def capture_pending_cancellation(exc: asyncio.CancelledError | None = None) -> bool:
                nonlocal cancellation
                if current_task is None or not current_task.cancelling():
                    return False
                if cancellation is None:
                    cancellation = exc or asyncio.CancelledError()
                while current_task.cancelling():
                    current_task.uncancel()
                return True

            capture_pending_cancellation(cancellation)

            async def finish_cleanup(awaitable: Awaitable[None]) -> None:
                try:
                    # Cleanup normally stays in the task that entered plugin and AnyIO scopes.
                    await awaitable
                except asyncio.CancelledError as exc:
                    if not capture_pending_cancellation(exc):
                        capture_cleanup_failure(exc)
                except BaseException as exc:
                    capture_cleanup_failure(exc)
                finally:
                    # Cleanup code may suppress or translate the injected CancelledError.
                    capture_pending_cancellation()

            # Repeated cancellation while draining the reader must not skip its producer.
            phase.set_attribute("a13n.phase.step", "responses")
            self._emitter.stop_consuming()
            await finish_cleanup(self._cancel_event_next_task())
            await finish_cleanup(self._stop_execution())
            phase.set_attribute("a13n.phase.step", "state_export")
            outcome = outcome or self._validated_outcome
            with CancelScope(shield=True):
                if outcome is not None:
                    # A validated middleware-owned result remains the state authority.
                    self._shutdown_state = outcome.state
                elif self._context is not None:
                    try:
                        self._shutdown_state = await self._context.export_state(self._latest_messages)
                    except BaseException as exc:
                        # The Host can diagnose export failure without losing the original
                        # execution error or preventing resource cleanup.
                        self._shutdown_state_error = exc
            phase.set_attribute("a13n.phase.step", "attachments")
            # Choose one cleanup owner before yielding: the last retained call may
            # finish while foreground cleanup is progressing.
            self._attachments_retained = self._context is not None and self._context._tool_executions.retained
            if not self._attachments_retained:
                await finish_cleanup(self._close_run_attachments())
            for source_failure in self._source_cleanup_failures:
                capture_cleanup_failure(source_failure)
            self._source_cleanup_failures.clear()

            phase.set_attribute("a13n.phase.step", "environment")
            await finish_cleanup(self._close_environment_lifecycle())
            self._emitter.close()
            if self._environment_event_task is not None:
                task = self._environment_event_task
                self._environment_event_task = None
                await finish_cleanup(_stop_environment_event_task(task))
            self._closed = True

            phase_status = "failed" if causes or self._shutdown_state_error is not None else "completed"
            record_span_metadata(
                phase,
                {
                    "phase.status": phase_status,
                    "finalize.cleanup_error_count": len(causes),
                    "finalize.state_export_failed": self._shutdown_state_error is not None,
                },
            )
            observe_output(
                phase,
                {
                    "state_available": self._shutdown_state is not None,
                    "cleanup_error_count": len(causes),
                    "state_export_failed": self._shutdown_state_error is not None,
                    "cancelled": cancellation is not None,
                },
                status=phase_status,
            )
            if phase_status == "failed":
                phase.set_status(StatusCode.ERROR)

        self._finish_observation(
            outcome=outcome,
            cancellation=cancellation,
            failure=failure,
            cleanup_failed=bool(causes) or (outcome is not None and failure is not None and cancellation is None),
        )

        if cancellation is not None:
            for cause in causes:
                cancellation.add_note(f"Harness cleanup also failed: {cause!r}")
            raise cancellation
        if causes:
            cleanup_error = RunCleanupError(
                "Harness run cleanup failed.",
                outcome=outcome,
                causes=tuple(causes),
            )
            if failure is not None and outcome is None:
                # Keep the primary exception catchable while retaining both cleanup
                # diagnostics and its original exception chain, including suppression.
                cleanup_error.__cause__ = failure.__cause__
                cleanup_error.__context__ = failure.__context__
                cleanup_error.__suppress_context__ = failure.__suppress_context__
                raise failure from cleanup_error
            raise cleanup_error

    def _finish_observation(
        self,
        *,
        outcome: HarnessRunResult[Any] | None,
        cancellation: asyncio.CancelledError | None,
        failure: BaseException | None,
        cleanup_failed: bool,
    ) -> None:
        observation = self._observation
        if observation is not None:
            if cancellation is not None:
                observed_outcome = "cancelled"
            elif cleanup_failed or failure is not None:
                observed_outcome = "failed"
            elif outcome is not None:
                observed_outcome = outcome.status
            else:
                observed_outcome = "cancelled"

            failure_code: str | None = None
            if cleanup_failed:
                failure_code = "run_cleanup_failed"
            elif observed_outcome == "failed" and outcome is not None and outcome.failure is not None:
                failure_code = outcome.failure.code
            elif observed_outcome == "failed" and isinstance(failure, HarnessError):
                failure_code = failure.code
            elif observed_outcome == "failed":
                failure_code = "run_unhandled"
            observation.record_output(outcome.output if outcome is not None else None, status=observed_outcome)
            observation.finish(
                outcome=observed_outcome,
                failure_code=failure_code,
                error=observed_outcome == "failed" or cleanup_failed,
            )

    async def _close_run_attachments(self) -> None:
        """Close collaborators claimed by finalized definition owners before Environment teardown."""
        if self._run_attachments_closed:
            return
        self._run_attachments_closed = True
        if self._context is not None:
            await self._context._close_run_cleanups()
