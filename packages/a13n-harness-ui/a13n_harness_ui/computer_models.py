"""API-key Model resources supported by the Live Computer executor."""

from __future__ import annotations

import os
from typing import Literal, cast

from pydantic import Field, SecretStr
from pydantic_ai.realtime import RealtimeModel, RealtimeModelSettings

from a13n_harness_ui.configuration.models import ApiKeyAuthentication, ComputerConfiguration, ModelResource, ResourceId
from a13n_harness_ui.errors import HarnessUiError
from a13n_harness_ui.model_accounts.api_keys import ApiKeyStore
from a13n_harness_ui.surfaces import SurfaceModel

QUICK_MODEL_ROUTE = "google-gemini:gemini-4-live"
QUICK_MODEL_NAME = "Gemini Live (gemini-4-live)"
GOOGLE_KEY_VARS = ("GEMINI_API_KEY", "GOOGLE_API_KEY")


class ComputerModelChoice(SurfaceModel):
    id: ResourceId
    name: str
    route: str
    provider: Literal["google", "openai"]


class ComputerQuickModelRequest(SurfaceModel):
    api_key: SecretStr | None = Field(default=None, min_length=1, max_length=32768, repr=False)
    credential_ref: ResourceId | None = None


def google_key_source() -> str | None:
    return next((name for name in GOOGLE_KEY_VARS if os.environ.get(name)), None)


def computer_model_choice(model: ModelResource) -> ComputerModelChoice | None:
    if not isinstance(model.authentication, ApiKeyAuthentication):
        return None
    provider, _, model_id = model.route.partition(":")
    name = model_id.removeprefix("models/")
    if (
        provider in {"google-gemini", "google", "google-gla"}
        and name.startswith(("gemini-4-live", "gemini-3.8-live", "gemini-2.5-flash-native-audio", "gemini-robotics-er"))
        and "-translate" not in name
    ):
        selected = "google"
    elif provider in {"openai", "openai-responses", "openai-chat"} and name.startswith("gpt-realtime"):
        selected = "openai"
    else:
        return None
    return ComputerModelChoice(id=model.id, name=model.name, route=model.route, provider=selected)


async def computer_api_key(authentication: ApiKeyAuthentication, api_keys: ApiKeyStore) -> str | None:
    if authentication.env is not None:
        return os.environ.get(authentication.env)
    if authentication.credential_ref is not None:
        return await api_keys.load(authentication.credential_ref)
    return None


async def realtime_model(
    model: ModelResource | None, config: ComputerConfiguration, api_keys: ApiKeyStore
) -> tuple[RealtimeModel, RealtimeModelSettings]:
    choice = computer_model_choice(model) if model is not None else None
    if model is None or choice is None or not isinstance(model.authentication, ApiKeyAuthentication):
        raise HarnessUiError("Select an API-key realtime Model in Computer settings.", code="computer_model_required")
    key = await computer_api_key(model.authentication, api_keys)
    if not key:
        raise HarnessUiError("The selected Model credential is unavailable.", code="model_credential_missing")
    name = model.route.split(":", 1)[1]
    base_url = model.model_configuration.get("base_url")
    if base_url is not None and not isinstance(base_url, str):
        raise HarnessUiError("Invalid Model base URL.", code="model_reconstruction_failed")
    if choice.provider == "google":
        from a13n_harness.providers.model.realtime import google_live_profile
        from pydantic_ai.providers.google import GoogleProvider
        from pydantic_ai.realtime.google import GoogleRealtimeModel

        level = config.thinking.upper()
        thinking = cast(RealtimeModelSettings, {"google_thinking_config": {"thinking_level": level}})
        profile = google_live_profile(name, thinking)
        settings = thinking if level in profile.get("google_thinking_levels", ()) else {}
        if config.voice and profile.get("supports_audio_output", True):
            settings = cast(RealtimeModelSettings, {**settings, "google_voice": config.voice})
        return GoogleRealtimeModel(
            name, provider=GoogleProvider(api_key=key, base_url=base_url), profile=profile
        ), settings
    from pydantic_ai.providers.openai import OpenAIProvider
    from pydantic_ai.realtime.openai import OpenAIRealtimeModel, OpenAIRealtimeModelSettings

    openai_settings: OpenAIRealtimeModelSettings = {"openai_voice": config.voice} if config.voice else {}
    return OpenAIRealtimeModel(name, provider=OpenAIProvider(api_key=key, base_url=base_url)), openai_settings
