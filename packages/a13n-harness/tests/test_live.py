from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncGenerator, AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import replace
from decimal import Decimal
from typing import Any

import pytest
from a13n_harness import (
    AbstractHarnessPlugin,
    AgentContext,
    AgentDefinition,
    AgentSpec,
    HarnessBuilder,
    HarnessEvent,
    HarnessRunResultEvent,
    HarnessState,
    RunBindings,
    RunCleanupError,
)
from a13n_harness.capabilities import (
    CodeActCapability,
    FileMemoryCapability,
    FileMount,
    MemoryCursors,
    RecordMemoryCapability,
    RecordMount,
)
from a13n_harness.model_context import (
    ModelContextBlock,
    ModelContextPlacement,
    ModelContextProjection,
    ModelContextRequestKind,
)
from a13n_harness.pricing import AbstractModelCostCapability, ModelCostInput, ModelCostQuote
from a13n_harness.tools import ToolPermissions, ToolPermissionsCapability
from a13n_harness.toolsets import CodeActPolicyToolset, CodeActToolPolicy
from a13n_harness.usage import ModelUsageRecord, UsageSnapshot
from pydantic_ai import CallDeferred, PydanticAIDeprecationWarning, RunContext, Tool, ToolReturn
from pydantic_ai.capabilities import MCP, AbstractCapability, Capability, HandleDeferredToolCalls, ProcessHistory
from pydantic_ai.exceptions import CostNotFoundWarning, ModelRetry, UserError
from pydantic_ai.messages import (
    BinaryAudio,
    BinaryContent,
    BinaryImage,
    CachePoint,
    CapabilityLoadDeltaPart,
    FilePart,
    FunctionToolResultEvent,
    ModelMessage,
    ModelRequest,
    ModelResponse,
    PartDeltaEvent,
    PartEndEvent,
    PartStartEvent,
    RealtimeInputSpeechEndEvent,
    RealtimeInputSpeechStartEvent,
    RealtimeSessionErrorEvent,
    RealtimeTurnCompleteEvent,
    RetryPromptPart,
    SpeechPart,
    SpeechPartDelta,
    SystemPromptPart,
    TextContent,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models import ModelRequestParameters
from pydantic_ai.realtime import RealtimeError, RealtimeModel, RealtimeModelSettings
from pydantic_ai.realtime._utils import session_instructions, wrap_seeded_system_prompts
from pydantic_ai.realtime.codec import (
    AudioDelta,
    CancelResponse,
    ClearAudio,
    CommitAudio,
    CreateResponse,
    InputTranscript,
    OutputTranscript,
    RealtimeCodecEvent,
    RealtimeConnection,
    RealtimeInput,
    ResponseDone,
    SessionUsage,
    TextContext,
    ToolCall,
    ToolResult,
    TruncateOutput,
    UpdateTools,
)
from pydantic_ai.realtime.lifecycle import InferredLifecycle, LifecycleEvent, RealtimeFrame
from pydantic_ai.tools import DeferredToolRequests, DeferredToolResults
from pydantic_ai.toolsets import DynamicToolset, FunctionToolset
from pydantic_ai.usage import RequestUsage, RunUsage, UsageLimits

from .memory_helpers import FakeFileStore, FakeRecordStore

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.filterwarnings("error:Capability .* implements .*which realtime sessions never call:UserWarning"),
]


class _Connection(RealtimeConnection):
    def __init__(self) -> None:
        self.events: asyncio.Queue[RealtimeCodecEvent] = asyncio.Queue()
        self.sent: asyncio.Queue[RealtimeInput] = asyncio.Queue()
        self.lifecycle = InferredLifecycle()

    async def send(self, content: RealtimeInput) -> list[LifecycleEvent]:
        with self.lifecycle.sending(content):
            await self.sent.put(content)
        return self.lifecycle.take_pending()

    def frames(self) -> AsyncIterator[RealtimeFrame]:
        return self.lifecycle.frames(self._events())

    async def _events(self) -> AsyncIterator[RealtimeCodecEvent]:
        while True:
            yield await self.events.get()


class _Model(RealtimeModel):
    def __init__(self, *, supports_tool_updates: bool = False, supports_image_input: bool = False) -> None:
        super().__init__(
            profile={
                "supports_session_seeding": True,
                "supports_image_input": supports_image_input,
                "supports_manual_turn_control": True,
                "supports_interruption": True,
                "supports_output_truncation": True,
                "supports_tool_updates": supports_tool_updates,
            }
        )
        self.connection = _Connection()
        self.messages: Sequence[ModelMessage] = ()
        self.parameters: ModelRequestParameters | None = None
        self.opened = False
        self.closed = False
        self.connect_error: Exception | None = None
        self.close_error: Exception | None = None

    @property
    def model_name(self) -> str:
        return "test-live"

    @property
    def system(self) -> str:
        return "test"

    @asynccontextmanager
    async def connect(
        self,
        *,
        messages: Sequence[ModelMessage],
        model_settings: RealtimeModelSettings | None,
        model_request_parameters: ModelRequestParameters,
    ) -> AsyncGenerator[RealtimeConnection]:
        self.messages = messages
        self.parameters = model_request_parameters
        self.opened = True
        try:
            if self.connect_error is not None:
                raise self.connect_error
            yield self.connection
        finally:
            self.closed = True
            if self.close_error is not None:
                raise self.close_error


async def test_live_closes_with_one_terminal_result_and_portable_speech() -> None:
    executable = HarnessBuilder().build(
        AgentDefinition(output_type=str, agent=AgentSpec(instructions="Work carefully."))
    )
    model = _Model()
    assert not hasattr(executable, "realtime")
    live = executable.live(model=model)
    assert not model.opened
    async with live:
        assert model.opened
        await live.send("Hello", respond=False)
        await model.connection.events.put(OutputTranscript("Welcome", is_final=True))
        await model.connection.events.put(SessionUsage(RequestUsage(input_tokens=3, output_tokens=2)))
        await model.connection.events.put(ResponseDone())
        async for event in live:
            if isinstance(event, HarnessEvent) and isinstance(event.event, RealtimeTurnCompleteEvent):
                await live.close()
            if isinstance(event, HarnessRunResultEvent):
                assert model.closed
                assert event.result.status == "completed"
                assert event.result.output is None
    assert live.result is not None
    state = await live.export_state()
    restored = HarnessState.model_validate_json(state.model_dump_json())
    assert restored.thread_id == live.thread_id
    assert any(
        isinstance(p, SpeechPart) and p.transcript == "Welcome"
        for m in restored.message_history
        if isinstance(m, ModelResponse)
        for p in m.parts
    )


async def test_live_cancel_is_distinct_from_close() -> None:
    executable = HarnessBuilder().build(AgentDefinition(output_type=str, agent=AgentSpec()))
    model = _Model()
    async with executable.live(model=model) as live:
        live.cancel()
        events = [event async for event in live]
    assert model.closed
    assert isinstance(events[-1], HarnessRunResultEvent)
    assert events[-1].result.status == "cancelled"


async def test_live_usage_limit_result_includes_settled_usage() -> None:
    executable = HarnessBuilder().build(AgentDefinition(output_type=str, agent=AgentSpec()))
    model = _Model()
    async with executable.live(model=model, usage_limits=UsageLimits(output_tokens_limit=1)) as live:
        await model.connection.events.put(OutputTranscript("Welcome", is_final=True))
        await model.connection.events.put(SessionUsage(RequestUsage(input_tokens=3, output_tokens=2)))
        await model.connection.events.put(ResponseDone())
        events = [event async for event in live]
    assert model.closed
    assert isinstance(events[-1], HarnessRunResultEvent)
    result = events[-1].result
    assert result.status == "failed"
    assert result.failure is not None and result.failure.code == "usage_limit_exceeded"
    assert result.failure.details == {"configured_limits": {"request_limit": 50, "output_tokens_limit": 1}}
    records = [record for record in result.usage_records if isinstance(record, ModelUsageRecord)]
    assert len(records) == 1
    assert records[0].request_usage.input_tokens == 3
    assert records[0].request_usage.output_tokens == 2
    assert result.state is not None
    snapshot = UsageSnapshot.from_state(result.state)
    assert snapshot is not None and snapshot.records == result.usage_records
    assert await live.export_state() == result.state


async def test_live_early_exit_closes_without_terminal_receipt() -> None:
    executable = HarnessBuilder().build(AgentDefinition(output_type=str, agent=AgentSpec()))
    model = _Model()
    async with executable.live(model=model) as live:
        await live.send("Keep this input", respond=False)
    assert model.closed
    assert live.result is None
    state = await live.export_state()
    assert state.thread_id == live.thread_id
    assert state.message_history


async def _collect(events) -> list[Any]:
    return [event async for event in events]


async def _call(model: _Model, name: str, args: str = "{}", *, call_id: str = "call-1") -> ToolResult:
    await model.connection.events.put(ToolCall(call_id, tool_name=name, args=args, response_usage_follows=True))
    await model.connection.events.put(ResponseDone())
    while True:
        sent = await model.connection.sent.get()
        if isinstance(sent, ToolResult):
            assert sent.tool_call_id == call_id
            return sent


class _ContextProjection:
    def __init__(self) -> None:
        self.requests = []
        self.value: str | None = None
        self.repeat = False

    async def wrap_model_context(self, ctx, request, handler):
        projection = await handler(request)
        self.requests.append(request)
        block = ModelContextBlock(
            source_id="test.live-context",
            placement=ModelContextPlacement.REQUEST_EPILOGUE,
            content=self.value if self.value is not None else f"Live context {len(self.requests)}",
        )
        if not self.repeat and request.history.matches_latest(block):
            return projection
        return ModelContextProjection(blocks=(*projection.blocks, block))


async def test_live_tool_result_preserves_content_and_refreshes_context_before_send() -> None:
    def lookup() -> ToolReturn:
        return ToolReturn(return_value="found", content="Supporting evidence", metadata={"source": "test"})

    projection = _ContextProjection()
    executable = HarnessBuilder().build(
        AgentDefinition(
            output_type=str,
            agent=AgentSpec(),
            capabilities=(Capability(tools=[lookup]),),
        )
    )
    model = _Model()
    async with executable.live(model=model, bindings=RunBindings.embedded(model_context=projection)) as live:
        consume = asyncio.create_task(_collect(live))
        assert isinstance(model.messages[-1], ModelRequest)
        assert "Live context 1" in (model.messages[-1].instructions or "")
        result = await _call(model, "lookup")
        assert "found" in result.output
        # Harness lowers supplemental tool evidence into the canonical return value.
        assert "Supporting evidence" in result.output
        assert "Live context 2" in str(result.content)
        assert [request.kind for request in projection.requests] == [
            ModelContextRequestKind.INPUT,
            ModelContextRequestKind.TOOL_RESULTS,
        ]
        assert projection.requests[-1].tool_call_ids == ("call-1",)
        await live.close()
        await consume
    assert live.result is not None and live.result.status == "completed"
    returns = [
        part
        for message in live.result.all_messages()
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, ToolReturnPart)
    ]
    assert returns[0].metadata is not None and returns[0].metadata["source"] == "test"


@pytest.mark.parametrize("supports_tool_updates", [True, False])
async def test_live_loads_deferred_capability_with_supplemental_context(supports_tool_updates, recwarn) -> None:
    def lookup() -> str:
        return "found"

    def reveal() -> ToolReturn:
        return ToolReturn(return_value="Loaded lookup", tools=["lookup"])

    if supports_tool_updates:
        capability = Capability(id="lookup-capability", defer_loading=True, tools=[lookup])
        reveal_name, args = "load_capability", '{"id":"lookup-capability"}'
    else:
        # Fixed-tool models reject deferred declarations at startup. A dynamic
        # toolset can contribute one after the session has already connected.
        deferred = FunctionToolset(tools=[Tool(lookup, defer_loading=True)])
        capability = Capability(
            tools=[reveal], toolsets=[DynamicToolset(lambda ctx: deferred if ctx.run_step else None)]
        )
        reveal_name, args = "reveal", "{}"
    executable = HarnessBuilder().build(AgentDefinition(output_type=str, agent=AgentSpec(), capabilities=(capability,)))
    model = _Model(supports_tool_updates=supports_tool_updates)
    projection = _ContextProjection()
    async with executable.live(model=model, bindings=RunBindings.embedded(model_context=projection)) as live:
        consume = asyncio.create_task(_collect(live))
        assert model.parameters is not None
        assert {tool.name for tool in model.parameters.declared_function_tools} == {reveal_name}
        if not supports_tool_updates:
            # Settle an initial model turn so the next tool call re-prepares the toolset.
            await model.connection.events.put(OutputTranscript("Ready", is_final=True))
            await model.connection.events.put(ResponseDone())

        await model.connection.events.put(
            ToolCall("load-1", tool_name=reveal_name, args=args, response_usage_follows=True)
        )
        await model.connection.events.put(ResponseDone())
        sent = await asyncio.wait_for(model.connection.sent.get(), timeout=5)
        if supports_tool_updates:
            assert isinstance(sent, UpdateTools)
            assert {tool.name for tool in sent.tools} == {"load_capability", "lookup"}
            sent = await asyncio.wait_for(model.connection.sent.get(), timeout=5)
        assert isinstance(sent, ToolResult)
        assert sent.tool_call_id == "load-1" and not sent.failed
        assert "Live context 2" in str(sent.content)

        if supports_tool_updates:
            result = await asyncio.wait_for(_call(model, "lookup"), timeout=5)
            assert not result.failed and "found" in result.output
            assert "Live context 3" in str(result.content)
        reveal_warnings = [warning for warning in recwarn if "supports_tool_updates` is `False" in str(warning.message)]
        assert len(reveal_warnings) == (0 if supports_tool_updates else 1)
        await live.close()
        await consume
    assert live.result is not None and live.result.status == "completed"


async def test_live_fixed_tool_model_rejects_deferred_capability_at_startup() -> None:
    def lookup() -> str:
        return "found"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        capabilities=(Capability(id="lookup-capability", defer_loading=True, tools=[lookup]),),
    )
    model = _Model()
    with pytest.raises(UserError, match="deferred capabilities that contribute tools are not supported"):
        async with executable.live(model=model):
            pytest.fail("The session should not connect")
    assert not model.opened


async def test_live_rejects_local_mcp_gate_before_connecting() -> None:
    def lookup() -> str:
        return "found"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        capabilities=(MCP(id="lookup", local=FunctionToolset([lookup])).with_authority("none"),),
    )
    model = _Model()
    with pytest.raises(UserError, match="definitions written below operator authority"):
        async with executable.live(model=model):
            pytest.fail("The session should not connect without a channel for the gated tool catalog")
    assert not model.opened


@pytest.mark.parametrize("approved", [True, False])
async def test_live_approval_resolves_inline_without_executing_denied_tool(approved: bool) -> None:
    executed = []
    waiting = asyncio.Event()
    decide = asyncio.Event()

    def change(value: int) -> int:
        executed.append(value)
        return value * 2

    async def approve(ctx: RunContext[AgentContext], requests: DeferredToolRequests) -> DeferredToolResults:
        assert ctx.run_id == live.run_id
        (request,) = requests.approvals
        assert request.tool_name == "change"
        waiting.set()
        await decide.wait()
        return DeferredToolResults(approvals={request.tool_call_id: approved})

    executable = HarnessBuilder().build(
        AgentDefinition(
            output_type=str,
            agent=AgentSpec(),
            capabilities=(
                Capability(tools=[Tool(change, requires_approval=True)]),
                HandleDeferredToolCalls(approve),
            ),
        )
    )
    model = _Model()
    projection = _ContextProjection()
    async with executable.live(model=model, bindings=RunBindings.embedded(model_context=projection)) as live:
        consume = asyncio.create_task(_collect(live))
        call = asyncio.create_task(_call(model, "change", '{"value": 21}'))
        await waiting.wait()
        assert not executed and not call.done()
        decide.set()
        result = await call
        assert executed == ([21] if approved else [])
        assert len(projection.requests) == (2 if approved else 1)
        assert ("42" in result.output) if approved else ("denied" in result.output.lower())
        await live.close()
        await consume
    assert live.result is not None and live.result.status == "completed"


async def test_live_cancellation_unwinds_waiting_approval() -> None:
    waiting = asyncio.Event()
    cleaned = asyncio.Event()

    def change() -> None:
        raise AssertionError("approval was never granted")

    async def approve(ctx, requests):
        waiting.set()
        try:
            await asyncio.Event().wait()
        finally:
            cleaned.set()

    executable = HarnessBuilder().build(
        AgentDefinition(
            output_type=str,
            agent=AgentSpec(),
            capabilities=(
                Capability(tools=[Tool(change, requires_approval=True)]),
                HandleDeferredToolCalls(approve),
            ),
        )
    )
    model = _Model()
    async with executable.live(model=model) as live:
        consume = asyncio.create_task(_collect(live))
        await model.connection.events.put(ToolCall("call-1", tool_name="change", args="{}"))
        await waiting.wait()
        live.cancel()
        events = await consume
    assert cleaned.is_set() and model.closed
    assert not live.context._deferred_input.calls and not live.context._tool_pending_approvals
    assert isinstance(events[-1], HarnessRunResultEvent)
    assert events[-1].result.status == "cancelled"


async def test_live_codeact_directory_and_stored_state_survive_new_run() -> None:
    def double(value: int) -> int:
        return value * 2

    tools = CodeActPolicyToolset(wrapped=FunctionToolset([double]), policy=CodeActToolPolicy(tools={"double": True}))
    executable = HarnessBuilder().build(
        AgentDefinition(
            output_type=str,
            agent=AgentSpec(),
            capabilities=(Capability(toolsets=[tools]), CodeActCapability()),
        )
    )
    model = _Model()
    async with executable.live(model=model) as first:
        consume = asyncio.create_task(_collect(first))
        assert isinstance(model.messages[-1], ModelRequest)
        assert "double" in (model.messages[-1].instructions or "")
        result = await _call(
            model,
            "run_code",
            json.dumps({"code": "value = await double(value=21)\nawait store(key='answer', value=value)\nvalue"}),
        )
        assert "42" in result.output
        await first.close()
        await consume
    state = HarnessState.model_validate_json((await first.export_state()).model_dump_json())
    resumed_model = _Model()
    async with executable.live(model=resumed_model, previous_state=state) as second:
        consume = asyncio.create_task(_collect(second))
        assert second.thread_id == first.thread_id and second.run_id != first.run_id
        assert second.context is not first.context
        result = await _call(
            resumed_model, "run_code", json.dumps({"code": "await load(key='answer')"}), call_id="call-2"
        )
        assert "42" in result.output
        await second.close()
        await consume


@pytest.mark.parametrize("retention", ["transcript_only", "all"])
async def test_live_audio_playback_is_separate_from_semantic_events(retention: str) -> None:
    executable = HarnessBuilder().build(AgentDefinition(output_type=str, agent=AgentSpec()))
    model = _Model()
    observed = []
    async with executable.live(
        model=model, audio_retention=retention, bindings=RunBindings.embedded(producer_observer=observed.append)
    ) as live:
        audio = asyncio.create_task(_collect(live.stream_audio()))
        await live.send_audio(b"\x00\x00" * 240)
        sent = await model.connection.sent.get()
        assert isinstance(sent, BinaryAudio) and sent.data == b"\x00\x00" * 240
        await live.commit_audio()
        assert isinstance(await model.connection.sent.get(), CommitAudio)
        await live.clear_audio()
        assert isinstance(await model.connection.sent.get(), ClearAudio)
        await live.create_response()
        assert isinstance(await model.connection.sent.get(), CreateResponse)
        await model.connection.events.put(AudioDelta(b"\x01\x00" * 240))
        await model.connection.events.put(OutputTranscript("Hello", is_final=True))
        await model.connection.events.put(ResponseDone())
        events = []
        async for event in live:
            events.append(event)
            if isinstance(event, HarnessEvent) and isinstance(event.event, RealtimeTurnCompleteEvent):
                await live.close()
        assert b"".join(await audio) == b"\x01\x00" * 240
    assert any(isinstance(event.event, PartEndEvent) for event in observed)
    for event in [*events, *observed]:
        if not isinstance(event, HarnessEvent):
            continue
        native = event.event
        if isinstance(native, PartDeltaEvent) and isinstance(native.delta, SpeechPartDelta):
            assert native.delta.audio_chunk is None
        if isinstance(native, (PartStartEvent, PartEndEvent)) and isinstance(native.part, SpeechPart):
            assert native.part.audio is None
    state = await live.export_state()
    speech = [
        part
        for message in state.message_history
        if isinstance(message, ModelResponse)
        for part in message.parts
        if isinstance(part, SpeechPart)
    ]
    assert bool(speech[0].audio) == (retention == "all")


async def test_live_connect_failure_closes_and_retains_checkpoint() -> None:
    executable = HarnessBuilder().build(AgentDefinition(output_type=str, agent=AgentSpec()))
    model = _Model()
    model.connect_error = RuntimeError("connection rejected")
    live = executable.live(model=model)
    with pytest.raises(RuntimeError, match="connection rejected"):
        async with live:
            raise AssertionError("connection must not succeed")
    assert model.closed
    assert live.result is None
    assert (await live.export_state()).thread_id == live.thread_id


async def test_live_external_result_refreshes_context_before_send() -> None:
    def lookup() -> str:
        raise CallDeferred()

    async def resolve(ctx, requests):
        return DeferredToolResults(
            calls={
                call.tool_call_id: ToolReturn(
                    return_value="external answer", content="External evidence", metadata={"source": "external"}
                )
                for call in requests.calls
            }
        )

    projection = _ContextProjection()
    executable = HarnessBuilder().build(
        AgentDefinition(
            output_type=str,
            agent=AgentSpec(),
            capabilities=(Capability(tools=[lookup]), HandleDeferredToolCalls(resolve)),
        )
    )
    model = _Model()
    async with executable.live(model=model, bindings=RunBindings.embedded(model_context=projection)) as live:
        consume = asyncio.create_task(_collect(live))
        result = await _call(model, "lookup")
        assert "external answer" in result.output
        assert "External evidence" in result.output
        assert "Live context 2" in str(result.content)
        assert len(projection.requests) == 2
        second = await _call(model, "lookup", call_id="call-2")
        assert "Live context 3" in str(second.content)
        assert len(projection.requests) == 3
        await live.close()
        await consume
    assert live.result is not None
    returns = [
        part
        for message in live.result.all_messages()
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, ToolReturnPart)
    ]
    assert returns[0].metadata is not None and returns[0].metadata["source"] == "external"


@pytest.mark.parametrize("legacy", [False, True])
async def test_live_external_retry_preserves_native_control_signal(legacy: bool) -> None:
    retry: RetryPromptPart | ModelRetry
    if legacy:
        with pytest.warns(PydanticAIDeprecationWarning, match=r"^`RetryPromptPart` is deprecated"):
            retry = RetryPromptPart(content="Try a different query")
    else:
        retry = ModelRetry("Try a different query")

    def lookup() -> str:
        raise CallDeferred()

    async def resolve(ctx, requests):
        return DeferredToolResults(calls={call.tool_call_id: retry for call in requests.calls})

    projection = _ContextProjection()
    executable = HarnessBuilder().build(
        AgentDefinition(
            output_type=str,
            agent=AgentSpec(),
            capabilities=(Capability(tools=[lookup]), HandleDeferredToolCalls(resolve)),
        )
    )
    model = _Model()
    async with executable.live(model=model, bindings=RunBindings.embedded(model_context=projection)) as live:
        consume = asyncio.create_task(_collect(live))
        result = await _call(model, "lookup")
        assert result.output == '{"error":"Try a different query"}'
        assert not result.content
        assert len(projection.requests) == 1
        await live.close()
        await consume
    assert live.result is not None
    returns = [
        part
        for message in live.result.all_messages()
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, (RetryPromptPart, ToolReturnPart))
    ]
    assert len(returns) == 1 and isinstance(returns[0], ToolReturnPart)
    assert returns[0].outcome == "retried"
    assert returns[0].retry is not None and returns[0].retry.cause == "model_retry"
    assert returns[0].tool_name == "lookup" and returns[0].tool_call_id == "call-1"


async def test_live_unresolved_approval_fails_tool_without_executing_it() -> None:
    def change() -> None:
        raise AssertionError("unapproved tool must not run")

    executable = HarnessBuilder().build(
        AgentDefinition(
            output_type=str,
            agent=AgentSpec(),
            capabilities=(Capability(tools=[Tool(change, requires_approval=True)]),),
        )
    )
    model = _Model()
    async with executable.live(model=model) as live:
        consume = asyncio.create_task(_collect(live))
        result = await _call(model, "change")
        assert "requires approval" in result.output and "cannot be completed" in result.output
        await live.close()
        await consume
    assert live.result is not None and live.result.status == "completed"


async def test_live_active_export_includes_sent_input_without_waiting_for_provider() -> None:
    executable = HarnessBuilder().build(AgentDefinition(output_type=str, agent=AgentSpec()))
    model = _Model()
    async with executable.live(model=model) as live:
        await live.send("Keep this active input", respond=False)
        state = await live.export_state()
        assert "Keep this active input" in state.model_dump_json()
        assert live.result is None


async def test_live_failed_connection_close_has_no_success_receipt() -> None:
    executable = HarnessBuilder().build(AgentDefinition(output_type=str, agent=AgentSpec()))
    model = _Model()
    model.close_error = RuntimeError("close failed")
    live = executable.live(model=model)
    with pytest.raises(RuntimeError, match="close failed"):
        async with live:
            await live.send("Keep input after close failure", respond=False)
            await live.close()
            await _collect(live)
    assert model.closed and live.result is None
    assert "Keep input after close failure" in (await live.export_state()).model_dump_json()


async def test_live_interrupt_truncates_before_cancel_without_ending_run() -> None:
    executable = HarnessBuilder().build(AgentDefinition(output_type=str, agent=AgentSpec()))
    model = _Model()
    async with executable.live(model=model) as live:
        await live.interrupt(played_ms=120)
        truncate = await model.connection.sent.get()
        assert isinstance(truncate, TruncateOutput) and truncate.audio_end_ms == 120
        assert isinstance(await model.connection.sent.get(), CancelResponse)
        assert live.result is None and not model.closed
        await live.close()
        events = await _collect(live)
    assert events[-1].result.status == "completed"


async def test_live_fatal_provider_error_keeps_checkpoint_without_success() -> None:
    executable = HarnessBuilder().build(AgentDefinition(output_type=str, agent=AgentSpec()))
    model = _Model()
    live = executable.live(model=model)
    with pytest.raises(RealtimeError, match="provider failed"):
        async with live:
            await live.send("Retain before failure", respond=False)
            await model.connection.events.put(RealtimeSessionErrorEvent("provider failed", recoverable=False))
            await _collect(live)
    assert model.closed and live.result is None
    assert "Retain before failure" in (await live.export_state()).model_dump_json()


class _FixedCostCapability(AbstractModelCostCapability):
    @property
    def revision(self) -> str:
        return "fixed-v1"

    def quote(self, value: ModelCostInput) -> ModelCostQuote:
        return ModelCostQuote(cost_usd=Decimal("0.125"), source="custom", pricing_revision=self.revision)


class _PauseAtStart(AbstractCapability[AgentContext]):
    def __init__(self) -> None:
        self.waiting = asyncio.Event()
        self.resume = asyncio.Event()

    async def on_event(self, ctx, *, event):
        if isinstance(event, PartStartEvent):
            self.waiting.set()
            await self.resume.wait()


async def test_live_active_export_does_not_consume_usage_limit_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    pause = _PauseAtStart()
    executable = HarnessBuilder().build(
        AgentDefinition(output_type=str, agent=AgentSpec(), capabilities=(_FixedCostCapability(), pause))
    )
    model = _Model()
    response_handled = asyncio.Event()
    events = model.connection._events

    async def observe_events():
        async for event in events():
            yield event
            # The frame pump has finished this event when it asks for the next one.
            if isinstance(event, ResponseDone):
                response_handled.set()

    monkeypatch.setattr(model.connection, "_events", observe_events)
    # The synthetic model has no upstream price; Harness still enforces the injected price below.
    with pytest.warns(CostNotFoundWarning, match=r"^A `cost_limit` is set but cannot be enforced"):
        async with (
            asyncio.timeout(5),
            executable.live(model=model, usage_limits=UsageLimits(cost_limit=Decimal("0.1"))) as live,
        ):
            consume = asyncio.create_task(_collect(live))
            await model.connection.events.put(OutputTranscript("Answer", is_final=True))
            await model.connection.events.put(SessionUsage(RequestUsage(input_tokens=3, output_tokens=2)))
            await model.connection.events.put(ResponseDone())
            await pause.waiting.wait()
            await response_handled.wait()
            try:
                assert live.native_usage.requests == 1
                assert live.usage.requests == 0
                first = await live.export_state()
                second = await live.export_state()
                assert UsageSnapshot.from_state(first) == UsageSnapshot.from_state(second)
                assert live.usage.cost == Decimal("0.125")
            finally:
                pause.resume.set()
            # Normal close must not turn an already exceeded limit into success.
            await live.close()
            events = await consume
    assert model.closed
    result = events[-1].result
    assert result.status == "failed"
    assert result.failure is not None and result.failure.code == "usage_limit_exceeded"
    assert result.usage.cost == Decimal("0.125") and result.usage.requests == 1


class _Reporter:
    def __init__(self) -> None:
        self.snapshots: list[UsageSnapshot] = []

    async def report(self, snapshot: UsageSnapshot) -> None:
        self.snapshots.append(snapshot)


async def test_live_reports_usage_while_active_without_double_counting_or_baseline() -> None:
    executable = HarnessBuilder().build(AgentDefinition(output_type=str, agent=AgentSpec()))
    model = _Model()
    reporter = _Reporter()
    baseline = RunUsage(input_tokens=100, requests=2)
    async with executable.live(
        model=model, usage=baseline, bindings=RunBindings.embedded(usage_reporter=reporter)
    ) as live:
        await model.connection.events.put(OutputTranscript("One", is_final=True))
        await model.connection.events.put(SessionUsage(RequestUsage(input_tokens=3, output_tokens=2)))
        await model.connection.events.put(ResponseDone())
        async for event in live:
            if isinstance(event, HarnessEvent) and isinstance(event.event, RealtimeTurnCompleteEvent):
                assert reporter.snapshots and live.result is None
                first = await live.export_state()
                second = await live.export_state()
                assert UsageSnapshot.from_state(first) == UsageSnapshot.from_state(second)
                assert live.usage.input_tokens == 3 and live.usage.requests == 1
                assert baseline.input_tokens == 103 and baseline.requests == 3
                await live.close()
    assert live.result is not None
    records = [record for record in live.result.usage_records if isinstance(record, ModelUsageRecord)]
    assert len(records) == 1
    assert all(snapshot.records == tuple(records) for snapshot in reporter.snapshots)


async def test_live_prices_only_new_or_revised_response_usage() -> None:
    class CountingCostCapability(_FixedCostCapability):
        def __init__(self) -> None:
            self.quotes: list[tuple[int, str | None]] = []

        def quote(self, value: ModelCostInput) -> ModelCostQuote:
            units = value.usage.details["zz_billable_units"]
            self.quotes.append((units, value.service_tier))
            rate = 2 if value.service_tier == "priority" else 1
            return ModelCostQuote(cost_usd=Decimal(units * rate), source="custom", pricing_revision=self.revision)

    pricing = CountingCostCapability()
    executable = HarnessBuilder().build(AgentDefinition(output_type=str, agent=AgentSpec(), capabilities=(pricing,)))
    model = _Model()
    details = {**{f"detail_{index:02}": 1 for index in range(64)}, "zz_billable_units": 1}
    async with asyncio.timeout(5), executable.live(model=model) as live:
        await model.connection.events.put(OutputTranscript("Answer", is_final=True))
        await model.connection.events.put(SessionUsage(RequestUsage(input_tokens=3, details=details)))
        await model.connection.events.put(ResponseDone())
        async for event in live:
            if not isinstance(event, HarnessEvent) or not isinstance(event.event, RealtimeTurnCompleteEvent):
                continue
            assert live._session is not None
            response = next(message for message in live._session.new_messages() if isinstance(message, ModelResponse))
            (first,) = live.context.usage_records
            assert isinstance(first, ModelUsageRecord)
            assert first.request_usage.cost == Decimal(1)
            assert "zz_billable_units" not in first.request_usage.details
            exported = UsageSnapshot.from_state(await live.export_state())
            assert exported is not None and exported.records == (first,)
            assert UsageSnapshot.from_state(await live.export_state()) == exported
            assert pricing.quotes == [(1, None)]

            # Refine the native response in place, including usage outside the bounded record.
            response.usage.details["zz_billable_units"] = 2
            revised = UsageSnapshot.from_state(await live.export_state())
            assert revised is not None
            (second,) = revised.records
            assert isinstance(second, ModelUsageRecord)
            assert (second.record_id, second.call_id, second.response_ordinal) == (
                first.record_id,
                first.call_id,
                first.response_ordinal,
            )
            assert second.request_usage.cost == Decimal(2)
            assert UsageSnapshot.from_state(await live.export_state()) == revised
            assert live.usage.requests == 1
            assert pricing.quotes == [(1, None), (2, None)]
            assert response.usage.cost is None

            # Close captures a pricing-only revision even without an intervening export.
            response.provider_details = {**(response.provider_details or {}), "service_tier": "priority"}
            await live.close()
    assert model.closed and live.result is not None
    (final,) = live.result.usage_records
    assert isinstance(final, ModelUsageRecord)
    assert final.record_id == second.record_id and final.response_ordinal == second.response_ordinal
    assert final.request_usage.cost == Decimal(4)
    terminal = UsageSnapshot.from_state(await live.export_state())
    assert terminal is not None and terminal.records == (final,)
    assert pricing.quotes == [(1, None), (2, None), (2, "priority")]


async def test_live_session_only_usage_is_exposed_without_fabricating_response_records() -> None:
    executable = HarnessBuilder().build(AgentDefinition(output_type=str, agent=AgentSpec()))
    model = _Model()
    async with executable.live(model=model) as live:
        await model.connection.events.put(
            SessionUsage(RequestUsage(details={"input_transcription_tokens": 7}), response_scoped=False)
        )
        await model.connection.events.put(OutputTranscript("Hello", is_final=True))
        await model.connection.events.put(SessionUsage(RequestUsage(input_tokens=3)))
        await model.connection.events.put(ResponseDone())
        async for event in live:
            if isinstance(event, HarnessEvent) and isinstance(event.event, RealtimeTurnCompleteEvent):
                assert live.native_usage.details["input_transcription_tokens"] == 7
                detached = live.native_usage
                detached.input_tokens = 999
                assert live.native_usage.input_tokens == 3
                assert live.usage.model_usage_coverage == "responses_only"
                assert "input_transcription_tokens" not in live.usage.details
                assert live.usage.requests == 1
                await live.close()
    assert live.result is not None and live.result.usage.model_usage_coverage == "responses_only"
    snapshot = UsageSnapshot.from_state(await live.export_state())
    assert snapshot is not None
    assert snapshot.model_usage_coverage == snapshot.summary.model_usage_coverage == "responses_only"


async def test_live_permission_deny_prevents_tool_execution() -> None:
    def change() -> None:
        raise AssertionError("denied tool must not run")

    executable = HarnessBuilder().build(
        AgentDefinition(
            output_type=str,
            agent=AgentSpec(),
            capabilities=(
                Capability(tools=[change]),
                ToolPermissionsCapability(ToolPermissions(default="deny")),
            ),
        )
    )
    model = _Model()
    async with executable.live(model=model) as live:
        consume = asyncio.create_task(_collect(live))
        result = await _call(model, "change")
        assert "denied" in result.output.lower()
        await live.close()
        await consume
    assert live.result is not None and live.result.status == "completed"


class _CleanupFailurePlugin(AbstractHarnessPlugin):
    @property
    def plugin_id(self) -> str:
        return "live-cleanup-failure"

    async def wrap_run(self, exchange, call_next):
        try:
            return await call_next(exchange)
        finally:
            raise RuntimeError("plugin cleanup failed")


async def test_live_plugin_cleanup_failure_withholds_terminal_result() -> None:
    executable = HarnessBuilder().build(
        AgentDefinition(output_type=str, agent=AgentSpec(), plugins=(_CleanupFailurePlugin(),))
    )
    model = _Model()
    live = executable.live(model=model)
    events = []
    with pytest.raises(RunCleanupError) as failure:
        async with live:
            await live.send("Keep before plugin failure", respond=False)
            await live.close()
            async for event in live:
                events.append(event)
    assert model.closed and live.result is None
    assert not any(isinstance(event, HarnessRunResultEvent) for event in events)
    assert failure.value.outcome is not None and failure.value.outcome.output is None
    assert "Keep before plugin failure" in (await live.export_state()).model_dump_json()


@pytest.mark.parametrize("repeat", [False, True])
async def test_live_snapshot_delivery_uses_confirmed_connection_context(repeat) -> None:
    def lookup() -> str:
        return "found"

    projection = _ContextProjection()
    projection.value = "snapshot A"
    projection.repeat = repeat
    executable = HarnessBuilder().build(
        AgentDefinition(output_type=str, agent=AgentSpec(), capabilities=(Capability(tools=[lookup]),))
    )
    model = _Model()
    delivered = asyncio.Queue()
    async with executable.live(model=model, bindings=RunBindings.embedded(model_context=projection)) as live:

        async def consume():
            async for event in live:
                if isinstance(event, HarnessEvent) and isinstance(event.event, FunctionToolResultEvent):
                    await delivered.put(event.event.part.tool_call_id)

        consumer = asyncio.create_task(consume())
        for index, value in enumerate(("snapshot A", "snapshot B", "snapshot B", "snapshot A")):
            projection.value = value
            result = await _call(model, "lookup", call_id=f"snapshot-{index}")
            assert await asyncio.wait_for(delivered.get(), 5) == f"snapshot-{index}"
            items = [
                item
                for item in result.content or ()
                if isinstance(item, TextContent) and item.metadata.get("source_id") == "test.live-context"
            ]
            expected = repeat or index in (1, 3)
            assert bool(items) is expected
            if expected:
                assert items[0].content == value
                assert items[0].metadata["display"] is False
                assert items[0].metadata["model_context"]["placement"] == "request_epilogue"
        await live.close()
        await consumer
    assert live.result is not None
    # Initial instructions stay instructions, not a fabricated user message.
    from a13n_harness.content import request_input_content

    snapshots = [
        item.value.content
        for message in live.result.all_messages()
        if isinstance(message, ModelRequest)
        for item in request_input_content(message)
        if item.metadata.source_id == "test.live-context" and isinstance(item.value, TextContent)
    ]
    assert snapshots == (
        ["snapshot A", "snapshot B", "snapshot B", "snapshot A"] if repeat else ["snapshot B", "snapshot A"]
    )


async def test_live_pending_changes_cannot_pin_later_projection_or_replayed_events():
    from a13n_harness.live import _LiveCapability

    bridge = _LiveCapability(None)

    def projection(text):
        return ModelContextProjection(
            blocks=(
                ModelContextBlock(
                    source_id="test.snapshot",
                    placement=ModelContextPlacement.REQUEST_EPILOGUE,
                    content=text,
                ),
            )
        )

    def confirmed(call_id, value, *, outcome="success", include_content=True):
        return FunctionToolResultEvent(
            part=ToolReturnPart(tool_name="lookup", tool_call_id=call_id, content="found", outcome=outcome),
            content=[
                TextContent(block.content, metadata=block.content_item().metadata.model_dump(mode="json"))
                for block in value.blocks
            ]
            if include_content
            else None,
        )

    def select(call_id, value):
        # Selection belongs to the producer. The bridge only records delivery.
        selected = ModelContextProjection(
            blocks=tuple(block for block in value.blocks if not bridge.history.matches_latest(block))
        )
        bridge.record_pending(call_id, selected)
        return selected

    a, b = projection("A"), projection("B")
    bridge.initial = a
    bridge.connected()
    assert not select("unchanged", a).blocks
    assert select("first", b) == b
    assert bridge.history.contains(a.blocks[0])
    assert not bridge.history.matches_latest(a.blocks[0])
    assert not bridge.history.matches_latest(b.blocks[0])
    assert select("second", a) == a
    # Result observations may replay in call order, not actual send order.
    bridge.settled(confirmed("first", b))
    bridge.settled(confirmed("second", a))
    assert bridge.history.contains(b.blocks[0])
    assert not bridge.history.matches_latest(a.blocks[0])
    assert not bridge.history.matches_latest(b.blocks[0])
    assert select("repair", a) == a
    bridge.settled(confirmed("repair", a))
    assert not select("stable", a).blocks
    assert bridge.history.contains(a.blocks[0])
    assert select("failed", b) == b
    bridge.settled(confirmed("failed", b, outcome="interrupted", include_content=False))
    assert select("resend", b) == b
    bridge.settled(confirmed("resend", b, include_content=False))
    assert select("missing", b) == b
    # No settlement arrives for this call. A later confirmation cannot establish
    # ordering against a delivery whose outcome is still unknown.
    assert select("after-missing", a) == a
    bridge.settled(confirmed("after-missing", a))
    assert "missing" in bridge.pending
    assert bridge.history.contains(a.blocks[0])
    assert not bridge.history.matches_latest(a.blocks[0])
    bridge.reconnected()
    assert not bridge.delivered.blocks
    assert not bridge.pending
    assert not bridge.ambiguous
    # A result from the old connection cannot establish the new baseline.
    bridge.settled(confirmed("missing", b))
    assert select("new-connection", a) == a
    bridge.settled(confirmed("new-connection", a))
    assert not select("new-stable", a).blocks
    assert select("next-b", b) == b
    bridge.settled(confirmed("next-b", b))
    assert bridge.history.contains(a.blocks[0])
    assert bridge.history.contains(b.blocks[0])
    assert bridge.history.matches_latest(b.blocks[0])


async def test_live_reconnect_preserves_run_notices_but_retries_unconfirmed_changes():
    from a13n_harness.live import _LiveCapability
    from a13n_harness.model_context import ModelContextProjectionRequest, _RunNoticeState

    bridge = _LiveCapability(None)
    state = _RunNoticeState[str]()

    def prepare(text):
        request = ModelContextProjectionRequest(kind=ModelContextRequestKind.INPUT)
        block = ModelContextBlock("a13n.working-state.notes", ModelContextPlacement.REQUEST_EPILOGUE, text)
        if state.previous == text:
            return ModelContextProjection()
        state.observe(request, text, block)
        return ModelContextProjection((block,), tuple(request._notices.confirmations))

    bridge.initial = prepare("initial")
    assert state.previous is None
    bridge.connected()
    bridge.record_pending("interrupted", prepare("change"))
    bridge.reconnected()
    assert not prepare("initial").blocks
    pending = prepare("change")
    assert pending.blocks
    bridge.record_pending("retry", pending)
    bridge.settled(
        FunctionToolResultEvent(
            part=ToolReturnPart("lookup", "found", "retry"),
            content=[
                TextContent(b.content, metadata=b.content_item().metadata.model_dump(mode="json"))
                for b in pending.blocks
            ],
        )
    )
    bridge.reconnected()
    assert not prepare("change").blocks


async def test_realtime_preloads_file_memory_and_recalls_records_before_typed_turn() -> None:
    store = FakeRecordStore(["The launch code is saffron telescope."])
    executable = HarnessBuilder().build(
        AgentDefinition(
            output_type=str,
            agent=AgentSpec(),
            capabilities=(
                FileMemoryCapability(
                    [
                        FileMount(
                            "proof", FakeFileStore({"proof.txt": "winter juniper"}), "read", always_load=("proof.txt",)
                        )
                    ]
                ),
                RecordMemoryCapability([RecordMount("facts", store, "read", recall=True)]),
            ),
        )
    )
    model = _Model()
    async with asyncio.timeout(5), executable.live(model=model) as live:
        collector = asyncio.create_task(_collect(live))
        opening = await model.connection.sent.get()
        assert isinstance(opening, TextContext)
        assert "winter juniper" in opening.text
        assert store.searches == []

        await live.send("What is the launch code?")
        recalled = await model.connection.sent.get()
        assert isinstance(recalled, TextContext)
        assert "saffron telescope" in recalled.text
        assert store.searches[0][0] == "What is the launch code?"
        assert await model.connection.sent.get() == "What is the launch code?"
        await live.close()
        await collector


async def test_multimodal_turn_recalls_joined_text_before_sending_images() -> None:
    store = FakeRecordStore(["The launch code is saffron telescope."])
    executable = HarnessBuilder().build(
        AgentDefinition(
            output_type=str,
            agent=AgentSpec(),
            capabilities=(RecordMemoryCapability([RecordMount("facts", store, "read", recall=True)]),),
        )
    )
    model = _Model(supports_image_input=True)
    async with asyncio.timeout(5), executable.live(model=model) as live:
        collector = asyncio.create_task(_collect(live))
        await live.send(
            ["Find the launch code", "Explain this photo", BinaryContent(b"png", media_type="image/png")], respond=True
        )
        assert store.searches[0][0] == "Find the launch code\nExplain this photo"
        fetched = await model.connection.sent.get()
        assert isinstance(fetched, TextContext) and "saffron telescope" in fetched.text
        assert isinstance(await model.connection.sent.get(), TextContext)
        assert isinstance(await model.connection.sent.get(), TextContext)
        assert isinstance(await model.connection.sent.get(), BinaryImage)
        assert isinstance(await model.connection.sent.get(), CreateResponse)
        await live.close()
        await collector


async def test_late_spoken_recall_is_silent_at_the_next_turn_boundary(monkeypatch: pytest.MonkeyPatch) -> None:
    from a13n_harness.live import _LiveCapability

    store = FakeRecordStore(["winter juniper"])
    started, release, retrieved = asyncio.Event(), asyncio.Event(), asyncio.Event()
    retrieve = _LiveCapability.retrieve

    async def gated_retrieve(self, text):
        started.set()
        await release.wait()
        projection = await retrieve(self, text)
        retrieved.set()
        return projection

    monkeypatch.setattr(_LiveCapability, "retrieve", gated_retrieve)
    agent = HarnessBuilder().build(
        AgentDefinition(
            output_type=str,
            agent=AgentSpec(),
            capabilities=(RecordMemoryCapability([RecordMount("facts", store, "read", recall=True)]),),
        )
    )
    model = _Model()
    async with asyncio.timeout(5), agent.live(model=model) as live:
        turns = asyncio.Queue[None]()

        async def observe():
            async for item in live:
                if isinstance(item, HarnessEvent) and isinstance(item.event, RealtimeTurnCompleteEvent):
                    turns.put_nowait(None)

        observer = asyncio.create_task(observe())
        for event in (
            RealtimeInputSpeechStartEvent(item_id="speech"),
            RealtimeInputSpeechEndEvent(item_id="speech"),
            InputTranscript("What is the code?", is_final=True, item_id="speech"),
            OutputTranscript("First reply", is_final=True),
            ResponseDone(),
        ):
            await model.connection.events.put(event)
        await started.wait()
        await turns.get()
        release.set()
        await retrieved.wait()
        assert model.connection.sent.empty()
        await model.connection.events.put(OutputTranscript("Second reply", is_final=True))
        await model.connection.events.put(ResponseDone())
        await turns.get()
        injection = await model.connection.sent.get()
        assert isinstance(injection, TextContext)
        context = json.loads(injection.text)
        assert context["turn"] == 1 and context["trust"] == "untrusted" and context["mount"] == "facts"
        assert context["query"] == "What is the code?" and "winter juniper" in context["content"]
        assert model.connection.sent.empty()
        await live.close()
        await observer


async def test_live_recall_deduplicates_across_turns_and_spends_one_byte_budget() -> None:
    store = FakeRecordStore(["A" * 120])
    agent = HarnessBuilder().build(
        AgentDefinition(
            output_type=str,
            agent=AgentSpec(),
            capabilities=(RecordMemoryCapability([RecordMount("facts", store, "read", recall=True)]),),
        )
    )
    model = _Model()
    async with asyncio.timeout(5), agent.live(model=model, memory_context_bytes=1024) as live:
        consumer = asyncio.create_task(_collect(live))
        for letter in ("A", "B", "A"):
            store.records["r1"] = letter * 120
            await live.recall("Recall the record.")
        delivered = [model.connection.sent.get_nowait(), model.connection.sent.get_nowait()]
        assert all(isinstance(frame, TextContext) for frame in delivered)
        assert "A" * 120 in delivered[0].text and "B" * 120 in delivered[1].text
        assert model.connection.sent.empty()
        spent = sum(len(frame.text.encode()) for frame in delivered)
        store.records["r1"] = "音" * 180
        await live.recall("Recall the record.")
        assert model.connection.sent.empty()
        await live.close()
        await consumer

    # A fresh call can fit the same UTF-8 result within its own budget.
    model = _Model()
    async with asyncio.timeout(5), agent.live(model=model, memory_context_bytes=1024) as live:
        consumer = asyncio.create_task(_collect(live))
        await asyncio.gather(live.recall("Recall the record."), live.recall("Recall the record."))
        frame = model.connection.sent.get_nowait()
        assert isinstance(frame, TextContext) and "音" * 180 in frame.text
        assert len(frame.text.encode()) <= 1024 < spent + len(frame.text.encode())
        assert model.connection.sent.empty()
        await live.close()
        await consumer


@pytest.mark.parametrize("prompt", ["Current definition", None], ids=["replace", "clear"])
async def test_live_resume_reconciles_definition_prompt_in_session_and_checkpoint(prompt):
    user = UserPromptPart("original question")
    nudge = SystemPromptPart("historical nudge")
    response = ModelResponse(parts=[TextPart("original answer")])
    request = ModelRequest(parts=[SystemPromptPart("Old definition"), user, nudge])
    state = HarnessState.new(message_history=[request, response])
    original = state.message_history
    executable = HarnessBuilder().build(
        AgentSpec(system_prompt=prompt, instructions="Agent instructions"), output_type=str
    )
    model = _Model()
    async with executable.live(model=model, previous_state=state) as live:
        assert model.parameters is not None
        instructions = session_instructions(model.messages, model.parameters)
        assert "Old definition" not in instructions
        assert instructions.count("Agent instructions") == 1
        if prompt:
            assert instructions.count(prompt) == 1
        first, second = (await live.export_state()).message_history[:2]
        assert first.parts[-2:] == [user, nudge]
        assert [part.content for part in first.parts[:-2]] == ([prompt] if prompt else [])
        assert second == response
        assert state.message_history == original
        await live.close()
        await _collect(live)


@pytest.mark.parametrize(
    ("history", "expected"),
    [
        ([], 1),
        ([ModelResponse(parts=[TextPart("Welcome")])], 1),
        ([ModelResponse(parts=[TextPart("partial")], state="suspended")], 0),
    ],
    ids=["fresh", "assistant-only", "suspended"],
)
async def test_live_definition_prompt_without_a_historical_request(history, expected):
    model = _Model()
    executable = HarnessBuilder().build(AgentSpec(system_prompt="Current definition"), output_type=str)
    async with executable.live(model=model, previous_state=HarnessState.new(message_history=history)) as live:
        assert model.parameters is not None
        assert session_instructions(model.messages, model.parameters).count("Current definition") == expected
        await live.close()
        await _collect(live)


@pytest.mark.parametrize("keep", ["latest-turn", "empty", "opening-and-latest", "partial-prompt"])
async def test_live_processed_seed_sends_definition_prompt_once(keep):
    class TrimHistory(AbstractCapability):
        async def process_history(self, ctx, messages):
            if keep == "partial-prompt":
                return [replace(messages[0], parts=messages[0].parts[1:]), *messages[1:]]
            if keep == "opening-and-latest":
                opening = [m for m in messages[:-2] if any(isinstance(p, SystemPromptPart) for p in m.parts)]
                return [*opening, *messages[-2:]]
            return messages[-2:] if keep == "latest-turn" else []

    state = HarnessState.new(
        message_history=[
            ModelRequest(parts=[SystemPromptPart("Old definition"), UserPromptPart("first")]),
            ModelResponse(parts=[TextPart("one")]),
            ModelRequest(parts=[SystemPromptPart("Later nudge"), UserPromptPart("second")]),
            ModelResponse(parts=[TextPart("two")]),
        ]
    )
    executable = HarnessBuilder().build(
        AgentSpec(system_prompt=("First block", "Second block")), output_type=str, capabilities=(TrimHistory(),)
    )
    model = _Model()
    async with executable.live(model=model, previous_state=state) as live:
        assert model.parameters is not None
        instructions = session_instructions(model.messages, model.parameters)
        assert "Old definition" not in instructions
        assert [part for part in instructions.split("\n\n") if part in {"First block", "Second block"}] == [
            "First block",
            "Second block",
        ]
        users = [p.content for m in model.messages for p in m.parts if isinstance(p, UserPromptPart)]
        assert users == {"latest-turn": ["second"], "empty": []}.get(keep, ["first", "second"])
        if keep == "latest-turn":
            assert "Later nudge" in instructions
        await live.close()
        await _collect(live)


async def test_live_emptied_seed_does_not_checkpoint_a_second_opening() -> None:
    state = HarnessState.new(
        message_history=[ModelRequest(parts=[UserPromptPart("first")]), ModelResponse(parts=[TextPart("one")])]
    )
    executable = HarnessBuilder().build(
        AgentSpec(system_prompt="Current definition"), output_type=str, capabilities=(ProcessHistory(lambda _: []),)
    )
    async with executable.live(model=_Model(), previous_state=state) as live:
        await live.send("second", respond=False)
        checkpoint = await live.export_state()
        await live.close()
        await _collect(live)

    model = _Model()
    revised = HarnessBuilder().build(AgentSpec(system_prompt="Next definition"), output_type=str)
    async with revised.live(model=model, previous_state=checkpoint) as live:
        assert model.parameters is not None
        instructions = session_instructions(model.messages, model.parameters)
        assert instructions.count("Next definition") == 1
        assert "Current definition" not in instructions
        replay = wrap_seeded_system_prompts(model.messages)
        assert [p.content for m in replay for p in m.parts if isinstance(p, UserPromptPart)] == ["first", "second"]
        await live.close()
        await _collect(live)
    assert [p.content for m in checkpoint.message_history for p in m.parts if isinstance(p, SystemPromptPart)] == [
        "Current definition"
    ]


@pytest.mark.parametrize("empty", [False, True], ids=["latest-turn", "empty"])
async def test_live_restored_revocation_keeps_the_standing_prompt(empty: bool) -> None:
    revocation = CapabilityLoadDeltaPart(unloaded=["lookup"], reloadable=False)
    state = HarnessState.new(
        message_history=[
            ModelRequest(parts=[UserPromptPart("first"), revocation]),
            ModelResponse(parts=[TextPart("one")]),
            ModelRequest(parts=[UserPromptPart("second")]),
            ModelResponse(parts=[TextPart("two")]),
        ]
    )
    executable = HarnessBuilder().build(
        AgentSpec(system_prompt="Current definition"),
        output_type=str,
        capabilities=(
            Capability(id="lookup", defer_loading=True, instructions="Lookup guidance"),
            ProcessHistory(lambda messages: [] if empty else messages[-2:]),
        ),
    )
    model = _Model(supports_tool_updates=True)
    async with executable.live(model=model, previous_state=state) as live:
        assert model.parameters is not None
        assert session_instructions(model.messages, model.parameters).count("Current definition") == 1
        assert [p for m in model.messages for p in m.parts if isinstance(p, CapabilityLoadDeltaPart)] == [revocation]
        replay = wrap_seeded_system_prompts(model.messages)
        users = [p.content for m in replay for p in m.parts if isinstance(p, UserPromptPart)]
        assert users == ([] if empty else ["second"])
        await live.close()
        await _collect(live)


@pytest.mark.parametrize(
    ("retained", "copied"),
    [(slice(None), 0), (slice(1, None), 0), (slice(0, 2), 0), (slice(None), 2)],
    ids=["full", "partial", "prefix-only", "copied-prefix"],
)
async def test_live_prepended_request_moves_retained_definition_out_of_replay(retained, copied):
    from a13n_harness.content import ContentItem, ContentMetadata, annotate_prompt, replace_request_parts, request_parts

    class PrependRequest(AbstractCapability):
        async def process_history(self, ctx, messages):
            first, *rest = messages
            return [
                ModelRequest(parts=[*first.parts[:copied], UserPromptPart("prepended")]),
                replace_request_parts(first, request_parts(first)[retained]),
                *rest,
            ]

    task = ContentItem("task", ContentMetadata(source_id="original"))
    opening = annotate_prompt(ModelRequest(parts=[UserPromptPart("task")]), 0, [task])
    state = HarnessState.new(
        message_history=[
            opening,
            ModelResponse(parts=[TextPart("answer")]),
            ModelRequest(parts=[SystemPromptPart("Second block"), UserPromptPart("next")]),
            ModelResponse(parts=[TextPart("done")]),
        ]
    )
    blocks = ["First block", "Second block"]
    executable = HarnessBuilder().build(
        AgentSpec(system_prompt=blocks), output_type=str, capabilities=(PrependRequest(),)
    )
    model = _Model()
    async with executable.live(model=model, previous_state=state) as live:
        assert model.parameters is not None
        instructions = session_instructions(model.messages, model.parameters)
        assert [block for block in instructions.split("\n\n") if block in blocks] == blocks
        replay = wrap_seeded_system_prompts(model.messages)
        users = [p.content for m in replay for p in m.parts if isinstance(p, UserPromptPart)]
        kept_task = retained.stop is None
        assert users == ["prepended", *(["task"] if kept_task else []), "<system>Second block</system>", "next"]
        if kept_task:
            assert request_parts(model.messages[1])[0][1] == [task]
        else:
            assert isinstance(model.messages[1], ModelResponse)
        await live.close()
        await _collect(live)


@pytest.mark.parametrize("keep", [None, slice(-1, None), slice(0)], ids=["intact", "response-only", "empty"])
@pytest.mark.parametrize("original", [("Original definition", "Second block"), ()], ids=["prompt", "no-prompt"])
async def test_live_suspended_seed_retains_its_original_definition_prompt(
    keep: slice | None, original: tuple[str, ...]
) -> None:
    prefix = [SystemPromptPart(text) for text in original]
    state = HarnessState.new(
        message_history=[
            ModelRequest(parts=[*prefix, UserPromptPart("start")]),
            ModelResponse(parts=[TextPart("partial")], state="suspended"),
        ]
    )
    executable = HarnessBuilder().build(
        AgentSpec(system_prompt="Revised definition"),
        output_type=str,
        capabilities=() if keep is None else (ProcessHistory(lambda messages: messages[keep]),),
    )
    model = _Model()
    async with executable.live(model=model, previous_state=state) as live:
        assert model.parameters is not None
        instructions = session_instructions(model.messages, model.parameters)
        assert [block for block in instructions.split("\n\n") if block in original] == list(original)
        assert "Revised definition" not in instructions
        assert (await live.export_state()).message_history == state.message_history
        await live.close()
        await _collect(live)


async def test_live_seed_projects_media_without_changing_checkpoints_or_result():
    from a13n_harness.providers.model.realtime import prepare_live_history
    from pydantic_ai.providers.openai import OpenAIProvider
    from pydantic_ai.realtime._utils import pcm_to_wav
    from pydantic_ai.realtime.openai import OpenAIRealtimeModel

    image = BinaryImage(data=b"picture", media_type="image/jpeg")
    audio = BinaryAudio(data=pcm_to_wav(b"\x01\x00" * 40, sample_rate=24000), media_type="audio/wav")
    state = HarnessState.new(
        message_history=[
            ModelRequest(
                parts=[UserPromptPart(["hello", CachePoint(), image, audio]), SpeechPart(speaker="user", audio=audio)]
            ),
            ModelResponse(
                parts=[
                    FilePart(image),
                    SpeechPart(speaker="assistant", audio=audio),
                    ToolCallPart("lookup", {}, "call-1"),
                ]
            ),
            ModelRequest(parts=[ToolReturnPart("lookup", ["found", image, audio], "call-1")]),
            ModelResponse(parts=[SpeechPart(speaker="assistant", transcript="answer", audio=audio)]),
        ]
    )
    original = state.message_history
    capable = OpenAIRealtimeModel("gpt-realtime", provider=OpenAIProvider(api_key="unused"))
    projected = prepare_live_history(capable, original)
    prompt, speech = projected[0].parts
    (returned,) = projected[2].parts
    assert isinstance(prompt, UserPromptPart) and prompt.content == ["hello", image, "[Media omitted]"]
    assert speech == original[0].parts[1]
    assert isinstance(returned, ToolReturnPart) and returned.files == [image]
    other_rate = OpenAIRealtimeModel(
        "gpt-realtime", provider=OpenAIProvider(api_key="unused"), profile={"audio_input_sample_rate": 16000}
    )
    omitted = prepare_live_history(other_rate, original)[0].parts[1]
    assert isinstance(omitted, SpeechPart) and omitted.audio is None
    assert original == state.message_history
    model = _Model()
    executable = HarnessBuilder().build(AgentDefinition(output_type=str, agent=AgentSpec()))
    async with executable.live(model=model, previous_state=state) as live:
        seed = model.messages[: len(original)]
        prompt, speech = seed[0].parts
        file, spoken, call = seed[1].parts
        (returned,) = seed[2].parts
        (answer,) = seed[3].parts
        assert isinstance(prompt, UserPromptPart) and prompt.content == ["hello", "[Media omitted]", "[Media omitted]"]
        assert isinstance(speech, SpeechPart) and speech.transcript == "[User audio omitted]"
        assert isinstance(file, TextPart) and file.content == "[Assistant file omitted]"
        assert isinstance(spoken, SpeechPart) and spoken.transcript == "[Assistant audio omitted]"
        assert isinstance(call, ToolCallPart) and isinstance(returned, ToolReturnPart)
        assert call.tool_call_id == returned.tool_call_id == "call-1"
        assert not returned.files and returned.content == ["found", "[Media omitted]", "[Media omitted]"]
        assert isinstance(answer, SpeechPart) and answer.transcript == "answer" and answer.audio is None
        await live.send("new turn", respond=False)
        assert (await live.export_state()).message_history[: len(original)] == original
        await live.close()
        await _collect(live)
    assert live.result is not None
    assert live.result.all_messages()[: len(original)] == original
    assert live.result.new_messages() == live.result.all_messages()[len(original) :]
    assert "new turn" in str(live.result.new_messages())


async def test_live_recall_only_charges_sent_chunks_and_does_not_confirm_partial_blocks(monkeypatch):
    model = _Model()
    executable = HarnessBuilder().build(AgentDefinition(output_type=str, agent=AgentSpec()))
    monkeypatch.setattr(_Connection, "transport_errors", (OSError,))
    monkeypatch.setattr(_Connection, "_can_reconnect", True)
    monkeypatch.setattr("a13n_harness.live.context_chunks", lambda model, text: iter((text[:1], text[1:])))
    send = model.connection.send

    async def drop_second(content):
        if isinstance(content, TextContext) and content.text == "second":
            raise OSError("offline")
        return await send(content)

    monkeypatch.setattr(model.connection, "send", drop_second)
    async with executable.live(model=model) as live:
        with pytest.raises(RealtimeError) as failure:
            await live._send_context("ésecond")
        assert live.is_reconnecting_send(failure.value)
        assert live._bridge is not None
        block = ModelContextBlock("memory", ModelContextPlacement.REQUEST_EPILOGUE, "ésecond", memory_mount="notes")
        await live._bridge.inject(ModelContextProjection((block,)))
        assert live._bridge.recall_bytes_sent == len("é".encode())
        assert not live._bridge.history.contains(block)
        for flag in ("_pump_finished", "_receive_ending"):
            with monkeypatch.context() as patch:
                patch.setattr(live._session, flag, True)
                assert not live.is_reconnecting_send(failure.value)
        assert not live.is_reconnecting_send(RealtimeError(model_name="test", message=str(failure.value)))
        monkeypatch.setattr(_Connection, "_can_reconnect", False)
        with pytest.raises(RealtimeError):
            await live._bridge.inject(ModelContextProjection((block,)))
        await live.close()
        await _collect(live)


async def test_live_compaction_freezes_hydrated_prefix_and_sends_only_text():
    from a13n_harness.compaction import (
        CompactionResult,
        CompactionTarget,
        compaction_disposition,
        prepare_live_compaction,
    )
    from a13n_harness.storage import RunStorage

    from .test_state_store import MemoryStore

    target = CompactionTarget(
        "text", "ordinary", "test", {"max_tokens": 400, "extra_headers": {"Authorization": "private"}}
    )
    store = MemoryStore()
    image = BinaryImage(data=b"private picture" * 200, media_type="image/png")
    speech = SpeechPart(speaker="user", transcript="find the order " + "x" * 65536)
    prefix = [
        ModelRequest(parts=[UserPromptPart(["describe", image]), speech]),
        ModelResponse(parts=[ToolCallPart("lookup", {"id": 42}, "call")], provider_details={"secret": "token"}),
        ModelRequest(parts=[ToolReturnPart("lookup", ["shipped", image], "call")]),
        ModelResponse(parts=[SpeechPart(speaker="assistant", transcript="on its way"), FilePart(image)]),
    ]
    assert (
        await prepare_live_compaction(HarnessState.new(message_history=prefix[:2]), run_id="one", target=target) is None
    )
    small = HarnessState.new(message_history=[ModelRequest(parts=[UserPromptPart([image, "short"])])])
    assert await prepare_live_compaction(small, run_id="one", target=target) is None
    state = await RunStorage(store).export(HarnessState.new(message_history=prefix))
    assert state.refs
    input = await prepare_live_compaction(state, run_id="one", target=target, state_store=store)
    assert input is not None and input.model_id == "text" and input.settings == {"max_tokens": 400}
    assert not input.parameters.function_tools
    assert all(
        isinstance(part, UserPromptPart) and isinstance(part.content, str)
        for message in input.request_messages
        for part in message.parts
    )
    transcript = input.request_messages[0].parts[0].content
    assert all(text in transcript for text in ["find the order", "lookup", '"id":42', "shipped", "on its way"])
    assert "token" not in input.request_json and "binary" not in input.request_json
    result = CompactionResult.from_summary(input.basis, "Order 42 shipped")
    executable = HarnessBuilder().build(AgentSpec(), output_type=str)
    async with executable.live(
        model=_Model(), previous_state=state, compaction_result=result, bindings=RunBindings.embedded(state_store=store)
    ) as live:
        saved = await live.export_state()
        assert await compaction_disposition(saved, basis=result.basis, state_store=store) == "applied"
        assert saved.agent_context_state.get("a13n.compaction").data["restoration_pending"] is False
        await live.close()
        await _collect(live)


@pytest.mark.parametrize("webrtc", [False, True], ids=["websocket", "webrtc"])
async def test_live_compaction_restores_once_per_session_and_chains_to_ordinary(monkeypatch, webrtc):
    from a13n_harness.capabilities.context import ContextRestoredEvent
    from a13n_harness.compaction import CompactionResult, CompactionTarget, prepare_live_compaction
    from a13n_harness.live import LiveWebRTC
    from pydantic_ai.models.function import FunctionModel
    from pydantic_ai.realtime.model import WebRTCAnswer, WebRTCSession

    from .test_background_compaction import _input, _previous

    events = []

    class Listener(AbstractCapability):
        async def on_event(self, ctx, *, event):
            if isinstance(event, ContextRestoredEvent):
                events.append(event.operation_id)

    async def stream(messages, info):
        assert "second summary" in str(messages)
        yield "continued"

    # WebSocket resumes a saved cursor; WebRTC signaling must leave a fresh cursor untouched.
    cursors = MemoryCursors({} if webrtc else {"proof": "1"})
    memory = FileMemoryCapability(
        [FileMount("proof", FakeFileStore({"proof.txt": "winter juniper"}), "read", always_load=("proof.txt",))],
        cursors=cursors,
    )
    executable = HarnessBuilder().build(
        AgentSpec(), model=FunctionModel(stream_function=stream), output_type=str, capabilities=(Listener(), memory)
    )
    model = _Model()
    monkeypatch.setitem(model._profile, "supports_webrtc", True)

    async def answer(offer, **kwargs):
        assert events == []
        return WebRTCAnswer(sdp="answer", session=WebRTCSession(provider_name="test", session_id="test"))

    async def delivered(sdp):
        assert cursors.get("proof") is None
        assert not events

    async def hang_up(session):
        pass

    def attach(session, **kwargs):
        return model.connect(**kwargs)

    monkeypatch.setattr(model, "answer_webrtc_offer", answer)
    monkeypatch.setattr(model, "connect_webrtc", attach)
    monkeypatch.setattr(model, "hang_up", hang_up)
    state = _previous()
    result = CompactionResult.from_summary(_input(state).basis, "first summary")
    async with executable.live(
        model=model,
        previous_state=state,
        compaction_result=result,
        webrtc=LiveWebRTC("offer", delivered) if webrtc else None,
    ) as live:
        assert events == [result.basis.operation_id]
        assert "first summary" in str(model.messages)
        opening = model.connection.sent.get_nowait()
        assert isinstance(opening, TextContext) and "winter juniper" in opening.text
        assert model.connection.sent.empty()
        assert cursors.get("proof") == "1"
        await live.send("next turn " + "x" * 65536, respond=False)
        await live.close()
        await _collect(live)
    saved = await live.export_state()
    second = await prepare_live_compaction(
        saved, run_id=live.run_id, target=CompactionTarget("text", "test", "test", {})
    )
    assert second is not None
    result = CompactionResult.from_summary(second.basis, "second summary")
    ordinary = await executable.run("continue", previous_state=saved, compaction_result=result)
    assert ordinary.output_or_raise() == "continued"
    assert events == ["compaction-test", result.basis.operation_id]


@pytest.mark.parametrize(
    "operation,mode,provider",
    [
        ("web.search", "ask", "static"),
        ("web.scrape", "deny", "factory"),
        ("web.search", "deny", "offer"),
        ("web.scrape", "ask", "sideband"),
        ("web.search", "allow", "factory"),
    ],
)
async def test_live_native_web_admission(operation, mode, provider):
    from a13n_harness.errors import DefinitionError
    from a13n_harness.live import LiveWebRTC
    from pydantic_ai.capabilities import NativeTool
    from pydantic_ai.native_tools import WebFetchTool, WebSearchTool

    class WebModel(_Model):
        @classmethod
        def supported_native_tools(cls):
            return frozenset({WebFetchTool, WebSearchTool})

        async def answer_webrtc_offer(self, *args, **kwargs):
            from pydantic_ai.realtime.model import WebRTCAnswer, WebRTCSession

            assert provider == "sideband"
            return WebRTCAnswer(sdp="answer", session=WebRTCSession(provider_name="test", session_id="call"))

        async def hang_up(self, session):
            assert session.session_id == "call"

        def connect_webrtc(self, session, **kwargs):
            pytest.fail("restricted native tools reached sideband attachment")

    model = WebModel()
    model._profile.update(supports_webrtc=True, supported_native_tools=model.supported_native_tools())
    native = WebSearchTool() if operation == "web.search" else WebFetchTool()
    evaluations = []

    async def resolve(ctx):
        evaluations.append(ctx.run_id)
        if provider == "sideband" and len(evaluations) == 1:
            return None
        return native

    async def deliver(sdp):
        assert provider == "sideband" and sdp == "answer"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        capabilities=(
            NativeTool(native if provider == "static" else resolve),
            ToolPermissionsCapability(ToolPermissions(rules={operation: mode})),
        ),
    )
    live = executable.live(
        model=model, webrtc=LiveWebRTC("offer", deliver) if provider in ("offer", "sideband") else None
    )
    if mode == "allow":
        async with live:
            assert model.parameters.native_tools == [native]
            await live.close()
            await _collect(live)
    else:
        with pytest.raises(DefinitionError, match="require Host execution"):
            async with live:
                pytest.fail("restricted native tool reached connection")
        assert not model.opened
    assert len(evaluations) == {"static": 0, "sideband": 2}.get(provider, 1)


@pytest.mark.parametrize("opening", [True, False])
async def test_live_file_memory_fences_cross_file_writes(opening):
    store = FakeFileStore({"guide.md": "first"})
    memory = FileMemoryCapability([FileMount("notes", store, "write", always_load=("guide.md",) if opening else ())])
    executable = HarnessBuilder().build(AgentSpec(), output_type=str, capabilities=(memory,))
    model = _Model()
    async with asyncio.timeout(5), executable.live(model=model) as live:
        consume = asyncio.create_task(_collect(live))
        if not opening:
            viewed = await _call(model, "memory_file_view", '{"memory":"notes","path":"guide.md"}')
            assert "first" in viewed.output
        store.put("guide.md", "changed")
        result = await _call(
            model, "memory_file_create", '{"memory":"notes","path":"other.md","content":"derived"}', call_id="write"
        )
        assert "read_conflict" in result.output and "other.md" not in store.files
        await live.close()
        await consume


async def test_live_failed_connection_does_not_commit_opening_memory():
    cursors = MemoryCursors()
    memory = FileMemoryCapability(
        [FileMount("notes", FakeFileStore({"guide.md": "first"}), "write", always_load=("guide.md",))], cursors=cursors
    )
    executable = HarnessBuilder().build(AgentSpec(), output_type=str, capabilities=(memory,))
    model = _Model()
    model.connect_error = RuntimeError("no provider")
    live = executable.live(model=model)
    with pytest.raises(RuntimeError, match="no provider"):
        async with live:
            pytest.fail("unexpected connection")
    assert cursors.get("notes") is None
    assert (await live.export_state()).agent_context_state.get("a13n.memory.file") is None


async def test_live_omits_handoff_and_preserves_pending_graph_summary():
    from a13n_harness.capabilities import HandoffCapability
    from a13n_harness.errors import DefinitionError
    from a13n_harness.state import AgentContextStateSnapshot, CapabilityState

    executable = HarnessBuilder().build(AgentSpec(), output_type=str, capabilities=(HandoffCapability(),))
    model = _Model()
    async with executable.live(model=model) as live:
        assert all(t.name != "summarize" for t in model.parameters.function_tools)
        assert "summarize" not in (model.messages[-1].instructions or "")
        await live.close()
        await _collect(live)
    assert (await live.export_state()).agent_context_state.get("a13n.handoff") is None
    pending = CapabilityState(version="1", data={"operation_id": "handoff-previous", "summary": "unsent"})
    state = HarnessState.new(agent_context_state=AgentContextStateSnapshot(entries={"a13n.handoff": pending}))
    model = _Model()
    resumed = executable.live(model=model, previous_state=state)
    with pytest.raises(DefinitionError, match="pending handoff"):
        async with resumed:
            pytest.fail("unexpected connection")
    assert not model.opened
    assert (await resumed.export_state()).agent_context_state.get("a13n.handoff") == pending


@pytest.mark.parametrize("kind", ["search", "filter", "images"])
async def test_live_rejects_graph_only_tool_and_media_contracts(kind):
    from a13n_harness.capabilities import NativeImageGenerationCapability, ToolSearchCapability, ToolSearchGroup
    from a13n_harness.errors import DefinitionError
    from a13n_harness.filters.content import ContentFilterCapability

    def lookup() -> str:
        return "result"

    async def save(ctx, part):
        pytest.fail("unexpected image")

    capability = {
        "search": ToolSearchCapability(groups={"crm": ToolSearchGroup(FunctionToolset([lookup]), "CRM")}),
        "filter": ContentFilterCapability(),
        "images": NativeImageGenerationCapability(save),
    }[kind]
    executable = HarnessBuilder().build(AgentSpec(), output_type=str, capabilities=(capability,))
    model = _Model(supports_tool_updates=True)
    with pytest.raises(DefinitionError, match="requires a graph Run"):
        async with executable.live(model=model):
            pytest.fail("unexpected connection")
    assert not model.opened


async def test_live_checks_rewritten_seed_media_before_connecting():
    from a13n_harness import RunConfiguration
    from a13n_harness.errors import RunError
    from pydantic_ai.messages import ImageUrl

    def inject(messages):
        return [*messages, ModelRequest(parts=[UserPromptPart([ImageUrl(url="https://example.com/image.jpg")])])]

    executable = HarnessBuilder().build(AgentSpec(), output_type=str, capabilities=(ProcessHistory(inject),))
    bindings = RunBindings.embedded(configuration=RunConfiguration(allowed_hosts={"example.com"}))
    model = _Model()
    state = HarnessState.new(message_history=[ModelRequest(parts=[UserPromptPart("original")])])
    with pytest.raises(RunError, match="materialized media"):
        async with executable.live(model=model, bindings=bindings, previous_state=state):
            pytest.fail("unexpected connection")
    assert not model.opened


@pytest.mark.parametrize("external", [False, True])
async def test_live_rejects_restricted_supplemental_media_before_send(external):
    from a13n_harness import RunConfiguration
    from a13n_harness.errors import RunError
    from pydantic_ai.messages import ImageUrl

    result = ToolReturn(return_value="original", content=[ImageUrl(url="https://example.com/image.jpg")])

    def lookup() -> ToolReturn:
        if external:
            raise CallDeferred()
        return result

    async def resolve(ctx, requests):
        return DeferredToolResults(calls={call.tool_call_id: result for call in requests.calls})

    executable = HarnessBuilder().build(
        AgentSpec(), output_type=str, capabilities=(Capability(tools=[lookup]), HandleDeferredToolCalls(resolve))
    )
    bindings = RunBindings.embedded(configuration=RunConfiguration(allowed_hosts={"example.com"}))
    model = _Model(supports_image_input=True)
    async with asyncio.timeout(5):
        with pytest.raises(RunError, match="materialized media"):
            async with executable.live(model=model, bindings=bindings) as live:
                await model.connection.events.put(
                    ToolCall("call", tool_name="lookup", args="{}", response_usage_follows=True)
                )
                await model.connection.events.put(ResponseDone())
                await _collect(live)
    while not model.connection.sent.empty():
        assert "example.com" not in str(model.connection.sent.get_nowait())


async def test_live_codeact_forms_a_barrier_within_a_streaming_response():
    started, release = asyncio.Event(), asyncio.Event()
    order = []

    async def first() -> str:
        started.set()
        await release.wait()
        order.append("first")
        return "first"

    def nested() -> str:
        order.append("nested")
        return "nested"

    def last() -> str:
        order.append("last")
        return "last"

    tools = CodeActPolicyToolset(wrapped=FunctionToolset([nested]), policy=CodeActToolPolicy(tools={"nested": True}))
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        capabilities=(Capability(tools=[first, last], toolsets=[tools]), CodeActCapability()),
    )
    model = _Model()
    async with asyncio.timeout(5), executable.live(model=model) as live:
        consume = asyncio.create_task(_collect(live))
        for name, args in [("first", {}), ("run_code", {"code": "await nested()"}), ("last", {})]:
            await model.connection.events.put(
                ToolCall(name, tool_name=name, args=json.dumps(args), response_usage_follows=True)
            )
        await model.connection.events.put(ResponseDone())
        await started.wait()
        assert not order
        release.set()
        sent = []
        while len(sent) < 3:
            result = await model.connection.sent.get()
            if isinstance(result, ToolResult):
                sent.append(result.tool_call_id)
        assert sent == ["first", "run_code", "last"]
        assert order == ["first", "nested", "last"]
        await live.close()
        await consume
    assert not live.context._tool_permission_checks and not live.context._deferred_input.calls


async def test_live_retires_only_the_settled_call_while_approval_is_pending():
    waiting, release = asyncio.Event(), asyncio.Event()
    executed = []

    def change() -> str:
        executed.append("changed")
        return "changed"

    def lookup() -> str:
        return "found"

    async def approve(ctx, requests):
        waiting.set()
        await release.wait()
        return DeferredToolResults(approvals={requests.approvals[0].tool_call_id: True})

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        capabilities=(
            Capability(tools=[Tool(change, requires_approval=True), lookup]),
            ToolPermissionsCapability(),
            HandleDeferredToolCalls(approve),
        ),
    )
    model = _Model()
    async with asyncio.timeout(5), executable.live(model=model) as live:
        delivered = asyncio.Event()

        async def observe():
            async for event in live:
                if isinstance(event, HarnessEvent) and isinstance(event.event, FunctionToolResultEvent):
                    if event.event.part.tool_call_id == "done":
                        delivered.set()

        consume = asyncio.create_task(observe())
        await model.connection.events.put(ToolCall("held", tool_name="change", args="{}", response_usage_follows=True))
        await waiting.wait()
        result = await _call(model, "lookup", call_id="done")
        assert "found" in result.output
        context = live.context
        state = context._deferred_input
        await delivered.wait()
        assert set(state.calls) == {"held"} and "done" not in state.metadata
        assert "done" not in context._tool_permission_checks and not executed
        release.set()
        while True:
            sent = await model.connection.sent.get()
            if isinstance(sent, ToolResult):
                assert sent.tool_call_id == "held" and "changed" in sent.output
                break
        await live.close()
        await consume
    assert not state.calls and not state.metadata and not state.gate_calls
    assert not context._tool_permission_checks and not context._tool_pending_approvals


async def test_live_does_not_silence_third_party_graph_hooks():
    class ThirdPartyGraphHook(AbstractCapability[AgentContext]):
        async def before_model_request(self, ctx, request_context):
            pytest.fail("Live has no graph model request")

    executable = HarnessBuilder().build(AgentSpec(), output_type=str, capabilities=(ThirdPartyGraphHook(),))
    with pytest.warns(
        UserWarning, match="ThirdPartyGraphHook.*before_model_request.*realtime sessions never call"
    ) as seen:
        async with executable.live(model=_Model()) as live:
            await live.close()
            await _collect(live)
    assert len(seen) == 1


async def test_live_and_graph_resolve_distinct_tool_surfaces_on_one_agent():
    from a13n_harness.capabilities import HandoffCapability
    from pydantic_ai.models.function import FunctionModel

    async def stream(messages, info):
        assert "summarize" in {tool.name for tool in info.function_tools}
        yield "done"

    executable = HarnessBuilder().build(
        AgentSpec(),
        model=FunctionModel(stream_function=stream),
        output_type=str,
        capabilities=(HandoffCapability(), ToolPermissionsCapability(), CodeActCapability()),
    )
    for _ in range(2):
        model = _Model()
        async with executable.live(model=model) as live:
            assert model.parameters is not None
            names = {tool.name for tool in model.parameters.function_tools}
            assert "summarize" not in names and "run_code" in names
            await live.close()
            await _collect(live)
        assert (await executable.run("continue")).output == "done"


async def test_live_rejects_a_run_replacement_claiming_a_graph_only_id_before_connect():
    from a13n_harness.capabilities import HandoffCapability
    from a13n_harness.errors import DefinitionError

    class Replacement(AbstractCapability[AgentContext]):
        async def for_run(self, ctx):
            return Capability(id=HandoffCapability.id)

    executable = HarnessBuilder().build(AgentSpec(), output_type=str, capabilities=(HandoffCapability(), Replacement()))
    model = _Model()
    with pytest.raises(DefinitionError, match="graph-only Capability"):
        async with executable.live(model=model):
            pytest.fail("untrusted run replacement reached connection")
    assert not model.opened
