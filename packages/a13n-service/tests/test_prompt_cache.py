"""Service cache defaults reach Anthropic gateways as supported content-block markers."""

import json

import httpx2
import pytest
from a13n_service.providers.model_settings import AutoPromptCachePolicy, effective_settings
from pydantic_ai import Agent
from pydantic_ai.models.anthropic import AnthropicModel
from pydantic_ai.models.openai import OpenAIResponsesModel
from pydantic_ai.models.openrouter import OpenRouterModel
from pydantic_ai.providers.anthropic import AnthropicProvider
from pydantic_ai.providers.openai import OpenAIProvider
from pydantic_ai.providers.openrouter import OpenRouterProvider


@pytest.mark.anyio
@pytest.mark.parametrize(
    "policy,defaults,overrides,expected_blocks",
    [
        (AutoPromptCachePolicy(), {}, {}, {"system": "5m", "tools": "5m", "messages": "5m"}),
        (
            AutoPromptCachePolicy(anthropic="5m", openai="12h"),
            {"anthropic_cache_instructions": "1h"},
            {},
            {"system": "1h", "tools": "1h", "messages": "5m"},
        ),
        (
            AutoPromptCachePolicy(anthropic="1h"),
            {},
            {"anthropic_cache_messages": False},
            {"system": "1h", "tools": "1h"},
        ),
        (AutoPromptCachePolicy(default=False), {}, {}, {}),
        (AutoPromptCachePolicy(default=False), {"anthropic_cache_instructions": True}, {}, {"system": "5m"}),
        (AutoPromptCachePolicy(), {"cache": False}, {}, {}),
        (AutoPromptCachePolicy(), {}, {"cache": False}, {}),
        (AutoPromptCachePolicy(), {"anthropic_cache": "1h"}, {}, {"root": "1h"}),
        (AutoPromptCachePolicy(), {"anthropic_cache": False}, {}, {}),
    ],
)
async def test_anthropic_cache_defaults_reach_wire(policy, defaults, overrides, expected_blocks):
    settings = effective_settings("anthropic.messages", defaults, overrides, auto_prompt_cache=policy)
    if defaults.get("anthropic_cache_instructions") == "1h":
        assert settings["anthropic_cache_tool_definitions"] == settings["anthropic_cache_messages"] == "5m"
    bodies = []

    def handler(request):
        bodies.append(json.loads(request.content))
        message = {
            "id": "msg_fixture",
            "type": "message",
            "role": "assistant",
            "model": "claude-sonnet-4-6",
            "content": [],
            "stop_reason": None,
            "stop_sequence": None,
            "usage": {"input_tokens": 10, "output_tokens": 0},
        }
        events = [
            {"type": "message_start", "message": message},
            {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
            {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "Hello"}},
            {"type": "content_block_stop", "index": 0},
            {
                "type": "message_delta",
                "delta": {"stop_reason": "end_turn", "stop_sequence": None},
                "usage": {"output_tokens": 1},
            },
            {"type": "message_stop"},
        ]
        return httpx2.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content="".join(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n" for event in events),
        )

    def lookup() -> str:
        """Look up a reference."""
        return "reference"

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handler)) as client:
        model = AnthropicModel("claude-sonnet-4-6", provider=AnthropicProvider(api_key="fixture", http_client=client))
        agent = Agent(
            model,
            instructions="Answer briefly.",
            tools=[lookup],
            model_settings=settings,
        )
        assert (await agent.run("hello")).output == "Hello"
    assert len(bodies) == 1
    body = bodies[0]
    blocks = {
        "root": body,
        "system": body["system"][-1],
        "tools": body["tools"][-1],
        "messages": body["messages"][-1]["content"][-1],
    }
    assert {name: block["cache_control"] for name, block in blocks.items() if "cache_control" in block} == {
        name: {"type": "ephemeral", "ttl": ttl} for name, ttl in expected_blocks.items()
    }


@pytest.mark.parametrize(
    ("api", "name", "enabled"),
    [
        ("openai.responses", "claude", False),
        ("openrouter.chat_completions", "anthropic/claude-sonnet-4.6", True),
        ("openrouter.chat_completions", "openai/gpt-5", False),
        ("openrouter.chat_completions", "google/gemini", False),
        ("openrouter.chat_completions", None, False),
        ("bedrock.converse", "anthropic.claude-sonnet", True),
        ("bedrock.converse", "global.anthropic.claude-sonnet", True),
        ("bedrock.converse", "us.amazon.nova", False),
        ("bedrock.converse", "arn:aws:bedrock:us-east-1::foundation-model/anthropic.claude-sonnet-4-6", True),
        ("bedrock.converse", "arn:aws:bedrock:us-east-1:123456789012:application-inference-profile/opaque", False),
    ],
)
def test_anthropic_mode_only_adds_defaults_for_matching_apis_and_upstreams(api, name, enabled):
    policy = AutoPromptCachePolicy(default=False, anthropic="1h")
    settings = effective_settings(api, {}, {}, auto_prompt_cache=policy, model_name=name)
    assert settings.get("cache") == ("1h" if enabled else None)
    assert not any(key.startswith("anthropic_cache") for key in settings)
    assert effective_settings(api, {}, {"cache": False}, auto_prompt_cache=policy, model_name=name)["cache"] is False


def test_off_preserves_non_cache_baselines_and_user_cache_settings():
    assert effective_settings("openai.responses", {}, {}, auto_prompt_cache=AutoPromptCachePolicy(default=False)) == {
        "openai_store": False
    }
    assert effective_settings("openai.responses", {}, {}, model_name="fixture") == {
        "openai_store": False,
        "cache": True,
    }
    assert effective_settings(
        "anthropic.messages", {"anthropic_cache": "1h"}, {}, auto_prompt_cache=AutoPromptCachePolicy(default=False)
    ) == {
        "anthropic_cache": "1h",
    }


@pytest.mark.anyio
@pytest.mark.parametrize(("explicit", "system_ttls"), [("1h", ["1h"]), (False, [])])
async def test_openrouter_anthropic_cache_baseline_reaches_wire(explicit, system_ttls):
    settings = effective_settings(
        "openrouter.chat_completions",
        {"openrouter_cache_instructions": explicit},
        {},
        auto_prompt_cache=AutoPromptCachePolicy(anthropic="5m", openai="12h"),
        model_name="anthropic/claude-sonnet-4.6",
    )
    assert settings == {
        "cache": "5m",
        "openrouter_cache_instructions": explicit,
        "openrouter_cache_tool_definitions": "5m",
        "openrouter_cache_messages": "5m",
    }
    bodies = []

    def handler(request):
        bodies.append(json.loads(request.content))
        return httpx2.Response(
            200,
            json={
                "id": "fixture",
                "object": "chat.completion",
                "provider": "Anthropic",
                "created": 0,
                "model": "anthropic/claude-sonnet-4.6",
                "choices": [{"index": 0, "message": {"role": "assistant", "content": "Done"}, "finish_reason": "stop"}],
            },
        )

    def lookup() -> str:
        """Look up a reference."""
        return "reference"

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handler)) as client:
        model = OpenRouterModel(
            "anthropic/claude-sonnet-4.6", provider=OpenRouterProvider(api_key="fixture", http_client=client)
        )
        agent = Agent(model, instructions="Answer briefly.", tools=[lookup], model_settings=settings)
        assert (await agent.run("Hello")).output == "Done"
    (body,) = bodies
    markers = [
        part["cache_control"]
        for message in body["messages"]
        if message["role"] == "system" and isinstance(message["content"], list)
        for part in message["content"]
        if "cache_control" in part
    ]
    assert [marker["ttl"] for marker in markers] == system_ttls
    # The adapter promotes earlier breakpoints to keep TTLs in descending order.
    assert body["tools"][-1]["cache_control"]["ttl"] == ("1h" if system_ttls else "5m")
    assert [
        part["cache_control"]["ttl"]
        for message in body["messages"]
        if message["role"] == "user" and isinstance(message["content"], list)
        for part in message["content"]
        if "cache_control" in part
    ] == ["5m"]


@pytest.mark.anyio
async def test_openai_responses_receives_12h_with_anthropic_5m():
    settings = effective_settings(
        "openai.responses",
        {},
        {},
        auto_prompt_cache=AutoPromptCachePolicy(anthropic="5m", openai="12h"),
        model_name="gpt-6.2-sol",
    )
    bodies = []

    def handler(request):
        bodies.append(json.loads(request.content))
        return httpx2.Response(
            200,
            json={
                "id": "resp_fixture",
                "object": "response",
                "status": "completed",
                "created_at": 0,
                "model": "gpt-6.2-sol",
                "output": [
                    {
                        "id": "msg_fixture",
                        "type": "message",
                        "role": "assistant",
                        "status": "completed",
                        "content": [{"type": "output_text", "text": "Done", "annotations": []}],
                    }
                ],
                "usage": {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2},
            },
        )

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handler)) as client:
        model = OpenAIResponsesModel("gpt-6.2-sol", provider=OpenAIProvider(api_key="fixture", http_client=client))
        agent = Agent(model, instructions="Answer briefly.", model_settings=settings)
        assert (await agent.run("Hello")).output == "Done"
    (body,) = bodies
    assert body["prompt_cache_options"]["ttl"] == "12h"
