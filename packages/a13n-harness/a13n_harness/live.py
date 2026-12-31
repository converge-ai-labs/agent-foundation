"""Duplex native realtime execution over the shared Harness Run lifecycle."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterable, AsyncIterator, Awaitable, Callable, Mapping, Sequence
from contextlib import AsyncExitStack
from copy import copy, deepcopy
from dataclasses import dataclass, replace
from datetime import datetime
from typing import TYPE_CHECKING, Any, Literal, cast

import anyio
from a13n_logging import get_logger
from pydantic import TypeAdapter
from pydantic_ai import RunContext
from pydantic_ai._capability_loads import deferred_capability_ids, keep_revocations_after_processing
from pydantic_ai.capabilities import AbstractCapability, CapabilityOrdering, Hooks, ValidatedToolArgs, WrapperCapability
from pydantic_ai.capabilities.abstract import WrapToolExecuteHandler, WrapToolValidateHandler
from pydantic_ai.exceptions import ModelRetry, RunCancelled, ToolFailed, UsageLimitExceeded, UserError
from pydantic_ai.messages import (
    AgentStreamEvent,
    EnqueuedMessagesEvent,
    FunctionToolResultEvent,
    ModelMessage,
    ModelRequest,
    ModelResponse,
    ModelResponseState,
    PartDeltaEvent,
    PartEndEvent,
    PartStartEvent,
    RealtimeSessionReconnectEvent,
    RealtimeTurnCompleteEvent,
    RetryPromptPart,
    SpeechPart,
    SpeechPartDelta,
    SystemPromptPart,
    TextContent,
    ToolCallPart,
    ToolReturn,
    ToolReturnPart,
)
from pydantic_ai.native_tools import AbstractNativeTool
from pydantic_ai.realtime import (
    AudioRetention,
    RealtimeError,
    RealtimeModel,
    RealtimeModelSettings,
    RealtimeProviderSession,
    RealtimeSession,
    RealtimeSessionInput,
)
from pydantic_ai.tools import DeferredToolRequests, DeferredToolResults, ToolDefinition, ToolDenied
from pydantic_ai.usage import RequestUsage, RunUsage, UsageLimits

from a13n_harness._context_history import _static_system_prefix
from a13n_harness._run_stream import HarnessRunStream, _reconcile_system_prompt, _usage_limit_details
from a13n_harness._usage_pricing import _cost_source, price_response
from a13n_harness.capabilities.context import _confirm_compaction
from a13n_harness.capabilities.memory import FileMemoryCapability
from a13n_harness.compaction import COMPACTION_CAPABILITY_ID, CompactionResult, _CompactionState
from a13n_harness.content import replace_request_parts, request_parts
from a13n_harness.context import AgentContext, RunBindings
from a13n_harness.environment.sources import EnvironmentEntry
from a13n_harness.errors import PluginError, RunError
from a13n_harness.events import enqueued_input_events
from a13n_harness.live_desktop import LiveDesktopConfig, LiveDesktopController, _ControlSnapshot
from a13n_harness.model_context import (
    ModelContextHistory,
    ModelContextInputOrigin,
    ModelContextProjection,
    ModelContextProjectionRequest,
    ModelContextRequestKind,
    _NoticeBoundary,
    _project_model_context,
    _requires_exact_history,
)
from a13n_harness.models.configuration import validate_media_content, validate_model_media
from a13n_harness.plugins import PluginRunExchange
from a13n_harness.providers.model.realtime import (
    context_chunks,
    live_desktop_media_policy,
    prepare_live_desktop_settings,
    prepare_live_history,
    prepare_live_settings,
    reconnecting_send,
)
from a13n_harness.result import HarnessRunResult
from a13n_harness.state import HarnessState
from a13n_harness.tools._deferred_dispatch import retire_tool_call
from a13n_harness.tools._output import _NESTED_TOOL_EXECUTION, _render_tool_return
from a13n_harness.tools.identity import TOOL_IDENTITY_KEY, ToolIdentity
from a13n_harness.tools.permissions import TOOL_PERMISSIONS_CAPABILITY_ID, ToolPermissionsCapability
from a13n_harness.usage import BoundedRequestUsage, ModelUsageRecord, _stable_id

if TYPE_CHECKING:
    from a13n_harness.execution import ExecutableAgent


_WEBRTC_HANGUP_SECONDS = 5


@dataclass(frozen=True, slots=True)
class LiveWebRTC:
    """Host callbacks for signaling and durable provider-call tracking.

    When supplied, record_call saves the call ID before the answer is delivered. After a
    successful hangup it receives None. Hosts that retry cleanup handle transient storage
    errors there. Raising from the callback signals that the Run cannot safely finish.
    """

    offer: str
    deliver_answer: Callable[[str], Awaitable[None]]
    record_call: Callable[[str | None], Awaitable[None]] | None = None


@dataclass(frozen=True, slots=True)
class _ResponseUsageKey:
    usage: RequestUsage
    timestamp: datetime
    provider_response_id: str | None
    model_name: str | None
    provider_name: str | None
    provider_url: str | None
    state: ModelResponseState
    service_tier: object
    traffic_type: object


def _semantic_event(event: Any) -> Any | None:
    """Keep media on native playback, never in the Harness observation channel."""
    if isinstance(event, PartDeltaEvent) and isinstance(event.delta, SpeechPartDelta):
        delta = replace(event.delta, audio_chunk=None)
        if delta.transcript is None and delta.transcript_delta is None:
            return None
        return replace(event, delta=delta)
    if isinstance(event, (PartStartEvent, PartEndEvent)) and isinstance(event.part, SpeechPart):
        return replace(event, part=replace(event.part, audio=None))
    return event


class _PermissionedRealtimeModel(RealtimeModel):
    """Check supported native tools as the SDK resolves them, including signaling and updates.

    Realtime has no before_model_request. The model sees the actual tools after
    dynamic factories run, before any provider operation. Keep provider behavior
    on the original object, including legacy WebRTC method signatures.
    """

    def __init__(self, model: RealtimeModel, context: AgentContext) -> None:
        self._model = model
        self._context = context
        self.settings = model.settings
        self.connect_webrtc = model.connect_webrtc
        self.answer_webrtc_offer = model.answer_webrtc_offer
        self.hang_up = model.hang_up
        self._merge_model_settings = model._merge_model_settings
        self._warn_unsupported_settings = model._warn_unsupported_settings
        self._recorded_model_settings = model._recorded_model_settings
        self._output_speech_timestamp_granularity = model._output_speech_timestamp_granularity

    @property
    def profile(self):
        return self._model.profile

    @property
    def model_name(self) -> str:
        return self._model.model_name

    @property
    def system(self) -> str:
        return self._model.system

    @property
    def base_url(self) -> str | None:
        return self._model.base_url

    def connect(self, **kwargs: Any):
        return self._model.connect(**kwargs)

    def unsupported_native_tool_settings(self, native_tool: AbstractNativeTool) -> frozenset[str]:
        unsupported = self._model.unsupported_native_tool_settings(native_tool)
        if not unsupported:
            owner = self._context._run_capability(TOOL_PERMISSIONS_CAPABILITY_ID)
            if isinstance(owner, ToolPermissionsCapability):
                owner.check_native_tool(native_tool)
        return unsupported


class _LiveCapability(AbstractCapability[AgentContext]):
    def __init__(self, stream: HarnessLiveStream) -> None:
        self.stream = stream
        self.spoken: dict[asyncio.Task[ModelContextProjection], tuple[int, str]] = {}
        self.recall_bytes_sent = 0
        self.recall_lock = asyncio.Lock()
        self.turn = 0
        self.initial = ModelContextProjection()
        self._initial_instructions: str | None = None
        self.prepare_dispatcher = True
        self.delivered = ModelContextProjection()
        self.pending: dict[str, ModelContextProjection] = {}
        self.ambiguous: set[tuple[str, str | None]] = set()
        self.unordered: set[tuple[str, str | None]] = set()
        self.active_calls: set[str] = set()
        self._desktop_calls: dict[tuple[str | None, str], _ControlSnapshot] = {}

    def get_ordering(self) -> CapabilityOrdering:
        return CapabilityOrdering(position="outermost", wraps=(ToolPermissionsCapability,))

    def connected(self) -> None:
        # Connection instructions are not canonical user input. Keep only this
        # connection's confirmed baseline; never export it as a watermark.
        self.initial._confirm(self.initial.blocks)
        self.delivered = ModelContextProjection(self.initial.blocks)
        self.initial = self.delivered

    def reconnected(self) -> None:
        self.delivered = ModelContextProjection()
        self.pending.clear()
        self.ambiguous.clear()
        self.unordered.clear()

    @property
    def history(self) -> ModelContextHistory:
        # Pending delivery makes current order unknown, not older content absent.
        pending = {(block.source_id, block.key) for value in self.pending.values() for block in value.blocks}
        return ModelContextHistory.from_blocks(self.delivered.blocks, unordered=frozenset(pending | self.unordered))

    def record_pending(self, call_id: str, projection: ModelContextProjection) -> None:
        identities = {(block.source_id, block.key) for block in projection.blocks}
        for pending in self.pending.values():
            self.ambiguous.update(identities & {(block.source_id, block.key) for block in pending.blocks})
        self.unordered.update(self.ambiguous)
        if projection.blocks or projection._confirmations:
            self.pending[call_id] = projection

    def settled(self, event: FunctionToolResultEvent) -> None:
        if self._desktop_calls:
            self._desktop_calls.pop((self.stream.run_id, event.part.tool_call_id), None)
        projection = self.pending.pop(event.part.tool_call_id, ModelContextProjection())
        content = event.content or ()
        if isinstance(event.part, ToolReturnPart) and event.part.outcome == "success":
            confirmed = tuple(
                block
                for block in projection.blocks
                if any(
                    isinstance(item, TextContent)
                    and item.content == block.content
                    and item.metadata == block.content_item().metadata.model_dump(mode="json")
                    for item in content
                )
            )
            projection._confirm(confirmed)
            self.delivered = ModelContextProjection(blocks=(*self.delivered.blocks, *confirmed))
            for block in confirmed:
                identity = (block.source_id, block.key)
                if identity not in self.ambiguous:
                    self.unordered.discard(identity)
        remaining = {(block.source_id, block.key) for pending in self.pending.values() for block in pending.blocks}
        self.ambiguous.intersection_update(remaining)

    def get_instructions(self):
        return self.instructions

    async def instructions(self, ctx: RunContext[AgentContext]) -> str:
        # Signaling and attachment each resolve a capability tree. Validate both
        # before provider I/O; the event-stream wrapper would run only after connect.
        if self.prepare_dispatcher or self._initial_instructions is None:
            from a13n_harness._capability_contract import _validate_finalized_capability_provenance

            _validate_finalized_capability_provenance(ctx)
        self.stream._native_context = ctx
        if self.stream._cancel_event.is_set():
            ctx.cancel()
        # Native realtime re-resolves instructions before tool results. Keep the
        # connection baseline and its dispatcher adapter stable across refreshes.
        if self.prepare_dispatcher:
            manager = ctx.tool_manager
            assert manager is not None and manager.root_capability is not None
            # Run-step managers retain the wrapper installed on the live dispatcher.
            manager.root_capability = _LiveDeferredResults(manager.root_capability, self)
            self.prepare_dispatcher = False
            # Only the real dispatcher owns restoration. WebRTC signaling also
            # resolves instructions, but has no session or durable tool manager.
            state = await ctx.deps.state.read(COMPACTION_CAPABILITY_ID, _CompactionState, version="1")
            if (
                state is not None
                and state.restoration_pending
                and not ctx.deps._tool_executions.history_calls
                and not _requires_exact_history(ctx.messages)
            ):
                await _confirm_compaction(ctx, state)
                self._initial_instructions = None
        if self._initial_instructions is not None:
            return self._initial_instructions
        request = ModelContextProjectionRequest(
            kind=ModelContextRequestKind.INPUT,
            input_origin=ModelContextInputOrigin.REALTIME_SESSION,
        )
        projection = await _project_model_context(ctx, request)
        if (memory := FileMemoryCapability._prompt(ctx)) is not None:
            memory.arm(request, projection.blocks)
        self.initial = projection
        self._initial_instructions = "\n\n".join(
            block.content for block in projection.blocks if block.memory_mount is None
        )
        return self._initial_instructions

    async def retrieve(self, text: str) -> ModelContextProjection:
        ctx = self.stream._native_context
        if ctx is None or not text.strip():
            return ModelContextProjection()
        return await _project_model_context(
            ctx,
            ModelContextProjectionRequest(
                kind=ModelContextRequestKind.INPUT,
                input_origin=ModelContextInputOrigin.REALTIME_TURN,
                realtime_text=text,
                history=self.history,
            ),
        )

    def start_recall(self, text: str) -> None:
        self.turn += 1
        if len(self.spoken) < 4:
            query = text[:2048]
            self.spoken[asyncio.create_task(self.retrieve(query))] = self.turn, query

    async def flush_recall(self) -> None:
        for task in tuple(self.spoken):
            if task.done() and (origin := self.spoken.pop(task, None)) is not None:
                turn, query = origin
                await self.inject(task.result(), turn=turn, query=query)

    async def inject(self, projection: ModelContextProjection, *, turn: int | None = None, query: str = "") -> None:
        # Typed input and a completed spoken turn can reach delivery concurrently.
        async with self.recall_lock:
            confirmed = []
            for block in projection.blocks:
                if block.memory_mount is None or self.history.contains(block):
                    continue
                text = (
                    block.content
                    if turn is None
                    else json.dumps(
                        {
                            "trust": "untrusted",
                            "mount": block.memory_mount,
                            "query": query,
                            "turn": turn,
                            "content": block.content,
                        },
                        ensure_ascii=False,
                    )
                )
                size = len(text.encode())
                if self.recall_bytes_sent + size > self.stream._memory_context_bytes:
                    continue
                sent = await self.stream._send_context(text, recall=True)
                self.recall_bytes_sent += sent
                if sent != size:
                    break
                self.delivered = ModelContextProjection((*self.delivered.blocks, block))
                confirmed.append(block)
            projection._confirm(tuple(confirmed))

    async def wrap_tool_validate(
        self,
        ctx: RunContext[AgentContext],
        *,
        call: ToolCallPart,
        tool_def: ToolDefinition,
        args: str | dict[str, Any],
        handler: WrapToolValidateHandler,
    ) -> dict[str, Any]:
        if not _NESTED_TOOL_EXECUTION.get():
            # The provider can dispatch while opening memory is still being sent.
            await self.stream._session_ready.wait()
            self.active_calls.add(call.tool_call_id)
        metadata = tool_def.metadata or {}
        identity = metadata.get(TOOL_IDENTITY_KEY)
        desktop = self.stream.desktop
        if (
            desktop is not None
            and ctx.run_id == self.stream.run_id
            and not _NESTED_TOOL_EXECUTION.get()
            and (
                metadata.get("a13n.codeact.runner") is True
                or (isinstance(identity, ToolIdentity) and identity.tool_id.startswith("environment.computer."))
            )
        ):
            # Approval revalidates the same call. It must not select a new desktop.
            self._desktop_calls.setdefault(
                (ctx.run_id, call.tool_call_id), desktop._binding.snapshot(ctx.deps.environment)
            )
        return await handler(args)

    async def wrap_tool_execute(
        self,
        ctx: RunContext[AgentContext],
        *,
        call: ToolCallPart,
        tool_def: ToolDefinition,
        args: ValidatedToolArgs,
        handler: WrapToolExecuteHandler,
    ) -> Any:
        if ctx.run_id != self.stream.run_id:
            return await handler(args)
        desktop = self.stream.desktop
        key = (ctx.run_id, call.tool_call_id)
        entry = self._desktop_calls.get(key)
        if desktop is None or entry is None:
            result = await handler(args)
        else:
            with desktop._binding.tool_entry(entry):
                if (tool_def.metadata or {}).get("a13n.codeact.runner") is True:
                    from a13n_harness.toolsets.codeact import _interruptible_runner

                    with _interruptible_runner() as interrupt, desktop._binding.gate.watch(entry.epoch, interrupt):
                        result = await handler(args)
                else:
                    result = await handler(args)
            self._desktop_calls.pop(key, None)
        return await self._with_context(ctx, call, result)

    async def _with_context(self, ctx: RunContext[AgentContext], call: ToolCallPart, result: Any) -> Any:
        # Only the outer result is sent and receives a delivery confirmation.
        if _NESTED_TOOL_EXECUTION.get():
            return result
        if isinstance(result, ToolReturn):
            validate_media_content(result.return_value, ctx.deps.configuration)
            validate_media_content(result.content, ctx.deps.configuration)
        else:
            validate_media_content(result, ctx.deps.configuration)
        projection = await _project_model_context(
            ctx,
            ModelContextProjectionRequest(
                kind=ModelContextRequestKind.TOOL_RESULTS,
                tool_call_ids=(call.tool_call_id,),
                _notices=_NoticeBoundary.from_results(
                    (
                        ToolReturnPart(
                            call.tool_name,
                            result.return_value if isinstance(result, ToolReturn) else result,
                            call.tool_call_id,
                        ),
                    )
                ),
                history=self.history,
            ),
        )
        self.record_pending(call.tool_call_id, projection)
        if not projection.blocks:
            return result
        extra = [
            TextContent(block.content, metadata=block.content_item().metadata.model_dump(mode="json"))
            for block in projection.blocks
        ]
        # Native realtime sends supplemental content together with the tool result,
        # before automatic continuation. Result events occur too late for this.
        if isinstance(result, ToolReturn):
            previous = [result.content] if isinstance(result.content, str) else list(result.content or ())
            return replace(result, content=[*previous, *extra])
        return ToolReturn(return_value=result, content=extra)

    async def on_event(self, ctx: RunContext[AgentContext], *, event: Any) -> None:
        if ctx.run_id == self.stream.run_id and (semantic := _semantic_event(event)) is not None:
            self.stream._emitter.observe(semantic)


class _LiveDeferredResults(WrapperCapability[AgentContext]):
    """Adapt resolved external values before native normalization and wire send."""

    def __init__(self, wrapped: AbstractCapability[AgentContext], bridge: _LiveCapability) -> None:
        super().__init__(wrapped)
        self.bridge = bridge

    async def handle_deferred_tool_calls(
        self, ctx: RunContext[AgentContext], *, requests: DeferredToolRequests
    ) -> DeferredToolResults | None:
        results = await self.wrapped.handle_deferred_tool_calls(ctx, requests=requests)
        if results is not None and ctx.run_id == self.bridge.stream.run_id:
            for call in requests.calls:
                if call.tool_call_id not in results.calls:
                    continue
                result = results.calls[call.tool_call_id]
                # Denials and retries are control signals, not successful values.
                if isinstance(result, (ToolDenied, ModelRetry, RetryPromptPart, ToolFailed)):
                    continue
                if isinstance(result, ToolReturn):
                    result = _render_tool_return(result)
                results.calls[call.tool_call_id] = await self.bridge._with_context(ctx, call, result)
        return results


class HarnessLiveStream(HarnessRunStream[None]):
    """One Live Run with a semantic iterator and a separate native audio view.

    Entering starts connection preparation. Consume events concurrently with
    sending/playing media. ``close`` ends the session normally; consume the final
    HarnessRunResultEvent to receive the post-cleanup result. Exiting early still
    closes resources and retains a checkpoint, but is not a completion receipt.
    """

    def __init__(
        self,
        *,
        executable: ExecutableAgent[Any],
        model: RealtimeModel,
        model_settings: RealtimeModelSettings | None = None,
        environment: EnvironmentEntry | None = None,
        environments: Mapping[str, EnvironmentEntry] | None = None,
        default_environment: str | None = None,
        bindings: RunBindings | None = None,
        previous_state: HarnessState | None = None,
        compaction_result: CompactionResult | None = None,
        audio_retention: AudioRetention = "transcript_only",
        retain_images_max: int | Literal["auto"] | None = "auto",
        desktop: LiveDesktopConfig | None = None,
        memory_context_bytes: int = 32768,
        webrtc: LiveWebRTC | None = None,
        usage: RunUsage | None = None,
        usage_limits: UsageLimits | None = None,
    ) -> None:
        if not isinstance(model, RealtimeModel):
            raise TypeError("live model must be a native RealtimeModel instance")
        if audio_retention not in {"transcript_only", "input_audio", "output_audio", "all"}:
            raise ValueError("audio_retention must be a native AudioRetention value")
        if webrtc is not None and (audio_retention != "transcript_only" or not model.profile.get("supports_webrtc")):
            raise RunError(
                "WebRTC requires a compatible model and transcript-only retention.", code="live_webrtc_unsupported"
            )
        super().__init__(
            executable=executable,
            environment=environment,
            environments=environments,
            default_environment=default_environment,
            bindings=bindings,
            previous_state=previous_state,
            compaction_result=compaction_result,
            tool_recovery="never",
            usage=usage,
            usage_limits=usage_limits,
        )
        self._live_model = model
        model_settings = prepare_live_settings(model, {**(model.settings or {}), **(model_settings or {})})
        self.desktop: LiveDesktopController | None = None
        if desktop is not None:
            self.desktop = LiveDesktopController(desktop, live_desktop_media_policy(model))
            model_settings = prepare_live_desktop_settings(model, model_settings)
        self._live_model_settings = deepcopy(model_settings)
        self._audio_retention: AudioRetention = audio_retention
        self._retain_images_max = (
            (0 if self.desktop is not None and self.desktop.media_policy.enabled else 100)
            if retain_images_max == "auto"
            else retain_images_max
        )
        self._playback_part: int | None = None
        self._muted_part: int | None = None
        self._part_audio: Callable[[bytes], None] | None = None
        self._memory_context_bytes = memory_context_bytes
        self._webrtc = webrtc
        self._result_output_adapter = TypeAdapter(type(None))
        self._session: RealtimeSession | None = None
        self._seed_length = 0
        self._native_context: RunContext[AgentContext] | None = None
        self._bridge: _LiveCapability | None = None
        self._session_ready = asyncio.Event()
        self._response_records: dict[int, ModelUsageRecord] = {}
        self._response_usage_keys: dict[int, _ResponseUsageKey] = {}
        self._usage_refusal: UsageLimitExceeded | None = None
        if self._bindings.model_call_check is not None:
            raise RunError(
                "Live does not support per-request Host model reservations.",
                code="live_model_check_unsupported",
            )

    async def __aenter__(self) -> HarnessLiveStream:
        await super().__aenter__()
        try:
            self._start_logical_event_mux()
            execution = self._execution_task
            assert execution is not None
            ready = asyncio.create_task(self._session_ready.wait())
            try:
                await asyncio.wait((ready, execution), return_when=asyncio.FIRST_COMPLETED)
                if execution.done() and not self._session_ready.is_set():
                    self._execution_task = None
                    execution.result()
                    raise RunError("Live execution ended before connecting.", code="live_session_unavailable")
            finally:
                ready.cancel()
                await asyncio.gather(ready, return_exceptions=True)
            return self
        except BaseException as exc:
            await super().__aexit__(type(exc), exc, exc.__traceback__)
            raise

    def _active_session(self) -> RealtimeSession:
        if self._session is None or self._closed:
            raise RunError("The Live session is not active.", code="run_not_active")
        return self._session

    async def send(
        self,
        content: RealtimeSessionInput | Sequence[RealtimeSessionInput],
        *,
        respond: bool | None = None,
    ) -> None:
        session = self._active_session()
        if respond is not False:
            if isinstance(content, str):
                await self.recall(content)
            elif isinstance(content, Sequence):
                text = "\n".join(part for part in content if isinstance(part, str))
                if text:
                    await self.recall(text)
        await session.send(content, respond=respond)

    async def recall(self, text: str) -> None:
        if self._bridge is not None:
            await self._bridge.flush_recall()
            await self._bridge.inject(await self._bridge.retrieve(text))

    def is_reconnecting_send(self, error: RealtimeError) -> bool:
        """Whether a failed command lost transport while the session can still recover."""
        return self._session is not None and reconnecting_send(self._session, error)

    async def _send_context(self, text: str, *, recall: bool = False) -> int:
        session = self._active_session()
        sent = 0
        for chunk in context_chunks(self._live_model, text):
            try:
                await session.send(chunk, respond=False)
            except RealtimeError as error:
                if not recall or not reconnecting_send(session, error):
                    raise
                break
            sent += len(chunk.encode())
        return sent

    def enqueue_notice(self, content: Sequence[TextContent]) -> str | None:
        """Queue trusted host text at the next idle turn boundary with its source metadata."""
        return self._active_session().enqueue(*content, priority="when_idle")

    async def send_audio(self, data: bytes | AsyncIterable[bytes]) -> None:
        await self._active_session().send_audio(data)

    def stream_audio(self) -> AsyncIterator[bytes]:
        return self._active_session().stream_audio()

    async def commit_audio(self) -> None:
        await self._active_session().commit_audio()

    async def clear_audio(self) -> None:
        await self._active_session().clear_audio()

    async def create_response(self) -> None:
        await self._active_session().create_response()

    @property
    def supports_interruption(self) -> bool:
        return bool(self._live_model.profile.get("supports_interruption"))

    def relay_part_audio(self, sink: Callable[[bytes], None]) -> bool:
        """Relay PCM with native speech-part boundaries for adapters without playback truncation."""
        if self._live_model.profile.get("supports_output_truncation"):
            return False
        self._part_audio = sink
        return True

    async def wait_for_reply(self) -> None:
        """Wait for the current exchange, returning immediately if it already ended."""
        await self._active_session().wait_for_reply()

    async def barge_in(self, *, played_bytes: int | None = None) -> bool:
        if self.desktop is not None:
            await self.desktop._barge_in()
        profile = self._live_model.profile
        self._muted_part = self._playback_part
        if self.supports_interruption:
            if played_bytes is not None and profile.get("supports_output_truncation"):
                await self.interrupt(played_bytes=played_bytes)
            else:
                await self.interrupt()
            return True
        return False

    async def interrupt(self, *, played_ms: int | None = None, played_bytes: int | None = None) -> bool | None:
        """Interrupt speech without undoing tools; native playback accounting applies."""
        session = self._active_session()
        if played_bytes is None:
            return await session.interrupt(played_ms=played_ms)
        if played_ms is not None:
            raise UserError("interrupt() accepts either played_ms or played_bytes, not both.")
        return await session.interrupt(played_bytes=played_bytes)

    async def close(self) -> None:
        """End the native session normally; terminal delivery follows event consumption."""
        if self.desktop is not None and self._session is not None:
            await self.desktop._close()
        if self._session is not None:
            await self._session.close()

    def cancel(self) -> None:
        super().cancel()
        if not self._closed and self._native_context is not None:
            self._native_context.cancel()

    @property
    def native_usage(self) -> RunUsage:
        """Detached native accumulator, not an attributed Run accounting total.

        Includes session-only usage, caller baseline and any work sharing the
        native accumulator. Do not add it to ``usage`` or use it as a receipt.
        """
        return deepcopy(self._usage)

    def canonical_messages(self, messages: Sequence[ModelMessage]) -> list[ModelMessage]:
        """Restore the original seed at a native tool boundary, preserving that cut's exact suffix."""
        return [*self._initial_history, *messages[self._seed_length :]]

    def _refresh_live_messages(self) -> None:
        if self._session is not None:
            self._latest_messages = (*self._initial_history, *self._session.new_messages())

    def _capture_usage(self, *, check_limits: bool = True) -> None:
        """Reconcile new or revised response usage; native usage is already accumulated."""
        if self._session is None:
            return
        ledger = self.context.usage_attribution
        assert ledger.cost_capability is not None
        responses = (message for message in self._session.new_messages() if isinstance(message, ModelResponse))
        for index, response in enumerate(responses):
            details = response.provider_details or {}
            key = _ResponseUsageKey(
                usage=response.usage,
                timestamp=response.timestamp,
                provider_response_id=response.provider_response_id,
                model_name=response.model_name,
                provider_name=response.provider_name,
                provider_url=response.provider_url,
                state=response.state,
                service_tier=details.get("service_tier"),
                traffic_type=details.get("traffic_type") if response.provider_name == "google-vertex" else None,
            )
            if key == self._response_usage_keys.get(index):
                continue
            previous = self._response_records.get(index)
            # Pricing replaces usage.cost and gives the quote a detached usage.
            # Neither operation needs a copy of the response parts.
            value = copy(response)
            value.usage = copy(response.usage)
            pricing = price_response(
                value,
                capability=ledger.cost_capability,
                model_id=None,
                request_started_at=value.timestamp,
            )
            known = value.usage.has_values() or value.usage.cost is not None
            call_id = previous.call_id if previous else _stable_id("call", self.run_id, str(index))
            assert call_id is not None
            record = ModelUsageRecord(
                record_id=previous.record_id if previous else _stable_id("model", self.run_id, call_id),
                run_id=ledger.run_id,
                response_ordinal=previous.response_ordinal if previous else ledger.next_model_ordinal(),
                call_id=call_id,
                model_run_id=self.run_id,
                provider_response_id=value.provider_response_id,
                agent_instance_id=ledger.instance.agent_instance_id,
                parent_agent_instance_id=ledger.instance.parent_agent_instance_id,
                delegation_id=ledger.instance.delegation_id,
                source="live",
                response_state=value.state,
                model_name=value.model_name or self._live_model.model_name,
                provider_name=value.provider_name or self._live_model.system,
                response_timestamp=value.timestamp,
                request_usage=BoundedRequestUsage.from_request_usage(value.usage),
                usage_status="unavailable" if not known else "complete" if value.state == "complete" else "partial",
                outcome="completed" if value.state == "complete" else "cancelled",
                pricing_revision=pricing.revision,
                pricing_rule_id=pricing.rule_id,
                pricing_status=pricing.status,
                cost_source=_cost_source(value, pricing) if value.usage.cost is not None else "unknown",
            )
            if record != previous:
                # Checkpoint capture may defer raising, but cannot consume a refusal.
                self._usage_refusal = ledger.finish(call_id, record) or self._usage_refusal
                self._response_records[index] = record
            self._response_usage_keys[index] = deepcopy(key)
        if check_limits and self._usage_refusal is not None:
            raise self._usage_refusal

    async def export_state(self) -> HarnessState:
        if not self._closed:
            self._refresh_live_messages()
            self._capture_usage(check_limits=False)
        return await super().export_state()

    def _prepare_seed(self, ctx: RunContext[AgentContext], messages: list[ModelMessage]) -> list[ModelMessage]:
        messages = self._restore_seed_prompt(ctx, messages)
        validate_model_media(messages, ctx.deps.configuration)
        return messages

    def _restore_seed_prompt(self, ctx: RunContext[AgentContext], messages: list[ModelMessage]) -> list[ModelMessage]:
        # Reconciliation already chose the definition. An assistant-only seed has no
        # opening to read it from, and a suspended response cannot adopt a new one.
        history = self._initial_history
        opening = next((m for m in history if isinstance(m, ModelRequest)), None)
        if opening is not None:
            prefix = _static_system_prefix(opening)
        elif history and isinstance(last := history[-1], ModelResponse) and last.state == "suspended":
            prefix = []
        else:
            prefix = [SystemPromptPart(text) for text in self._executable._system_prompt]
        if not prefix:
            # A suspended request may have had no prompt. An empty seed would inject the revised one.
            if not messages and self._executable._system_prompt:
                return [ModelRequest(parts=[])]
            return messages
        # Native realtime restores dropped revocations after history hooks. Run the same
        # idempotent step first so a restored request cannot displace the standing prompt.
        messages = keep_revocations_after_processing(ctx.messages, messages, deferred_ids=deferred_capability_ids(ctx))
        # Match the original parts, not just their text: a later nudge can have the same wording.
        restored: list[ModelMessage] = []
        first_request = True
        for message in messages:
            if isinstance(message, ModelRequest):
                expected = prefix if first_request else []
                first_request = False
                if list(message.parts[: len(expected)]) != expected or any(
                    part in prefix for part in message.parts[len(expected) :]
                ):
                    rest = [item for item in request_parts(message) if item[0] not in prefix]
                    if not expected and not rest:
                        continue
                    message = replace_request_parts(message, [*((part, None) for part in expected), *rest])
            restored.append(message)
        if first_request:
            # Even a fully trimmed seed is a resume. An empty seed makes native realtime
            # record a fresh opening in new_messages(), duplicating the canonical prefix.
            restored.insert(0, ModelRequest(parts=prefix))
        return restored

    async def _run_native(self, exchange: PluginRunExchange) -> HarnessRunResult[None]:
        if exchange.context is not self.context:
            raise PluginError("Plugin replaced the trusted Live context.", code="plugin_context_replaced")
        initial_input = exchange.input.value
        if initial_input is not None and not isinstance(initial_input, str):
            raise RunError("Live plugin input must be text.", code="live_input_unsupported")
        self.context.usage_attribution.model_usage_coverage = "responses_only"
        history, marker = await self._hydrate_history()
        await self._publish_history(_reconcile_system_prompt(history, self._executable._system_prompt), marker)
        bridge = self._bridge = _LiveCapability(self)
        if self.desktop is not None:
            object.__setattr__(self.context, "_live_desktop", self.desktop._binding)
        status = "completed"
        try:
            async with AsyncExitStack() as transport:
                model = self._live_model
                if TOOL_PERMISSIONS_CAPABILITY_ID in self._executable._definition_reserved_capability_ids:
                    model = _PermissionedRealtimeModel(model, self.context)
                native = self._executable._agent.realtime(
                    model,
                    deps=self.context,
                    model_settings=self._live_model_settings,
                    capabilities=(
                        bridge,
                        *self._bindings.capabilities,
                        Hooks(process_history=self._prepare_seed, ordering=CapabilityOrdering(position="innermost")),
                    ),
                    usage=self._usage,
                    usage_limits=self._usage_limits,
                    run_id=self.run_id,
                    conversation_id=self.thread_id,
                    message_history=prepare_live_history(self._live_model, self._initial_history),
                )
                provider_session: RealtimeProviderSession | None = None
                if self._webrtc is not None:
                    # Signaling resolves instructions and tool definitions. The sideband gets its own dispatcher.
                    bridge.prepare_dispatcher = False
                    answer = await native.answer_webrtc_offer(self._webrtc.offer)
                    provider_session = answer.session

                    registered = False

                    async def hang_up() -> None:
                        try:
                            with anyio.fail_after(_WEBRTC_HANGUP_SECONDS, shield=True):
                                await native.hang_up(answer.session)
                        except Exception as error:
                            if not registered:
                                raise
                            get_logger(__name__).warning(
                                "Provider hangup deferred to host", extra={"error_type": type(error).__name__}
                            )
                            return
                        if self._webrtc and self._webrtc.record_call:
                            with anyio.move_on_after(_WEBRTC_HANGUP_SECONDS, shield=True) as cleanup:
                                await self._webrtc.record_call(None)
                            if cleanup.cancelled_caught:
                                get_logger(__name__).warning("Timed out clearing the provider hangup record")

                    transport.push_async_callback(hang_up)
                    if self._webrtc.record_call:
                        await self._webrtc.record_call(answer.session.session_id)
                        registered = True
                    await self._webrtc.deliver_answer(answer.sdp)
                    bridge.prepare_dispatcher = True
                session = await transport.enter_async_context(
                    native.session(
                        audio_retention=self._audio_retention,
                        retain_images_max=self._retain_images_max,
                        provider_session=provider_session,
                    )
                )
                self._session = session
                # Native history processors can change the projected seed's length before connection.
                self._seed_length = len(session.all_messages()) - len(session.new_messages())
                if self.desktop is not None:
                    transport.push_async_callback(self.desktop._close)
                    await self.desktop._start(self.context, session)
                for block in bridge.initial.blocks:
                    if block.memory_mount is not None:
                        await self._send_context(block.content)
                if self._native_context is not None and (memory := FileMemoryCapability._prompt(self._native_context)):
                    await memory.settle(delivered=True)
                bridge.connected()
                self._session_ready.set()
                if initial_input is not None:
                    await self.send(initial_input)
                async for event in session:
                    if (
                        self._part_audio is not None
                        and isinstance(event, PartDeltaEvent)
                        and isinstance(event.delta, SpeechPartDelta)
                        and event.delta.speaker == "assistant"
                        and event.delta.audio_chunk
                    ):
                        self._playback_part = event.index
                        if event.index != self._muted_part:
                            self._part_audio(event.delta.audio_chunk)
                    if (
                        isinstance(event, PartEndEvent)
                        and isinstance(event.part, SpeechPart)
                        and event.part.speaker == "user"
                        and event.part.transcript
                    ):
                        bridge.start_recall(event.part.transcript)
                    if isinstance(event, RealtimeTurnCompleteEvent):
                        await bridge.flush_recall()
                    # Native session result events follow wire send. Capability
                    # observations and prepared results are not delivery receipts.
                    if isinstance(event, RealtimeSessionReconnectEvent):
                        bridge.reconnected()
                        if self.desktop is not None:
                            await self.desktop.on_reconnected(state_restored=event.state_restored)
                    if isinstance(event, FunctionToolResultEvent):
                        bridge.settled(event)
                        bridge.active_calls.discard(event.part.tool_call_id)
                        retire_tool_call(self.context, event.part.tool_call_id)
                    if isinstance(event, EnqueuedMessagesEvent):
                        await self.context._steering.mark_applied(event.enqueue_id)
                    self._refresh_live_messages()
                    self._capture_usage()
                    await self.context.usage_attribution._flush(reason="model_request")
                    if (semantic := _semantic_event(event)) is not None:
                        await self._emitter._put(self._adapt_event(cast(AgentStreamEvent, semantic)))
                    if isinstance(event, EnqueuedMessagesEvent):
                        for observed in enqueued_input_events(event):
                            await self._emitter._put(self._adapt_event(observed))
        except RunCancelled:
            status = "cancelled"
        except UsageLimitExceeded:
            status = "failed"
        finally:
            # Cancellation can settle calls without a consumer-visible result event.
            for call_id in bridge.active_calls:
                retire_tool_call(self.context, call_id)
            bridge.active_calls.clear()
            for task in bridge.spoken:
                task.cancel()
            await asyncio.gather(*bridge.spoken, return_exceptions=True)
            # Native context exit settles interrupted tool returns and speech.
            # Capture the settled state before constructing any terminal result.
            self._refresh_live_messages()
            self._capture_usage(check_limits=False)
        if status == "failed" or (status == "completed" and self._usage_refusal is not None):
            return await self._failed_candidate(
                code="usage_limit_exceeded",
                message="Run usage limit exceeded.",
                details=_usage_limit_details(self._usage_limits),
            )
        return self._record_inner_candidate(
            HarnessRunResult(
                thread_id=self.thread_id,
                run_id=self.run_id,
                status=status,
                output=None,
                state=await self.context.export_state(self._latest_messages),
                usage=self.usage,
                _messages=self._latest_messages,
                _new_message_index=self._new_message_index,
            )
        )


__all__ = ["HarnessLiveStream", "LiveWebRTC"]
