"""Shared native Provider construction for OpenAI-compatible vendors."""

from __future__ import annotations

from collections.abc import Callable
from importlib import import_module
from typing import TYPE_CHECKING, cast

import httpx2

from .credentials import ApiKeyCredential
from .definition import (
    ConnectionProbeRequest,
    ModelProviderDefinition,
    bearer_models_request,
    require_credential,
    require_endpoint,
)
from .types import ModelConnection, ProviderConfiguration


class ClientEndpointProvider:
    _client: AsyncOpenAI
    """Keep native vendor behavior while reporting the injected client's real endpoint."""

    @property
    def base_url(self) -> str:
        return str(self._client.base_url)


def build[NativeOpenAIProvider: Provider[AsyncOpenAI]](
    provider: ModelConnection,
    http_client: httpx2.AsyncClient,
    _model_api: str,
    provider_factory: Callable[..., NativeOpenAIProvider],
) -> NativeOpenAIProvider:
    from openai import AsyncOpenAI

    client = AsyncOpenAI(
        max_retries=0,
        api_key=require_credential(provider),
        base_url=require_endpoint(provider),
        http_client=http_client,
        default_headers=provider.extra_headers,
    )
    return provider_factory(openai_client=client)


def compatible_definition(
    *,
    provider_type: str,
    catalog_providers: tuple[str, ...],
    display_name: str,
    setup_url: str,
    endpoint: str,
    native_provider: str,
    connection_probe: Callable[[ModelConnection[ProviderConfiguration, ApiKeyCredential]], ConnectionProbeRequest]
    | None = bearer_models_request,
) -> ModelProviderDefinition[ProviderConfiguration, ApiKeyCredential]:
    def _vendor() -> type[Provider[AsyncOpenAI]]:
        module, name = native_provider.rsplit(".", 1)
        return cast("type[Provider[AsyncOpenAI]]", getattr(import_module(f"pydantic_ai.providers.{module}"), name))

    def _model_profile(model_name: str) -> ModelProfile | None:
        return _vendor().model_profile(model_name)

    def _build_provider(
        provider: ModelConnection[ProviderConfiguration, ApiKeyCredential],
        http_client: httpx2.AsyncClient,
        model_api: str,
    ) -> Provider[AsyncOpenAI]:
        vendor = _vendor()

        class CompatibleProvider(ClientEndpointProvider, vendor):
            pass

        return build(provider, http_client, model_api, CompatibleProvider)

    return ModelProviderDefinition(
        type=provider_type,
        catalog_providers=catalog_providers,
        setup_url=setup_url,
        display_name=display_name,
        configuration_model=ProviderConfiguration,
        credential_model=ApiKeyCredential,
        supported_model_apis=("openai.chat_completions",),
        build_provider=_build_provider,
        endpoint=endpoint,
        connection_probe=connection_probe,
        model_profile=_model_profile,
    )


if TYPE_CHECKING:
    from openai import AsyncOpenAI
    from pydantic_ai.profiles import ModelProfile
    from pydantic_ai.providers import Provider
