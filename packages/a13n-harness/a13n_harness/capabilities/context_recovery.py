"""Default Run-local recovery from native context and input item limits."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from hashlib import sha256
from typing import cast

from pydantic_ai import RunContext
from pydantic_ai.capabilities import AbstractCapability, CapabilityOrdering
from pydantic_ai.capabilities.model_fallback import ModelFallback
from pydantic_ai.exceptions import RetryModelRequest
from pydantic_ai.messages import (
    CompactionPart,
    ModelMessage,
    ModelRequest,
    ModelRequestPart,
    ModelResponse,
    TextContent,
    UserPromptPart,
)
from pydantic_ai.models import ModelRequestContext
from pydantic_ai.settings import ModelSettings

from a13n_harness._context_recovery import (
    CONTEXT_RECOVERY_STATE_ID,
    INPUT_PROVENANCE,
    ContextRecoveryState,
    prepare_recovery,
)
from a13n_harness.capabilities.context import (
    CompactionCapability,
    ContextRestoredEvent,
    _replace_context_history,
    _requires_exact_boundary,
    _same_request_model,
)
from a13n_harness.content import CONTENT_METADATA_KEY, ContentItem, replace_request_parts, request_parts
from a13n_harness.context import AgentContext
from a13n_harness.errors import DefinitionError
from a13n_harness.filters.image import ImageFilterCapability
from a13n_harness.models.self_healing import is_input_item_limit_error
from a13n_harness.recovery import ContextRecoveryPolicy
from a13n_harness.usage import UsageCapability

CONTEXT_RECOVERY_CAPABILITY_ID = "a13n.context-recovery-runtime"
_PRUNABLE_OVERLAY_SOURCES = frozenset({"a13n.runtime-context", "a13n.handoff"})


@dataclass(init=False)
class ContextRecoveryCapability(AbstractCapability[AgentContext]):
    """Builder-owned recovery; proactive compaction remains independently optional."""

    id = CONTEXT_RECOVERY_CAPABILITY_ID

    def __init__(self, policy: ContextRecoveryPolicy) -> None:
        self.policy = policy
        self._request: ModelRequestContext | None = None
        self._matches_selection = False
        self._compaction_attempted = False
        self._item_limit_attempted = False
        self._item_limit_baseline: tuple[ModelMessage, ...] = ()

    def get_ordering(self) -> CapabilityOrdering:
        return CapabilityOrdering(
            position="innermost",
            wrapped_by=(CompactionCapability, ModelFallback),
            wraps=(ImageFilterCapability, UsageCapability),
        )

    async def for_run(self, ctx: RunContext[AgentContext]) -> AbstractCapability[AgentContext]:
        existing = ctx.deps._run_capability(CONTEXT_RECOVERY_CAPABILITY_ID)
        if existing is not None:
            if not isinstance(existing, ContextRecoveryCapability):
                raise DefinitionError(
                    "Context recovery has an incompatible run replacement.", code="capability_type_mismatch"
                )
            return existing
        replacement = ContextRecoveryCapability(self.policy)
        ctx.deps._record_run_capability(CONTEXT_RECOVERY_CAPABILITY_ID, replacement)
        return replacement

    async def before_model_request(
        self, ctx: RunContext[AgentContext], request_context: ModelRequestContext
    ) -> ModelRequestContext:
        state = await ctx.deps.state.read(CONTEXT_RECOVERY_STATE_ID, ContextRecoveryState, version="1")
        if state is not None:
            # Remote history must remain detached even in later Runs or when recovery is disabled.
            settings = dict(request_context.model_settings or {})
            settings.update(
                openai_conversation_id=None,
                openai_previous_response_id=None,
                xai_previous_response_id=None,
                google_cached_content=None,
            )
            request_context = replace(request_context, model_settings=cast(ModelSettings, settings))
        if not ctx.deps._compacting and ctx.run_id == ctx.deps._model_recovery.attempt_id:
            self._request = replace(request_context)
            self._matches_selection = False
            self._item_limit_attempted = False
            self._item_limit_baseline = ()
        return request_context

    async def prepare_model_request(
        self, ctx: RunContext[AgentContext], request_context: ModelRequestContext
    ) -> ModelRequestContext:
        if self._request is not None and ctx.run_id == ctx.deps._model_recovery.attempt_id:
            self._matches_selection = _same_request_model(self._request, request_context)
            # The before-chain has finished; capture shared objects before the image wire projection.
            if self._matches_selection and self.policy.enabled:
                self._item_limit_baseline = tuple(request_context.messages)
        return request_context

    def _prunable_history(
        self, ctx: RunContext[AgentContext], request_context: ModelRequestContext
    ) -> list[ModelRequest]:
        settings = request_context.model_settings or {}
        if (
            not self.policy.enabled
            or ctx.deps._compacting
            or ctx.run_id != ctx.deps._model_recovery.attempt_id
            or not self._matches_selection
            or self._item_limit_attempted
            or ctx.deps._tool_executions.history_calls
            # Provider continuations can omit the local prefix from the outgoing input.
            or settings.get("openai_conversation_id")
            or settings.get("openai_previous_response_id")
            or settings.get("xai_previous_response_id")
            or settings.get("openai_transport") == "websocket"
            or not _has_overlay_candidates(ctx.messages)
            or _requires_exact_boundary(ctx, ctx.messages)
        ):
            return []
        # A provider-native compaction artifact can also hide the earlier prefix from input.
        history: list[ModelRequest] = []
        baseline = {id(message) for message in self._item_limit_baseline}
        for message in reversed(ctx.messages):
            if isinstance(message, ModelRequest) and id(message) in baseline:
                history.append(message)
            elif isinstance(message, ModelResponse) and any(
                isinstance(part, CompactionPart)
                and part.encrypted_content
                and request_context.model.accepts_stateless_artifacts(message, part)
                for part in message.parts
            ):
                break
        history.reverse()
        return history

    def _handles_model_request_error(self, ctx: RunContext[AgentContext], request_context: ModelRequestContext) -> bool:
        # Pydantic AI primes a stream only when an active error hook could retry it.
        return _has_overlay_candidates(self._prunable_history(ctx, request_context))

    async def on_model_request_error(
        self, ctx: RunContext[AgentContext], *, request_context: ModelRequestContext, error: Exception
    ) -> ModelResponse:
        if not is_input_item_limit_error(error):
            raise error
        history = self._prunable_history(ctx, request_context)
        if not history:
            raise error
        self._item_limit_attempted = True
        if not _prune_superseded_overlays(history):
            raise error
        raise RetryModelRequest() from error

    def record_primary_progress(self) -> None:
        """Allow normal compaction again after an accepted primary response."""
        self._compaction_attempted = False

    async def recover_overflow(self, ctx: RunContext[AgentContext]) -> None:
        """Prepare replacement before native collaborators leave the failed attempt."""
        # Compaction's saved request concerns the original selection, not a different fallback model.
        if not self.policy.enabled or self._request is None or not self._matches_selection or ctx.deps._compacting:
            return
        previous = await ctx.deps.state.read(CONTEXT_RECOVERY_STATE_ID, ContextRecoveryState, version="1")
        consumed = previous is not None and previous.scope_id == (ctx.deps.context_recovery_scope_id or ctx.deps.run_id)
        # The scope's single reconstruction is spent. Only a reconstruction that resumed with accepted primary
        # progress leaves normal compaction available; a pending or failed one is terminal.
        if consumed and (previous is None or previous.pending or previous.outcome != "resumed"):
            return
        request = self._request
        if ctx.deps._tool_executions.history_calls or _requires_exact_boundary(ctx, request.messages):
            return
        if self._compaction_attempted:
            return
        self._compaction_attempted = True
        compaction = next(
            (capability for capability in ctx.capabilities.values() if isinstance(capability, CompactionCapability)),
            None,
        )
        # Reuse the normal implementation without installing proactive compaction.
        compaction = compaction if compaction is not None else CompactionCapability()
        outcome = await compaction.compact_overflow(ctx, request)
        if outcome != "overflow":
            if outcome == "compacted":
                ctx.deps._model_recovery.context_replacement = tuple(ctx.messages)
            return
        if consumed:
            return
        rebuilt = await prepare_recovery(
            ctx, request, policy=self.policy, compaction_policy=compaction.policy, background=compaction.background
        )
        replacement = _replace_context_history(ctx, request, list(rebuilt.messages), set())
        ctx.messages[:] = replacement.messages
        ctx.deps._model_recovery.context_recovery_pending = True
        ctx.deps._model_recovery.context_replacement = tuple(ctx.messages)
        await ctx.emit(ContextRestoredEvent(source="recovery", operation_id=f"recovery-{ctx.deps.run_id}"))
        from a13n_harness.tools.discovery import finish_discovery_replacement

        await finish_discovery_replacement(ctx)


def _overlay_identity(annotation: object) -> tuple[str, str | None] | None:
    if not isinstance(annotation, dict) or INPUT_PROVENANCE in annotation or annotation.get("media"):
        return None
    source = annotation.get("source_id")
    marker = annotation.get("model_context")
    if not isinstance(source, str) or source not in _PRUNABLE_OVERLAY_SOURCES or not isinstance(marker, dict):
        return None
    key = marker.get("key")
    if key is None or isinstance(key, str):
        return source, key
    return None


def _has_overlay_candidates(messages: Sequence[ModelMessage]) -> bool:
    """Keep streams lazy when no duplicate overlay markers could qualify for pruning."""
    seen: set[tuple[str, str | None]] = set()
    for message in reversed(messages):
        if not isinstance(message, ModelRequest):
            continue
        annotations = (message.metadata or {}).get(CONTENT_METADATA_KEY)
        if not isinstance(annotations, dict):
            continue
        for slots in reversed(annotations.values()):
            if not isinstance(slots, list):
                continue
            for slot in reversed(slots):
                if (identity := _overlay_identity(slot)) is not None:
                    if identity in seen:
                        return True
                    seen.add(identity)
    return False


def _verified_overlay_identity(item: ContentItem, annotation: object) -> tuple[str, str | None] | None:
    if not isinstance(annotation, dict) or (identity := _overlay_identity(annotation)) is None:
        return None
    extra = item.metadata.model_extra or {}
    if isinstance(item.value, TextContent) and INPUT_PROVENANCE in (item.value.metadata or {}):
        return None
    marker = extra.get("model_context")
    # request_parts can fall back to native TextContent metadata; require canonical slot annotations.
    if (
        INPUT_PROVENANCE in extra
        or item.metadata.media
        or item.metadata.source_id != identity[0]
        or not isinstance(marker, dict)
        or annotation.get("model_context") != marker
    ):
        return None
    text = item.value.content if isinstance(item.value, TextContent) else item.value
    if isinstance(text, str) and marker.get("sha256") == sha256(text.encode("utf-8")).hexdigest():
        return identity
    return None


def _prune_superseded_overlays(messages: list[ModelRequest]) -> bool:
    seen: set[tuple[str, str | None]] = set()
    replacements: list[tuple[ModelRequest, ModelRequest]] = []
    removed_parts = 0
    for message in reversed(messages):
        annotations = (message.metadata or {}).get(CONTENT_METADATA_KEY)
        if not isinstance(annotations, dict):
            continue
        parts = request_parts(message)
        kept_parts: list[tuple[int, ModelRequestPart]] = []
        annotations = dict(annotations)
        changed = False
        for index in reversed(range(len(parts))):
            part, items = parts[index]
            slots = annotations.get(str(index))
            if (
                not isinstance(part, UserPromptPart)
                or not items
                or not isinstance(slots, list)
                or len(slots) != len(items)
            ):
                kept_parts.append((index, part))
                continue
            kept_items: list[tuple[ContentItem, object]] = []
            for item, slot in zip(reversed(items), reversed(slots), strict=True):
                identity = _verified_overlay_identity(item, slot)
                if identity is not None:
                    if identity in seen:
                        continue
                    seen.add(identity)
                kept_items.append((item, slot))
            if len(kept_items) == len(items):
                kept_parts.append((index, part))
                continue
            changed = True
            if kept_items:
                kept_items.reverse()
                content = [item.value for item, _ in kept_items]
                kept_parts.append(
                    (index, replace(part, content=tuple(content) if isinstance(part.content, tuple) else content))
                )
                annotations[str(index)] = [slot for _, slot in kept_items]
        if changed and kept_parts:
            kept_parts.reverse()
            replacement = replace_request_parts(message, [(part, None) for _, part in kept_parts])
            # Reindex only original canonical slots. Native TextContent annotations are not canonicalized here.
            retained_annotations = {
                str(index): annotations[str(original)]
                for index, (original, _) in enumerate(kept_parts)
                if str(original) in annotations
            }
            if retained_annotations:
                replacement.metadata = {**(replacement.metadata or {}), CONTENT_METADATA_KEY: retained_annotations}
            replacements.append((message, replacement))
            removed_parts += len(parts) - len(kept_parts)
    if not removed_parts:
        return False
    # The native retry baseline shallow-copies the message list before wire projection.
    # Update its shared Run-owned requests, not the projected envelopes or a prior HarnessState.
    for original, replacement in replacements:
        original.parts = replacement.parts
        original.metadata = replacement.metadata
    return True


def context_recovery_enabled(ctx: RunContext[AgentContext]) -> bool:
    capability = ctx.capabilities.get(CONTEXT_RECOVERY_CAPABILITY_ID)
    return isinstance(capability, ContextRecoveryCapability) and capability.policy.enabled
