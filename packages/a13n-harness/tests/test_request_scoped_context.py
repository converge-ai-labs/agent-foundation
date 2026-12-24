"""Request-only overlays at the native provider and usage boundaries."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from dataclasses import replace
from io import BytesIO
from itertools import pairwise

import httpx2
import pytest
from a13n_harness import AgentContext, AgentSpec, HarnessBuilder, RunBindings, RunConfiguration
from a13n_harness.capabilities import (
    HandoffCapability,
    HandoffConfiguration,
    RuntimeContextCapability,
    RuntimeContextConfiguration,
)
from a13n_harness.content import request_input_content
from a13n_harness.model_context import ModelContextProjection
from a13n_harness.providers.endpoint_policy import EndpointPolicy
from a13n_harness.usage import ModelUsageRecord
from anthropic import AsyncAnthropic
from PIL import Image
from pydantic_ai.capabilities import AbstractCapability, Capability, CompactionRequest, CompactionResult
from pydantic_ai.messages import BinaryContent, CachePoint, CompactionPart, ModelMessage, ModelRequest
from pydantic_ai.models.anthropic import AnthropicModel, AnthropicModelSettings
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, DeltaToolCalls, FunctionModel
from pydantic_ai.models.openai import OpenAIChatModel, OpenAIResponsesModel
from pydantic_ai.models.wrapper import WrapperModel
from pydantic_ai.profiles.anthropic import AnthropicModelProfile
from pydantic_ai.providers.anthropic import AnthropicProvider
from pydantic_ai.providers.openai import OpenAIProvider
from pydantic_ai.settings import CacheConfig

pytestmark = pytest.mark.anyio

_LOCAL_WEBSOCKET_POLICY = EndpointPolicy(configuration=RunConfiguration(private_network_access="allow_local"))


def _operation() -> str:
    """Return a stable tool result."""
    return "tool output"


def _runtime_items(messages):
    return [
        item
        for message in messages
        if isinstance(message, ModelRequest)
        for item in request_input_content(message)
        if item.metadata.source_id == "a13n.runtime-context"
    ]


def _runtime_contents(messages):
    return [json.loads(item.value.splitlines()[1]) for item in _runtime_items(messages)]


def _is_volatile_wire_item(item):
    content = item.get("content")
    if isinstance(content, str):
        texts = [content]
    elif isinstance(content, list):
        texts = [part.get("text", "") for part in content if isinstance(part, dict)]
    else:
        return False
    return any(
        text.startswith('<context-reminder source="a13n.handoff">')
        or (text.startswith("<runtime-context ") and "current_time" in text)
        for text in texts
    )


async def test_openai_wire_keeps_a_stable_durable_prefix_over_three_tool_steps():
    provider = OpenAIProvider(api_key="test-only")
    chat = OpenAIChatModel("gpt-4.1", provider=provider)
    responses = OpenAIResponsesModel("gpt-4.1", provider=provider)
    wire_requests = []
    seen = []

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str | DeltaToolCalls]:
        seen.append(messages)
        parameters = info.model_request_parameters
        wire_requests.append(
            (
                await chat._map_messages(messages, parameters, model_settings={}),
                (await responses._map_messages(messages, {}, parameters))[1],
            )
        )
        if len(seen) < 3:
            yield {0: DeltaToolCall(name="_operation", json_args="{}", tool_call_id=f"call-{len(seen)}")}
        else:
            yield "done"

    executable = HarnessBuilder().build(
        AgentSpec(instructions="Keep the standing instructions."),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        capabilities=(
            Capability(tools=[_operation], id="test-tools"),
            RuntimeContextCapability(RuntimeContextConfiguration(metadata_keys=("tenant",))),
            HandoffCapability(HandoffConfiguration(summary_reminder_tokens=0)),
        ),
    )
    bindings = RunBindings.embedded(metadata={"tenant": "alpha"})
    first = await executable.run("Start", bindings=bindings)
    assert first.output_or_raise() == "done"
    assert len(wire_requests) == 3
    for messages in seen:
        retained, volatile = _runtime_contents(messages)
        assert retained == {"metadata": {"tenant": "alpha"}}
        assert "current_time" in volatile
    assert "usage" in _runtime_contents(seen[0])[-1]
    assert "usage" not in _runtime_contents(seen[-1])[-1]
    final_request = seen[-1][-1]
    assert [item.metadata.source_id for item in request_input_content(final_request)[-2:]] == [
        "a13n.runtime-context",
        "a13n.handoff",
    ]

    for recorded in zip(*wire_requests, strict=True):
        durable_prefixes = []
        for wire in recorded:
            # One wire item holds the whole volatile tail; none of the earlier tails are replayed.
            assert [i for i, item in enumerate(wire) if _is_volatile_wire_item(item)] == [len(wire) - 1]
            durable_prefixes.append(wire[:-1])
        for previous, current in pairwise(durable_prefixes):
            assert json.dumps(current[: len(previous)]) == json.dumps(previous)
            assert len(current) == len(previous) + 2  # One assistant call and one tool result, no new overlays.

    assert _runtime_contents(first.state.message_history) == [{"metadata": {"tenant": "alpha"}}]
    assert "<context-reminder" not in first.state.model_dump_json()
    second = await executable.run("Continue", previous_state=first.state, bindings=bindings)
    assert _runtime_contents(second.state.message_history) == [{"metadata": {"tenant": "alpha"}}]
    assert "<context-reminder" not in second.state.model_dump_json()


async def test_durable_runtime_metadata_clears_and_restores_selected_values():
    async def stream(messages, info):
        yield "done"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        capabilities=(RuntimeContextCapability(RuntimeContextConfiguration(metadata_keys=("tenant",))),),
    )
    absent = RunBindings.embedded(metadata={"unselected": "ignored"})
    selected = RunBindings.embedded(metadata={"tenant": "alpha"})
    alpha = {"metadata": {"tenant": "alpha"}}
    cleared = {"metadata": {}}
    previous = None
    for bindings, expected in (
        (absent, []),
        (selected, [alpha]),
        (absent, [alpha, cleared]),
        (absent, [alpha, cleared]),
        (selected, [alpha, cleared, alpha]),
    ):
        result = await executable.run("next", previous_state=previous, bindings=bindings)
        assert result.output_or_raise() == "done"
        previous = result.state
        assert _runtime_contents(previous.message_history) == expected


@pytest.mark.parametrize("current_time", [False, True])
async def test_time_only_runtime_context_emits_on_input_and_tools_or_omits_empty_payload(current_time):
    seen = []

    async def stream(messages, info):
        seen.append(messages)
        if len(seen) == 1:
            yield {0: DeltaToolCall(name="_operation", json_args="{}")}
        else:
            yield "done"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        capabilities=(
            Capability(tools=[_operation], id="test-tools"),
            RuntimeContextCapability(
                RuntimeContextConfiguration(
                    include_current_time=current_time,
                    include_elapsed_time=False,
                    include_usage=False,
                    include_latest_request_usage=False,
                )
            ),
        ),
    )
    result = await executable.run("Start")
    assert result.output_or_raise() == "done"
    expected = [{"current_time"}] if current_time else []
    assert [[set(payload) for payload in _runtime_contents(messages)] for messages in seen] == [expected, expected]
    assert _runtime_contents(result.state.message_history) == []


def _anthropic_reply():
    message = {
        "id": "msg_test",
        "type": "message",
        "role": "assistant",
        "model": "claude-sonnet-4-6",
        "content": [],
        "stop_reason": None,
        "usage": {"input_tokens": 42, "output_tokens": 0},
    }
    events = [
        {"type": "message_start", "message": message},
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "done"}},
        {"type": "content_block_stop", "index": 0},
        {
            "type": "message_delta",
            "delta": {"stop_reason": "end_turn", "stop_sequence": None},
            "usage": {"output_tokens": 2},
        },
        {"type": "message_stop"},
    ]
    return httpx2.Response(
        200,
        headers={"content-type": "text/event-stream"},
        content="".join(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n" for event in events),
    )


@pytest.mark.parametrize("supports_auto_cache", [True, False], ids=["automatic", "per-block"])
@pytest.mark.parametrize(
    ("settings", "conversation", "instructions", "tools"),
    [
        pytest.param(None, None, None, None, id="unset"),
        pytest.param({"cache": False}, None, None, None, id="disabled"),
        pytest.param({"cache": True}, "5m", "5m", "5m", id="unified-default"),
        pytest.param({"cache": "1h"}, "1h", "1h", "1h", id="unified-hour"),
        pytest.param({"cache": "12h"}, "1h", "1h", "1h", id="unified-snapped"),
        pytest.param(
            {"cache": CacheConfig(retention="12h", messages=True)}, "1h", "1h", "1h", id="unified-config-snapped"
        ),
        pytest.param({"cache": CacheConfig(retention="1h", messages=False)}, None, "1h", "1h", id="static-only"),
        pytest.param({"anthropic_cache": "1h"}, "1h", "1h", "1h", id="provider-automatic"),
        pytest.param({"anthropic_cache_messages": "5m"}, "5m", None, None, id="provider-explicit"),
        pytest.param({"cache": "1h", "anthropic_cache_instructions": "5m"}, None, "5m", None, id="provider-precedence"),
        pytest.param(
            {
                "anthropic_cache_messages": "5m",
                "anthropic_cache_instructions": "1h",
                "anthropic_cache_tool_definitions": "1h",
            },
            "5m",
            "1h",
            "1h",
            id="independent-static-ttl",
        ),
        pytest.param(
            {"anthropic_cache": True, "anthropic_cache_instructions": False}, "5m", None, "5m", id="keep-opt-out"
        ),
    ],
)
async def test_anthropic_wire_anchors_caching_before_the_volatile_tail(
    supports_auto_cache: bool,
    settings: AnthropicModelSettings | None,
    conversation,
    instructions,
    tools,
):
    payloads = []

    async def handle(request):
        payloads.append(json.loads(request.content))
        return _anthropic_reply()

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handle)) as client:
        sdk = AsyncAnthropic(api_key="test-only", max_retries=0, http_client=client)
        model = AnthropicModel(
            "claude-sonnet-4-6",
            provider=AnthropicProvider(anthropic_client=sdk),
            settings=settings,
            profile=AnthropicModelProfile(supports_auto_cache=supports_auto_cache),
        )
        executable = HarnessBuilder().build(
            AgentSpec(instructions="Keep the standing instructions."),
            output_type=str,
            model=WrapperModel(model),
            capabilities=(
                Capability(tools=[_operation], id="test-tools"),
                RuntimeContextCapability(RuntimeContextConfiguration(metadata_keys=("tenant",))),
            ),
        )
        result = await executable.run("Start", bindings=RunBindings.embedded(metadata={"tenant": "alpha"}))
    assert result.output_or_raise() == "done"
    assert len(payloads) == 1
    payload = payloads[0]
    assert "cache_control" not in payload
    last_durable, volatile = payload["messages"][-1]["content"][-2:]
    assert '"metadata":{"tenant":"alpha"}' in last_durable["text"]
    assert '"current_time":' in volatile["text"]
    assert "cache_control" not in volatile

    def controls(blocks):
        return [block["cache_control"] for block in blocks if "cache_control" in block]

    def breakpoint(ttl):
        return [{"type": "ephemeral", "ttl": ttl}] if ttl else []

    assert controls([last_durable]) == breakpoint(conversation)
    assert controls(payload["messages"][-1]["content"][:-2]) == []
    assert controls(payload["system"]) == breakpoint(instructions)
    assert controls(payload["tools"]) == breakpoint(tools)
    assert _runtime_contents(result.state.message_history) == [{"metadata": {"tenant": "alpha"}}]
    record = next(record for record in result.usage_records if isinstance(record, ModelUsageRecord))
    assert record.context_breakdown is not None
    assert record.context_breakdown.groups["runtime_state"].items["Time and usage"].characters == (
        len(last_durable["text"]) + len(volatile["text"])
    )


async def test_anthropic_cache_tail_preserves_an_authored_breakpoint(monkeypatch):
    async def empty_projection(self, request):
        return ModelContextProjection()

    monkeypatch.setattr(AgentContext, "project_model_context", empty_projection)
    payloads = []

    async def handle(request):
        payloads.append(json.loads(request.content))
        return _anthropic_reply()

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handle)) as client:
        model = AnthropicModel(
            "claude-sonnet-4-6",
            provider=AnthropicProvider(anthropic_client=AsyncAnthropic(api_key="test-only", http_client=client)),
            settings=AnthropicModelSettings(anthropic_cache_messages="5m"),
        )
        executable = HarnessBuilder().build(
            AgentSpec(), output_type=str, model=model, capabilities=(RuntimeContextCapability(),)
        )
        result = await executable.run(["Start", CachePoint(ttl="1h")])
    assert result.output_or_raise() == "done"
    authored, volatile = payloads[0]["messages"][-1]["content"]
    assert authored["cache_control"] == {"type": "ephemeral", "ttl": "1h"}
    assert "<runtime-context" in volatile["text"]
    assert "cache_control" not in volatile


@pytest.mark.parametrize("with_image", [False, True], ids=["replace-tail", "retain-filtered-tail"])
async def test_native_compaction_never_reads_the_ephemeral_tail_but_dispatch_still_sends_it(with_image):
    seen = []
    compacted = []

    class CompactBeforeDispatch(AbstractCapability[AgentContext]):
        async def before_model_request(self, ctx, request_context):
            ctx.request_compaction()
            return request_context

        async def compact_history(self, ctx, request: CompactionRequest):
            compacted.append(request.messages)
            final = request.messages[-1]
            assert isinstance(final, ModelRequest)
            summary = CompactionPart(content="Durable summary")
            if with_image:
                messages = [ModelRequest(parts=[summary]), final]
            else:
                messages = [replace(final, parts=[summary, *final.parts])]
            return CompactionResult(messages=messages, part=summary, handler="test")

    async def stream(messages, info):
        seen.append(messages)
        yield "done"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        capabilities=(CompactBeforeDispatch(), RuntimeContextCapability()),
    )
    if with_image:
        buffer = BytesIO()
        Image.new("RGB", (1, 1)).save(buffer, format="PNG")
        prompt = ["Start", BinaryContent(data=buffer.getvalue(), media_type="image/png")]
    else:
        prompt = "Start"
    result = await executable.run(prompt)
    assert result.output_or_raise() == "done"
    assert len(compacted) == len(seen) == 1
    assert _runtime_contents(compacted[0]) == []
    assert len(_runtime_contents(seen[0])) == 1
    assert "Durable summary" in result.state.model_dump_json()
    assert _runtime_contents(result.state.message_history) == []


async def test_responses_websocket_tool_loop_retains_tail_and_chains_previous_response_id():
    from a13n_harness.models.responses import ResponsesModel
    from openai import AsyncOpenAI
    from websockets.asyncio.server import serve

    requests: list[dict] = []

    def tool_call_events(response_id: str, call_id: str) -> list[dict]:
        response = {
            "id": response_id,
            "created_at": 1,
            "model": "gpt-6.2-sol",
            "object": "response",
            "output": [],
            "parallel_tool_calls": True,
            "tool_choice": "auto",
            "tools": [],
        }
        item = {
            "type": "function_call",
            "id": f"fc_{call_id}",
            "call_id": call_id,
            "name": "_operation",
            "arguments": "{}",
            "status": "completed",
        }
        return [
            {"type": "response.created", "sequence_number": 0, "response": {**response, "status": "in_progress"}},
            {"type": "response.output_item.added", "sequence_number": 1, "output_index": 0, "item": item},
            {"type": "response.output_item.done", "sequence_number": 2, "output_index": 0, "item": item},
            {"type": "response.completed", "sequence_number": 3, "response": {**response, "status": "completed"}},
        ]

    def text_events(response_id: str) -> list[dict]:
        response = {
            "id": response_id,
            "created_at": 1,
            "model": "gpt-6.2-sol",
            "object": "response",
            "output": [],
            "parallel_tool_calls": True,
            "tool_choice": "auto",
            "tools": [],
        }
        return [
            {"type": "response.created", "sequence_number": 0, "response": {**response, "status": "in_progress"}},
            {
                "type": "response.output_item.added",
                "sequence_number": 1,
                "output_index": 0,
                "item": {
                    "type": "message",
                    "id": "msg-done",
                    "role": "assistant",
                    "content": [],
                    "status": "in_progress",
                },
            },
            {
                "type": "response.content_part.added",
                "sequence_number": 2,
                "output_index": 0,
                "content_index": 0,
                "item_id": "msg-done",
                "part": {"type": "output_text", "text": "", "annotations": []},
            },
            {
                "type": "response.output_text.delta",
                "sequence_number": 3,
                "output_index": 0,
                "content_index": 0,
                "item_id": "msg-done",
                "delta": "done",
            },
            {"type": "response.completed", "sequence_number": 4, "response": {**response, "status": "completed"}},
        ]

    async def respond(socket):
        async for raw in socket:
            payload = json.loads(raw)
            requests.append(payload)
            step = len(requests)
            frames = tool_call_events(f"resp-{step}", f"call-{step}") if step < 3 else text_events(f"resp-{step}")
            for event in frames:
                await socket.send(json.dumps(event))

    async with serve(respond, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        async with httpx2.AsyncClient() as http:
            provider = OpenAIProvider(
                openai_client=AsyncOpenAI(api_key="test-key", base_url=f"http://127.0.0.1:{port}/v1", http_client=http)
            )
            model = ResponsesModel(
                "gpt-6.2-sol",
                provider=provider,
                settings={"openai_transport": "websocket", "openai_store": False},
            )
            model.endpoint_policy = _LOCAL_WEBSOCKET_POLICY
            executable = HarnessBuilder(instrumentation=None).build(
                AgentSpec(instructions="Keep standing instructions."),
                output_type=str,
                model=model,
                capabilities=(
                    Capability(tools=[_operation], id="test-tools"),
                    RuntimeContextCapability(),
                    HandoffCapability(HandoffConfiguration(summary_reminder_tokens=0)),
                ),
            )
            result = await executable.run("Start")

    assert result.output_or_raise() == "done"
    assert len(requests) == 3
    assert requests[0].get("previous_response_id") is None
    assert requests[1]["previous_response_id"] == "resp-1"
    assert requests[2]["previous_response_id"] == "resp-2"
    # Incremental continuation sends only the new step's items, never replaying earlier steps.
    assert "Start" not in json.dumps(requests[1]["input"])
    assert "Start" not in json.dumps(requests[2]["input"])
    assert json.dumps(requests[1]["input"]).count("<runtime-context ") == 1
    assert json.dumps(requests[2]["input"]).count("<runtime-context ") == 1
    assert len(_runtime_contents(result.state.message_history)) == 3


@pytest.mark.parametrize(
    ("model_name", "retain_tail"),
    [
        pytest.param("gpt-6.2-sol", True, id="encrypted-reasoning-retains"),
        pytest.param("gpt-4.1", False, id="non-reasoning-stateless-omits"),
    ],
)
async def test_stateless_http_responses_retains_tail_only_when_encrypted_reasoning_is_supported(
    model_name: str,
    retain_tail: bool,
):
    from a13n_harness.models.responses import ResponsesModel
    from openai import AsyncOpenAI

    payloads: list[dict] = []

    async def handle(request):
        payload = json.loads(request.content)
        payloads.append(payload)
        step = len(payloads)
        response = {
            "id": f"resp-{step}",
            "created_at": 1,
            "model": model_name,
            "object": "response",
            "output": [],
            "parallel_tool_calls": True,
            "tool_choice": "auto",
            "tools": [],
        }
        if step == 1:
            item = {
                "type": "function_call",
                "id": "fc_1",
                "call_id": "call-1",
                "name": "_operation",
                "arguments": "{}",
                "status": "completed",
            }
            frames = [
                {"type": "response.created", "sequence_number": 0, "response": {**response, "status": "in_progress"}},
                {"type": "response.output_item.added", "sequence_number": 1, "output_index": 0, "item": item},
                {"type": "response.output_item.done", "sequence_number": 2, "output_index": 0, "item": item},
                {"type": "response.completed", "sequence_number": 3, "response": {**response, "status": "completed"}},
            ]
        else:
            frames = [
                {"type": "response.created", "sequence_number": 0, "response": {**response, "status": "in_progress"}},
                {
                    "type": "response.output_item.added",
                    "sequence_number": 1,
                    "output_index": 0,
                    "item": {
                        "type": "message",
                        "id": "msg-done",
                        "role": "assistant",
                        "content": [],
                        "status": "in_progress",
                    },
                },
                {
                    "type": "response.content_part.added",
                    "sequence_number": 2,
                    "output_index": 0,
                    "content_index": 0,
                    "item_id": "msg-done",
                    "part": {"type": "output_text", "text": "", "annotations": []},
                },
                {
                    "type": "response.output_text.delta",
                    "sequence_number": 3,
                    "output_index": 0,
                    "content_index": 0,
                    "item_id": "msg-done",
                    "delta": "done",
                },
                {"type": "response.completed", "sequence_number": 4, "response": {**response, "status": "completed"}},
            ]
        return httpx2.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content="".join(f"data: {json.dumps(event)}\n\n" for event in frames),
        )

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handle)) as http:
        provider = OpenAIProvider(openai_client=AsyncOpenAI(api_key="test-key", http_client=http))
        model = ResponsesModel(
            model_name,
            provider=provider,
            settings={"openai_transport": "http", "openai_store": False},
        )
        executable = HarnessBuilder(instrumentation=None).build(
            AgentSpec(instructions="Keep standing instructions."),
            output_type=str,
            model=model,
            capabilities=(
                Capability(tools=[_operation], id="test-tools"),
                RuntimeContextCapability(),
            ),
        )
        result = await executable.run("Start")

    assert result.output_or_raise() == "done"
    assert len(payloads) == 2
    first_input, second_input = payloads[0]["input"], payloads[1]["input"]
    if retain_tail:
        # Step 2 replays Step 1's complete input prefix (including its <runtime-context> tail) byte-for-byte.
        assert json.dumps(second_input[: len(first_input)]) == json.dumps(first_input)
        assert len(_runtime_contents(result.state.message_history)) == 2
    else:
        assert json.dumps(second_input[: len(first_input) - 1]) == json.dumps(first_input[:-1])
        assert json.dumps(second_input).count("<runtime-context ") == 1
        assert _runtime_contents(result.state.message_history) == []


async def test_native_compaction_on_responses_websocket_keeps_tail_out_of_compaction_and_chains_next_turn():
    from a13n_harness.models.responses import ResponsesModel
    from openai import AsyncOpenAI
    from websockets.asyncio.server import serve

    requests: list[dict] = []
    compacted: list[list[ModelMessage]] = []

    class CompactOnce(AbstractCapability[AgentContext]):
        def __init__(self) -> None:
            self._done = False

        async def before_model_request(self, ctx, request_context):
            if not self._done:
                self._done = True
                ctx.request_compaction()
            return request_context

        async def compact_history(self, ctx, request: CompactionRequest):
            compacted.append(request.messages)
            final = request.messages[-1]
            assert isinstance(final, ModelRequest)
            summary = CompactionPart(content="Durable summary")
            return CompactionResult(
                messages=[replace(final, parts=[summary, *final.parts])],
                part=summary,
                handler="test",
            )

    def ok_events(response_id: str) -> list[dict]:
        response = {
            "id": response_id,
            "created_at": 1,
            "model": "gpt-4.1",
            "object": "response",
            "output": [],
            "parallel_tool_calls": True,
            "tool_choice": "auto",
            "tools": [],
        }
        return [
            {"type": "response.created", "sequence_number": 0, "response": {**response, "status": "in_progress"}},
            {
                "type": "response.output_item.added",
                "sequence_number": 1,
                "output_index": 0,
                "item": {
                    "type": "message",
                    "id": f"msg-{response_id}",
                    "role": "assistant",
                    "content": [],
                    "status": "in_progress",
                },
            },
            {
                "type": "response.content_part.added",
                "sequence_number": 2,
                "output_index": 0,
                "content_index": 0,
                "item_id": f"msg-{response_id}",
                "part": {"type": "output_text", "text": "", "annotations": []},
            },
            {
                "type": "response.output_text.delta",
                "sequence_number": 3,
                "output_index": 0,
                "content_index": 0,
                "item_id": f"msg-{response_id}",
                "delta": "done",
            },
            {"type": "response.completed", "sequence_number": 4, "response": {**response, "status": "completed"}},
        ]

    async def respond(socket):
        async for raw in socket:
            payload = json.loads(raw)
            requests.append(payload)
            for event in ok_events(f"resp-{len(requests)}"):
                if "response" in event:
                    event["response"]["store"] = True
                await socket.send(json.dumps(event))

    async with serve(respond, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        async with httpx2.AsyncClient() as http:
            provider = OpenAIProvider(
                openai_client=AsyncOpenAI(api_key="test-key", base_url=f"http://127.0.0.1:{port}/v1", http_client=http)
            )
            model = ResponsesModel(
                "gpt-4.1",
                provider=provider,
                settings={"openai_transport": "websocket", "openai_store": True},
            )
            model.endpoint_policy = _LOCAL_WEBSOCKET_POLICY
            executable = HarnessBuilder(instrumentation=None).build(
                AgentSpec(),
                output_type=str,
                model=model,
                capabilities=(CompactOnce(), RuntimeContextCapability()),
            )
            first = await executable.run("Start")
            second = await executable.run("Continue", previous_state=first.state)

    assert first.output_or_raise() == "done"
    assert second.output_or_raise() == "done"
    assert len(compacted) == 1
    assert _runtime_contents(compacted[0]) == []
    assert len(requests) == 2
    assert requests[0].get("previous_response_id") is None
    assert requests[1]["previous_response_id"] == "resp-1"
    assert "Durable summary" not in json.dumps(requests[1]["input"])
    assert len(_runtime_contents(second.state.message_history)) == 2


async def test_model_fallback_from_anthropic_to_responses_websocket_retains_tail_and_chains():
    from a13n_harness.models.responses import ResponsesModel
    from openai import AsyncOpenAI
    from pydantic_ai.capabilities.model_fallback import ModelFallback
    from websockets.asyncio.server import serve

    ws_requests: list[dict] = []

    def ok_events(response_id: str) -> list[dict]:
        response = {
            "id": response_id,
            "created_at": 1,
            "model": "gpt-4.1",
            "object": "response",
            "output": [],
            "parallel_tool_calls": True,
            "tool_choice": "auto",
            "tools": [],
        }
        return [
            {"type": "response.created", "sequence_number": 0, "response": {**response, "status": "in_progress"}},
            {
                "type": "response.output_item.added",
                "sequence_number": 1,
                "output_index": 0,
                "item": {
                    "type": "message",
                    "id": f"msg-{response_id}",
                    "role": "assistant",
                    "content": [],
                    "status": "in_progress",
                },
            },
            {
                "type": "response.content_part.added",
                "sequence_number": 2,
                "output_index": 0,
                "content_index": 0,
                "item_id": f"msg-{response_id}",
                "part": {"type": "output_text", "text": "", "annotations": []},
            },
            {
                "type": "response.output_text.delta",
                "sequence_number": 3,
                "output_index": 0,
                "content_index": 0,
                "item_id": f"msg-{response_id}",
                "delta": "done",
            },
            {"type": "response.completed", "sequence_number": 4, "response": {**response, "status": "completed"}},
        ]

    async def respond(socket):
        async for raw in socket:
            payload = json.loads(raw)
            ws_requests.append(payload)
            for event in ok_events(f"resp-{len(ws_requests)}"):
                if "response" in event:
                    event["response"]["store"] = True
                await socket.send(json.dumps(event))

    async def fail_anthropic(request):
        return httpx2.Response(503, json={"type": "error", "error": {"type": "overloaded_error", "message": "busy"}})

    async with serve(respond, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        async with (
            httpx2.AsyncClient(transport=httpx2.MockTransport(fail_anthropic)) as anthropic_http,
            httpx2.AsyncClient() as openai_http,
        ):
            primary = AnthropicModel(
                "claude-sonnet-4-6",
                provider=AnthropicProvider(
                    anthropic_client=AsyncAnthropic(api_key="test-only", max_retries=0, http_client=anthropic_http)
                ),
                settings=AnthropicModelSettings(anthropic_cache="5m"),
            )
            fallback = ResponsesModel(
                "gpt-4.1",
                provider=OpenAIProvider(
                    openai_client=AsyncOpenAI(
                        api_key="test-key", base_url=f"http://127.0.0.1:{port}/v1", http_client=openai_http
                    )
                ),
                settings={"openai_transport": "websocket", "openai_store": True},
            )
            fallback.endpoint_policy = _LOCAL_WEBSOCKET_POLICY
            executable = HarnessBuilder(instrumentation=None).build(
                AgentSpec(),
                output_type=str,
                model=primary,
                capabilities=(ModelFallback(fallback), RuntimeContextCapability()),
            )
            first = await executable.run("Start")
            second = await executable.run("Continue", previous_state=first.state)

    assert first.output_or_raise() == "done"
    assert second.output_or_raise() == "done"
    assert len(ws_requests) == 2
    assert ws_requests[0].get("previous_response_id") is None
    assert ws_requests[1]["previous_response_id"] == "resp-1"
    assert len(_runtime_contents(second.state.message_history)) == 2
