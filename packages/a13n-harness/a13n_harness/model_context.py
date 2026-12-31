"""Typed dynamic model-context projection and its single request commit boundary."""

from __future__ import annotations

import sys
from collections.abc import Awaitable, Callable, Iterable
from copy import copy, deepcopy
from dataclasses import dataclass, field, replace
from enum import StrEnum
from hashlib import sha256
from typing import TYPE_CHECKING, Literal, Protocol, cast

from pydantic_ai import ModelRetry, RunContext
from pydantic_ai.capabilities import AbstractCapability, CapabilityOrdering, CombinedCapability, WrapModelRequestHandler
from pydantic_ai.messages import (
    BaseToolCallPart,
    BaseToolReturnPart,
    CachePoint,
    ModelMessage,
    ModelRequest,
    ModelResponse,
    RetryFeedbackPart,
    RetryPromptPart,
    TextContent,
    ToolCallPart,
    ToolReturnPart,
    UserContent,
    UserPromptPart,
)
from pydantic_ai.models import Model, ModelRequestContext, ModelRequestParameters
from pydantic_ai.models._prompt_cache import snap_cache_setting, split_cache_setting
from pydantic_ai.models.wrapper import WrapperModel
from pydantic_ai.settings import CacheConfig, ModelSettings, merge_model_settings

from a13n_harness.content import (
    ContentItem,
    ContentMetadata,
    annotate_prompt,
    replace_request_parts,
    request_input_content,
    request_parts,
)
from a13n_harness.context import AgentContext
from a13n_harness.context_breakdown import ContextGroupName
from a13n_harness.errors import DefinitionError
from a13n_harness.events import input_events

if TYPE_CHECKING:
    from pydantic_ai.models.anthropic import AnthropicModelSettings

MODEL_CONTEXT_COORDINATOR_CAPABILITY_ID = "a13n.model-context-coordinator"
_MAX_BLOCKS = 128
_MAX_SOURCE_ID_LENGTH = 256
_MAX_BLOCK_BYTES = 2 * 1024 * 1024
_MAX_AGGREGATE_BYTES = 2 * 1024 * 1024


def user_prompt_content(part: UserPromptPart) -> list[UserContent]:
    """Observe native content, making plain text metadata-capable without editing history."""
    items = [part.content] if isinstance(part.content, str) else part.content
    return [TextContent(item) if isinstance(item, str) else item for item in items]


class ModelContextRequestKind(StrEnum):
    """Eligible semantic request boundaries."""

    INPUT = "input"
    TOOL_RESULTS = "tool_results"


class ModelContextInputOrigin(StrEnum):
    """Provenance of an input boundary when the producer makes it explicit."""

    USER = "user"
    ENQUEUE = "enqueue"
    ACP_PROMPT = "acp_prompt"
    REALTIME_SESSION = "realtime_session"
    REALTIME_TURN = "realtime_turn"


class ModelContextPlacement(StrEnum):
    """The two structurally safe locations for projected blocks."""

    INPUT_PREAMBLE = "input_preamble"
    REQUEST_EPILOGUE = "request_epilogue"


@dataclass(frozen=True, slots=True)
class ModelContextHistory:
    """Detached, read-only facts about context still retained at this boundary.

    Presence and latest-hash comparisons are observations, never emission policies.
    Querying does not reserve a block or establish a delivery watermark.
    """

    _entries: tuple[tuple[str, str | None, str], ...] = ()
    _unordered: frozenset[tuple[str, str | None]] = frozenset()

    def __post_init__(self) -> None:
        object.__setattr__(self, "_entries", tuple(self._entries))
        object.__setattr__(self, "_unordered", frozenset(self._unordered))

    @classmethod
    def from_messages(cls, messages: list[ModelMessage]) -> ModelContextHistory:
        entries: list[tuple[str, str | None, str]] = []
        for message in messages:
            if not isinstance(message, ModelRequest):
                continue
            for item in request_input_content(message):
                source = item.metadata.source_id
                marker = (item.metadata.model_extra or {}).get("model_context")
                if source is None or not isinstance(marker, dict):
                    continue
                key = marker.get("key")
                if key is not None and not isinstance(key, str):
                    continue
                value = item.value.content if isinstance(item.value, TextContent) else item.value
                if isinstance(value, str):
                    digest = sha256(value.encode("utf-8")).hexdigest()
                    if marker.get("sha256") == digest:
                        entries.append((source, key, digest))
        return cls(tuple(entries))

    @classmethod
    def from_blocks(
        cls,
        blocks: tuple[ModelContextBlock, ...],
        *,
        unordered: frozenset[tuple[str, str | None]] = frozenset(),
    ) -> ModelContextHistory:
        """Observe confirmed content; unsettled delivery can leave latest order unknown."""
        return cls(tuple((block.source_id, block.key, block.content_hash) for block in blocks), unordered)

    def contains(self, block: ModelContextBlock) -> bool:
        """Whether this source/key/content hash occurs anywhere in retained context."""
        return (block.source_id, block.key, block.content_hash) in self._entries

    def has_identity(self, source_id: str, key: str | None) -> bool:
        """Whether this source and key occur in retained context."""
        return any((source, block_key) == (source_id, key) for source, block_key, _ in self._entries)

    def matches_latest(self, block: ModelContextBlock) -> bool:
        """Compare with the most recent same-identity hash; absent or unknown is false."""
        identity = (block.source_id, block.key)
        if identity in self._unordered:
            return False
        latest_hash = next(
            (digest for source, key, digest in reversed(self._entries) if (source, key) == identity),
            None,
        )
        return latest_hash == block.content_hash


@dataclass
class _NoticeBoundary:
    """Transient evidence for the current append. Never stored in messages or portable state."""

    results: tuple[ToolReturnPart, ...] = ()
    completion_ids: frozenset[str] = frozenset()
    result_call_ids: tuple[str, ...] = ()
    confirmations: list[tuple[ModelContextBlock | None, Callable[[], None]]] = field(default_factory=list)
    receipt_statuses: tuple[tuple[str, str], ...] = ()

    @classmethod
    def from_request(cls, message: ModelRequest) -> _NoticeBoundary:
        completion_ids = set()
        for item in request_input_content(message):
            extra = item.metadata.model_extra or {}
            if extra.get("notice_kind", item.metadata.source_id) == "tool_execution.completion":
                ids = extra.get("execution_ids")
                if isinstance(ids, list):
                    completion_ids.update(value for value in ids if isinstance(value, str))
        return cls.from_results((p for p in message.parts if isinstance(p, ToolReturnPart)), completion_ids)

    @classmethod
    def from_results(cls, parts: Iterable[ToolReturnPart], completion_ids: Iterable[str] = ()) -> _NoticeBoundary:
        from a13n_harness.capabilities._skill_checkpoint import is_skill_checkpoint_return

        # Keep middleware detached from canonical messages. Other tool results can
        # contain large media or arbitrary Python values; only their call IDs matter.
        results = []
        calls = []
        for part in parts:
            if part.outcome != "success" or is_skill_checkpoint_return(part):
                continue
            calls.append(part.tool_call_id)
            value = part.content
            if isinstance(value, dict) and (
                part.tool_name in ("note_write", "note_delete", "task_create", "task_update")
                or value.get("type") == "tool_execution_receipt"
            ):
                results.append(ToolReturnPart(part.tool_name, deepcopy(value), part.tool_call_id))
        return cls(tuple(results), frozenset(completion_ids), tuple(calls))


class _RunNoticeState[T]:
    """One source's last confirmed observation in this logical Run, across native attempts."""

    def __init__(self) -> None:
        self.previous: T | None = None
        self._prepared = self._confirmed = 0

    def observe(self, request: ModelContextProjectionRequest, current: T, block: ModelContextBlock | None) -> None:
        self._prepared += 1
        revision = self._prepared

        def confirm() -> None:
            # Concurrent Live tool sends can settle in a different order.
            if revision > self._confirmed:
                self._confirmed = revision
                self.previous = current

        request._notices.confirmations.append((block, confirm))


@dataclass(frozen=True, slots=True)
class ModelContextProjectionRequest:
    """Detached description of the current eligible model request."""

    kind: ModelContextRequestKind
    input_origin: ModelContextInputOrigin | None = None
    realtime_text: str | None = field(default=None, kw_only=True)
    tool_call_ids: tuple[str, ...] = ()
    history: ModelContextHistory = field(default_factory=ModelContextHistory)
    _notices: _NoticeBoundary = field(default_factory=_NoticeBoundary, repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "tool_call_ids", tuple(self.tool_call_ids))


@dataclass(frozen=True, slots=True)
class ModelContextBlock:
    """One source-owned context block awaiting structural placement."""

    source_id: str
    placement: ModelContextPlacement
    content: str
    memory_mount: str | None = None
    context_group: ContextGroupName | None = None
    key: str | None = None
    scope: Literal["durable", "request"] = "durable"

    @property
    def content_hash(self) -> str:
        """SHA-256 of the complete rendered UTF-8 text, shared by comparison and metadata."""
        return sha256(self.content.encode("utf-8")).hexdigest()

    def content_item(self) -> ContentItem:
        metadata = ContentMetadata.model_validate(
            {
                "display": False,
                "source_id": self.source_id,
                "model_context": {
                    "key": self.key,
                    "placement": self.placement.value,
                    "sha256": self.content_hash,
                },
            }
        )
        if self.memory_mount is not None:
            metadata = metadata.model_copy(update={"memory_mount": self.memory_mount})
        if self.context_group is not None:
            metadata = metadata.model_copy(update={"context_group": self.context_group})
        return ContentItem(self.content, metadata)


@dataclass(frozen=True, slots=True)
class ModelContextProjection:
    """An immutable ordered set of projected blocks."""

    blocks: tuple[ModelContextBlock, ...] = ()

    _confirmations: tuple[tuple[ModelContextBlock | None, Callable[[], None]], ...] = field(
        default=(), repr=False, compare=False
    )

    def _confirm(self, delivered: tuple[ModelContextBlock, ...]) -> None:
        for block, confirm in self._confirmations:
            if block is None or block in delivered:
                confirm()

    def __post_init__(self) -> None:
        object.__setattr__(self, "blocks", tuple(self.blocks))


ModelContextNext = Callable[[ModelContextProjectionRequest], Awaitable[ModelContextProjection]]


class ModelContextMiddleware(Protocol):
    """Fresh Host middleware around one run's default projection chain."""

    async def wrap_model_context(
        self,
        ctx: AgentContext,
        request: ModelContextProjectionRequest,
        handler: ModelContextNext,
    ) -> ModelContextProjection: ...


class AbstractModelContextCapability(AbstractCapability[AgentContext]):
    """Capability subtype that transforms detached dynamic model context."""

    async def wrap_model_context(
        self,
        ctx: RunContext[AgentContext],
        request: ModelContextProjectionRequest,
        handler: ModelContextNext,
    ) -> ModelContextProjection:
        return await handler(request)


@dataclass(init=False)
class ModelContextCoordinatorCapability(AbstractCapability[AgentContext]):
    """Classify, resolve, validate, and commit exactly one request overlay."""

    id = MODEL_CONTEXT_COORDINATOR_CAPABILITY_ID

    def __init__(self) -> None:
        self._request_blocks: tuple[ModelContextBlock, ...] = ()
        self._request_confirmations: tuple[Callable[[], None], ...] = ()
        self._request_events_emitted = False
        self._cache_point: CachePoint | None = None
        self._retain_request_blocks = False
        self._sent_request_tail: _PromptPart | None = None
        self._attempt_responded = False

    async def for_run(self, ctx: RunContext[AgentContext]) -> AbstractCapability[AgentContext]:
        if ctx.realtime:
            return CombinedCapability([])
        return ModelContextCoordinatorCapability()

    def get_ordering(self) -> CapabilityOrdering:
        return CapabilityOrdering(position="innermost")

    async def prepare_model_request(
        self, ctx: RunContext[AgentContext], request_context: ModelRequestContext
    ) -> ModelRequestContext:
        # Foreground or background replacement may have committed since the before hook;
        # resolve defaults against the actual attempt model, including on fallback.
        request_context = await _detach_compacted_remote_history(ctx, request_context)
        self._cache_point = None
        self._retain_request_blocks = False
        self._sent_request_tail = None
        self._attempt_responded = False
        if not self._request_blocks:
            return request_context
        # Background compaction can replace the projection before the first attempt.
        if not self._request_events_emitted:
            self._request_events_emitted = True
            for confirm in self._request_confirmations:
                confirm()
            await _emit_context_input(ctx, self._request_blocks)
        self._retain_request_blocks = _requires_retained_request_context(request_context)
        if self._retain_request_blocks or not _has_conversation_content(request_context.messages):
            return request_context
        self._cache_point, settings = _request_tail_cache(request_context)
        return replace(request_context, model_settings=settings)

    def get_wrapper_model(self, model: Model) -> Model | None:
        if self._request_blocks:
            return _RequestContextModel(
                model,
                self._request_blocks,
                self._cache_point,
                on_tail=self._record_sent_tail if self._retain_request_blocks else None,
            )
        return None

    def _record_sent_tail(self, tail: _PromptPart) -> None:
        self._sent_request_tail = tail

    def _commit_retained_request_tail(self, messages: list[ModelMessage]) -> None:
        if not self._retain_request_blocks or self._sent_request_tail is None:
            return
        if not messages or not isinstance(final := messages[-1], ModelRequest):
            return
        tail, items = self._sent_request_tail
        messages[-1] = annotate_prompt(replace(final, parts=(*final.parts, tail)), len(final.parts), items)
        self._sent_request_tail = None

    async def after_model_request(
        self,
        ctx: RunContext[AgentContext],
        *,
        request_context: ModelRequestContext,
        response: ModelResponse,
    ) -> ModelResponse:
        del ctx, request_context
        self._attempt_responded = True
        return response

    async def wrap_model_request(
        self,
        ctx: RunContext[AgentContext],
        *,
        request_context: ModelRequestContext,
        handler: WrapModelRequestHandler,
    ) -> ModelResponse:
        try:
            response = await handler(request_context)
        except ModelRetry:
            if self._attempt_responded:
                self._commit_retained_request_tail(ctx.messages)
            raise
        self._commit_retained_request_tail(ctx.messages)
        return response

    async def before_model_request(
        self,
        ctx: RunContext[AgentContext],
        request_context: ModelRequestContext,
    ) -> ModelRequestContext:
        from a13n_harness.capabilities.context import (
            CompactionCapability,
            _restore_compacted_state,
        )
        from a13n_harness.compaction import COMPACTION_CAPABILITY_ID

        self._request_blocks = ()
        self._request_confirmations = ()
        self._request_events_emitted = False
        self._cache_point = None
        self._retain_request_blocks = False
        self._sent_request_tail = None
        self._attempt_responded = False
        compaction = ctx.capabilities.get(COMPACTION_CAPABILITY_ID)
        if ctx.deps._compacting or (isinstance(compaction, CompactionCapability) and compaction.generating_summary):
            return request_context
        if _requires_exact_boundary(ctx, request_context.messages) or _requires_exact_boundary(ctx, ctx.messages):
            return request_context

        request_context = await _restore_compacted_state(ctx, request_context)
        original_request = _projection_boundary(ctx.messages, request_context.messages)
        if original_request is None:
            return request_context
        request = _classify_request(original_request)
        if request is None:
            return request_context

        request = replace(
            request,
            history=ModelContextHistory.from_messages(ctx.messages),
            _notices=_NoticeBoundary.from_request(original_request),
        )
        projection = await _project_model_context(ctx, request)
        committed = _persist_projection(ctx.messages, request_context.messages, original_request, request, projection)
        if committed is None:
            return request_context
        durable_blocks = tuple(block for block in projection.blocks if block.scope == "durable")
        self._request_blocks = tuple(block for block in projection.blocks if block.scope == "request")
        self._request_confirmations = tuple(
            confirm for block, confirm in projection._confirmations if block in self._request_blocks
        )
        projection._confirm(durable_blocks)
        await _emit_context_input(ctx, durable_blocks)
        return _replace_messages(request_context, committed)


async def _emit_context_input(ctx: RunContext[AgentContext], blocks: tuple[ModelContextBlock, ...]) -> None:
    for event in input_events(
        [block.content_item() for block in blocks],
        source="context",
        input_id=f"context-{ctx.run_id}-{ctx.run_step}",
    ):
        await ctx.emit(event)


async def _project_model_context(
    ctx: RunContext[AgentContext], request: ModelContextProjectionRequest
) -> ModelContextProjection:
    """Resolve the same validated projection for request and duplex boundaries."""

    async def terminal(current: ModelContextProjectionRequest) -> ModelContextProjection:
        return await ctx.deps.project_model_context(current)

    projection_handler: ModelContextNext = terminal
    capabilities = tuple(
        capability for capability in ctx.capabilities.values() if isinstance(capability, AbstractModelContextCapability)
    )
    for capability in reversed(capabilities):
        inner = projection_handler

        async def wrapped(
            current: ModelContextProjectionRequest,
            *,
            capability: AbstractModelContextCapability = capability,
            inner: ModelContextNext = inner,
        ) -> ModelContextProjection:
            return await capability.wrap_model_context(ctx, current, inner)

        projection_handler = wrapped

    host = ctx.deps.model_context
    if host is not None:
        inner = projection_handler

        async def host_wrapped(current: ModelContextProjectionRequest) -> ModelContextProjection:
            return await host.wrap_model_context(ctx.deps, current, inner)

        projection_handler = host_wrapped

    projection = await projection_handler(request)
    _validate_projection(projection, request)
    return replace(projection, _confirmations=tuple(request._notices.confirmations))


async def _detach_compacted_remote_history(
    ctx: RunContext[AgentContext], request: ModelRequestContext
) -> ModelRequestContext:
    from a13n_harness.compaction import COMPACTION_CAPABILITY_ID, _CompactionState

    effective = merge_model_settings(request.model.settings, request.model_settings) or {}
    previous_id = effective.get("openai_previous_response_id")
    overrides = {
        key: None for key in ("openai_conversation_id", "xai_previous_response_id") if effective.get(key) is not None
    }
    if previous_id is not None and previous_id != "auto":
        overrides["openai_previous_response_id"] = None
    if not overrides:
        return request
    state = await ctx.deps.state.read(COMPACTION_CAPABILITY_ID, _CompactionState, version="1")
    if state is None or not state.remote_history_detached:
        return request
    return replace(request, model_settings=merge_model_settings(request.model_settings, cast(ModelSettings, overrides)))


class _RequestContextModel(WrapperModel):
    def __init__(
        self,
        model: Model,
        blocks: tuple[ModelContextBlock, ...],
        cache_point: CachePoint | None,
        *,
        on_tail: Callable[[_PromptPart], None] | None = None,
    ) -> None:
        super().__init__(model)
        self._blocks = blocks
        self._cache_point = cache_point
        self._on_tail = on_tail

    def prepare_messages(
        self, messages: list[ModelMessage], model_request_parameters: ModelRequestParameters | None = None
    ) -> list[ModelMessage]:
        # Native compaction runs after the prepare hooks but before the serving model's
        # message preparation. Attach here so compactors see only durable content and
        # a replacement final request still receives the tail.
        if messages and isinstance(final := messages[-1], ModelRequest):
            anchor = self._cache_point
            if anchor and (_ends_at_cache_point(final) or not _has_conversation_content(messages)):
                anchor = None
            tail, items = _prompt_part(self._blocks, cache_point=anchor)
            if self._on_tail is not None:
                self._on_tail((tail, items))
            updated = annotate_prompt(replace(final, parts=(*final.parts, tail)), len(final.parts), items)
            messages = [*messages[:-1], updated]
        return super().prepare_messages(messages, model_request_parameters)


def _unwrap_model(model: Model) -> Model:
    while isinstance(model, WrapperModel):
        model = model.wrapped
    return model


def _is_openai_responses_model(model: Model) -> bool:
    # Avoid importing `openai` at CLI/WebUI startup; any live Responses instance has already loaded its defining module.
    module = sys.modules.get("pydantic_ai.models.openai._responses_model")
    responses_model = getattr(module, "OpenAIResponsesModel", None)
    return isinstance(responses_model, type) and isinstance(model, responses_model)


def _is_anthropic_model(model: Model) -> bool:
    # Any live Anthropic instance has already loaded its defining module.
    module = sys.modules.get("pydantic_ai.models.anthropic")
    anthropic_model = getattr(module, "AnthropicModel", None)
    return isinstance(anthropic_model, type) and isinstance(model, anthropic_model)


def _requires_retained_request_context(request: ModelRequestContext) -> bool:
    """Whether the serving model binds continuation or encrypted reasoning to the sent tail."""
    model = _unwrap_model(request.model)
    effective = (
        merge_model_settings(model.settings, merge_model_settings(request.model.settings, request.model_settings)) or {}
    )
    if _is_openai_responses_model(model):
        return (
            effective.get("openai_transport") == "websocket"
            or effective.get("openai_previous_response_id") is not None
            or bool(model.profile.get("openai_supports_encrypted_reasoning_content", False))
        )
    if _is_anthropic_model(model):
        return effective.get("anthropic_previous_message_id") is not None
    return getattr(model, "system", None) == "xai" and effective.get("xai_previous_response_id") is not None


def _has_conversation_content(messages: list[ModelMessage]) -> bool:
    # A CachePoint needs preceding conversation content, not just system instructions.
    return any(
        message.parts
        if isinstance(message, ModelResponse)
        else any(
            isinstance(part, BaseToolReturnPart) or (isinstance(part, UserPromptPart) and part.content)
            for part in message.parts
        )
        for message in messages
    )


def _ends_at_cache_point(final: ModelRequest) -> bool:
    last = next((part for part in reversed(final.parts) if isinstance(part, BaseToolReturnPart | UserPromptPart)), None)
    # Anthropic's rolling breakpoint respects an authored marker at the same boundary.
    return (
        isinstance(last, UserPromptPart)
        and not isinstance(last.content, str)
        and bool(last.content)
        and isinstance(last.content[-1], CachePoint)
    )


def _request_tail_cache(request: ModelRequestContext) -> tuple[CachePoint | None, ModelSettings | None]:
    """Move Anthropic's rolling breakpoint ahead of the transient text."""
    model = _unwrap_model(request.model)
    settings = request.model_settings
    if not _is_anthropic_model(model):
        return None, settings
    effective = cast("AnthropicModelSettings", merge_model_settings(request.model.settings, settings) or {})
    overrides: AnthropicModelSettings
    if any(
        key in effective
        for key in (
            "anthropic_cache",
            "anthropic_cache_messages",
            "anthropic_cache_instructions",
            "anthropic_cache_tool_definitions",
        )
    ):
        auto_cache = effective.get("anthropic_cache")
        message_cache = effective.get("anthropic_cache_messages")
        if auto_cache and message_cache:
            return None, settings  # Let AnthropicModel reject mutually exclusive settings.
        if auto_cache:
            ttl = "5m" if auto_cache is True else auto_cache
            overrides = {"anthropic_cache": False}
            if "anthropic_cache_instructions" not in effective:
                overrides["anthropic_cache_instructions"] = ttl
            if "anthropic_cache_tool_definitions" not in effective:
                overrides["anthropic_cache_tool_definitions"] = ttl
        elif message_cache:
            ttl = "5m" if message_cache is True else message_cache
            overrides = {"anthropic_cache_messages": False}
        else:
            return None, settings
    else:
        cache = effective.get("cache")
        if cache is None or cache is False or not model.profile.get("supports_cache", False):
            return None, settings
        resolved_cache = snap_cache_setting(cache, model.profile.get("supported_cache_retentions", ()))
        retention, messages = split_cache_setting(resolved_cache)
        if not messages:
            return None, settings
        ttl = retention if retention in ("5m", "1h") else "5m"
        static_cache = CacheConfig(messages=False)
        if retention is not True:
            static_cache["retention"] = retention
        overrides = {"cache": static_cache}
    return CachePoint(ttl=ttl), merge_model_settings(settings, overrides)


def _projection_boundary(active: list[ModelMessage], outgoing: list[ModelMessage]) -> ModelRequest | None:
    """Find the current durable request shared with dispatch."""
    if not active or not outgoing:
        return None
    final, sent = active[-1], outgoing[-1]
    if not isinstance(final, ModelRequest) or not isinstance(sent, ModelRequest):
        return None
    if final is sent:
        return final
    # A before hook can copy the outgoing request to append transient prompts.
    # Shared preceding parts identify the same boundary without comparing payloads.
    count = len(final.parts)
    if (
        count <= len(sent.parts)
        and all(a is b for a, b in zip(final.parts, sent.parts[:count], strict=True))
        and all(isinstance(part, UserPromptPart) for part in sent.parts[count:])
    ):
        return final
    return None


def _classify_request(final: ModelRequest) -> ModelContextProjectionRequest | None:
    if any(
        isinstance(part, RetryFeedbackPart | RetryPromptPart)
        or (isinstance(part, ToolReturnPart) and part.outcome == "retried")
        for part in final.parts
    ):
        return None

    tool_results = tuple(part for part in final.parts if isinstance(part, BaseToolReturnPart))
    if tool_results:
        if len(tool_results) == len(final.parts):
            return ModelContextProjectionRequest(
                kind=ModelContextRequestKind.TOOL_RESULTS,
                tool_call_ids=tuple(part.tool_call_id for part in tool_results),
            )
        # Native enqueue appends input after the complete result batch.
        # Project at that input without splitting sibling tool results.
        if tuple(final.parts[: len(tool_results)]) != tool_results or not all(
            isinstance(part, UserPromptPart) for part in final.parts[len(tool_results) :]
        ):
            return None

    if any(isinstance(part, UserPromptPart) for part in final.parts):
        # Pydantic does not expose reliable enqueue provenance on ordinary text input.
        return ModelContextProjectionRequest(
            kind=ModelContextRequestKind.INPUT,
            input_origin=ModelContextInputOrigin.USER,
            tool_call_ids=tuple(part.tool_call_id for part in tool_results),
        )
    return None


def _validate_projection(
    projection: ModelContextProjection,
    request: ModelContextProjectionRequest,
) -> None:
    if not isinstance(projection, ModelContextProjection):
        raise DefinitionError(
            "Model context middleware must return ModelContextProjection.",
            code="model_context_projection_invalid",
        )
    if len(projection.blocks) > _MAX_BLOCKS:
        raise DefinitionError("Model context contains too many blocks.", code="model_context_projection_invalid")

    aggregate_bytes = 0
    identities: set[tuple[str, str | None]] = set()
    for block in projection.blocks:
        if not isinstance(block, ModelContextBlock):
            raise DefinitionError(
                "Model context projection contains an invalid block.",
                code="model_context_projection_invalid",
            )
        if (
            not isinstance(block.source_id, str)
            or not block.source_id.strip()
            or block.source_id != block.source_id.strip()
            or len(block.source_id) > _MAX_SOURCE_ID_LENGTH
            or "\x00" in block.source_id
        ):
            raise DefinitionError(
                "Model context source_id must be a non-blank bounded string.",
                code="model_context_projection_invalid",
            )
        if not isinstance(block.placement, ModelContextPlacement) or not isinstance(block.content, str):
            raise DefinitionError(
                "Model context block placement or content is invalid.",
                code="model_context_projection_invalid",
            )
        if block.scope not in ("durable", "request"):
            raise DefinitionError("Model context scope is invalid.", code="model_context_projection_invalid")
        if block.scope == "request" and block.placement is not ModelContextPlacement.REQUEST_EPILOGUE:
            raise DefinitionError(
                "Request-scoped context requires REQUEST_EPILOGUE placement.",
                code="model_context_placement_invalid",
            )
        if block.key is not None and (not isinstance(block.key, str) or not block.key or len(block.key) > 4096):
            raise DefinitionError("Model context identity is invalid.", code="model_context_projection_invalid")
        identity = (block.source_id, block.key)
        if identity in identities:
            raise DefinitionError(
                "Model context block identities must be unique.", code="model_context_projection_invalid"
            )
        identities.add(identity)
        size = len(block.content.encode("utf-8"))
        if size > _MAX_BLOCK_BYTES:
            raise DefinitionError(
                "Model context block exceeds its byte limit.", code="model_context_projection_invalid"
            )
        aggregate_bytes += size
        if (
            request.kind is ModelContextRequestKind.TOOL_RESULTS
            and block.placement is ModelContextPlacement.INPUT_PREAMBLE
        ):
            raise DefinitionError(
                "Tool-result context cannot use INPUT_PREAMBLE placement.",
                code="model_context_placement_invalid",
            )
    if aggregate_bytes > _MAX_AGGREGATE_BYTES:
        raise DefinitionError(
            "Model context exceeds its aggregate byte limit.", code="model_context_projection_invalid"
        )


type _PromptPart = tuple[UserPromptPart, list[ContentItem]]


def _prompt_part(blocks: Iterable[ModelContextBlock], *, cache_point: CachePoint | None = None) -> _PromptPart:
    items = [block.content_item() for block in blocks]
    if cache_point is not None:
        items.insert(0, ContentItem(cache_point))
    values = [item.value for item in items]
    return UserPromptPart(values[0] if len(values) == 1 and isinstance(values[0], str) else values), items


def _projected_parts(projection: ModelContextProjection) -> dict[ModelContextPlacement, _PromptPart]:
    groups: dict[ModelContextPlacement, list[ModelContextBlock]] = {}
    for block in projection.blocks:
        if block.scope == "durable":
            groups.setdefault(block.placement, []).append(block)
    return {placement: _prompt_part(blocks) for placement, blocks in groups.items()}


def _commit_projection(
    messages: list[ModelMessage],
    request: ModelContextProjectionRequest,
    projection: ModelContextProjection,
    *,
    projected_parts: dict[ModelContextPlacement, _PromptPart] | None = None,
) -> list[ModelMessage]:
    selected = _projected_parts(projection) if projected_parts is None else projected_parts
    if not selected:
        return messages
    if not messages or not isinstance(final := messages[-1], ModelRequest):
        raise DefinitionError("Model context requires a request boundary.", code="model_context_placement_invalid")
    parts = request_parts(final)
    preamble = selected.get(ModelContextPlacement.INPUT_PREAMBLE)
    epilogue = selected.get(ModelContextPlacement.REQUEST_EPILOGUE)

    if request.kind is ModelContextRequestKind.INPUT and preamble:
        input_index = next((index for index, (part, _) in enumerate(parts) if isinstance(part, UserPromptPart)), None)
        if input_index is None:
            raise DefinitionError("An input preamble requires an input part.", code="model_context_placement_invalid")
    else:
        input_index = len(parts)
    if preamble is not None:
        parts.insert(input_index, preamble)
    if epilogue is not None:
        parts.append(epilogue)
    updated = list(messages)
    updated[-1] = replace_request_parts(final, parts)
    return updated


def _persist_projection(
    active_messages: list[ModelMessage],
    outgoing_messages: list[ModelMessage],
    original_request: ModelRequest,
    request: ModelContextProjectionRequest,
    projection: ModelContextProjection,
) -> list[ModelMessage] | None:
    """Commit the same overlay to both views without copying request-only content into history."""
    if _projection_boundary(active_messages, outgoing_messages) is not original_request:
        return None
    # Native compaction reconciles the two views by part identity. A shared
    # overlay keeps a request-only suffix distinguishable from a durable edit.
    parts = _projected_parts(projection)
    if not parts:
        return outgoing_messages
    committed_request = _commit_projection([original_request], request, projection, projected_parts=parts)[0]
    if outgoing_messages[-1] is original_request:
        outgoing = [*outgoing_messages[:-1], committed_request]
    else:
        outgoing = _commit_projection(outgoing_messages, request, projection, projected_parts=parts)
    active_messages[-1] = committed_request
    return outgoing


def _requires_exact_boundary(ctx: RunContext[AgentContext], messages: list[ModelMessage]) -> bool:
    return _requires_exact_history(messages) or _is_deferred_result_boundary(ctx, messages)


def _is_deferred_result_boundary(ctx: RunContext[AgentContext], messages: list[ModelMessage]) -> bool:
    resume = ctx.deps.deferred_resume
    if resume is None or not messages or not isinstance(messages[-1], ModelRequest):
        return False
    expected = {part.model_call.tool_call_id for part in (*resume.requests.calls, *resume.requests.approvals)}
    integrated = {
        part.tool_call_id for part in messages[-1].parts if isinstance(part, BaseToolReturnPart | RetryPromptPart)
    }
    return bool(expected) and expected <= integrated


def _requires_exact_history(messages: list[ModelMessage]) -> bool:
    if messages and isinstance(last := messages[-1], ModelResponse) and last.state == "suspended":
        return True
    return _last_complete_history_boundary(messages) != len(messages)


def _last_complete_history_boundary(messages: Iterable[ModelMessage]) -> int:
    """Return the longest prefix with no pending tool calls or suspended final response."""
    boundary = 0
    pending: set[str] = set()
    previous_response_calls: set[str] = set()
    for index, message in enumerate(messages, 1):
        if isinstance(message, ModelResponse):
            pending.update(part.tool_call_id for part in message.parts if isinstance(part, BaseToolCallPart))
            previous_response_calls = {part.tool_call_id for part in message.parts if isinstance(part, ToolCallPart)}
        else:
            if any(
                isinstance(part, RetryFeedbackPart) or (isinstance(part, RetryPromptPart) and part.tool_name is None)
                for part in message.parts
            ):
                # A model-level retry rejects the preceding response before function-tool dispatch.
                # Its generated ID does not match those calls. Older and provider-native calls
                # still need their own results; a retry before a response retires no calls.
                pending.difference_update(previous_response_calls)
            previous_response_calls.clear()
        # Provider-executed native tools return inside ModelResponse, not ModelRequest.
        pending.difference_update(
            part.tool_call_id for part in message.parts if isinstance(part, BaseToolReturnPart | RetryPromptPart)
        )
        if not pending and not (isinstance(message, ModelResponse) and message.state == "suspended"):
            boundary = index
    return boundary


def _replace_messages(request_context: ModelRequestContext, messages: list[ModelMessage]) -> ModelRequestContext:
    updated = copy(request_context)
    updated.messages = messages
    return updated


__all__ = [
    "AbstractModelContextCapability",
    "ModelContextBlock",
    "ModelContextHistory",
    "ModelContextInputOrigin",
    "ModelContextMiddleware",
    "ModelContextNext",
    "ModelContextPlacement",
    "ModelContextProjection",
    "ModelContextProjectionRequest",
    "ModelContextRequestKind",
    "user_prompt_content",
]
