from __future__ import annotations

from pathlib import Path
from typing import cast

import pytest
from a13n_harness_ui.app import open_harness_ui_app
from a13n_harness_ui.interactive.onboarding import run_setup
from a13n_harness_ui.model_presets import settings_presets
from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings

pytestmark = pytest.mark.usefixtures("migrated_databases")


@pytest.mark.parametrize(
    "provider,model_id",
    [
        ("openai-responses", "gpt-5-custom"),
        ("openai-responses", "GPT-5.6-SOL"),
        ("openrouter", "openai/gpt-5.4:free"),
        ("openrouter", "anthropic/claude-sonnet-4-6"),
        ("openai-codex", "gpt-5.6-sol"),
    ],
)
def test_unreviewed_routes_do_not_gain_output_budgets(provider, model_id) -> None:
    assert all("max_tokens" not in preset.settings for preset in settings_presets(provider, model_id))


def test_custom_anthropic_presets_retain_safe_existing_thinking_budget() -> None:
    presets = settings_presets("anthropic", "custom-claude")
    assert {p.key: p.settings.get("max_tokens") for p in presets} == {
        "interleaved": 16384,
        "default": None,
    }


@pytest.mark.anyio
@pytest.mark.parametrize("preset_key,expected", [("high", 65536), ("default", None)])
async def test_all_creation_paths_display_and_persist_paired_settings(tmp_path: Path, preset_key, expected) -> None:
    output: list[str] = []
    questions: list[str] = []
    reuse = False

    async def ask(question, selection):
        questions.append(question.key)
        if question.key == "action" and "retry" in question.choices:
            pytest.fail("\n".join(output))
        if question.key == "preset":
            chosen = next(choice for choice in selection.choices if choice.value == preset_key)
            label = f"Output limit: {expected:,} tokens" if expected else "Output limit: provider default"
            assert label in chosen.description
        return {
            "model_source": "model-api-key" if reuse else "new",
            "track": "api",
            "api_provider": "openai-responses",
            "base_url": "https://example.invalid/v1",
            "credential": "env:TEST_KEY",
            "model": "gpt-5.4",
            "preset": preset_key,
            "context": "128k",
            "tools": "none",
            "environment": "full-control",
            "name": "Output example",
        }.get(question.key, question.default)

    async with open_harness_ui_app(
        HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data")),
        configuration_path=tmp_path / "config.yaml",
    ) as app:
        for operation in ({}, {"add_model": True}, {"add_agent": True}):
            original = {path: path.read_bytes() for path in tmp_path.rglob("*.yaml")}
            assert await run_setup(app, tmp_path, ask_user=ask, emit=output.append, **operation), "\n".join(output)
            source = await app.current_configuration()
            assert all(model.settings.get("max_tokens") == expected for model in source.models.values())
            assert all(
                model.settings.get("thinking") == (None if expected is None else preset_key)
                for model in source.models.values()
            )
            assert all(path.read_bytes() == content for path, content in original.items())
            assert source.document.defaults.agent == "agent-api-key"
        assert questions.count("preset") == 3
        label = f"Output limit: {expected:,} tokens" if expected else "Output limit: provider default"
        assert sum(label in notice and "Settings:" in notice for notice in output) == 3

        original_models = {path: path.read_bytes() for path in (tmp_path / "models").glob("*.yaml")}
        questions.clear()
        reuse = True
        assert await run_setup(
            app, tmp_path, ask_user=ask, emit=output.append, add_agent=True, existing_model_id="model-api-key"
        )
        assert "preset" not in questions
        assert all(path.read_bytes() == content for path, content in original_models.items())


@pytest.mark.anyio
@pytest.mark.parametrize(
    "provider,model_id",
    [("google", "gemini-2.5-pro"), ("openai-chat", "gpt-5.4"), ("openrouter", "google/gemini-2.5-pro")],
)
async def test_output_budget_reaches_native_request_payload(provider, model_id) -> None:
    """Exercise upstream serialization, not live provider acceptance."""
    import json

    import httpx2 as httpx
    from pydantic_ai import Agent, DeprecatedModelWarning
    from pydantic_ai.models.google import GoogleModel
    from pydantic_ai.models.openai import OpenAIChatModel
    from pydantic_ai.models.openrouter import OpenRouterModel
    from pydantic_ai.providers.google import GoogleProvider
    from pydantic_ai.providers.openai import OpenAIProvider
    from pydantic_ai.providers.openrouter import OpenRouterProvider
    from pydantic_ai.settings import ModelSettings

    payloads = []

    def respond(request):
        payloads.append(json.loads(request.content))
        body = (
            {"candidates": [{"content": {"role": "model", "parts": [{"text": "Done"}]}, "finishReason": "STOP"}]}
            if provider == "google"
            else {
                "id": "chat_test",
                "object": "chat.completion",
                "provider": "Google",
                "created": 1,
                "model": model_id,
                "choices": [{"index": 0, "message": {"role": "assistant", "content": "Done"}, "finish_reason": "stop"}],
            }
        )
        return httpx.Response(200, json=body)

    async with httpx.AsyncClient(timeout=30, transport=httpx.MockTransport(respond)) as client:
        if provider == "google":
            model = GoogleModel(model_id, provider=GoogleProvider(api_key="fixture", http_client=client))
        elif provider == "openrouter":
            model = OpenRouterModel(model_id, provider=OpenRouterProvider(api_key="fixture", http_client=client))
        else:
            model = OpenAIChatModel(model_id, provider=OpenAIProvider(api_key="fixture", http_client=client))
        settings = settings_presets(provider, model_id)[0].settings
        agent = Agent(model, model_settings=cast(ModelSettings, settings))
        if provider == "google":
            # The legacy Google preset uses a token budget instead of a thinking level.
            with pytest.warns(DeprecatedModelWarning, match=r"^Model 'google:gemini-2\.5-pro' is deprecated"):
                result = await agent.run("Hello")
        else:
            result = await agent.run("Hello")
    assert result.output == "Done"
    assert len(payloads) == 1
    if provider == "google":
        config = payloads[0]["generationConfig"]
        assert config["maxOutputTokens"] == 32768
        assert config["thinkingConfig"] == {"thinking_budget": 24576, "include_thoughts": True}
    elif provider == "openrouter":
        assert payloads[0]["max_tokens"] == 32768
        assert payloads[0]["reasoning"] == {"effort": "high", "exclude": False}
    else:
        assert payloads[0]["max_completion_tokens"] == 65536
        assert payloads[0]["reasoning_effort"] == "high"
