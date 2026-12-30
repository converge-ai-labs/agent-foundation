"""Snapshots observe prepared primary requests without altering dispatch."""

import gc
from dataclasses import replace
from weakref import ref

import pytest
from a13n_harness import AgentDefinition, HarnessBuilder, RunBindings
from a13n_harness.side_prefix import PrefixSnapshot
from pydantic_ai import WebSearchTool
from pydantic_ai.agent.spec import AgentSpec
from pydantic_ai.capabilities import Capability
from pydantic_ai.messages import ModelRequest, ModelResponse, TextPart, ToolCallPart, ToolReturnPart, UserPromptPart
from pydantic_ai.models import ModelRequestParameters
from pydantic_ai.models.function import DeltaToolCall, FunctionModel
from pydantic_ai.tools import ToolDefinition


@pytest.mark.anyio
async def test_prefix_observation_sees_distinct_prepared_steps():
    prefixes = []
    seen = []

    async def echo():
        return "tool completed"

    async def provider(messages, info):
        seen.append(messages)
        if len(seen) == 1:
            yield {0: DeltaToolCall(name="echo", json_args="{}", tool_call_id="echo-1")}
        else:
            yield "settled"

    executable = HarnessBuilder().build(
        AgentDefinition(
            agent=AgentSpec(instructions="Testing the side prefix"),
            output_type=str,
            model=FunctionModel(stream_function=provider),
            capabilities=(Capability(id="tools", tools=[echo]),),
        )
    )
    result = await executable.run("go", bindings=replace(RunBindings.embedded(), prefix_observer=prefixes.append))
    assert len(prefixes) == len(seen) == 2
    assert list(prefixes[0].messages) == seen[0]
    assert list(prefixes[1].messages) == seen[1]
    assert prefixes[0].parameters.function_tools[0].name == "echo"
    assert any(isinstance(part, ToolReturnPart) for part in prefixes[1].messages[-1].parts)
    assert prefixes[0].run_id == prefixes[1].run_id
    reply = result.new_messages()[-1]
    assert isinstance(reply, ModelResponse)
    assert prefixes[1].with_reply(reply).messages[-1].parts == [TextPart("settled")]
    assert not isinstance(prefixes[1].messages[-1], ModelResponse)


def test_model_detachment_releases_live_model_and_survives_reply_update():
    model = FunctionModel(lambda *_: ModelResponse(parts=[TextPart("unused")]))
    model_ref = ref(model)
    request = ModelRequest(parts=[UserPromptPart("parent question")])
    prefix = PrefixSnapshot.capture(model, "model-test", [request], None, ModelRequestParameters(), "run-parent")
    assert prefix is not None and prefix.model is model
    detached = replace(prefix, model=None)
    reply = ModelResponse(parts=[TextPart("parent reply")])
    completed = detached.with_reply(reply)
    del model, prefix
    gc.collect()
    assert model_ref() is None
    assert completed.model is None and completed.model_id == "model-test"
    assert completed.messages == (request, reply)


def test_detachment_retains_wire_parameters_and_drops_only_provider_session_state():
    model = FunctionModel(lambda *_: ModelResponse(parts=[TextPart("unused")]))
    request = ModelRequest(parts=[UserPromptPart("parent question")])
    settings = {
        "openai_transport": "websocket",
        "openai_previous_response_id": "auto",
        "openai_conversation_id": "conv-parent",
        "anthropic_container": "container-parent",
        "prompt_cache_key": "affinity",
        "tool_choice": "required",
        "extra_body": {"conversation": "conv-parent", "previous_response_id": "old", "ordinary": {"value": "keep"}},
    }
    parameters = ModelRequestParameters(
        function_tools=[ToolDefinition(name="echo", parameters_json_schema={"type": "object"})],
        native_tools=[WebSearchTool()],
    )
    prefix = PrefixSnapshot.capture(model, "model-test", [request], settings, parameters, "run-parent")
    assert prefix is not None
    assert prefix.parameters.function_tools == parameters.function_tools
    assert prefix.parameters.native_tools == parameters.native_tools
    detached = prefix.detached_settings()
    assert detached["openai_conversation_id"] is None
    assert detached["openai_previous_response_id"] is None
    assert detached["anthropic_container"] is False
    assert detached["openai_transport"] == "http"
    assert detached["tool_choice"] == "required"
    assert detached["prompt_cache_key"] == "affinity"
    assert detached["extra_body"] == {"ordinary": {"value": "keep"}}
    assert settings["extra_body"]["conversation"] == "conv-parent"
    blocked = ModelResponse(parts=[ToolCallPart("echo", "{}", "pending")], state="suspended")
    assert PrefixSnapshot.capture(model, "model-test", [request, blocked], settings, parameters, "run-parent") is None
    assert prefix.with_reply(blocked) is prefix
