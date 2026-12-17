import json
from dataclasses import replace
from typing import cast

import httpx2
import pytest
from a13n_harness.media_profile import MediaProfileOverride, apply_media_profile, explicitly_unsupported
from a13n_harness.providers.model import alibaba_model_studio, azure_openai, openai, openai_chatgpt, openrouter
from a13n_harness.providers.model.apis import MODEL_APIS
from a13n_harness.providers.model.aws_bedrock import catalog_api_profile
from pydantic_ai.exceptions import ModelHTTPError
from pydantic_ai.messages import BinaryContent, ModelRequest, UserPromptPart
from pydantic_ai.models import ModelRequestParameters
from pydantic_ai.models.function import FunctionModel
from pydantic_ai.models.openai import OpenAIResponsesModel
from pydantic_ai.profiles import ModelProfile
from pydantic_ai.providers.azure import AzureProvider
from pydantic_ai.providers.openai import OpenAIProvider
from pydantic_ai.providers.openai_chatgpt import OpenAIChatGPTCredentials, OpenAIChatGPTProvider
from pydantic_ai.providers.openrouter import OpenRouterProvider

_RESPONSES_AUDIO = {"audio/wav", "audio/mpeg", "audio/ogg", "audio/mp4", "audio/webm"}


@pytest.mark.parametrize(
    "definition,kind,api,name,override,accepted",
    [
        (openai.DEFINITION, "openai", "openai.responses", "gpt-6.2-sol", None, set()),
        (openai.DEFINITION, "openai", "openai.responses", "gpt-6.3-astra", None, _RESPONSES_AUDIO),
        (openai.DEFINITION, "openai", "openai.responses", "gpt-audio", {"supports_audio_file_input": True}, None),
        (openai.DEFINITION, "openai", "openai.chat_completions", "gpt-audio-1.5", None, {"audio/wav", "audio/mpeg"}),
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
        (openai_chatgpt.DEFINITION, "chatgpt", "openai.responses", "gpt-5.4", None, set()),
        (openai_chatgpt.DEFINITION, "chatgpt", "openai.responses", "gpt-6.3-astra", None, _RESPONSES_AUDIO),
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
    mimes = _RESPONSES_AUDIO
    native_accepted = {mime for mime in mimes if not explicitly_unsupported(real, "audio", mime)}
    assert {mime for mime in mimes if not explicitly_unsupported(static, "audio", mime)} == native_accepted
    if accepted is not None:
        assert native_accepted == accepted
    if name == "gpt-6.3-astra":
        native = OpenAIResponsesModel(name, provider=provider).profile
        assert static.get("supports_audio_file_input") is native.get("supports_audio_file_input") is True
        assert (
            static.get("supported_audio_media_types") == native.get("supported_audio_media_types") == _RESPONSES_AUDIO
        )


@pytest.mark.parametrize("model_api", ["openai.responses", "bedrock_mantle.responses"])
def test_transport_profile_merges_audio_fields_before_optional_class_narrowing(model_api):
    api = replace(MODEL_APIS[model_api], model_module=FunctionModel.__module__, model_name=FunctionModel.__name__)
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


@pytest.mark.anyio
@pytest.mark.parametrize(
    "definition,name,config,encoded",
    [
        (openai.DEFINITION, "gpt-audio-1.5", {}, "c2FtcGxl"),
        (
            alibaba_model_studio.DEFINITION,
            "qwen3.8-omni-flash",
            {"region": "ap-southeast-1", "domain_type": "international"},
            "data:audio/wav;base64,c2FtcGxl",
        ),
    ],
)
async def test_reviewed_chat_models_serialize_audio_for_their_provider(definition, name, config, encoded):
    bodies = []

    async def capture(request):
        bodies.append(json.loads(request.content))
        return httpx2.Response(401, json={"error": {"message": "offline fixture"}})

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(capture)) as client:
        model = await definition.build(
            name,
            configuration=config,
            credential={"api_key": "offline-test"},
            model_api="openai.chat_completions",
            http_client=client,
        )
        messages = [
            ModelRequest(
                parts=[UserPromptPart(["Describe this", BinaryContent(data=b"sample", media_type="audio/wav")])]
            )
        ]
        with pytest.raises(ModelHTTPError, match="401"):
            async with model, model.request_stream(messages, None, ModelRequestParameters()):
                pytest.fail("The mock provider must reject the request after capturing the body")
    [body] = bodies
    assert body["model"] == name
    assert body["messages"][-1]["content"][-1] == {
        "type": "input_audio",
        "input_audio": {"data": encoded, "format": "wav"},
    }


def test_openrouter_static_profile_ignores_unqualified_model_name():
    assert openrouter._model_profile("gpt-sol-latest") is None


@pytest.mark.parametrize(
    "name,api,applicable",
    [
        ("openai.gpt-5.6-cyber", "bedrock.converse", False),
        ("openai.gpt-5.6-cyber", "bedrock_mantle.responses", True),
        ("openai.gpt-5.6-cyber", "bedrock_mantle.chat_completions", False),
        ("openai.gpt-oss-safeguard-20b", "bedrock_mantle.responses", False),
        ("openai.gpt-oss-safeguard-20b", "bedrock_mantle.chat_completions", True),
        ("us.moonshotai.kimi-k3", "bedrock_mantle.responses", False),
    ],
)
def test_bedrock_catalog_profile_requires_an_applicable_api(name, api, applicable):
    assert (catalog_api_profile(name, api) is not None) is applicable
