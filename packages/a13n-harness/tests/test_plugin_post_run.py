from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from dataclasses import replace
from types import SimpleNamespace
from typing import TypedDict

import pytest
from a13n_harness import AbstractHarnessPlugin, HarnessBuilder, PluginError, RunBindings
from a13n_harness._tool_execution import TOOL_EXECUTION_METADATA_KEY
from a13n_harness.capabilities.tool_execution import ToolExecutionCapability
from a13n_harness.fork import _PrefixCapture
from a13n_harness.tool_execution import ToolExecutionConfig, ToolExecutionRuntime
from pydantic_ai import Tool
from pydantic_ai.agent.spec import AgentSpec
from pydantic_ai.capabilities import Capability, NativeTool
from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart, ToolReturnPart
from pydantic_ai.models import ModelRequestContext, ModelRequestParameters
from pydantic_ai.models.function import DeltaToolCall, FunctionModel
from pydantic_ai.models.openai import OpenAIResponsesModelSettings
from pydantic_ai.native_tools import WebSearchTool
from pydantic_ai.tools import ToolDefinition
from pydantic_ai.usage import UsageLimits

from .test_plugins import TaskAffineEnvironment
from .test_responses_transport import endpoint

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize("convenience", [False, True])
async def test_post_run_reuses_bound_plugins_after_environment_closes(convenience):
    environment = TaskAffineEnvironment()
    calls = []
    hooks = []

    def lookup(value: str) -> str:
        pytest.fail(f"Fork dispatched a tool: {value}")

    async def stream(messages, info):
        calls.append((messages, info))
        yield " Next\nline " if messages[-1].parts[0].content == "Follow up" else "Answer"

    model = FunctionModel(
        stream_function=stream,
        profile={"supports_thinking": True},
        settings=OpenAIResponsesModelSettings(
            openai_native_tools=({"type": "web_search"},), openai_transport="websocket", thinking="low"
        ),
    )

    class Plugin(AbstractHarnessPlugin):
        def __init__(self, name, data=None):
            self._name = name
            self.data = data

        @property
        def plugin_id(self):
            return self._name

        def get_capabilities(self):
            if self.plugin_id == "outer":
                return (Capability(tools=[Tool(lookup, metadata={"private": True})]),)
            return ()

        async def for_run(self, context):
            return Plugin(self.plugin_id, context.environment)

        async def wrap_run(self, exchange, call_next):
            result = await call_next(exchange)
            assert self.data is exchange.context.environment
            assert not environment.closed.is_set()
            self.data = "captured"
            hooks.append(f"wrap:{self.plugin_id}")
            return result

        async def post_run(self, context):
            assert self.data == "captured"
            assert environment.closed.is_set()
            assert context.metadata["original"] is True
            assert context.agent.definition is executable.definition
            assert context.agent.settled_model_id == model.model_name
            assert context.agent.can_replay_prefix
            assert context.result.output == "Answer"
            hooks.append(f"post:{self.plugin_id}")
            if self.plugin_id == "inner":
                assert await context.agent.complete_text("Follow up") == " Next\nline "

    executable = HarnessBuilder().build(
        AgentSpec(), output_type=str, model=model, plugins=(Plugin("outer"), Plugin("inner"))
    )
    kwargs = dict(
        bindings=RunBindings.embedded(environment=environment, metadata={"original": True}),
        usage_limits=UsageLimits(request_limit=1),
    )
    if convenience:
        result = await executable.run("Start", **kwargs)
    else:
        async with executable.stream("Start", **kwargs) as stream_run:
            assert stream_run.post_run is None
            async for _ in stream_run:
                pass
        assert hooks == ["wrap:inner", "wrap:outer"]
        result = stream_run.result
        session = stream_run.post_run
        assert session is not None
        await session.run()
        with pytest.raises(PluginError, match="only run once"):
            await session.run()
    assert hooks == ["wrap:inner", "wrap:outer", "post:inner", "post:outer"]
    assert result is not None and len(result.usage_records) == 1
    initial, fork = calls
    assert fork[0][:-2] == initial[0]
    assert fork[0][-1].parts[0].content == "Follow up"
    assert fork[1].function_tools == [replace(tool, metadata=None) for tool in initial[1].function_tools]
    assert fork[1].model_settings["openai_native_tools"] == initial[1].model_settings["openai_native_tools"]
    assert fork[1].model_settings["tool_choice"] == "none"
    assert fork[1].model_settings["openai_transport"] == "http"
    assert initial[1].model_settings["openai_transport"] == "websocket"
    assert fork[1].model_request_parameters.thinking == initial[1].model_request_parameters.thinking == "low"


async def test_post_run_completes_while_detached_tool_retains_environment():
    environment = TaskAffineEnvironment()
    runtime = ToolExecutionRuntime()
    release = asyncio.Event()
    executions = []
    hooks = []

    async def background():
        await release.wait()
        return "done"

    async def stream(messages, info):
        if messages[-1].parts[0].content == "Continue":
            yield "Follow-up"
            return
        for message in messages:
            for part in message.parts:
                if isinstance(part, ToolReturnPart):
                    executions.append(part.content["execution_id"])
                    yield "Answer"
                    return
        yield {0: DeltaToolCall(name="background", json_args="{}", tool_call_id="call-background")}

    class Plugin(AbstractHarnessPlugin):
        @property
        def plugin_id(self):
            return "post-run"

        async def post_run(self, context):
            assert not environment.closed.is_set()
            hooks.append(await context.agent.complete_text("Continue"))

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        plugins=(Plugin(),),
        capabilities=(
            ToolExecutionCapability(ToolExecutionConfig(mode="auto", foreground_wait_seconds=0)),
            Capability(tools=[Tool(background, metadata={TOOL_EXECUTION_METADATA_KEY: "owned"})]),
        ),
    )
    thread_id = None
    try:
        async with executable.stream(
            "Start", bindings=RunBindings.embedded(environment=environment, tool_execution=runtime)
        ) as stream_run:
            thread_id = stream_run.thread_id
            async for _ in stream_run:
                pass
        assert stream_run.post_run is not None
        await asyncio.wait_for(stream_run.post_run.run(), timeout=2)
        assert hooks == ["Follow-up"]
    finally:
        release.set()
        if executions:
            await runtime.wait(thread_id, executions[0])
    assert environment.closed.is_set()


@pytest.mark.parametrize("cancel", [False, True])
async def test_post_run_isolates_failures_but_propagates_cancellation(cancel):
    calls = []

    class Plugin(AbstractHarnessPlugin):
        def __init__(self, name):
            self._name = name

        @property
        def plugin_id(self):
            return self._name

        async def post_run(self, context):
            calls.append(self.plugin_id)
            if self.plugin_id == "inner":
                if cancel:
                    raise asyncio.CancelledError
                raise ValueError("inner failed")
            raise TypeError("outer failed")

    async def stream(messages, info):
        yield "Answer"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        plugins=(Plugin("outer"), Plugin("inner")),
    )
    if cancel:
        with pytest.raises(asyncio.CancelledError):
            await executable.run("Start", bindings=RunBindings.embedded())
        assert calls == ["inner"]
    else:
        with pytest.raises(ExceptionGroup) as error:
            await executable.run("Start", bindings=RunBindings.embedded())
        assert [str(cause) for cause in error.value.exceptions] == ["inner failed", "outer failed"]
        assert calls == ["inner", "outer"]


@pytest.mark.parametrize(
    ("settings", "part"),
    [
        ({"openai_conversation_id": "conv-test"}, TextPart("Reply")),
        ({"openai_background": True}, TextPart("Reply")),
        ({"extra_body": {"tools": []}}, TextPart("Reply")),
        ({"anthropic_container": "container-test"}, TextPart("Reply")),
        ({"google_cached_content": "cachedContents/retrieval"}, TextPart("Reply")),
        (None, ToolCallPart("test_tool", {})),
    ],
)
async def test_capture_ignores_auxiliary_calls_and_resets_after_an_ineligible_response(settings, part):
    capture = _PrefixCapture()
    capture.begin("run-test")
    context = SimpleNamespace(run_id="run-test")
    request = ModelRequestContext(
        model=FunctionModel(function=lambda *_: ModelResponse(parts=[TextPart("Reply")])),
        model_id="model-test",
        messages=[],
        model_settings=None,
        model_request_parameters=ModelRequestParameters(),
    )
    await capture.after_model_request(
        context, request_context=request, response=ModelResponse(parts=[TextPart("Reply")])
    )
    prefix = capture.prefix
    assert prefix is not None
    excluded = replace(request, model_settings=settings)
    response = ModelResponse(parts=[part])
    await capture.after_model_request(SimpleNamespace(run_id="aux"), request_context=excluded, response=response)
    assert capture.prefix is prefix
    assert await capture.after_model_request(context, request_context=excluded, response=response) is response
    assert capture.prefix is None


async def test_post_run_capture_keeps_tool_declarations_without_live_metadata():
    capture = _PrefixCapture()
    capture.begin("run-test")
    output = ToolDefinition(name="final_result", parameters_json_schema={"type": "object"}, metadata={"private": True})
    parameters = ModelRequestParameters(native_tools=[WebSearchTool()], output_mode="tool", output_tools=[output])
    request = ModelRequestContext(
        model=FunctionModel(function=lambda *_: ModelResponse(parts=[TextPart("Reply")])),
        messages=[],
        model_settings=None,
        model_request_parameters=parameters,
    )
    await capture.after_model_request(
        SimpleNamespace(run_id="run-test"), request_context=request, response=ModelResponse(parts=[TextPart("Reply")])
    )
    assert capture.prefix is not None
    captured = capture.prefix.parameters
    assert captured.native_tools == parameters.native_tools
    assert captured.output_tools == [replace(output, metadata=None)]
    assert captured.output_mode == "tool"
    assert captured.allow_text_output


async def test_responses_fork_streams_over_http_with_identical_tool_prefix():
    class Draft(TypedDict):
        text: str

    def lookup(query: str) -> str:
        pytest.fail(f"Fork dispatched a tool: {query}")

    class Plugin(AbstractHarnessPlugin):
        plugin_id = "wire-replay"

        async def post_run(self, context):
            assert await context.agent.complete_text("Follow up") == "OK"

    async with endpoint(settings={"openai_transport": "websocket", "openai_store": False, "thinking": "low"}) as (
        model,
        sockets,
        requests,
        http_requests,
    ):
        executable = HarnessBuilder().build(
            AgentSpec(),
            output_type=[str, Draft],
            model=model,
            plugins=(Plugin(),),
            capabilities=(Capability(tools=[Tool(lookup)]), NativeTool(WebSearchTool())),
        )
        await executable.run("Start")
        assert len(sockets) == 1
        (primary,) = requests
        (fork,) = http_requests
        assert fork["stream"] is True
        assert fork["tool_choice"] == "none"
        assert fork["reasoning"] == primary["reasoning"]
        assert fork["tools"] == primary["tools"]
        assert {tool["type"] for tool in fork["tools"]} == {"function", "web_search"}
        assert len(fork["tools"]) == 3


@pytest.mark.parametrize(
    "reason, state, expected",
    [
        ("stop", None, "Partial sentence"),
        ("length", None, None),
        ("content_filter", None, None),
        ("error", None, None),
        ("tool_call", None, None),
        (None, "incomplete", None),
    ],
)
async def test_fork_discards_text_from_an_abnormal_termination(reason, state, expected):
    async def foreground(messages, info):
        yield "Complete reply."

    async def sample(messages, info):
        yield "Partial sentence"

    class PredictionModel(FunctionModel):
        @asynccontextmanager
        async def request_stream(self, *args, **kwargs):
            async with super().request_stream(*args, **kwargs) as stream:
                stream.finish_reason = reason
                if state is not None:
                    stream.state = state
                yield stream

    observed = []

    class Plugin(AbstractHarnessPlugin):
        plugin_id = "fork-finish-reason"

        async def post_run(self, context):
            observed.append(await context.agent.complete_text("Follow up"))

    async def resolve(*args):
        return PredictionModel(stream_function=sample)

    executable = HarnessBuilder().build(
        AgentSpec(), output_type=str, model=FunctionModel(stream_function=foreground), plugins=(Plugin(),)
    )
    async with executable.stream("Start") as result:
        async for _ in result:
            pass
    assert result.post_run is not None
    await result.post_run.run(model_resolver=resolve)
    assert observed == [expected]


async def test_fork_skips_gemini_when_native_tools_cannot_be_disabled(monkeypatch):
    from pydantic_ai.models.google import GoogleModel
    from pydantic_ai.providers.google import GoogleProvider

    async def stream(messages, info):
        yield "Answer"

    async def resolved(*args):
        return GoogleModel("gemini-test", provider=GoogleProvider(api_key="fixture"))

    def no_native_execution(*args, **kwargs):
        pytest.fail("Replay must not submit provider tools that tool_choice cannot disable")

    class Plugin(AbstractHarnessPlugin):
        plugin_id = "gemini-replay"

        async def post_run(self, context):
            assert await context.agent.complete_text("Follow up") is None

    monkeypatch.setattr(GoogleModel, "request_stream", no_native_execution)
    model = FunctionModel(stream_function=stream, profile={"supported_native_tools": frozenset({WebSearchTool})})
    executable = HarnessBuilder().build(
        AgentSpec(), output_type=str, model=model, plugins=(Plugin(),), capabilities=(NativeTool(WebSearchTool()),)
    )
    async with executable.stream("Start") as result:
        async for _ in result:
            pass
    assert result.post_run is not None
    await result.post_run.run(model_resolver=resolved)
