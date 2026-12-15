from dataclasses import replace
from typing import cast

import pytest
from a13n_harness.media_profile import MediaProfileOverride, apply_media_profile, explicitly_unsupported
from a13n_harness.providers.model import azure_openai, openai, openai_chatgpt, openrouter
from a13n_harness.providers.model.apis import MODEL_APIS
from pydantic_ai.models.function import FunctionModel
from pydantic_ai.profiles import ModelProfile
from pydantic_ai.providers.azure import AzureProvider
from pydantic_ai.providers.openai import OpenAIProvider
from pydantic_ai.providers.openai_chatgpt import OpenAIChatGPTCredentials, OpenAIChatGPTProvider
from pydantic_ai.providers.openrouter import OpenRouterProvider


@pytest.mark.parametrize(
    "definition,kind,api,name,override,accepted",
    [
        (openai.DEFINITION, "openai", "openai.responses", "gpt-6.3-astra", None, set()),
        (openai.DEFINITION, "openai", "openai.responses", "gpt-audio", {"supports_audio_file_input": True}, set()),
        (openai.DEFINITION, "openai", "openai.chat_completions", "gpt-audio", None, {"audio/wav", "audio/mpeg"}),
        (openai.DEFINITION, "openai", "openai.chat_completions", "gpt-5", None, set()),
        (
            openai.DEFINITION,
            "openai",
            "openai.chat_completions",
            "gpt-audio",
            {"supported_audio_media_types": []},
            set(),
        ),
        (
            openai.DEFINITION,
            "openai",
            "openai.chat_completions",
            "gpt-5",
            {"supports_audio_file_input": True, "supported_audio_media_types": ["audio/wav", "audio/ogg"]},
            {"audio/wav"},
        ),
        (azure_openai.DEFINITION, "azure", "openai.responses", "custom-deployment", None, set()),
        (
            azure_openai.DEFINITION,
            "azure",
            "openai.chat_completions",
            "custom-deployment",
            None,
            {"audio/wav", "audio/mpeg"},
        ),
        (openai_chatgpt.DEFINITION, "chatgpt", "openai.responses", "gpt-6.3-astra", None, set()),
        (openrouter.DEFINITION, "openrouter", "openrouter.chat_completions", "openai/gpt-5", None, set()),
        (
            openrouter.DEFINITION,
            "openrouter",
            "openrouter.chat_completions",
            "google/gemini-2.5-pro",
            None,
            {"audio/wav", "audio/mpeg"},
        ),
    ],
)
def test_static_audio_admission_matches_native_adapter_profile(definition, kind, api, name, override, accepted):
    transport = MODEL_APIS[api]
    match kind:
        case "openai":
            provider = OpenAIProvider(api_key="offline-test")
        case "azure":
            provider = AzureProvider(
                azure_endpoint="https://example.openai.azure.com", api_key="offline-test", api_version="2024-10-21"
            )
        case "openrouter":
            provider = OpenRouterProvider(api_key="offline-test")
        case "chatgpt":
            provider = OpenAIChatGPTProvider(
                credentials=OpenAIChatGPTCredentials(
                    client_id="fixture",
                    access_token="offline-test",
                    refresh_token="offline-test",
                    scope="chatgpt.tokens.use.direct",
                )
            )
    profile = apply_media_profile({}, MediaProfileOverride.model_validate(override) if override is not None else None)
    assert definition.model_profile is not None
    static = transport.transport_media_profile(profile, provider_profile=definition.model_profile(name))
    real = (definition.build_model or transport.build)(name, provider, profile=profile).profile
    mimes = {"audio/wav", "audio/mpeg", "audio/ogg", "audio/mp4"}
    assert {mime for mime in mimes if not explicitly_unsupported(static, "audio", mime)} == accepted
    assert {mime for mime in mimes if not explicitly_unsupported(real, "audio", mime)} == accepted


def test_transport_profile_merges_audio_fields_before_optional_class_narrowing():
    api = replace(
        MODEL_APIS["openai.responses"], model_module=FunctionModel.__module__, model_name=FunctionModel.__name__
    )
    provider_profile = cast(
        ModelProfile,
        {
            "openai_responses_supports_audio_input": True,
            "supports_audio_file_input": False,
            "supported_audio_media_types": frozenset({"audio/wav"}),
        },
    )
    assert api.transport_media_profile({}, provider_profile=provider_profile) == {
        "supports_audio_file_input": True,
        "supported_audio_media_types": frozenset({"audio/wav"}),
    }
    assert api.transport_media_profile(
        {"supported_audio_media_types": frozenset()}, provider_profile=provider_profile
    ) == {
        "supports_audio_file_input": True,
        "supported_audio_media_types": frozenset(),
    }
