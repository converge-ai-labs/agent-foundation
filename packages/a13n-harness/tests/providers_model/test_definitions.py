from __future__ import annotations

import json
from unittest.mock import patch

import httpx2
import pytest
from a13n_harness.configuration import RunConfiguration
from a13n_harness.media_profile import explicitly_unsupported
from a13n_harness.models.google_ai_plan import GoogleAIPlanModel
from a13n_harness.providers.authentication import Authentication, AuthenticationCase, CredentialMode
from a13n_harness.providers.endpoint_policy import EndpointPolicy
from a13n_harness.providers.model.apis import MODEL_APIS
from a13n_harness.providers.model.builtins import BUILT_IN_MODEL_PROVIDERS
from google.auth.credentials import AnonymousCredentials
from pydantic import BaseModel
from pydantic_ai.messages import ModelRequest, UserPromptPart
from pydantic_ai.models import ModelRequestParameters
from pydantic_ai.models.anthropic import AnthropicModel
from pydantic_ai.models.bedrock import BedrockConverseModel
from pydantic_ai.models.bedrock_mantle import BedrockMantleChatModel, BedrockMantleResponsesModel
from pydantic_ai.models.google import GoogleModel
from pydantic_ai.models.ollama import OllamaModel
from pydantic_ai.models.openai import OpenAIChatModel, OpenAIResponsesModel
from pydantic_ai.models.openrouter import OpenRouterModel
from pydantic_ai.models.typesafe import TypeSafeModel
from pydantic_ai.providers.cerebras import CerebrasProvider
from pydantic_ai.providers.fireworks import FireworksProvider
from pydantic_ai.providers.sambanova import SambaNovaProvider
from pydantic_ai.providers.together import TogetherProvider
from pydantic_ai.providers.vercel import VercelProvider


class UnusedOAuthSource:
    async def load(self):
        raise AssertionError("Construction must not load OAuth credentials")

    async def rotate(self, expected, exchange):
        raise AssertionError("Construction must not refresh OAuth credentials")


class UnusedGoogleOAuthSource:
    async def current(self):
        raise AssertionError("Construction must not load OAuth credentials")

    async def refresh(self, expected):
        raise AssertionError("Construction must not refresh OAuth credentials")


class AllowEndpoints:
    async def validate(self, endpoint: str) -> str:
        return endpoint


@pytest.mark.anyio
async def test_every_builtin_constructs_its_declared_native_apis():
    expected = {
        "openai.responses": OpenAIResponsesModel,
        "openai.chat_completions": OpenAIChatModel,
        "anthropic.messages": AnthropicModel,
        "google.generate_content": GoogleModel,
        "google.interactions": GoogleAIPlanModel,
        "bedrock.converse": BedrockConverseModel,
        "bedrock_mantle.responses": BedrockMantleResponsesModel,
        "bedrock_mantle.chat_completions": BedrockMantleChatModel,
        "openrouter.chat_completions": OpenRouterModel,
        "ollama.chat_completions": OllamaModel,
        "typesafe.system_one": TypeSafeModel,
    }
    configurations = {
        "cloudflare_ai_gateway": {"account_id": "a" * 32},
        "aws_bedrock": {"region": "us-east-1"},
        "azure_openai": {"base_url": "https://example.openai.azure.com/openai/v1"},
        "google_vertex": {"project_id": "project", "location": "us-central1"},
        "ollama": {"base_url": "http://localhost:11434"},
        "alibaba_model_studio": {"region": "ap-southeast-1", "domain_type": "international"},
    }
    credentials = {
        "aws_bedrock": {"aws_access_key_id": "access", "aws_secret_access_key": "secret"},
        "google_vertex": {"project_id": "project", "client_email": "fixture@example.com", "private_key": "fixture-pem"},
        "ollama": None,
        "openai_chatgpt": None,
        "google_ai_plan": None,
    }
    oauth_sources = {"openai_chatgpt": UnusedOAuthSource(), "google_ai_plan": UnusedGoogleOAuthSource()}
    async with httpx2.AsyncClient() as client:
        with patch(
            "a13n_harness.providers.model.credentials.GoogleServiceAccount.native_credentials",
            return_value=AnonymousCredentials(),
        ):
            for definition in BUILT_IN_MODEL_PROVIDERS:
                for api in definition.supported_model_apis:
                    name = {
                        "bedrock_mantle.responses": "openai.gpt-5.6-sol",
                        "bedrock_mantle.chat_completions": "openai.gpt-oss-safeguard-20b",
                    }.get(api, "provider/model")
                    model = await definition.build(
                        name,
                        configuration=configurations.get(definition.type, {}),
                        credential=credentials.get(definition.type, {"api_key": "secret"}),
                        credential_source=oauth_sources.get(definition.type),
                        model_api=api,
                        http_client=client,
                        endpoint_policy=AllowEndpoints(),
                    )
                    async with model:
                        assert isinstance(model, expected[api])
                        if isinstance(model, (OpenAIChatModel, OpenAIResponsesModel, AnthropicModel)):
                            assert model.client.max_retries == 0
                        if isinstance(model, BedrockConverseModel):
                            assert model.client.meta.config.retries["total_max_attempts"] == 1
    assert len(BUILT_IN_MODEL_PROVIDERS) == 23


class Configuration(BaseModel):
    access: str = "public"
    enabled: bool = True


def test_authentication_presence():
    for mode in CredentialMode:
        for configured in (False, True):
            accepted = mode == CredentialMode.optional or (mode == CredentialMode.required) == configured
            authentication = Authentication(mode=mode)
            if accepted:
                authentication.validate_presence(Configuration(), configured)
            else:
                with pytest.raises(ValueError):
                    authentication.validate_presence(Configuration(), configured)


def test_authentication_conditions_use_defaults_and_exact_json_types():
    authentication = Authentication(
        cases=(
            AuthenticationCase(field="access", equals="public", mode=CredentialMode.forbidden),
            AuthenticationCase(field="enabled", equals=1, mode=CredentialMode.optional),
        )
    )
    authentication.validate_configuration_model(Configuration)
    assert authentication.resolve(Configuration()) is CredentialMode.forbidden
    assert authentication.resolve(Configuration(access="private")) is CredentialMode.required
    with pytest.raises(ValueError, match="duplicate"):
        Authentication(cases=(authentication.cases[0], authentication.cases[0]))
    with pytest.raises(ValueError, match="fields"):
        Authentication(
            cases=(AuthenticationCase(field="missing", equals="value", mode=CredentialMode.optional),)
        ).validate_configuration_model(Configuration)


def test_authentication_condition_uses_public_configuration_alias():
    from pydantic import Field

    class AliasedConfiguration(BaseModel):
        internal: str = Field(default="public", alias="access")

    authentication = Authentication(
        cases=(AuthenticationCase(field="access", equals="public", mode=CredentialMode.forbidden),)
    )
    authentication.validate_configuration_model(AliasedConfiguration)
    assert authentication.resolve(AliasedConfiguration()) is CredentialMode.forbidden


@pytest.mark.anyio
async def test_owned_bedrock_client_respects_operator_tls_without_overriding_default_ca_selection(monkeypatch):
    from botocore.session import Session

    definition = next(item for item in BUILT_IN_MODEL_PROVIDERS if item.type == "aws_bedrock")
    original = Session.create_client
    for value, expected in ((None, None), ("true", None), ("false", False)):
        monkeypatch.delenv("A13N_OUTBOUND_TLS_VERIFY", raising=False)
        if value is not None:
            monkeypatch.setenv("A13N_OUTBOUND_TLS_VERIFY", value)
        captured = []

        def create(session, *args, captured=captured, **kwargs):
            captured.append(kwargs["verify"])
            return original(session, *args, **kwargs)

        monkeypatch.setattr(Session, "create_client", create)
        async with httpx2.AsyncClient() as client:
            model = await definition.build(
                "fixture-model",
                configuration={"region": "us-east-1"},
                credential={"aws_access_key_id": "fixture", "aws_secret_access_key": "fixture"},
                model_api="bedrock.converse",
                http_client=client,
                endpoint_policy=AllowEndpoints(),
            )
            async with model:
                assert isinstance(model, BedrockConverseModel)
        assert captured == [expected]


@pytest.mark.anyio
async def test_hosted_open_models_preserve_native_profiles_and_request_wiring():
    for provider_type, native_type, model_name, default_endpoint in (
        ("cerebras", CerebrasProvider, "gpt-oss-120b", "https://api.cerebras.ai/v1"),
        ("sambanova", SambaNovaProvider, "DeepSeek-R1", "https://api.sambanova.ai/v1"),
        ("vercel", VercelProvider, "anthropic/claude-sonnet-4.6", "https://ai-gateway.vercel.sh/v1"),
        (
            "fireworks",
            FireworksProvider,
            "accounts/fireworks/models/deepseek-r1",
            "https://api.fireworks.ai/inference/v1",
        ),
        (
            "together",
            TogetherProvider,
            "deepseek-ai/DeepSeek-R1",
            "https://api.together.xyz/v1",
        ),
    ):
        definition = next(item for item in BUILT_IN_MODEL_PROVIDERS if item.type == provider_type)
        for base_url in (None, "https://gateway.example/custom/v1"):
            endpoint = base_url or default_endpoint
            requests = []

            async def handler(request, *, endpoint=endpoint, model_name=model_name, requests=requests):
                requests.append(request)
                assert str(request.url) == f"{endpoint}/chat/completions"
                assert request.headers["authorization"] == "Bearer fixture-key"
                assert request.headers["x-routing-key"] == "team-1"
                assert json.loads(request.content)["model"] == model_name
                return httpx2.Response(
                    200,
                    json={
                        "id": "chatcmpl-test",
                        "object": "chat.completion",
                        "created": 0,
                        "model": model_name,
                        "choices": [
                            {"index": 0, "message": {"role": "assistant", "content": "Hello"}, "finish_reason": "stop"}
                        ],
                        "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
                    },
                )

            async with httpx2.AsyncClient(transport=httpx2.MockTransport(handler)) as client:
                model = await definition.build(
                    model_name,
                    configuration={"base_url": base_url} if base_url else {},
                    credential={"api_key": "fixture-key"},
                    http_client=client,
                    extra_headers={"x-routing-key": "team-1"},
                    endpoint_policy=EndpointPolicy(
                        configuration=RunConfiguration(private_network_access="allow_local")
                    ),
                )
                assert isinstance(model, OpenAIChatModel)
                assert isinstance(model.provider, native_type)
                assert model.system == provider_type
                assert str(model.provider.base_url).rstrip("/") == endpoint
                native_profile = native_type.model_profile(model_name)
                assert native_profile
                assert (
                    model.profile
                    == OpenAIChatModel(model_name, provider=native_type(openai_client=model.client)).profile
                )
                assert model.client.max_retries == 0
                async with model:
                    response = await model.request(
                        [ModelRequest(parts=[UserPromptPart("Hi")])], None, ModelRequestParameters()
                    )
                assert response.parts[0].content == "Hello"
                assert not client.is_closed
            assert len(requests) == 1


def test_context_forwarding_configuration_and_validation(monkeypatch):
    from a13n_harness.http import FORWARD_CONTEXT_HEADERS_ENV
    from a13n_harness.providers.model.types import ProviderConfiguration

    for value, expected in ((None, True), ("true", True), ("false", False), (" FALSE ", False)):
        monkeypatch.delenv(FORWARD_CONTEXT_HEADERS_ENV, raising=False)
        original = ProviderConfiguration()
        if value is not None:
            monkeypatch.setenv(FORWARD_CONTEXT_HEADERS_ENV, value)
        assert ProviderConfiguration().forward_context_headers is expected
        assert original.forward_context_headers is True
        assert ProviderConfiguration(forward_context_headers=not expected).forward_context_headers is not expected

    definition = next(item for item in BUILT_IN_MODEL_PROVIDERS if item.type == "openai")
    for enabled in (False, True):
        monkeypatch.setenv(FORWARD_CONTEXT_HEADERS_ENV, str(enabled).lower())
        inherited = definition.validate_configuration({}, credential_configured=True)
        assert "forward_context_headers" not in inherited.configuration
        validated = definition.validate_configuration({"forward_context_headers": enabled}, credential_configured=True)
        assert validated.configuration["forward_context_headers"] is enabled
        monkeypatch.setenv(FORWARD_CONTEXT_HEADERS_ENV, str(not enabled).lower())
        assert (
            definition.bind(validated.configuration, {"api_key": "test"}).configuration.forward_context_headers
            is enabled
        )

    for value in ("", "0", "off", "invalid"):
        monkeypatch.setenv(FORWARD_CONTEXT_HEADERS_ENV, value)
        with pytest.raises(ValueError, match="A13N_HARNESS_FORWARD_CONTEXT_HEADERS must be true or false"):
            ProviderConfiguration()
        assert ProviderConfiguration(forward_context_headers=True).forward_context_headers is True


@pytest.mark.anyio
async def test_legacy_plugin_constructor_rejects_requested_media_profile():
    from dataclasses import replace

    from a13n_harness import MediaProfileOverride
    from a13n_harness.errors import DefinitionError

    def legacy_constructor(_name, _provider):
        pytest.fail("unsupported constructor must not be called with a media profile")

    openai = next(item for item in BUILT_IN_MODEL_PROVIDERS if item.type == "openai")
    plugin = replace(openai, build_model=legacy_constructor)
    async with httpx2.AsyncClient() as client:
        with pytest.raises(DefinitionError) as error:
            await plugin.build(
                "gateway-model",
                configuration={},
                credential={"api_key": "synthetic"},
                http_client=client,
                endpoint_policy=AllowEndpoints(),
                media_profile=MediaProfileOverride(),
            )
    assert error.value.code == "media_profile_unsupported"


@pytest.mark.anyio
async def test_ollama_media_profile_preserves_its_native_schema_output_limit():
    from a13n_harness import MediaProfileOverride
    from a13n_harness.providers.model.ollama import DEFINITION

    async with httpx2.AsyncClient() as client:
        for name, native_schema_output in (("qwen3.5-cloud", False), ("qwen3.5", True)):
            native = await DEFINITION.build(
                name,
                configuration={"base_url": "http://127.0.0.1:9/v1"},
                http_client=client,
                endpoint_policy=AllowEndpoints(),
                media_profile=MediaProfileOverride(supported_image_media_types=frozenset()),
            )
            async with native:
                assert native.profile["supports_json_schema_output"] is native_schema_output
                assert native.profile["supported_image_media_types"] == frozenset()


@pytest.mark.anyio
async def test_media_profile_preserves_azure_client_document_limit():
    from dataclasses import replace

    from a13n_harness import MediaProfileOverride
    from openai import AsyncAzureOpenAI
    from pydantic_ai.providers.openai import OpenAIProvider

    def azure_provider(_connection, client, _api):
        return OpenAIProvider(
            openai_client=AsyncAzureOpenAI(
                azure_endpoint="https://gateway.example",
                api_key="synthetic",
                api_version="2024-10-21",
                http_client=client,
            )
        )

    openai = next(item for item in BUILT_IN_MODEL_PROVIDERS if item.type == "openai")
    gateway = replace(openai, build_provider=azure_provider)
    async with httpx2.AsyncClient() as client:
        native = await gateway.build(
            "gpt-4.1",
            configuration={},
            credential={"api_key": "synthetic"},
            model_api="openai.chat_completions",
            http_client=client,
            endpoint_policy=AllowEndpoints(),
            media_profile=MediaProfileOverride(supports_document_input=True),
        )
        async with native:
            assert "application/pdf" not in native.profile["supported_document_media_types"]


@pytest.mark.anyio
@pytest.mark.parametrize(
    "provider_type,model_api,name",
    [
        ("minimax", "openai.chat_completions", "MiniMax-M3.1-Flash"),
        ("typesafe", "typesafe.system_one", "jev-1.13"),
        ("google_ai_plan", "google.interactions", "gemini-4-neon"),
        ("aws_bedrock", "bedrock_mantle.responses", "openai.gpt-5.6-sol"),
        *(
            (provider, "openai.chat_completions", "provider/model")
            for provider in (
                "fireworks",
                "together",
                "cerebras",
                "sambanova",
                "vercel",
                "deepseek",
                "moonshot",
                "zhipu",
            )
        ),
    ],
)
async def test_static_and_runtime_transport_media_profiles_match(provider_type, model_api, name):
    definition = next(item for item in BUILT_IN_MODEL_PROVIDERS if item.type == provider_type)
    static_provider = definition.model_profile(name) if definition.model_profile else None
    static = MODEL_APIS[model_api].transport_media_profile({}, provider_profile=static_provider)
    configurations = {"aws_bedrock": {"region": "us-east-1"}}
    credentials = {
        "aws_bedrock": {"aws_access_key_id": "access", "aws_secret_access_key": "secret"},
        "google_ai_plan": None,
    }
    async with httpx2.AsyncClient() as client:
        model = await definition.build(
            name,
            configuration=configurations.get(provider_type, {}),
            credential=credentials.get(provider_type, {"api_key": "offline-test"}),
            credential_source=UnusedGoogleOAuthSource() if provider_type == "google_ai_plan" else None,
            model_api=model_api,
            http_client=client,
            endpoint_policy=AllowEndpoints(),
        )
        async with model:
            runtime = model.profile
            for mime in ("audio/wav", "audio/mpeg", "audio/aac"):
                assert explicitly_unsupported(static, "audio", mime) == explicitly_unsupported(runtime, "audio", mime)
            if provider_type in {"minimax", "typesafe", "google_ai_plan", "aws_bedrock"}:
                assert static["supports_audio_file_input"] is runtime["supports_audio_file_input"] is False
            if provider_type in {"typesafe", "google_ai_plan"}:
                assert static["supports_video_input"] is runtime["supports_video_input"] is False
