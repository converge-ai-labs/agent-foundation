"""Bounded model-attempt recovery and interrupted-history repair."""

from __future__ import annotations

import asyncio
import inspect
import random
import ssl
from collections.abc import Awaitable, Callable, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Literal

import httpx2
from pydantic_ai import RunContext
from pydantic_ai.exceptions import (
    ModelAPIError,
    ModelConnectionError,
    ModelContextWindowExceededError,
    ModelEmptyResponseError,
    ModelHTTPError,
    ModelQuotaExceededError,
    ModelRateLimitError,
    ModelServerError,
    ModelUnavailableError,
    RunCancelled,
    ToolFailed,
    UnexpectedModelBehavior,
    UsageLimitExceeded,
)
from pydantic_ai.messages import (
    AgentStreamEvent,
    BaseToolCallPart,
    BaseToolReturnPart,
    ModelMessage,
    ModelRequest,
    ModelResponse,
    ModelResponsePart,
    NativeToolCallPart,
    NativeToolReturnPart,
    PartDeltaEvent,
    PartEndEvent,
    PartStartEvent,
    RetryPromptPart,  # ty: ignore[deprecated]  # Preserve stored retry compatibility.
    TextPart,
    TextPartDelta,
    ThinkingPart,
    ToolCallPart,
    ToolReturnPart,
)
from pydantic_ai.tools import DeferredToolResult, DeferredToolResults, ToolApproved, ToolDenied

from a13n_harness.errors import HarnessError
from a13n_harness.input import RunInputValue
from a13n_harness.tools.deferred import DeferredToolRequests, DeferredToolResume

if TYPE_CHECKING:
    from a13n_harness.context import AgentContext

RecoveryPromptFactory = Callable[
    [BaseException, int, Sequence[ModelMessage]],
    RunInputValue | Awaitable[RunInputValue],
]

DEFAULT_RECOVERY_PROMPT = (
    "The previous model stream ended before the task finished. Continue from the available "
    "history and avoid repeating completed work. Continue unfinished text without repeating it; "
    "for structured output or a tool call, generate a complete new value or call, not a suffix. "
    "A tool operation may have partially or fully "
    "completed even when no result was recorded, so check the current state before retrying "
    "side-effecting work such as shell commands."
)

INTERRUPTED_TOOL_RESULT = (
    "No tool result was recorded because execution was interrupted. The operation may have "
    "partially or fully completed. Check the current state before deciding whether to retry it."
)


type ToolRecoveryMode = Literal["declared", "never", "always"]


@dataclass(slots=True)
class ToolRecoveryPlan:
    """One restored batch, its native continuation, and its remaining decisions."""

    mode: ToolRecoveryMode
    messages: tuple[ModelMessage, ...]
    pending: dict[str, ToolCallPart] = field(default_factory=dict)
    results: DeferredToolResults | None = None
    retained_requests: DeferredToolRequests | None = None
    native_results: dict[str, DeferredToolResult | Literal["skip"]] | None = None

    def resolve(self, declarations: Mapping[str, bool]) -> None:
        """Resolve this native batch once from its freshly prepared tool surface."""
        if self.native_results is None:
            return
        for call_id, call in tuple(self.pending.items()):
            if call.tool_name not in declarations or (self.mode == "declared" and not declarations[call.tool_name]):
                self.native_results[call_id] = ToolFailed(INTERRUPTED_TOOL_RESULT)
                self.pending.pop(call_id)
        self.native_results = None


def prepare_tool_recovery(
    messages: Sequence[ModelMessage], mode: ToolRecoveryMode, accepted: DeferredToolResume | None = None
) -> ToolRecoveryPlan:
    """Retain recorded results and resume only unanswered calls through native dispatch."""
    model_results = accepted.model_results() if accepted is not None else None
    supplied = dict(model_results.calls) if model_results is not None else {}
    if accepted is not None:
        assert model_results is not None
        for call_id, decision in model_results.approvals.items():
            if decision is False or isinstance(decision, ToolDenied):
                supplied[call_id] = ToolDenied() if decision is False else decision
    close_pending = mode == "never" and not supplied
    normalized, _ = normalize_interrupted_history(
        messages, close_pending_tools=close_pending, close_tool_calls=close_pending
    )
    plan = ToolRecoveryPlan(mode, normalized, retained_requests=accepted.requests if accepted is not None else None)
    if close_pending or not normalized:
        return plan
    response_index = next(
        (index for index in range(len(normalized) - 1, -1, -1) if isinstance(normalized[index], ModelResponse)),
        None,
    )
    if response_index is None:
        return plan
    response = normalized[response_index]
    assert isinstance(response, ModelResponse)
    if response.state == "suspended" and accepted is None:
        return plan
    result_parts = [
        part
        for message in normalized[response_index + 1 :]
        if isinstance(message, ModelRequest)
        for part in message.parts
    ]
    plan.pending = {call.tool_call_id: call for call in _missing_tool_calls(response, result_parts)}
    if plan.pending:
        # Native approval values select exact calls for validation and dispatch. The
        # Harness boundary separately enforces recovery policy and fresh approvals.
        plan.results = DeferredToolResults(approvals={call_id: ToolApproved() for call_id in plan.pending})
        for call_id, value in supplied.items():
            if call_id not in plan.pending:
                raise HarnessError("Retained deferred result is not pending.", code="deferred_state_invalid")
            plan.results.approvals.pop(call_id)
            plan.results.calls[call_id] = value
            plan.pending.pop(call_id)
        if mode == "never":
            for call_id in plan.pending:
                plan.results.approvals.pop(call_id)
                plan.results.calls[call_id] = ToolFailed(INTERRUPTED_TOOL_RESULT)
            plan.pending.clear()
        if accepted is not None:
            assert model_results is not None
            plan.results.metadata = deepcopy(model_results.metadata)
    return plan


@dataclass(slots=True)
class ModelRecoveryState:
    """Private logical-run budget, fenced to the active primary Agent invocation."""

    attempt_id: str | None = None
    consecutive_failures: int = 0
    request_error: BaseException | None = None
    output_limit_error: BaseException | None = None
    output_tool_names: tuple[str, ...] = ()
    context_replacement: tuple[ModelMessage, ...] | None = None
    context_recovery_pending: bool = False


@dataclass(frozen=True, slots=True)
class ContextRecoveryPolicy:
    """Native context-overflow recovery, independent of proactive compaction."""

    enabled: bool = True
    max_history_chars: int = 24_000
    preserve_history: bool = True

    def __post_init__(self) -> None:
        if self.max_history_chars < 2048:
            raise ValueError("max_history_chars must be at least 2048")


@dataclass(frozen=True, slots=True)
class ModelRecoveryPolicy:
    """Optional consecutive-failure attempt budget for interrupted model execution."""

    enabled: bool = False
    max_attempts: int = 5
    continuation_prompt: RunInputValue = DEFAULT_RECOVERY_PROMPT
    prompt_factory: RecoveryPromptFactory | None = None
    backoff_initial_seconds: float = 1.0
    backoff_max_seconds: float = 30.0
    retry_output_limit: bool = True

    def __post_init__(self) -> None:
        if self.max_attempts < 1:
            raise ValueError("max_attempts must be at least 1")
        if self.backoff_initial_seconds < 0 or self.backoff_max_seconds < 0:
            raise ValueError("recovery backoff values must not be negative")

    async def build_prompt(
        self,
        error: BaseException,
        attempt_index: int,
        messages: Sequence[ModelMessage],
        *,
        undispatched_tool_names: tuple[str, ...] = (),
    ) -> RunInputValue:
        if self.prompt_factory is None:
            if undispatched_tool_names and self.continuation_prompt == DEFAULT_RECOVERY_PROMPT:
                return (
                    f"{DEFAULT_RECOVERY_PROMPT}\n\n"
                    "The previous response reached its output token limit and its tool calls were not executed "
                    f"(tools: {', '.join(undispatched_tool_names)}). Do not repeat the same oversized calls. "
                    "Use smaller arguments per call, or split the work into steps such as chunked writes or "
                    "small edits where the available tools support them. If the operation cannot be split, "
                    "explain the limitation."
                )
            return self.continuation_prompt
        detached_messages = deepcopy(tuple(messages))
        value = self.prompt_factory(error, attempt_index, detached_messages)
        if inspect.isawaitable(value):
            value = await value
        return value

    def delay(self, attempt_index: int) -> float:
        """Use equal jitter so enabled backoff never becomes an immediate retry."""
        if self.backoff_initial_seconds == 0 or self.backoff_max_seconds == 0:
            return 0
        ceiling = min(
            self.backoff_initial_seconds * (2 ** max(0, attempt_index - 1)),
            self.backoff_max_seconds,
        )
        return random.uniform(ceiling / 2, ceiling)


@dataclass(slots=True)
class InterruptedResponseTracker:
    """Track response parts that are safe to retain after a stream interruption."""

    _parts: dict[int, ModelResponsePart] = field(default_factory=dict)
    _finalized_indices: set[int] = field(default_factory=set)
    _response_history_count: int | None = None
    _observed: bool = False

    def observe(self, event: AgentStreamEvent, *, response_history_count: int) -> None:
        """Observe a public response-part event at its model-response boundary."""
        if not isinstance(event, PartStartEvent | PartDeltaEvent | PartEndEvent):
            return
        self._select_response(response_history_count)
        self._observed = True
        if isinstance(event, PartStartEvent):
            self._observe_part(
                event.index,
                event.part,
                finalized=isinstance(event.part, BaseToolReturnPart),
            )
        elif isinstance(event, PartDeltaEvent):
            self._observe_delta(event.index, event)
        else:
            self._observe_part(event.index, event.part, finalized=True)

    def sanitize_output_limit(self, messages: Sequence[ModelMessage]) -> tuple[ModelMessage, ...]:
        """Discard ordinary calls rejected before dispatch, retaining safe partial output."""
        if not messages or not isinstance(messages[-1], ModelResponse):
            return tuple(messages)
        tail = messages[-1]
        # Native exceptions can leave an interrupted response without a finish reason.
        if tail.state == "suspended":
            return tuple(messages)
        if self._observed and self._response_history_count == len(messages) - 1:
            parts = self._safe_parts()
        else:
            parts = [part for part in tail.parts if isinstance(part, TextPart) and part.content]
        parts = [part for part in parts if not isinstance(part, ToolCallPart)]
        if not _native_parts_are_balanced(parts):
            parts = [part for part in parts if not isinstance(part, NativeToolCallPart | NativeToolReturnPart)]
        # Reasoning items need a surviving assistant successor on replay. Removing
        # rejected calls can leave a finalized reasoning item at the tail.
        while parts and isinstance(parts[-1], ThinkingPart):
            parts.pop()
        return (*messages[:-1], replace(tail, parts=parts, state="interrupted")) if parts else tuple(messages[:-1])

    def sanitize(self, messages: Sequence[ModelMessage]) -> tuple[ModelMessage, ...]:
        """Replace Pydantic's interrupted tail with observed text and finalized parts."""
        sanitized = list(messages)
        if not sanitized:
            return ()
        tail = sanitized[-1]
        if isinstance(tail, ModelResponse) and tail.finish_reason == "length" and tail.state != "suspended":
            return self.sanitize_output_limit(sanitized)
        if not isinstance(tail, ModelResponse) or tail.state != "interrupted":
            return tuple(sanitized)
        if not self._observed or self._response_history_count != len(sanitized) - 1 or not tail.parts:
            sanitized.pop()
            return tuple(sanitized)

        parts = self._safe_parts()
        if not parts:
            sanitized.pop()
        else:
            sanitized[-1] = replace(tail, parts=parts)
        return tuple(sanitized)

    def _select_response(self, response_history_count: int) -> None:
        if response_history_count == self._response_history_count:
            return
        self._parts.clear()
        self._finalized_indices.clear()
        self._response_history_count = response_history_count
        self._observed = False

    def _observe_part(self, index: int, part: ModelResponsePart, *, finalized: bool) -> None:
        if isinstance(part, TextPart):
            self._parts[index] = replace(part)
        elif isinstance(part, ThinkingPart | BaseToolCallPart | BaseToolReturnPart):
            self._parts[index] = part
        else:
            return
        if finalized:
            self._finalized_indices.add(index)
        else:
            self._finalized_indices.discard(index)

    def _observe_delta(self, index: int, event: PartDeltaEvent) -> None:
        delta = event.delta
        if not isinstance(delta, TextPartDelta):
            return
        existing = self._parts.get(index)
        if isinstance(existing, TextPart):
            self._parts[index] = delta.apply(existing)
        elif existing is None:
            self._parts[index] = TextPart(
                content=delta.content_delta,
                provider_name=delta.provider_name,
                provider_details=delta.provider_details,
            )

    def _safe_parts(self) -> list[ModelResponsePart]:
        safe: list[ModelResponsePart] = []
        for index in sorted(self._parts):
            part = self._parts[index]
            if isinstance(part, TextPart):
                if part.content:
                    safe.append(part)
            elif isinstance(part, ThinkingPart):
                if index in self._finalized_indices and (part.content or part.signature):
                    safe.append(part)
            elif isinstance(part, BaseToolCallPart | BaseToolReturnPart):
                if index in self._finalized_indices:
                    safe.append(part)
        return safe


def is_primary_output_limit(ctx: RunContext[AgentContext], response: ModelResponse) -> bool:
    """Recognize explicit primary truncation before structural validators or dispatch."""
    recovery = ctx.deps._model_recovery
    return (
        recovery.attempt_id is not None
        and ctx.run_id == recovery.attempt_id
        and response.state != "suspended"
        and response.finish_reason == "length"
    )


def normalize_interrupted_history(
    messages: Sequence[ModelMessage],
    *,
    response_tracker: InterruptedResponseTracker | None = None,
    close_pending_tools: bool = False,
    close_tool_calls: bool = True,
) -> tuple[tuple[ModelMessage, ...], int]:
    """Close interrupted calls, optionally including unanswered calls in restored history."""
    normalized = list(response_tracker.sanitize(messages) if response_tracker is not None else messages)
    if not normalized:
        return (), 0

    tail = normalized[-1]
    if isinstance(tail, ModelResponse) and (
        tail.state == "interrupted" or (close_pending_tools and tail.state != "suspended")
    ):
        if tail.state == "interrupted" and not _native_parts_are_balanced(tail.parts):
            # Native results have no portable synthetic closure. Discard the
            # native group, not independently recoverable text or ordinary calls.
            parts = [part for part in tail.parts if not isinstance(part, NativeToolCallPart | NativeToolReturnPart)]
            if not parts:
                normalized.pop()
                return tuple(normalized), 0
            tail = replace(tail, parts=parts)
            normalized[-1] = tail
        if not close_tool_calls:
            return tuple(normalized), 0
        missing = _missing_tool_calls(tail, ())
        if missing:
            normalized.append(ModelRequest(parts=[_failed_tool_result(call) for call in missing]))
        return tuple(normalized), len(missing)

    if isinstance(tail, ModelRequest) and (tail.state == "interrupted" or close_pending_tools):
        response_index = next(
            (index for index in range(len(normalized) - 2, -1, -1) if isinstance(normalized[index], ModelResponse)),
            None,
        )
        if response_index is None or not close_tool_calls:
            return tuple(normalized), 0
        response = normalized[response_index]
        assert isinstance(response, ModelResponse)
        if response.state == "suspended":
            return tuple(normalized), 0
        result_parts = [
            part
            for message in normalized[response_index + 1 :]
            if isinstance(message, ModelRequest)
            for part in message.parts
        ]
        missing = _missing_tool_calls(response, result_parts)
        if missing:
            normalized[-1] = replace(
                tail,
                parts=[*tail.parts, *(_failed_tool_result(call) for call in missing)],
            )
        return tuple(normalized), len(missing)

    return tuple(normalized), 0


def is_recoverable_model_failure(error: BaseException) -> bool:
    """Allow known transient failures; the caller owns model-boundary provenance."""
    if isinstance(error, HarnessError | RunCancelled | UsageLimitExceeded | asyncio.CancelledError):
        return False
    if isinstance(error, UnexpectedModelBehavior):
        # Retry the known empty-stream case, including its legacy form.
        return (
            isinstance(error, ModelEmptyResponseError) or type(error) is UnexpectedModelBehavior
        ) and error.message == "Streamed response ended without content or tool calls"
    if type(error) is ModelAPIError and error.message == "Streamed response ended without a `finish_reason`":
        return True
    if not isinstance(error, ModelAPIError | httpx2.HTTPError | ConnectionError | TimeoutError):
        return False

    transient = False
    seen: set[int] = set()
    cause: BaseException | None = error
    while cause is not None and id(cause) not in seen:
        seen.add(id(cause))
        if isinstance(cause, ssl.SSLCertVerificationError | ModelQuotaExceededError | ModelContextWindowExceededError):
            return False
        if isinstance(cause, httpx2.HTTPStatusError):
            try:
                body = cause.response.json()
            except (ValueError, httpx2.ResponseNotRead):
                body = None
            if cause.response.status_code not in {408, 429, 500, 502, 503, 504, 529} or _has_permanent_error_code(body):
                return False
            transient = True
        if isinstance(cause, ModelHTTPError):
            # Native HTTP errors also inherit a semantic category. Keep the
            # Harness status allowlist even for categories such as server errors.
            if cause.status_code not in {408, 429, 500, 502, 503, 504, 529} or _has_permanent_error_code(cause.body):
                return False
            transient = True
        if isinstance(
            cause,
            ModelConnectionError
            | ModelRateLimitError
            | ModelUnavailableError
            | ModelServerError
            | httpx2.TimeoutException
            | httpx2.NetworkError
            | httpx2.RemoteProtocolError
            | ConnectionError
            | TimeoutError,
        ):
            transient = True
        cause = cause.__cause__
    return transient


def _has_permanent_error_code(body: object) -> bool:
    """Read structured provider codes, never guess from arbitrary error prose."""
    if not isinstance(body, Mapping):
        return False
    error = body.get("error", body)
    if not isinstance(error, Mapping):
        return False
    return any(
        isinstance(code, str) and code in {"insufficient_quota", "billing_hard_limit_reached", "usage_limit_reached"}
        for code in (error.get("code"), error.get("type"))
    )


def _native_parts_are_balanced(parts: Sequence[object]) -> bool:
    pending: dict[str, str] = {}
    completed: set[str] = set()
    for part in parts:
        if isinstance(part, NativeToolCallPart):
            if part.tool_call_id in pending or part.tool_call_id in completed:
                return False
            pending[part.tool_call_id] = part.tool_name
        elif isinstance(part, NativeToolReturnPart):
            if pending.get(part.tool_call_id) != part.tool_name:
                return False
            del pending[part.tool_call_id]
            completed.add(part.tool_call_id)
    return not pending


def _missing_tool_calls(
    response: ModelResponse,
    result_parts: Sequence[object],
) -> list[ToolCallPart]:
    answered = {
        part.tool_call_id
        for part in result_parts
        if isinstance(part, ToolReturnPart | RetryPromptPart) and part.tool_call_id is not None  # ty: ignore[deprecated]  # Preserve stored retry compatibility.
    }
    return [part for part in response.parts if isinstance(part, ToolCallPart) and part.tool_call_id not in answered]


def _failed_tool_result(call: ToolCallPart) -> ToolReturnPart:
    return ToolReturnPart(
        tool_name=call.tool_name,
        tool_call_id=call.tool_call_id,
        content=INTERRUPTED_TOOL_RESULT,
        outcome="failed",
    )
