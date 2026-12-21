"""The common authoring contract expands defaults without composing a Model."""

import pytest
from a13n_harness.spec import HarnessModelCharacteristics
from a13n_harness_ui.configuration.models import ApiKeyAuthentication
from a13n_harness_ui.errors import HarnessUiError
from a13n_harness_ui.model_authoring import (
    ModelOptionsRequest,
    ModelRecipe,
    ModelRecipeRequest,
    model_connection,
    model_options,
    prepare_model,
    recipe_document,
)
from pydantic import ValidationError


@pytest.mark.anyio
async def test_codex_sol_preset_reaches_native_request(monkeypatch: pytest.MonkeyPatch) -> None:
    effort = "high"
    from typing import cast
    from unittest.mock import AsyncMock

    from pydantic_ai.messages import ModelRequest, UserPromptPart
    from pydantic_ai.models import ModelRequestParameters
    from pydantic_ai.models.openai import OpenAIResponsesModel
    from pydantic_ai.profiles.openai_codex import openai_codex_model_profile
    from pydantic_ai.providers.openai import OpenAIProvider
    from pydantic_ai.settings import ModelSettings

    recipe = prepare_model(ModelRecipeRequest(connection="codex", model_id="gpt-6-sol", preset=effort))
    provider = OpenAIProvider(api_key="test-not-a-secret")
    model = OpenAIResponsesModel("gpt-6-sol", provider=provider, profile=openai_codex_model_profile("gpt-6-sol"))
    send = AsyncMock(side_effect=RuntimeError("captured native request"))
    monkeypatch.setattr(model.client.responses, "create", send)
    async with model.client:
        with pytest.raises(RuntimeError, match="captured native request"):
            async with model.request_stream(
                [ModelRequest(parts=[UserPromptPart("Hello")])],
                cast(ModelSettings, recipe.settings),
                ModelRequestParameters(),
            ):
                pass
    request = send.call_args.kwargs
    assert request["model"] == "gpt-6-sol"
    assert request["reasoning"] == {"effort": effort, "summary": "detailed", "context": "all_turns"}
    assert request["service_tier"] == "priority"
    assert request["store"] is False


def test_prepare_preserves_explicit_native_mappings_and_empty_capabilities() -> None:
    recipe = prepare_model(
        ModelRecipeRequest(
            connection="openai-chat",
            model_id="deployment:model",
            authentication=ApiKeyAuthentication(kind="api_key", credential_ref="key-local"),
            settings={"temperature": 0.2, "extra_body": {"custom": True}},
            model_configuration={"base_url": "http://localhost:8080/v1", "session_affinity_header": "x-session-id"},
            model_characteristics=HarnessModelCharacteristics(context_window_tokens=32000, capabilities=frozenset()),
        )
    )
    assert recipe.model_configuration["base_url"] == "http://localhost:8080/v1"
    assert recipe.settings == {"temperature": 0.2, "extra_body": {"custom": True}}
    assert recipe_document(recipe)["model_characteristics"]["capabilities"] == []
    assert recipe_document(recipe)["model_characteristics"]["context_window_tokens"] == 32000
    assert prepare_model(ModelRecipeRequest(connection="codex", model_id="old-model", settings={})).settings == {}


@pytest.mark.parametrize("settings", [{}, {"openai_transport": "http"}])
def test_codex_transport_is_authored_only_for_omitted_creation_settings(settings) -> None:
    recipe = prepare_model(ModelRecipeRequest(connection="codex", model_id="custom", settings=settings))
    assert recipe_document(recipe)["settings"] == settings
    created = prepare_model(ModelRecipeRequest(connection="codex", model_id="custom"))
    assert recipe_document(created)["settings"]["openai_transport"] == "websocket"


def test_authentication_endpoint_and_preset_validation() -> None:
    with pytest.raises(HarnessUiError, match="authentication"):
        prepare_model(ModelRecipeRequest(connection="openai-chat", model_id="custom"))
    with pytest.raises(HarnessUiError, match="authentication"):
        prepare_model(
            ModelRecipeRequest(
                connection="codex",
                model_id="custom",
                authentication=ApiKeyAuthentication(kind="api_key", env="MY_API_KEY"),
            )
        )
    with pytest.raises(HarnessUiError, match="consistent"):
        prepare_model(
            ModelRecipeRequest(
                connection="openai-chat",
                model_id="custom",
                base_url="http://localhost:8080",
                model_configuration={"base_url": "http://localhost:9090"},
            )
        )
    with pytest.raises(HarnessUiError, match="native endpoint"):
        prepare_model(ModelRecipeRequest(connection="codex", model_id="custom", base_url="http://localhost:8080"))
    with pytest.raises(HarnessUiError, match="setting offered"):
        prepare_model(ModelRecipeRequest(connection="codex", model_id="custom", preset="xhigh"))
    with pytest.raises(ValidationError, match="native route"):
        ModelRecipe.model_validate({"route": "openai-chat:custom", "authentication": {"kind": "codex_subscription"}})


def test_terminal_saved_credential_choice_never_needs_the_secret() -> None:
    from a13n_harness_ui.interactive.setup import SetupWizard

    wizard = SetupWizard(add_model=True, saved_credentials=("key-existing",))
    for answer in ("api", "openai-chat", "", "key:key-existing", "custom:model", "default", "32k", "Local model"):
        wizard.accept(answer)
    assert wizard.question is None
    recipe = wizard.selection("/tmp")["model"]
    assert recipe["authentication"]["credential_ref"] == "key-existing"
    assert recipe["route"] == "openai-chat:custom:model"
    assert recipe["model_characteristics"]["context_window_tokens"] == 32000


def test_copilot_recipe_and_terminal_use_shared_device_only_declaration():
    from a13n_harness_ui.interactive.setup import SetupWizard
    from a13n_harness_ui.model_authoring import subscription_connection

    connection = subscription_connection("copilot")
    assert connection.account.login_methods == ("device",)
    assert connection.account.model_discovery
    assert not connection.models and not connection.default_model
    recipe = prepare_model(ModelRecipeRequest(connection=connection.id, model_id="custom-chat-model"))
    assert recipe.route == "github-copilot:custom-chat-model"
    assert recipe.authentication.kind == "copilot_subscription"
    assert recipe.settings == {} and recipe.model_configuration == {}
    assert recipe.model_characteristics.context_window_tokens is None
    options = model_options(ModelOptionsRequest(connection=connection.id, model_id="custom-chat-model"))
    assert not options.supports_service_tier
    assert not options.context_choices
    assert not options.native_tools
    wizard = SetupWizard(add_model=True)
    wizard.accept("subscription")
    wizard.accept("copilot")
    assert wizard.question.key == "model"
    wizard.accept("custom-chat-model")
    assert wizard.question.key == "name"
    wizard.accept("Copilot custom")
    assert wizard.selection("/tmp")["model"]["authentication"] == {"kind": "copilot_subscription"}


def test_shell_review_suggestions_keep_gateway_family_and_custom_ids_separate() -> None:
    from a13n_harness_ui.model_authoring import ModelChoice, model_connection, shell_review_models

    connection = model_connection("openrouter").model_copy(
        update={
            "models": (
                ModelChoice(value="anthropic/claude-haiku-4.5", label="Haiku"),
                ModelChoice(value="openai/gpt-5.4", label="GPT"),
                ModelChoice(value="openai/gpt-5.4-mini", label="Mini"),
            )
        }
    )
    assert [item.value for item in shell_review_models(connection, "openai/gpt-5.4")] == [
        "openai/gpt-5.4-mini",
        "openai/gpt-5.4",
        "anthropic/claude-haiku-4.5",
    ]
    assert all(item.value != "private-model" for item in shell_review_models(connection, "private-model"))


@pytest.mark.parametrize(
    "provider,first_choices",
    [
        ("anthropic", ("claude-opus-5-6", "claude-sonnet-5-6", "claude-sonnet-5-5")),
        ("openrouter", ("anthropic/claude-opus-5.6", "anthropic/claude-sonnet-5.6", "openai/gpt-6.1-sol")),
        ("vercel", ("anthropic/claude-opus-5.6", "anthropic/claude-sonnet-5.6", "openai/gpt-6.1-sol")),
        ("cloudflare", ("openai/gpt-5.4", "anthropic/claude-opus-5.6", "anthropic/claude-sonnet-5.6")),
    ],
)
def test_claude_5_6_authoring_suggestion_priority(provider, first_choices) -> None:
    connection = model_connection(provider)
    assert connection.default_model == first_choices[0]
    assert tuple(choice.value for choice in connection.models[: len(first_choices)]) == first_choices


@pytest.mark.parametrize(
    "model_id,preset_key,thinking_type",
    [
        ("claude-opus-5-6", "adaptive", "adaptive"),
        ("claude-sonnet-5-6", "adaptive", "adaptive"),
        ("claude-sonnet-5-5", "adaptive", "adaptive"),
        ("claude-sonnet-4-5", "interleaved", "enabled"),
        ("claude-haiku-4-5", "extended", "enabled"),
    ],
)
def test_anthropic_creation_materializes_model_appropriate_thinking(model_id, preset_key, thinking_type) -> None:
    options = model_options(ModelOptionsRequest(connection="anthropic", model_id=model_id))
    assert [preset.value for preset in options.presets] == [preset_key, "default"]
    recipe = prepare_model(
        ModelRecipeRequest(
            connection="anthropic",
            model_id=model_id,
            authentication=ApiKeyAuthentication(kind="api_key", env="ANTHROPIC_API_KEY"),
            base_url="https://gateway.example.com",
        )
    )
    assert recipe.settings == options.presets[0].settings
    assert recipe_document(recipe)["settings"] == recipe.settings
    assert recipe.settings["anthropic_thinking"]["type"] == thinking_type
    assert recipe.settings["anthropic_thinking"]["display"] == "summarized"
    if thinking_type == "adaptive":
        assert recipe.settings["anthropic_effort"] == "high"
        assert recipe.settings["max_tokens"] == 32768
    else:
        assert "anthropic_effort" not in recipe.settings
        assert recipe.settings["anthropic_thinking"]["budget_tokens"] == 8192
        assert recipe.settings["max_tokens"] == 16384
    assert recipe.settings.get("anthropic_betas", []) == (
        ["interleaved-thinking-2025-05-14"] if preset_key == "interleaved" else []
    )
    assert "anthropic_thinking" not in options.presets[-1].settings
    assert "anthropic_effort" not in options.presets[-1].settings
    assert "anthropic_betas" not in options.presets[-1].settings


@pytest.mark.parametrize("base_model", ["google-gla:gemini-3.8-flash", "google-gla:gemini-2.5-pro"])
def test_gateway_uses_base_model_identity_without_adopting_its_media_transport(base_model):
    options = {
        "connection": "openai-chat",
        "model_id": "custom-gemini",
        "base_url": "http://localhost:8080/v1",
        "base_model": base_model,
    }
    expected = {"image_understanding"}
    defaults = model_options(ModelOptionsRequest(**options))
    assert defaults.characteristics.capabilities == expected
    assert not defaults.characteristics.url_input.video

    recipe = prepare_model(
        ModelRecipeRequest(
            **options,
            authentication=ApiKeyAuthentication(kind="api_key", env="TEST_KEY"),
            model_characteristics=HarnessModelCharacteristics(),
        )
    )
    document = recipe_document(recipe)
    assert document["model_characteristics"]["capabilities"] == sorted(expected)
    assert "url_input" not in document["model_characteristics"]
    assert recipe_document(ModelRecipe.model_validate(document)) == document
