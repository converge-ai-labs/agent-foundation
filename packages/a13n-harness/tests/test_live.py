from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncGenerator, AsyncIterator, Sequence
from contextlib import asynccontextmanager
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
)
from a13n_harness.capabilities import (
    CodeActCapability,
    FileMemoryCapability,
    FileMount,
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
from a13n_harness.usage import UsageSnapshot
from pydantic_ai import RunContext, Tool, ToolReturn
from pydantic_ai.capabilities import AbstractCapability, Capability, HandleDeferredToolCalls
from pydantic_ai.messages import (
    FunctionToolResultEvent,
    ModelMessage,
    ModelRequest,
    ModelResponse,
    PartStartEvent,
    RealtimeTurnCompleteEvent,
    SpeechPart,
    TextContent,
    ToolReturnPart,
)
from pydantic_ai.models import ModelRequestParameters
from pydantic_ai.realtime import RealtimeModel, RealtimeModelSettings
from pydantic_ai.realtime.codec import (
    OutputTranscript,
    RealtimeCodecEvent,
    RealtimeConnection,
    RealtimeInput,
    ResponseDone,
    SessionUsage,
    TextContext,
    ToolCall,
    ToolResult,
    UpdateTools,
)
from pydantic_ai.realtime.lifecycle import InferredLifecycle, LifecycleEvent, RealtimeFrame
from pydantic_ai.tools import DeferredToolRequests, DeferredToolResults
from pydantic_ai.toolsets import DynamicToolset, FunctionToolset
from pydantic_ai.usage import RequestUsage

from .memory_helpers import FakeFileStore, FakeRecordStore

pytestmark = pytest.mark.anyio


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


@pytest.mark.parametrize("supports_tool_updates", [True])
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


class _Reporter:
    def __init__(self) -> None:
        self.snapshots: list[UsageSnapshot] = []

    async def report(self, snapshot: UsageSnapshot) -> None:
        self.snapshots.append(snapshot)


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
