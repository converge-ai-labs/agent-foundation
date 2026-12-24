"""API-key native routes for embedding hosts, including SDK-only transports."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Any, cast

from anyio import move_on_after

from ...configuration import RunConfiguration
from ...errors import DefinitionError
from ...media_profile import MediaProfileOverride, apply_media_profile
from ...models.configuration import configured_model
from ...models.inference import ROUTE_ALIASES as ROUTE_ALIASES
from ...models.transport import DEFAULT_MODEL_HTTP_RETRY_CONFIG, create_model_http_client
from ..endpoint_policy import EndpointPolicy
from .builtins import BUILT_IN_MODEL_PROVIDERS
from .credentials import ApiKeyCredential

if TYPE_CHECKING:
    from pydantic_ai.models import Model
    from pydantic_ai.profiles import ModelProfileSpec
    from pydantic_ai.providers import Provider

    from ...models.transport import ModelHttpRetryConfig


def _zai_model(model_name: str, model: Model, profile: ModelProfileSpec | None) -> Model:
    from pydantic_ai.models.zai import ZaiModel

    assert model.provider is not None
    return ZaiModel(model_name, provider=model.provider, profile=profile)


@dataclass(frozen=True, slots=True)
class RouteSpec:
    """One native route: the Provider definition, its calling API and its own endpoint."""

    provider_type: str
    model_api: str
    default_base_url: str | None = None
    post_construct: Callable[[str, Model, ModelProfileSpec | None], Model] | None = None


# Native route names select a calling API, never a hosted account or Model identity.
ROUTES = {
    "openai-responses": RouteSpec("openai", "openai.responses"),
    "openai-chat": RouteSpec("openai", "openai.chat_completions"),
    "anthropic": RouteSpec("anthropic", "anthropic.messages"),
    "typesafe": RouteSpec("typesafe", "typesafe.system_one"),
    "google": RouteSpec("google_gemini", "google.generate_content"),
    "openrouter": RouteSpec("openrouter", "openrouter.chat_completions"),
    "fireworks": RouteSpec("fireworks", "openai.chat_completions"),
    "together": RouteSpec("together", "openai.chat_completions"),
    "cerebras": RouteSpec("cerebras", "openai.chat_completions"),
    "sambanova": RouteSpec("sambanova", "openai.chat_completions"),
    "cloudflare": RouteSpec("cloudflare_ai_gateway", "openai.chat_completions"),
    "vercel": RouteSpec("vercel", "openai.chat_completions"),
    "deepseek": RouteSpec("deepseek", "openai.chat_completions"),
    "zai": RouteSpec("zhipu", "openai.chat_completions", "https://api.z.ai/api/paas/v4", _zai_model),
    "moonshotai": RouteSpec("moonshot", "openai.chat_completions", "https://api.moonshot.ai/v1"),
    "grok": RouteSpec("xai", "openai.chat_completions", "https://api.x.ai/v1"),
}


async def build_api_key_model(
    route: str,
    credential: ApiKeyCredential,
    *,
    base_url: str | None = None,
    configuration: RunConfiguration | None = None,
    http_retry: ModelHttpRetryConfig | None = DEFAULT_MODEL_HTTP_RETRY_CONFIG,
    media_profile: MediaProfileOverride | None = None,
) -> Model:
    """Build a native route with explicit credentials and host-selected endpoint access.

    The returned native Model owns its HTTP client, built with the shared model
    transport timeouts and accepted Run hostname authorization. Pass
    ``http_retry=None`` to disable transport retries on declared routes.
    Service uses definitions with its own Host client instead.
    """
    configuration = configuration or RunConfiguration()
    provider_name, separator, model_name = route.partition(":")
    if not separator:
        raise ValueError("an API-key Model route must include a provider")
    provider_name = ROUTE_ALIASES.get(provider_name, provider_name)
    selected = ROUTES.get(provider_name)
    if selected is None:
        if media_profile is not None:
            raise DefinitionError(
                "Native Model inference does not accept a media profile.", code="media_profile_unsupported"
            )
        if configuration.allowed_hosts is not None:
            raise ValueError("This native Model route cannot enforce Run allowed hosts")
        inferred = await build_inferred_route(f"{provider_name}:{model_name}", credential, base_url=base_url)
        return configured_model(inferred, configuration)
    return await _build_declared_route(
        selected,
        model_name,
        credential,
        base_url or selected.default_base_url,
        configuration,
        http_retry,
        media_profile,
    )


async def _build_declared_route(
    route: RouteSpec,
    model_name: str,
    credential: ApiKeyCredential,
    base_url: str | None,
    configuration: RunConfiguration,
    http_retry: ModelHttpRetryConfig | None,
    media_profile: MediaProfileOverride | None,
) -> Model:
    definition = next(item for item in BUILT_IN_MODEL_PROVIDERS if item.type == route.provider_type)
    policy = EndpointPolicy(configuration=configuration)
    client_factory = partial(create_model_http_client, configuration=configuration, retry=http_retry)
    client = client_factory()
    try:
        model = await definition.build(
            model_name,
            configuration={"base_url": base_url} if base_url is not None else {},
            credential=credential,
            model_api=route.model_api,
            http_client=client,
            endpoint_policy=policy,
            media_profile=media_profile if route.post_construct is None else None,
        )
        # Native Provider context management also supports later re-entry.
        assert model.provider is not None
        model.provider._own_http_client = client
        model.provider._http_client_factory = client_factory
        if route.post_construct is not None:
            profile = apply_media_profile({}, media_profile) if media_profile is not None else None
            model = route.post_construct(model_name, model, profile)
        return configured_model(model, configuration)
    except BaseException:
        with move_on_after(5, shield=True):
            await client.aclose()
        raise


async def build_inferred_route(route: str, credential: ApiKeyCredential, *, base_url: str | None = None) -> Model:
    """Build a route Pydantic AI owns, whose provider class constructs its own transport."""

    from pydantic_ai.models import infer_model
    from pydantic_ai.providers import Provider, infer_provider_class

    provider_name = route.partition(":")[0]

    def provider_factory(requested: str) -> Provider[Any]:
        if requested != provider_name:
            raise ValueError("the native Model requested a different provider")
        constructor = cast(Callable[..., Provider[Any]], infer_provider_class(requested))
        options = {"api_key": credential.api_key.get_secret_value()}
        if base_url is not None:
            options["base_url"] = base_url
        return constructor(**options)

    return infer_model(route, provider_factory=provider_factory)
