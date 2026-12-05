from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import Mock

import pytest
from a13n_harness import AgentContext
from a13n_harness.errors import ModelResolutionError
from a13n_harness.model_affinity import derive_model_affinity_id
from a13n_harness.providers.model.oauth import GrokCredentials
from a13n_harness_ui.composition.models import ResolvedModelRecipe
from a13n_harness_ui.configuration import CodexSubscriptionAuthentication, GrokSubscriptionAuthentication
from a13n_harness_ui.model_runtime import (
    CodexSubscriptionSource,
    GrokSubscriptionSource,
    HarnessUiModelResolver,
)
from pydantic_ai.models import ModelResolutionContext
from pydantic_ai.providers.openai_codex import OpenAICodexCredentials

pytestmark = pytest.mark.anyio

_NOW = datetime(2026, 9, 2, 10, 0, tzinfo=UTC)
_CONTEXT = ModelResolutionContext(agent=Mock(), deps=Mock(spec=AgentContext, thread_id="thread-current"))


class _CodexSource:
    async def load(self) -> OpenAICodexCredentials:
        raise AssertionError("resolver construction must not load credentials")

    async def save(self, credentials: OpenAICodexCredentials) -> None:
        del credentials
        raise AssertionError("resolver construction must not save credentials")


class _GrokSource:
    async def load(self) -> GrokCredentials:
        raise AssertionError("resolver construction must not load credentials")

    async def save(self, credentials: GrokCredentials) -> None:
        del credentials
        raise AssertionError("resolver construction must not save credentials")


def _recipe(authentication: CodexSubscriptionAuthentication | GrokSubscriptionAuthentication) -> ResolvedModelRecipe:
    provider = "openai-codex" if isinstance(authentication, CodexSubscriptionAuthentication) else "grok"
    return ResolvedModelRecipe(
        model_id="model-primary",
        route=f"{provider}:model-name",
        authentication=authentication,
    )


async def test_subscription_resolution_requires_compatible_host_wiring() -> None:
    recipe = _recipe(CodexSubscriptionAuthentication(kind="codex_subscription"))

    with pytest.raises(ModelResolutionError) as missing:
        await HarnessUiModelResolver({recipe.model_id: recipe})(_CONTEXT, recipe.model_id)
    assert missing.value.code == "model_account_integration_missing"

    resolver = HarnessUiModelResolver(
        {recipe.model_id: recipe},
        subscription_sources={"codex_subscription": GrokSubscriptionSource(source=_GrokSource())},
    )
    with pytest.raises(ModelResolutionError) as incompatible:
        await resolver(_CONTEXT, recipe.model_id)
    assert incompatible.value.code == "model_account_integration_invalid"


@pytest.mark.parametrize("fresh", [False, True])
async def test_codex_resolution_passes_current_thread_and_bound_source_without_loading_credentials(
    monkeypatch: pytest.MonkeyPatch, fresh: bool
) -> None:
    from a13n_harness_ui.model_accounts.codex import BoundCodexCredentialSource

    recipe = _recipe(CodexSubscriptionAuthentication(kind="codex_subscription"))
    source = _CodexSource()
    expected = object()
    build = Mock(return_value=expected)
    bind = Mock(wraps=BoundCodexCredentialSource)
    monkeypatch.setattr("a13n_harness_ui.model_accounts.codex_transport.SubscriptionCodexModel", build)
    monkeypatch.setattr("a13n_harness_ui.model_accounts.codex.BoundCodexCredentialSource", bind)
    resolver = HarnessUiModelResolver(
        {recipe.model_id: recipe},
        subscription_sources={"codex_subscription": CodexSubscriptionSource(source=source)},
    )

    resolved = await (resolver.fresh() if fresh else resolver)(_CONTEXT, recipe.model_id)

    assert resolved is expected
    bind.assert_called_once_with(source)
    bound = build.call_args.kwargs["credential_source"]
    assert isinstance(bound, BoundCodexCredentialSource)
    build.assert_called_once_with("model-name", credential_source=bound, thread_id="thread-current")


@pytest.mark.parametrize("header", [None, "x-session-id", "x-custom-affinity"])
async def test_api_recipe_affinity_uses_current_resolution_thread_and_immutable_recipe(header, monkeypatch):
    from a13n_harness.models.inference import RequestHeadersModel
    from a13n_harness_ui.configuration import ApiKeyAuthentication
    from a13n_harness_ui.model_runtime import model_recipe_id
    from pydantic_ai.models.test import TestModel

    recipe = ResolvedModelRecipe(
        model_id="primary",
        route="openai-chat:example-model",
        authentication=ApiKeyAuthentication(kind="api_key", env="TEST_KEY"),
        model_configuration={"session_affinity_header": header},
    )
    original_id = model_recipe_id(recipe)
    resolver = HarnessUiModelResolver({"primary": recipe})
    recipe.model_configuration["session_affinity_header"] = "x-later-edit"
    assert model_recipe_id(recipe) != original_id

    async def build(*args):
        return TestModel()

    monkeypatch.setattr(HarnessUiModelResolver, "_api_key_model", build)
    for thread_id in ("thread-root", "thread-child", "thread-fork", "thread-root"):
        context = ModelResolutionContext(agent=Mock(), deps=Mock(spec=AgentContext, thread_id=thread_id))
        model = await resolver.fresh()(context, "primary")
        if header:
            assert isinstance(model, RequestHeadersModel)
            assert model.common_headers == {header: derive_model_affinity_id(thread_id)}
        else:
            assert isinstance(model, TestModel)


@pytest.mark.parametrize("header", ["x-litellm-session-id", "X-Custom"])
def test_adapter_accepts_presets_and_custom_headers_but_rejects_static_values(header):
    from a13n_harness_ui.errors import CompositionError
    from a13n_harness_ui.model_adapters import PydanticAiModelAdapter

    adapter = PydanticAiModelAdapter()
    validated = adapter.validate(route="openai-chat:test", settings={}, model_cfg={"session_affinity_header": header})
    assert validated.model_cfg == {"session_affinity_header": header.lower()}
    with pytest.raises(CompositionError):
        adapter.validate(
            route="openai-chat:test",
            settings={"extra_headers": {header.upper(): "fixed"}},
            model_cfg=validated.model_cfg,
        )
    with pytest.raises(CompositionError):
        adapter.validate(route="xai:test", settings={}, model_cfg=validated.model_cfg)


@pytest.mark.parametrize("base_url", [None, "https://jev-gateway.example/custom", "http://localhost:8080"])
async def test_jev_is_resolved_as_a_normal_api_key_model(monkeypatch, base_url):
    from a13n_harness.providers.model import routes
    from a13n_harness_ui.configuration import ApiKeyAuthentication
    from a13n_harness_ui.model_adapters import PydanticAiModelAdapter
    from pydantic_ai.models.typesafe import TypeSafeModel

    async def validate(self, endpoint):
        return endpoint

    monkeypatch.setattr(routes.EndpointPolicy, "validate", validate)
    monkeypatch.setenv("TEST_TYPESAFE_KEY", "fixture")
    configuration = PydanticAiModelAdapter().validate(
        route="typesafe:jev-latest", settings={}, model_cfg={"base_url": base_url} if base_url else {}
    )
    recipe = ResolvedModelRecipe(
        model_id="model-jev",
        route="typesafe:jev-latest",
        authentication=ApiKeyAuthentication(kind="api_key", env="TEST_TYPESAFE_KEY"),
        model_configuration=configuration.model_cfg,
    )
    resolver = HarnessUiModelResolver({recipe.model_id: recipe})
    model = await resolver(_CONTEXT, recipe.model_id)
    assert isinstance(model, TypeSafeModel)
    async with model:
        assert model.model_name == "jev-latest"
        assert model.profile["supports_text_output"] is False
        assert model.provider is not None
        assert str(model.provider.base_url).rstrip("/") == (base_url or "https://api.typesafe.ai")
    # A subsequent Run reconstructs its own native client.
    fresh = await resolver.fresh()(_CONTEXT, recipe.model_id)
    async with fresh:
        assert fresh is not model and fresh.provider is not model.provider


@pytest.mark.parametrize("override", [True, False])
async def test_chatgpt_resolution_uses_native_provider_without_loading_credentials(monkeypatch, override) -> None:
    from a13n_harness import HarnessModelCharacteristics, MediaProfileOverride
    from a13n_harness_ui.configuration import ChatGPTSubscriptionAuthentication
    from a13n_harness_ui.model_runtime import ChatGPTSubscriptionSource

    recipe = ResolvedModelRecipe(
        model_id="model-chatgpt",
        route="openai-chatgpt:gpt-test",
        authentication=ChatGPTSubscriptionAuthentication(kind="chatgpt_subscription"),
        model_characteristics=HarnessModelCharacteristics(
            media_profile=MediaProfileOverride(supports_video_input=False)
        )
        if override
        else None,
    )
    source = Mock()
    provider = Mock()
    native = object()
    build_provider = Mock(return_value=provider)
    build_model = Mock(return_value=native)
    monkeypatch.setattr("pydantic_ai.providers.openai_chatgpt.OpenAIChatGPTProvider", build_provider)
    monkeypatch.setattr("pydantic_ai.models.openai.OpenAIResponsesModel", build_model)
    resolver = HarnessUiModelResolver(
        {recipe.model_id: recipe},
        subscription_sources={"chatgpt_subscription": ChatGPTSubscriptionSource(lambda: source)},
    )
    assert await resolver.resolve(recipe.model_id, thread_id="thread-test") is native
    build_provider.assert_called_once_with(credential_source=source)
    if override:
        (name,) = build_model.call_args.args
        assert name == "gpt-test" and build_model.call_args.kwargs["provider"] is provider
        assert build_model.call_args.kwargs["profile"] == {"supports_video_input": False}
    else:
        build_model.assert_called_once_with("gpt-test", provider=provider)
    assert provider.client.max_retries == 0
    source.load.assert_not_called()
    # Each Model owns its load/save baseline, including within the same Run.
    other = Mock()
    factory = Mock(side_effect=[source, other])
    resolver = HarnessUiModelResolver(
        {recipe.model_id: recipe},
        subscription_sources={"chatgpt_subscription": ChatGPTSubscriptionSource(factory)},
    )
    await resolver.resolve(recipe.model_id, thread_id="thread-test")
    await resolver.fresh().resolve(recipe.model_id, thread_id="thread-test")
    assert [call.kwargs["credential_source"] for call in build_provider.call_args_list[-2:]] == [source, other]


async def test_chatgpt_resolution_rejects_unenforceable_run_host_restrictions() -> None:
    from a13n_harness.configuration import RunConfiguration
    from a13n_harness_ui.configuration import ChatGPTSubscriptionAuthentication

    recipe = ResolvedModelRecipe(
        model_id="model-chatgpt",
        route="openai-chatgpt:gpt-test",
        authentication=ChatGPTSubscriptionAuthentication(kind="chatgpt_subscription"),
    )
    resolver = HarnessUiModelResolver(
        {recipe.model_id: recipe}, configuration=RunConfiguration(allowed_hosts={"api.openai.com"})
    )
    with pytest.raises(ModelResolutionError) as caught:
        await resolver.resolve(recipe.model_id, thread_id="thread-test")
    assert caught.value.code == "model_configuration_unsupported"


def test_review_uses_its_selected_recipe_even_with_the_same_gateway_response():
    from dataclasses import replace

    from a13n_harness.pricing import ModelCostInput, get_default_pricing_catalog
    from a13n_harness_ui.configuration import ApiKeyAuthentication
    from pydantic_ai.usage import RequestUsage

    primary = ResolvedModelRecipe(
        model_id="primary",
        route="anthropic:claude-opus-5.5",
        authentication=ApiKeyAuthentication(kind="api_key", env="TEST_KEY"),
    )
    review = _recipe(CodexSubscriptionAuthentication(kind="codex_subscription")).model_copy(
        update={"route": "openai-codex:gpt-5.6-luna", "model_id": "review"}
    )
    missing = review.model_copy(update={"route": "openai-codex:private-deployment"})
    catalog = get_default_pricing_catalog()
    pricing = HarnessUiModelResolver({"primary": primary, "review": review, "missing": missing}).pricing(catalog)
    value = ModelCostInput(
        model_name="gpt-5.6-luna",
        provider_name="openai",
        provider_url=None,
        request_started_at=_NOW,
        response_timestamp=_NOW,
        usage=RequestUsage(input_tokens=1000, output_tokens=100),
    )
    for selected, model, provider in [
        ("primary", "claude-opus-5.5", "anthropic"),
        ("review", "gpt-5.6-luna", "openai"),
    ]:
        expected = catalog.resolve(model, provider=provider).quote(value, source="catalog", revision=catalog.revision)
        assert pricing.quote(replace(value, selected_model_id=selected)).cost_usd == expected.cost_usd
    assert pricing.quote(replace(value, selected_model_id="missing")) is None


@pytest.mark.parametrize("previous_account", [None, "acct-codex-removed", "acct-codex-default"])
async def test_prediction_never_falls_back_to_another_subscription_account(previous_account):
    from unittest.mock import AsyncMock

    from a13n_harness_ui.model_runtime import ManagedSubscriptionSource

    account = Mock(provider="codex")
    accounts = Mock(get=AsyncMock(return_value=account))
    usage = Mock(tier=AsyncMock(return_value=None))
    source = ManagedSubscriptionSource(accounts, usage)
    recipe = _recipe(CodexSubscriptionAuthentication(kind="codex_subscription"))
    resolver = HarnessUiModelResolver({recipe.model_id: recipe}, subscription_sources={"codex_subscription": source})

    with pytest.raises(ModelResolutionError) as denied:
        await resolver.resolve(
            recipe.model_id, thread_id="thread-test", prediction=True, prediction_account=previous_account
        )
    assert denied.value.code == "subscription_group_unavailable"
    if previous_account == "acct-codex-default":
        accounts.get.assert_awaited_once_with(previous_account, available=True)
        usage.tier.assert_awaited_once_with(account, "model-name", allow_credits=False)
    else:
        accounts.get.assert_not_awaited()
        usage.tier.assert_not_awaited()
    accounts.store.assert_not_called()


@pytest.mark.parametrize("prediction", [True, False])
async def test_api_key_recipe_uses_native_media_profile(monkeypatch, prediction):
    from pydantic_ai.models.openai import OpenAIResponsesModel

    monkeypatch.setenv("FIXTURE_MODEL_KEY", "synthetic")
    recipe = ResolvedModelRecipe.model_validate(
        {
            "model_id": "model-primary",
            "route": "openai-responses:gpt-4o",
            "authentication": {"kind": "api_key", "env": "FIXTURE_MODEL_KEY"},
            "model_configuration": {"base_url": "http://127.0.0.1:9/v1"},
            "model_characteristics": {"media_profile": {"supported_image_media_types": []}},
        }
    )
    resolver = HarnessUiModelResolver({recipe.model_id: recipe})
    native = await resolver.resolve(recipe.model_id, thread_id="fixture", prediction=prediction)
    async with native:
        assert isinstance(native, OpenAIResponsesModel)
        assert native.profile["supported_image_media_types"] == frozenset()


async def test_unsupported_ui_subscription_reports_definition_error():
    from a13n_harness import HarnessModelCharacteristics, MediaProfileOverride
    from a13n_harness.errors import DefinitionError

    recipe = _recipe(CodexSubscriptionAuthentication(kind="codex_subscription")).model_copy(
        update={
            "model_characteristics": HarnessModelCharacteristics(media_profile=MediaProfileOverride()),
        }
    )
    with pytest.raises(DefinitionError) as info:
        await HarnessUiModelResolver({recipe.model_id: recipe}).resolve(recipe.model_id, thread_id="fixture")
    assert info.value.code == "media_profile_unsupported"
