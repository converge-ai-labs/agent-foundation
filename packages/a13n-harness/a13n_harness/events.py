"""Ordered process-local Harness event envelopes and run-local extensions."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from hashlib import sha256
from typing import TYPE_CHECKING, Any, Literal, Protocol, runtime_checkable
from weakref import WeakKeyDictionary

from pydantic import BaseModel, ConfigDict, Field, JsonValue, TypeAdapter, field_validator, model_validator
from pydantic_ai import RunContext
from pydantic_ai.messages import AgentStreamEvent, CapabilityEvent, EnqueuedMessagesEvent, ModelRequest, UserContent

from a13n_harness.content import (
    ContentItem,
    ContentMetadata,
    content_items,
    project_input_content,
    request_input_content,
)

if TYPE_CHECKING:
    from a13n_harness.context import AgentContext

from a13n_harness._json import dump_json_bytes, redact_json
from a13n_harness.errors import RunError
from a13n_harness.result import HarnessRunResult

_EXTENSION_PAYLOAD_ADAPTER = TypeAdapter(JsonValue)
_MAX_EXTENSION_PAYLOAD_BYTES = 64 * 1024
MAX_FAILURE_DETAIL_CHARS = 2000
type HarnessExtensionKind = Literal[
    "context",
    "state",
    "recovery",
    "invocation",
    "delegation",
    "usage",
    "lifecycle",
    "tool",
    "tool_progress",
    "diagnostic",
]


type InputSource = Literal[
    "user",
    "steering",
    "context",
    "recovery",
    "async_subagent",
    "background_process",
    "envd_session",
    "parent_agent",
    "tool_execution",
]


@dataclass(kw_only=True)
class InputTextEvent(CapabilityEvent, namespace="a13n.input", name="text", dispatch="immediate"):
    """One source-typed text observation, separate from native model content."""

    input_id: str
    source: InputSource
    content: str
    metadata: ContentMetadata = field(default_factory=ContentMetadata)


@dataclass(kw_only=True)
class InputMediaEvent(CapabilityEvent, namespace="a13n.input", name="media", dispatch="immediate"):
    """One payload-free media observation belonging to an input group."""

    input_id: str
    source: InputSource
    content: dict[str, JsonValue]
    metadata: ContentMetadata = field(default_factory=lambda: ContentMetadata(media=True))


type InputEvent = InputTextEvent | InputMediaEvent


def input_events(
    content: str | Sequence[UserContent | ContentItem], *, source: InputSource, input_id: str
) -> list[InputEvent]:
    """Project an ordered input group without exposing provider content objects."""
    events: list[InputEvent] = []
    for item in content_items(content):
        projected = project_input_content(item)
        if projected is None:
            continue
        value, metadata = projected
        if isinstance(value, str):
            events.append(InputTextEvent(input_id=input_id, source=source, content=value, metadata=metadata))
        else:
            events.append(InputMediaEvent(input_id=input_id, source=source, content=value, metadata=metadata))
    return events


def enqueued_input_events(event: EnqueuedMessagesEvent) -> list[InputEvent]:
    """Project native delivered input identically for producer capture and public delivery."""
    observed: list[InputEvent] = []
    for message in event.messages:
        if not isinstance(message, ModelRequest):
            continue
        for part in request_input_content(message):
            # Realtime joins multiple inputs into one native request and retains only their part metadata.
            notification = (message.metadata or {}).get(
                "a13n.steering-source", (part.metadata.model_extra or {}).get("a13n.steering-source")
            )
            if notification == "user" and not part.metadata.display:
                continue
            source: InputSource = (
                notification
                if notification
                in {"async_subagent", "background_process", "envd_session", "parent_agent", "tool_execution"}
                else "steering"
            )
            observed.extend(input_events([part], source=source, input_id=event.enqueue_id))
    return observed


class HarnessExtensionEvent(BaseModel):
    """One small Harness-owned observation absent from Pydantic AI's event vocabulary."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: str = Field(default="1", min_length=1, max_length=32)
    kind: HarnessExtensionKind
    payload: JsonValue

    @field_validator("payload", mode="before")
    @classmethod
    def _bound_payload(cls, value: Any) -> JsonValue:
        validated = _EXTENSION_PAYLOAD_ADAPTER.validate_python(value, strict=True)
        sanitized = redact_json(validated)
        if len(dump_json_bytes(sanitized)) > _MAX_EXTENSION_PAYLOAD_BYTES:
            raise ValueError("Harness extension payload is too large")
        return sanitized


class _FirstPartyPayload(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class EnvironmentChangedPayload(_FirstPartyPayload):
    type: Literal["environment_changed"] = "environment_changed"
    sequence: int = Field(ge=1)
    kind: Literal["mounted", "replaced", "refreshed", "unmounted", "default_changed", "availability_changed"]
    status: Literal["unavailable", "session_replaced"] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    name: str | None
    previous_default: str | None
    current_default: str | None


class ModelRetryScheduledPayload(_FirstPartyPayload):
    """A continuation numbered within a failure streak, not a durable Host retry."""

    type: Literal["model_retry_scheduled"] = "model_retry_scheduled"
    attempt: int = Field(ge=2)
    max_attempts: int = Field(ge=2)
    delay_seconds: float = Field(ge=0, allow_inf_nan=False)
    reason: Literal["output_token_limit"] | None = None


class RunStartedPayload(_FirstPartyPayload):
    """The prepared logical Run has begun public iteration."""

    type: Literal["run_started"] = "run_started"


class ModelRequestStartedPayload(_FirstPartyPayload):
    type: Literal["model_request_started"] = "model_request_started"
    request_id: str = Field(pattern=r"^model-request-[1-9][0-9]*$", max_length=64)
    request_index: int = Field(ge=0)
    message_count: int = Field(ge=0)


class ModelRequestTransportPayload(_FirstPartyPayload):
    type: Literal["model_request_transport"] = "model_request_transport"
    request_id: str = Field(pattern=r"^model-request-[1-9][0-9]*$", max_length=64)
    request_index: int = Field(ge=0)
    transport: Literal["http", "websocket"]


class ModelRequestCompletedPayload(_FirstPartyPayload):
    type: Literal["model_request_completed"] = "model_request_completed"
    request_id: str = Field(pattern=r"^model-request-[1-9][0-9]*$", max_length=64)
    request_index: int = Field(ge=0)


class ModelRequestFailedPayload(_FirstPartyPayload):
    """`status_code` is the provider's HTTP status and `detail` its error message; another failure that `error_code`
    does not name has the exception type as `detail`."""

    type: Literal["model_request_failed"] = "model_request_failed"
    request_id: str = Field(pattern=r"^model-request-[1-9][0-9]*$", max_length=64)
    request_index: int = Field(ge=0)
    error_code: str = Field(pattern=r"^[a-z][a-z0-9_]*$", max_length=128)
    status_code: int | None = None
    detail: str | None = Field(default=None, max_length=MAX_FAILURE_DETAIL_CHARS)


class ContextSnapshotPayload(_FirstPartyPayload):
    type: Literal["context_snapshot"] = "context_snapshot"
    request_index: int = Field(ge=0)
    request_tokens: int = Field(ge=0)
    trigger_tokens: int = Field(gt=0)


class ContextOperationStartedPayload(_FirstPartyPayload):
    type: Literal["handoff_started", "compaction_started"]
    operation_id: str = Field(min_length=1, max_length=128)

    @model_validator(mode="after")
    def _validate_operation_id(self) -> ContextOperationStartedPayload:
        _require_context_operation_prefix(self.type, self.operation_id)
        return self


class ContextOperationPreparedPayload(_FirstPartyPayload):
    type: Literal["handoff_prepared"]
    operation_id: str = Field(min_length=1, max_length=128)
    summary_size: int = Field(ge=0)
    files_count: int = Field(ge=0, le=64)

    @model_validator(mode="after")
    def _validate_operation_id(self) -> ContextOperationPreparedPayload:
        _require_context_operation_prefix(self.type, self.operation_id)
        return self


class ContextOperationCompletedPayload(_FirstPartyPayload):
    type: Literal["handoff_completed", "compaction_completed"]
    operation_id: str = Field(min_length=1, max_length=128)

    @model_validator(mode="after")
    def _validate_operation_id(self) -> ContextOperationCompletedPayload:
        _require_context_operation_prefix(self.type, self.operation_id)
        return self


class ContextOperationFailedPayload(_FirstPartyPayload):
    type: Literal["handoff_failed", "compaction_failed"]
    operation_id: str = Field(min_length=1, max_length=128)
    failed_phase: str = Field(min_length=1, max_length=128)
    error_code: str = Field(pattern=r"^[a-z][a-z0-9_]*$", max_length=128)
    retryable: bool

    @model_validator(mode="after")
    def _validate_operation_id(self) -> ContextOperationFailedPayload:
        _require_context_operation_prefix(self.type, self.operation_id)
        return self


def _require_context_operation_prefix(event_type: str, operation_id: str) -> None:
    expected_prefix = "compaction-" if event_type.startswith("compaction_") else "handoff-"
    if not operation_id.startswith(expected_prefix):
        raise ValueError("context operation identity does not match its event type")


class TaskEventProjection(_FirstPartyPayload):
    id: str = Field(pattern=r"^task-[1-9][0-9]*$", max_length=64)
    version: int = Field(ge=1)
    subject: str = Field(min_length=1, max_length=512)
    active_form: str | None = Field(default=None, min_length=1, max_length=512)
    status: Literal["pending", "in_progress", "completed"]
    owner: str | None = Field(default=None, min_length=1, max_length=256)
    blocks: tuple[str, ...] = Field(default=(), max_length=256)
    blocked_by: tuple[str, ...] = Field(default=(), max_length=256)


class TaskChangedPayload(_FirstPartyPayload):
    type: Literal["task_changed"] = "task_changed"
    operation_id: str = Field(pattern=r"^task-change-[A-Za-z0-9_-]+$", max_length=128)
    task_state_version: int = Field(ge=1)
    reason: Literal[
        "created",
        "updated",
        "claimed",
        "completed",
        "dependency_updated",
        "provider_observed",
    ]
    task: TaskEventProjection


class InlineDelegationPayload(_FirstPartyPayload):
    type: Literal["inline_delegation"] = "inline_delegation"
    invocation_id: str = Field(pattern=r"^delegation-[A-Za-z0-9_-]+$", max_length=128)
    action: Literal["started", "completed", "failed"]
    child_instance_id: str = Field(min_length=1, max_length=128)
    subagent: str = Field(min_length=1, max_length=128)
    status: str = Field(min_length=1, max_length=128)
    parent_run_id: str = Field(min_length=1, max_length=256)
    parent_agent_instance_id: str = Field(min_length=1, max_length=256)
    parent_tool_call_id: str | None = Field(default=None, min_length=1, max_length=256)
    child_run_id: str | None = Field(default=None, min_length=1, max_length=256)

    @model_validator(mode="after")
    def _require_started_or_completed_child_run(self) -> InlineDelegationPayload:
        if self.action in {"started", "completed"} and self.child_run_id is None:
            raise ValueError("started and completed inline delegation events require child_run_id")
        return self


class SteeringInputEnqueuedPayload(_FirstPartyPayload):
    """One external steering input or Harness lifecycle notice accepted by the active Run."""

    type: Literal["steering_input_enqueued"] = "steering_input_enqueued"
    enqueue_id: str = Field(min_length=1, max_length=256)
    source: Literal[
        "external", "async_subagent", "background_process", "envd_session", "parent_agent", "tool_execution"
    ]
    references: tuple[str, ...] = Field(default=(), max_length=16)
    handoff_requested: bool = False

    @field_validator("references")
    @classmethod
    def _validate_references(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if any(not reference or len(reference) > 128 for reference in value):
            raise ValueError("steering references must be non-empty bounded strings")
        return value


class UsageReportPayload(_FirstPartyPayload):
    type: Literal["usage_report"] = "usage_report"
    report_id: str = Field(min_length=1, max_length=128)
    usage_id: str | None = Field(default=None, min_length=1, max_length=128)
    usage_sequence: int | None = Field(default=None, ge=0)
    reason: Literal["model_request", "provider", "terminal"]
    trigger_record_id: str | None = Field(default=None, min_length=1, max_length=128)
    chunk_index: int = Field(ge=0)
    chunk_count: int = Field(gt=0)
    records: tuple[dict[str, JsonValue], ...] = Field(max_length=128)

    @model_validator(mode="after")
    def _validate_chunk_position(self) -> UsageReportPayload:
        if self.chunk_index >= self.chunk_count:
            raise ValueError("usage report chunk_index must be lower than chunk_count")
        if not self.records:
            raise ValueError("usage report must contain at least one record")
        return self


MAX_CODEACT_OUTER_CALL_ID = 256


def codeact_outer_call_key(outer_call_id: str) -> str:
    """Capture the same bounded correlation key in diagnostics and display."""
    if len(outer_call_id) <= MAX_CODEACT_OUTER_CALL_ID:
        return outer_call_id
    return sha256(outer_call_id.encode()).hexdigest()


class CodeActExecutionStartedPayload(_FirstPartyPayload):
    type: Literal["codeact_execution_started"] = "codeact_execution_started"
    execution_id: str = Field(pattern=r"^codeact-[a-f0-9]{32}$", max_length=64)
    outer_tool_call_id: str = Field(min_length=1, max_length=MAX_CODEACT_OUTER_CALL_ID)
    outer_tool_call_id_hashed: bool = Field(default=False, exclude_if=lambda value: not value)
    kind: Literal["inline", "program"]
    source_digest: str = Field(pattern=r"^[a-f0-9]{64}$", max_length=64)
    source_alias: str | None = Field(default=None, min_length=1, exclude_if=lambda value: value is None)
    source_path: str | None = Field(default=None, min_length=1, max_length=4096)
    catalog_fingerprint: str = Field(pattern=r"^[a-f0-9]{64}$", max_length=64)


class CodeActToolCallStartedPayload(_FirstPartyPayload):
    type: Literal["codeact_tool_call_started"] = "codeact_tool_call_started"
    execution_id: str = Field(pattern=r"^codeact-[a-f0-9]{32}$", max_length=64)
    nested_tool_call_id: str = Field(min_length=1, max_length=128)
    ordinal: int = Field(gt=0)
    canonical_tool_name: str = Field(min_length=1, max_length=256)
    sandbox_tool_name: str = Field(min_length=1, max_length=256)


class CodeActToolCallCompletedPayload(_FirstPartyPayload):
    type: Literal["codeact_tool_call_completed"] = "codeact_tool_call_completed"
    execution_id: str = Field(pattern=r"^codeact-[a-f0-9]{32}$", max_length=64)
    nested_tool_call_id: str = Field(min_length=1, max_length=128)
    outcome: Literal["completed", "failed", "cancelled", "deferred", "paused"]
    duration_ms: int = Field(ge=0)
    value_bytes: int | None = Field(default=None, ge=0)
    error_type: str | None = Field(default=None, min_length=1, max_length=128)
    side_effect_uncertain: bool


class CodeActExecutionCompletedPayload(_FirstPartyPayload):
    type: Literal["codeact_execution_completed"] = "codeact_execution_completed"
    execution_id: str = Field(pattern=r"^codeact-[a-f0-9]{32}$", max_length=64)
    status: Literal["completed", "failed", "timed_out", "cancelled", "busy"]
    duration_ms: int = Field(ge=0)
    call_count: int = Field(ge=0)
    cumulative_bytes: int = Field(ge=0)
    error_type: str | None = Field(default=None, min_length=1, max_length=128)
    side_effect_uncertain: bool


class FileChangeProjection(_FirstPartyPayload):
    """One confirmed logical file mutation without content disclosure."""

    alias: str = Field(min_length=1)
    destination_alias: str | None = Field(default=None, min_length=1)
    path: str = Field(min_length=1, max_length=4096)
    action: Literal["created", "modified", "written", "deleted", "moved", "copied"]
    destination: str | None = Field(default=None, min_length=1, max_length=4096)

    @model_validator(mode="after")
    def _validate_destination(self) -> FileChangeProjection:
        if (self.destination is None) != (self.destination_alias is None):
            raise ValueError("a file destination needs both alias and path")
        if self.action == "moved" and self.destination_alias != self.alias:
            raise ValueError("a move must stay on the same mount")
        if (self.action in {"moved", "copied"}) != (self.destination is not None):
            raise ValueError("file move and copy changes require exactly one destination")
        return self


class FilesystemChangedValue(_FirstPartyPayload):
    """Bounded confirmed file changes produced by one Tool call."""

    changes: tuple[FileChangeProjection, ...] = Field(min_length=1, max_length=256)


class ToolExtraEventPayload(_FirstPartyPayload):
    """Generic typed envelope for one Tool-owned semantic observation."""

    type: Literal["tool_extra"] = "tool_extra"
    tool_call_id: str = Field(min_length=1, max_length=256)
    tool_name: str = Field(min_length=1, max_length=256)
    tool_id: str = Field(min_length=1, max_length=256)
    name: str = Field(pattern=r"^[a-z][a-z0-9]*(?:[._-][a-z0-9]+)*$", max_length=256)
    value: JsonValue


class ToolProgressPayload(_FirstPartyPayload):
    """Live telemetry correlated with one tool call."""

    tool_call_id: str = Field(min_length=1)
    progress: float | None = Field(default=None, allow_inf_nan=False)
    total: float | None = Field(default=None, allow_inf_nan=False)
    message: str | None = Field(default=None, max_length=512)


type FirstPartyEventPayload = (
    EnvironmentChangedPayload
    | ModelRetryScheduledPayload
    | RunStartedPayload
    | ModelRequestStartedPayload
    | ModelRequestCompletedPayload
    | ModelRequestTransportPayload
    | ModelRequestFailedPayload
    | ContextSnapshotPayload
    | ContextOperationStartedPayload
    | ContextOperationPreparedPayload
    | ContextOperationCompletedPayload
    | ContextOperationFailedPayload
    | TaskChangedPayload
    | InlineDelegationPayload
    | SteeringInputEnqueuedPayload
    | UsageReportPayload
    | CodeActExecutionStartedPayload
    | CodeActToolCallStartedPayload
    | CodeActToolCallCompletedPayload
    | CodeActExecutionCompletedPayload
    | ToolExtraEventPayload
    | ToolProgressPayload
)


@runtime_checkable
class AgentStreamEventProtocol(Protocol):
    """Minimal runtime surface shared by native and extended Pydantic AI stream events."""

    @property
    def event_kind(self) -> str: ...


type HarnessEventValue = AgentStreamEvent | AgentStreamEventProtocol | HarnessExtensionEvent


@dataclass(frozen=True, slots=True)
class HarnessEvent:
    """A public event correlated to one Thread and Harness Run."""

    thread_id: str
    run_id: str
    sequence: int
    occurred_at: datetime
    event: HarnessEventValue

    def __post_init__(self) -> None:
        if (
            not isinstance(self.thread_id, str)
            or not self.thread_id.strip()
            or not isinstance(self.run_id, str)
            or not self.run_id.strip()
            or not isinstance(self.sequence, int)
            or self.sequence < 0
        ):
            raise ValueError("Harness event correlation is invalid")


@dataclass(eq=False, slots=True, weakref_slot=True)
class _ChildEventProvenanceToken:
    pass


@dataclass(frozen=True, slots=True)
class _ChildEventProvenance:
    thread_id: str
    run_id: str
    sequence: int


@dataclass(frozen=True, slots=True)
class _ForwardedChildEvent(HarnessEvent):
    """Private child envelope carrying an opaque provenance lookup token."""

    _child_provenance_token: _ChildEventProvenanceToken = field(repr=False, compare=False)


@dataclass(frozen=True, slots=True)
class HarnessRunResultEvent[OutputT]:
    """The sole terminal stream event, emitted only after teardown succeeds."""

    thread_id: str
    run_id: str
    sequence: int
    occurred_at: datetime
    result: HarnessRunResult[OutputT]

    def __post_init__(self) -> None:
        if (
            not isinstance(self.thread_id, str)
            or not self.thread_id.strip()
            or not isinstance(self.run_id, str)
            or not self.run_id.strip()
            or not isinstance(self.sequence, int)
            or self.sequence < 0
        ):
            raise ValueError("Harness result event correlation is invalid")
        if not isinstance(self.result, HarnessRunResult):
            raise TypeError("Harness result event requires HarnessRunResult")
        if self.result.thread_id != self.thread_id or self.result.run_id != self.run_id:
            raise ValueError("Harness result event correlation must match its result")


type HarnessStreamEvent[OutputT] = HarnessEvent | HarnessRunResultEvent[OutputT]


@runtime_checkable
class HarnessEventEmitter(Protocol):
    """Run-local path for Harness extensions into the canonical stream."""

    async def emit(self, event: HarnessExtensionEvent | CapabilityEvent) -> None: ...


async def emit_harness_event(
    emitter: HarnessEventEmitter,
    *,
    kind: HarnessExtensionKind,
    payload: FirstPartyEventPayload,
) -> None:
    """Emit one first-party event from a validated typed payload."""
    await emitter.emit(
        HarnessExtensionEvent(
            kind=kind,
            payload=payload.model_dump(mode="json"),
        )
    )


async def emit_capability_event(ctx: RunContext[AgentContext], event: CapabilityEvent) -> None:
    """ACP runs Host tools without a native model loop or its event buffer."""
    if isinstance(ctx, RunContext) and ctx._event_stream_buffer is None:
        await ctx.deps.events.emit(event)
    else:
        await ctx.emit(event)


async def emit_tool_event(
    ctx: RunContext[AgentContext],
    *,
    tool_id: str,
    name: str,
    value: BaseModel,
) -> None:
    """Emit one typed Tool-owned observation correlated to the active call."""
    if not ctx.tool_call_id or not ctx.tool_name:
        raise RunError("A Tool extra event requires active Tool correlation.", code="event_invalid")
    payload = ToolExtraEventPayload(
        tool_call_id=ctx.tool_call_id,
        tool_name=ctx.tool_name,
        tool_id=tool_id,
        name=name,
        value=value.model_dump(mode="json"),
    )
    await emit_harness_event(ctx.deps.events, kind="tool", payload=payload)


class _ChildEventForwarder:
    """Private proof that events were consumed from one exact child stream."""

    def __init__(self, parent: _RunEventEmitter, child: _RunEventEmitter) -> None:
        self._parent = parent
        self._child = child
        self._last_sequence_by_run: dict[str, int] = {}
        self._closed = False

    async def forward(self, event: HarnessEvent) -> None:
        if self._closed:
            raise RunError("The child event forwarder is closed.", code="child_event_invalid")
        if not isinstance(event, HarnessEvent) or event.sequence < 0:
            raise RunError("Forwarded child event is invalid.", code="child_event_invalid")
        if event.run_id == self._child.run_id:
            if event.thread_id != self._child.thread_id:
                raise RunError("Forwarded child event provenance is invalid.", code="child_event_invalid")
        elif not self._child.is_registered_child(event.run_id, event.thread_id):
            raise RunError("Forwarded child event provenance is invalid.", code="child_event_invalid")
        previous = self._last_sequence_by_run.get(event.run_id)
        if previous is not None and event.sequence <= previous:
            raise RunError("Forwarded child event sequence is invalid.", code="child_event_invalid")
        self._last_sequence_by_run[event.run_id] = event.sequence
        await self._parent._forward_from_child(event, source=self._child)

    def close(self) -> None:
        self._closed = True


class _RunEventEmitter:
    """Bounded queue consumed concurrently with the active Pydantic event iterator."""

    def __init__(
        self,
        thread_id: str,
        run_id: str,
        *,
        capacity: int = 64,
        observer: Callable[[HarnessEvent], None] | None = None,
    ) -> None:
        self.observer = observer
        self._producer_sequence = 0
        self.thread_id = thread_id
        self.run_id = run_id
        self._queue: asyncio.Queue[HarnessExtensionEvent | HarnessEvent] = asyncio.Queue(maxsize=capacity)
        self._child_runs: dict[str, str] = {}
        self._child_provenance_by_token: WeakKeyDictionary[_ChildEventProvenanceToken, _ChildEventProvenance] = (
            WeakKeyDictionary()
        )
        self._consumer_started = False
        self._producer_stopped = asyncio.Event()
        self._producer_stopped.set()
        self._closed = False

    async def emit(self, event: HarnessExtensionEvent | CapabilityEvent) -> None:
        if self._closed:
            from a13n_harness.tool_execution import _OWNED_TOOL_EXECUTION

            if _OWNED_TOOL_EXECUTION.get():
                # Detached execution reports completion through its runtime;
                # the original conversation stream is already terminal.
                return
            raise RunError("The Harness event emitter is closed.", code="event_emitter_closed")
        if isinstance(event, CapabilityEvent):
            # Harness preparation hooks precede Pydantic AI's native event buffer.
            # Keep typed Capability observations in the same producer-owned stream.
            self.observe(event)
            await self._put(self.envelope(event, sequence=0))
            return
        if not isinstance(event, HarnessExtensionEvent):
            raise RunError("Harness extension event is invalid.", code="event_invalid")
        try:
            validated = HarnessExtensionEvent.model_validate(event.model_dump(), strict=True)
        except ValueError as exc:
            raise RunError("Harness extension event is invalid.", code="event_invalid") from exc
        if (
            validated.kind == "lifecycle"
            and isinstance(validated.payload, dict)
            and validated.payload.get("type") == "run_started"
        ):
            raise RunError("Run start is owned by Harness.", code="event_invalid")
        self.observe(validated)
        await self._put(validated)

    def observe(self, event: AgentStreamEvent | HarnessExtensionEvent) -> None:
        """Synchronously observe production, independently of public delivery cursors."""
        if self.observer is not None:
            self._producer_sequence += 1
            self.observer(
                HarnessEvent(
                    thread_id=self.thread_id,
                    run_id=self.run_id,
                    sequence=self._producer_sequence,
                    occurred_at=datetime.now(UTC),
                    event=event,
                )
            )

    def observe_input(self, event: EnqueuedMessagesEvent) -> None:
        """Capture delivered Harness input once, at canonical history acceptance."""
        for observed in enqueued_input_events(event):
            self.observe(observed)

    def bind_child(self, child: _RunEventEmitter) -> _ChildEventForwarder:
        """Create a private forwarding proof for one exact child stream emitter."""
        if (
            self._closed
            or child._closed
            or child is self
            or not child.run_id.strip()
            or child.run_id == self.run_id
            or child.thread_id == self.thread_id
        ):
            raise RunError("Inline child correlation is invalid.", code="child_event_invalid")
        self._child_runs[child.run_id] = child.thread_id
        child.observer = self.observer
        return _ChildEventForwarder(self, child)

    async def _forward_from_child(self, event: HarnessEvent, *, source: _RunEventEmitter) -> None:
        if self._closed:
            raise RunError("The Harness event emitter is closed.", code="event_emitter_closed")
        if event.run_id == source.run_id:
            if event.thread_id != source.thread_id:
                raise RunError("Forwarded child event is invalid.", code="child_event_invalid")
        elif not source.is_registered_child(event.run_id, event.thread_id):
            raise RunError("Forwarded child event is invalid.", code="child_event_invalid")
        self._child_runs[event.run_id] = event.thread_id
        token = _ChildEventProvenanceToken()
        self._child_provenance_by_token[token] = _ChildEventProvenance(
            thread_id=event.thread_id,
            run_id=event.run_id,
            sequence=event.sequence,
        )
        await self._put(
            _ForwardedChildEvent(
                thread_id=event.thread_id,
                run_id=event.run_id,
                sequence=event.sequence,
                occurred_at=event.occurred_at,
                event=event.event,
                _child_provenance_token=token,
            )
        )

    def take_child_provenance(self, event: HarnessEvent) -> _ChildEventProvenance | None:
        if not isinstance(event, _ForwardedChildEvent):
            return None
        return self._child_provenance_by_token.pop(event._child_provenance_token, None)

    def is_registered_child(self, run_id: str, thread_id: str) -> bool:
        return self._child_runs.get(run_id) == thread_id

    def start_consuming(self) -> None:
        if self._closed:
            raise RunError("The Harness event emitter is closed.", code="event_emitter_closed")
        self._consumer_started = True
        self._producer_stopped.clear()

    def stop_consuming(self) -> None:
        self._consumer_started = False
        self._producer_stopped.set()

    async def _put(self, event: HarnessExtensionEvent | HarnessEvent) -> None:
        if self._consumer_started:
            put = asyncio.create_task(self._queue.put(event))
            stopped = asyncio.create_task(self._producer_stopped.wait())
            try:
                done, _ = await asyncio.wait({put, stopped}, return_when=asyncio.FIRST_COMPLETED)
                if put in done:
                    put.result()
                    return
                raise RunError(
                    "The Harness event consumer stopped before accepting an event.",
                    code="event_emitter_closed" if self._closed else "event_consumer_stopped",
                )
            finally:
                for task in (put, stopped):
                    if not task.done():
                        task.cancel()
                await asyncio.gather(put, stopped, return_exceptions=True)
            return
        try:
            self._queue.put_nowait(event)
        except asyncio.QueueFull as exc:
            raise RunError("The Harness event buffer is full.", code="event_buffer_full") from exc

    async def next(self) -> HarnessExtensionEvent | HarnessEvent:
        return await self._queue.get()

    def get_nowait(self) -> HarnessExtensionEvent | HarnessEvent:
        return self._queue.get_nowait()

    def empty(self) -> bool:
        return self._queue.empty()

    def close(self) -> None:
        self._closed = True
        self._consumer_started = False
        self._child_provenance_by_token.clear()
        self._producer_stopped.set()

    def envelope(self, event: HarnessExtensionEvent | CapabilityEvent, *, sequence: int) -> HarnessEvent:
        return HarnessEvent(
            thread_id=self.thread_id,
            run_id=self.run_id,
            sequence=sequence,
            occurred_at=datetime.now(UTC),
            event=event,
        )
