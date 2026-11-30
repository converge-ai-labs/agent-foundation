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
from pydantic_ai.models.openrouter import OpenRouterModel
from pydantic_ai.providers.anthropic import AnthropicProvider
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
    ("mode", "canonical"),
    [
        (None, "all"),
        ('"all"', "all"),
        ('"anthropic"', "anthropic"),
        ('"off"', "off"),
        ("off", "off"),
        ("false", "off"),
        ("true", "all"),
    ],
)
async def test_root_yaml_cache_mode(tmp_path, mode, canonical):
    doc = (await load_harness_ui_configuration(_write_root(tmp_path, mode))).document
    assert doc.auto_prompt_cache == canonical
    assert doc.model_dump().get("auto_prompt_cache") == (None if canonical == "all" else canonical)


@pytest.mark.anyio
@pytest.mark.parametrize("mode", ["sometimes", "1", "null", "[]", "{}"])
async def test_invalid_root_yaml_cache_mode(tmp_path, mode):
    with pytest.raises(ConfigurationError) as exc:
        await load_harness_ui_configuration(_write_root(tmp_path, mode))
    assert exc.value.code == "settings_invalid"
    assert exc.value.details["validation_error_count"] == 1


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("route", "mode", "expected"),
    [
        ("openai-responses:gpt-5", "all", {"cache": True}),
        ("openai-responses:gpt-5", "anthropic", {}),
        ("openai-chat:claude", "anthropic", {}),
        ("google:gemini", "anthropic", {}),
        ("openrouter:openai/gpt-5", "anthropic", {}),
        ("openrouter:google/gemini", "anthropic", {}),
        (_OPENROUTER, "anthropic", {"cache": True}),
        (_OPENROUTER, "off", {}),
    ],
)
async def test_model_cache_mode_by_route(tmp_path, route, mode, expected):
    assert (await _recipe(tmp_path, mode, route, {})).settings == expected


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("mode", "settings", "overrides", "expected_ttls"),
    [
        ("all", {}, None, {"system": "5m", "tools": "5m", "messages": "5m"}),
        ("anthropic", {}, None, {"system": "5m", "tools": "5m", "messages": "5m"}),
        ("all", {"cache": False}, None, {}),
        ("all", {"anthropic_cache": False}, None, {}),
        ("all", {"anthropic_cache": "1h"}, None, {"root": "1h"}),
        ("anthropic", {"anthropic_cache_instructions": "1h"}, None, {"system": "1h"}),
        ("all", {"anthropic_cache_messages": False}, None, {}),
        ("off", {}, None, {}),
        ("off", {"anthropic_cache_instructions": "1h"}, None, {"system": "1h"}),
        ("all", {}, {"cache": False}, {}),
        ("all", {}, {"anthropic_cache": "1h"}, {"root": "1h"}),
        ("all", {}, {"anthropic_cache_messages": False}, {}),
        ("all", {}, {"temperature": 0.5}, {"system": "5m", "tools": "5m", "messages": "5m"}),
        ("all", {"anthropic_cache_instructions": "1h"}, {"anthropic_cache_messages": False}, {"system": "1h"}),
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
@pytest.mark.parametrize(
    ("settings", "has_system_marker"), [({}, True), ({"openrouter_cache_instructions": False}, False)]
)
async def test_openrouter_anthropic_cache_baseline_reaches_wire(tmp_path, settings, has_system_marker):
    recipe = await _recipe(tmp_path, "anthropic", _OPENROUTER, settings)
    assert recipe.settings == {**settings, "cache": True}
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

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handler)) as client:
        model = OpenRouterModel(
            "anthropic/claude-sonnet-4.6", provider=OpenRouterProvider(api_key="fixture", http_client=client)
        )
        agent = Agent(model, instructions="Answer briefly.", model_settings=cast(ModelSettings, recipe.settings))
        assert (await agent.run("Hello")).output == "Done"
    (body,) = bodies
    markers = [
        part["cache_control"]
        for message in body["messages"]
        if message["role"] == "system" and isinstance(message["content"], list)
        for part in message["content"]
        if "cache_control" in part
    ]
    assert markers == ([{"type": "ephemeral", "ttl": "5m"}] if has_system_marker else [])
