"""Service cache defaults reach Anthropic gateways as supported content-block markers."""

import json

import httpx2
import pytest
from a13n_service.providers.model_settings import effective_settings
from pydantic_ai import Agent
from pydantic_ai.models.anthropic import AnthropicModel
from pydantic_ai.providers.anthropic import AnthropicProvider


@pytest.mark.anyio
@pytest.mark.parametrize(
    "mode,defaults,overrides,expected_blocks",
    [
        ("all", {}, {}, {"system", "tools", "messages"}),
        ("anthropic", {}, {}, {"system", "tools", "messages"}),
        ("off", {}, {}, set()),
        ("off", {"anthropic_cache_instructions": True}, {}, {"system"}),
        ("all", {"cache": False}, {}, set()),
        ("all", {}, {"cache": False}, set()),
        ("all", {"anthropic_cache_messages": False}, {}, set()),
        ("all", {"anthropic_cache_instructions": True}, {}, {"system"}),
        ("all", {"anthropic_cache_messages": True}, {"anthropic_cache_messages": False}, set()),
    ],
)
async def test_anthropic_cache_defaults_reach_wire(mode, defaults, overrides, expected_blocks):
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
            model_settings=effective_settings("anthropic.messages", defaults, overrides, auto_prompt_cache=mode),
        )
        assert (await agent.run("hello")).output == "Hello"
    assert len(bodies) == 1
    body = bodies[0]
    assert "cache_control" not in body
    blocks = {
        "system": body["system"][-1],
        "tools": body["tools"][-1],
        "messages": body["messages"][-1]["content"][-1],
    }
    assert {name for name, block in blocks.items() if "cache_control" in block} == expected_blocks
    for name in expected_blocks:
        assert blocks[name]["cache_control"]["type"] == "ephemeral"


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
    settings = effective_settings(api, {}, {}, auto_prompt_cache="anthropic", model_name=name)
    assert settings.get("cache") is (True if enabled else None)
    assert not any(key.startswith("anthropic_cache") for key in settings)
    assert (
        effective_settings(api, {}, {"cache": False}, auto_prompt_cache="anthropic", model_name=name)["cache"] is False
    )


def test_off_preserves_non_cache_baselines_and_user_cache_settings():
    assert effective_settings("openai.responses", {}, {}, auto_prompt_cache="off") == {"openai_store": False}
    assert effective_settings("openai.responses", {}, {}, model_name="fixture") == {
        "openai_store": False,
        "cache": True,
    }
    assert effective_settings("anthropic.messages", {"anthropic_cache": "1h"}, {}, auto_prompt_cache="off") == {
        "anthropic_cache": "1h",
    }
