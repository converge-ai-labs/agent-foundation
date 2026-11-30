"""A native Model recipe freezes prompt caching without writing Model YAML."""

import json
from pathlib import Path
from typing import cast

import httpx2
import pytest
import yaml
from a13n_harness_ui.composition.auxiliary import capability_configuration
from a13n_harness_ui.composition.models import ResolvedCapabilityRecipe, ResolvedModelRecipe
from a13n_harness_ui.composition.resolver import AgentCompositionResolver
from a13n_harness_ui.configuration import load_harness_ui_configuration
from a13n_harness_ui.errors import ConfigurationError
from a13n_harness_ui.model_runtime import model_recipe_id
from pydantic import JsonValue
from pydantic_ai import Agent
from pydantic_ai.models.anthropic import AnthropicModel
from pydantic_ai.models.openai import OpenAIResponsesModel
from pydantic_ai.models.openrouter import OpenRouterModel
from pydantic_ai.providers.anthropic import AnthropicProvider
from pydantic_ai.providers.openai import OpenAIProvider
from pydantic_ai.providers.openrouter import OpenRouterProvider
from pydantic_ai.settings import ModelSettings

_ANTHROPIC = "anthropic:claude-sonnet-4-6"
_OPENROUTER = "openrouter:anthropic/claude-sonnet-4.6"


def _write_root(path: Path, mode: str | None) -> Path:
    root = path / "a13n-harness-ui.yaml"
    field = "" if mode is None else f"auto_prompt_cache: {mode}\n"
    root.write_text(f'schema_version: "1"\n{field}')
    return root


async def _recipe(path: Path, mode: str, route: str, settings: dict[str, JsonValue]) -> ResolvedModelRecipe:
    root = _write_root(path, mode)
    models = path / "models"
    models.mkdir(exist_ok=True)
    model = models / "model-test.yaml"
    model_yaml = yaml.safe_dump(
        {
            "schema_version": "1",
            "kind": "model",
            "id": "model-test",
            "name": "Test",
            "route": route,
            "authentication": {"kind": "api_key", "env": "MODEL_API_KEY"},
            "settings": settings,
        }
    )
    model.write_text(model_yaml)
    source = await load_harness_ui_configuration(root)
    resource = source.models["model-test"]
    recipe = AgentCompositionResolver().model_recipe(resource, source)
    assert resource.settings == settings
    assert model.read_text() == model_yaml
    return recipe


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("mode", "expected"),
    [
        (None, None),
        ("all", None),
        ("true", None),
        ('"off"', {"default": False}),
        ("off", {"default": False}),
        ("false", {"default": False}),
        ("1h", {"default": "1h"}),
        ("{anthropic: 5m, openai: 12h}", {"anthropic": "5m", "openai": "12h"}),
        ('{default: "off", anthropic: "all", openai: null}', {"default": False, "anthropic": True}),
    ],
)
async def test_root_yaml_cache_mode(tmp_path, mode, expected):
    doc = (await load_harness_ui_configuration(_write_root(tmp_path, mode))).document
    assert doc.model_dump().get("auto_prompt_cache") == expected
    assert type(doc).model_validate(doc.model_dump()).auto_prompt_cache == doc.auto_prompt_cache


@pytest.mark.anyio
@pytest.mark.parametrize(
    "mode",
    [
        "sometimes",
        "anthropic",
        "0",
        "1",
        "null",
        "[]",
        "{default: 1}",
        "{anthropic: 12h}",
        "{openai: 5m}",
        "{unknown: false}",
        "24h",
    ],
)
async def test_invalid_root_yaml_cache_mode(tmp_path, mode):
    with pytest.raises(ConfigurationError) as exc:
        await load_harness_ui_configuration(_write_root(tmp_path, mode))
    assert exc.value.code == "settings_invalid"


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("route", "mode", "expected"),
    [
        ("openai-responses:gpt-6.2-sol", "{anthropic: 5m, openai: 12h}", {"cache": "12h"}),
        ("openai-chat:custom", "{default: false, openai: 30m}", {"cache": "30m"}),
        ("openai-chat:claude", "{default: false, anthropic: 5m}", {}),
        ("google:gemini", "{anthropic: 5m, openai: false}", {"cache": True}),
        ("openrouter:openai/gpt-5", "{default: false, openai: 12h}", {}),
        ("openrouter:google/gemini", "30m", {"cache": "30m"}),
        (
            _OPENROUTER,
            "30m",
            {
                "cache": "5m",
                "openrouter_cache_instructions": "5m",
                "openrouter_cache_tool_definitions": "5m",
                "openrouter_cache_messages": "5m",
            },
        ),
        (_OPENROUTER, "false", {}),
    ],
)
async def test_model_cache_mode_by_route(tmp_path, route, mode, expected):
    assert (await _recipe(tmp_path, mode, route, {})).settings == expected


@pytest.mark.anyio
async def test_capture_tracks_only_inserted_keys_and_reads_legacy(tmp_path):
    recipe = await _recipe(tmp_path, "true", _ANTHROPIC, {"anthropic_cache_instructions": "1h"})
    assert recipe.automatic_cache_keys == ("cache", "anthropic_cache_tool_definitions", "anthropic_cache_messages")
    assert recipe.settings_with_overrides({"cache": False}) == {"cache": False, "anthropic_cache_instructions": "1h"}
    legacy = recipe.model_dump(mode="json")
    legacy.pop("automatic_cache_keys")
    assert ResolvedModelRecipe.model_validate(legacy).model_dump(mode="json") == legacy
    legacy["automatic_anthropic_cache"] = True
    restored = ResolvedModelRecipe.model_validate(legacy)
    assert restored.settings_with_overrides({"cache": False}) == {"cache": False}


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("mode", "settings", "overrides", "expected_ttls"),
    [
        ("all", {}, None, {"system": "5m", "tools": "5m", "messages": "5m"}),
        ("{anthropic: 5m, openai: 12h}", {}, None, {"system": "5m", "tools": "5m", "messages": "5m"}),
        ("all", {"cache": False}, None, {}),
        ("all", {"anthropic_cache": False}, None, {}),
        ("all", {"anthropic_cache": "1h"}, None, {"root": "1h"}),
        (
            "{anthropic: 5m}",
            {"anthropic_cache_instructions": "1h"},
            None,
            {"system": "1h", "tools": "1h", "messages": "5m"},
        ),
        ("{anthropic: 1h}", {"anthropic_cache_messages": False}, None, {"system": "1h", "tools": "1h"}),
        ("off", {}, None, {}),
        ("off", {"anthropic_cache_instructions": "1h"}, None, {"system": "1h"}),
        ("all", {}, {"cache": False}, {}),
        ("all", {}, {"anthropic_cache": "1h"}, {"root": "1h"}),
        ("all", {}, {"anthropic_cache_messages": False}, {"system": "5m", "tools": "5m"}),
        ("all", {}, {"temperature": 0.5}, {"system": "5m", "tools": "5m", "messages": "5m"}),
        (
            "all",
            {"anthropic_cache_instructions": "1h"},
            {"anthropic_cache_messages": False},
            {"system": "1h", "tools": "1h"},
        ),
    ],
)
async def test_composed_anthropic_settings_reach_wire(tmp_path, mode, settings, overrides, expected_ttls):
    recipe = await _recipe(tmp_path, mode, _ANTHROPIC, settings)
    assert recipe.settings | settings == recipe.settings
    # Reconstruction uses the captured recipe, including the origin of the fallback flags.
    restored = ResolvedModelRecipe.model_validate_json(recipe.model_dump_json())
    assert model_recipe_id(restored) == model_recipe_id(recipe)
    if overrides is not None:
        capability = ResolvedCapabilityRecipe(
            capability="ToolPermissionsCapability",
            model=restored,
            configuration={"review": {"model": recipe.model_id, "model_settings": overrides}},
        )
        configuration = capability_configuration(capability, {})
        native_settings = configuration["review"]["model_settings"]
        assert native_settings | overrides == native_settings
    else:
        native_settings = restored.settings
    if settings.get("anthropic_cache_instructions") == "1h" and mode != "off":
        assert native_settings["anthropic_cache_tool_definitions"] in ("5m", True)
        assert native_settings["anthropic_cache_messages"] == (False if overrides else "5m")
    bodies = []

    def handler(request):
        bodies.append(json.loads(request.content))
        return httpx2.Response(
            200,
            json={
                "id": "msg_fixture",
                "type": "message",
                "role": "assistant",
                "model": "claude-sonnet-4-6",
                "content": [{"type": "text", "text": "Done"}],
                "stop_reason": "end_turn",
                "usage": {"input_tokens": 1, "output_tokens": 1},
            },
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
            model_settings=cast(ModelSettings, {**native_settings, "max_tokens": 1024}),
        )
        assert (await agent.run("Hello")).output == "Done"
    (body,) = bodies
    blocks = {
        "root": body,
        "system": body["system"][-1],
        "tools": body["tools"][-1],
        "messages": body["messages"][-1]["content"][-1],
    }
    assert {name: block["cache_control"] for name, block in blocks.items() if "cache_control" in block} == {
        name: {"type": "ephemeral", "ttl": ttl} for name, ttl in expected_ttls.items()
    }


@pytest.mark.anyio
@pytest.mark.parametrize(("explicit", "system_ttls"), [("1h", ["1h"]), (False, [])])
async def test_openrouter_anthropic_cache_baseline_reaches_wire(tmp_path, explicit, system_ttls):
    recipe = await _recipe(
        tmp_path, "{anthropic: 5m, openai: 12h}", _OPENROUTER, {"openrouter_cache_instructions": explicit}
    )
    assert recipe.settings == {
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
        agent = Agent(
            model, instructions="Answer briefly.", tools=[lookup], model_settings=cast(ModelSettings, recipe.settings)
        )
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
async def test_openai_responses_receives_12h_with_anthropic_5m(tmp_path):
    policy = "{anthropic: 5m, openai: 12h}"
    settings = cast(ModelSettings, (await _recipe(tmp_path, policy, "openai-responses:gpt-6.2-sol", {})).settings)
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
