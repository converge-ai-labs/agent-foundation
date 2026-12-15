import json
from pathlib import Path

import pytest
import yaml
from a13n_harness.providers.model.openrouter import supports_catalog_audio
from a13n_harness.spec import HarnessModelCharacteristics, ModelCapability
from a13n_harness_ui.composition import AgentCompositionResolver
from a13n_harness_ui.configuration import load_harness_ui_configuration
from a13n_harness_ui.configuration.setup import SetupSelection, preview_setup, publish_setup
from a13n_harness_ui.model_presets import known_model_capabilities, known_model_characteristics
from pydantic_ai.models.openai import OpenAIResponsesModel
from pydantic_ai.providers.openai import OpenAIProvider
from pydantic_ai.providers.openai_chatgpt import OpenAIChatGPTCredentials, OpenAIChatGPTProvider
from pydantic_ai.providers.openai_codex import OpenAICodexProvider

pytestmark = pytest.mark.usefixtures("migrated_databases")

IMAGE = frozenset({ModelCapability.IMAGE_UNDERSTANDING})
AUDIO = frozenset({ModelCapability.AUDIO_UNDERSTANDING})
MEDIA = frozenset(
    {
        ModelCapability.IMAGE_UNDERSTANDING,
        ModelCapability.AUDIO_UNDERSTANDING,
        ModelCapability.VIDEO_UNDERSTANDING,
    }
)


@pytest.mark.parametrize(
    "route,expected",
    [
        ("openai-responses:gpt-6.1-sol", IMAGE),
        ("google:gemini-2.5-pro", MEDIA),
        ("openrouter:google/gemini-2.5-pro", IMAGE | AUDIO),
        ("openrouter:google/gemini-3.8-flash", IMAGE | AUDIO),
        ("openrouter:mistralai/voxtral-small-24b-2507", AUDIO),
        ("openrouter:qwen/qwen3.8-omni-flash", AUDIO),
        ("openrouter:xiaomi/mimo-v2.6-pro", AUDIO),
        ("openrouter:meta/muse-ember", AUDIO),
        ("openrouter:openrouter/auto", None),
        ("openrouter:openrouter/auto-beta", None),
        ("openrouter:openrouter/auto-code", None),
        ("openrouter:openrouter/auto:beta", None),
        ("openrouter:google/gemini-2.5-pro:unknown-variant", None),
        ("openrouter:custom", None),
        ("openai-chat:gpt-audio-1.5", AUDIO),
        ("openai:gpt-audio-1.5", frozenset()),
        ("openai-chat:gpt-6.3-astra", IMAGE),
        ("vercel:openai/gpt-6.3-astra", IMAGE),
        ("openai-codex:gpt-audio-1.5", frozenset()),
        ("openai-chatgpt:gpt-audio-1.5", frozenset()),
        ("openrouter:openai/custom-gpt-5.4", None),
    ],
)
def test_known_media_uses_exact_catalog_identity_and_transport(route, expected) -> None:
    assert known_model_capabilities(route) == expected


@pytest.mark.parametrize("route", ["openai", "openai-responses", "openai-codex", "openai-chatgpt"])
def test_astra_responses_audio_defaults_match_installed_profile(route):
    name = "gpt-6.3-astra"
    if route == "openai-codex":
        # Codex uses the Responses adapter with its own provider profile.
        from a13n_harness.providers.model.apis import MODEL_APIS

        profile = MODEL_APIS["openai.responses"].transport_media_profile(
            {}, provider_profile=OpenAICodexProvider.model_profile(name)
        )
    else:
        provider = (
            OpenAIChatGPTProvider(
                credentials=OpenAIChatGPTCredentials(
                    client_id="fixture",
                    access_token="offline-test",
                    refresh_token="offline-test",
                    scope="chatgpt.tokens.use.direct",
                )
            )
            if route == "openai-chatgpt"
            else OpenAIProvider(api_key="offline-test")
        )
        profile = OpenAIResponsesModel(name, provider=provider).profile
    audio = (
        profile.get("supports_audio_file_input") is True and profile.get("supported_audio_media_types") != frozenset()
    )
    assert known_model_capabilities(f"{route}:{name}") == (IMAGE | AUDIO if audio else IMAGE)


def test_astra_openrouter_audio_defaults_follow_exact_catalog_profile():
    name = "openai/gpt-6.3-astra"
    assert known_model_capabilities(f"openrouter:{name}") == (IMAGE | AUDIO if supports_catalog_audio(name) else IMAGE)


def test_astra_responses_audio_defaults_follow_future_sdk_support(monkeypatch):
    name = "gpt-6.3-astra"
    model_profile = OpenAIProvider.model_profile

    def with_responses_audio(model_id):
        profile = model_profile(model_id)
        if model_id == name:
            return {**(profile or {}), "openai_responses_supports_audio_input": True}
        return profile

    monkeypatch.setattr(OpenAIProvider, "model_profile", staticmethod(with_responses_audio))
    monkeypatch.setattr(
        OpenAIResponsesModel, "_unsupported_file_inputs", OpenAIResponsesModel._unsupported_file_inputs - {"audio"}
    )
    for route in ("openai", "openai-responses", "openai-codex", "openai-chatgpt"):
        assert known_model_capabilities(f"{route}:{name}") == IMAGE | AUDIO
    assert known_model_capabilities(f"openai-chat:{name}") == IMAGE
    assert known_model_capabilities(f"vercel:openai/{name}") == IMAGE
    aliased = known_model_characteristics("openai-responses:deployment", identity=f"openai:{name}")
    assert aliased is not None and aliased.capabilities == IMAGE


def test_native_google_starter_never_infers_arbitrary_video_url_support(monkeypatch) -> None:
    from a13n_harness import model_catalog

    entry = model_catalog.OfficialModelEntry(
        model="google-gla:gemini-fixture",
        characteristics=HarnessModelCharacteristics(capabilities=frozenset(ModelCapability)),
        source_url="https://example.com/model",
    )
    monkeypatch.setattr(
        model_catalog, "get_official_model_catalog", lambda: model_catalog.OfficialModelCatalog({entry.key: entry})
    )
    expected = MEDIA
    assert known_model_capabilities("google:gemini-fixture") == expected
    assert known_model_capabilities("openrouter:google/gemini-fixture") == IMAGE


@pytest.mark.anyio
@pytest.mark.parametrize("capabilities", [None, [], ["document_understanding"]])
async def test_app_setup_fills_only_omitted_capabilities(tmp_path: Path, capabilities) -> None:
    characteristics = {
        "context_window_tokens": 123456,
        "proactive_context_management_threshold": None,
        "compact_threshold": 0.8,
    }
    if capabilities is not None:
        characteristics["capabilities"] = capabilities
    selection = SetupSelection.model_validate_json(
        json.dumps(
            {
                "model": {
                    "route": "anthropic:claude-sonnet-4-6",
                    "authentication": {"kind": "api_key", "env": "TEST_KEY"},
                    "model_characteristics": characteristics,
                    "model_configuration": {"base_url": "https://proxy.example/v1"},
                },
                "project": "project-local",
                "project_path": str(tmp_path),
                "default_agent": "agent-api-key",
                "environment_profile": "environment-native",
            }
        )
    )
    path = tmp_path / "config.yaml"
    validate = AgentCompositionResolver().validate_generation
    preview = await preview_setup(path, selection, validate_candidate=validate)
    expected = ["image_understanding"] if capabilities is None else capabilities
    document = yaml.safe_load(preview.files["models/api-key.yaml"])
    assert document["model_characteristics"] == {**characteristics, "capabilities": expected}
    publication = await publish_setup(path, selection, validate_candidate=validate)
    assert publication.completed
    assert (tmp_path / "models/api-key.yaml").read_bytes() == preview.files["models/api-key.yaml"].encode("utf-8")
    assert (await load_harness_ui_configuration(path)).models[
        "model-api-key"
    ].model_characteristics.capabilities == frozenset(expected)


@pytest.mark.parametrize("authored", [None, {"url_input": {"video": []}}, {"url_input": {"video": ["youtube"]}}])
def test_creation_persists_structural_url_defaults_and_explicit_empty_override(authored):
    from a13n_harness_ui.configuration.models import ApiKeyAuthentication
    from a13n_harness_ui.model_authoring import ModelRecipe, ModelRecipeRequest, prepare_model, recipe_document

    recipe = prepare_model(
        ModelRecipeRequest(
            connection="google",
            model_id="gemini-2.5-pro",
            authentication=ApiKeyAuthentication(kind="api_key", env="TEST_KEY"),
            model_characteristics=HarnessModelCharacteristics.model_validate(authored)
            if authored is not None
            else None,
        )
    )
    document = recipe_document(recipe)
    expected = [] if authored == {"url_input": {"video": []}} else ["youtube"]
    assert document["model_characteristics"]["url_input"] == {"video": expected}
    restored = ModelRecipe.model_validate(document)
    assert recipe_document(restored) == document
    assert restored.model_characteristics.url_input.video == frozenset(expected)


@pytest.mark.parametrize("route", ["openrouter:google/gemini-2.5-pro", "google:custom-model"])
def test_compatible_and_unknown_routes_never_inherit_native_youtube(route):
    inputs = known_model_characteristics(route)
    assert inputs is None or not inputs.url_input.video


@pytest.mark.parametrize(
    "provider,youtube",
    [("google", True), ("google-gla", True), ("gemini", True), ("google-vertex", False), ("google-cloud", False)],
)
def test_gemini_media_and_youtube_follow_the_exact_transport(provider, youtube):
    from a13n_harness_ui.model_presets import known_context_window

    inputs = known_model_characteristics(f"{provider}:gemini-2.5-pro")
    assert inputs is not None and inputs.capabilities == MEDIA
    assert bool(inputs.url_input.video) is youtube
    assert known_context_window(provider, "gemini-4-neon", "") == 1048576
