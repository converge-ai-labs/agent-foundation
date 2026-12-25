"""API-key Model resources supported by the Live Computer executor."""

from __future__ import annotations

import os
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal, cast

from pydantic import Field, SecretStr
from pydantic_ai.profiles.openai import is_openai_live_model
from pydantic_ai.realtime import RealtimeModel, RealtimeModelSettings

from a13n_harness_ui.configuration.models import ApiKeyAuthentication, ComputerConfiguration, ModelResource, ResourceId
from a13n_harness_ui.errors import HarnessUiError
from a13n_harness_ui.model_accounts.api_keys import ApiKeyStore
from a13n_harness_ui.surfaces import SurfaceModel

type ComputerModelProvider = Literal["google", "openai"]
type ComputerQuickModelPresetId = Literal["gemini-4-live", "gpt-realtime", "gpt-realtime-2.1", "gpt-live-1"]
type ComputerCredentialSource = Literal["env", "existing_model", "none"]

GOOGLE_ROUTE_PREFIXES = frozenset({"google-gemini", "google", "google-gla"})
OPENAI_ROUTE_PREFIXES = frozenset({"openai", "openai-responses", "openai-chat"})
PROVIDER_ROUTE_PREFIXES: dict[ComputerModelProvider, frozenset[str]] = {
    "google": GOOGLE_ROUTE_PREFIXES,
    "openai": OPENAI_ROUTE_PREFIXES,
}
GOOGLE_KEY_VARS = ("GEMINI_API_KEY", "GOOGLE_API_KEY")
OPENAI_KEY_VARS = ("OPENAI_API_KEY",)
PROVIDER_KEY_VARS: dict[ComputerModelProvider, tuple[str, ...]] = {
    "google": GOOGLE_KEY_VARS,
    "openai": OPENAI_KEY_VARS,
}


@dataclass(frozen=True, slots=True)
class QuickModelSpec:
    id: ComputerQuickModelPresetId
    model_id_prefix: str
    name: str
    route: str
    provider: ComputerModelProvider
    default_base_url: str
    recommended: bool = False


QUICK_MODEL_SPECS: tuple[QuickModelSpec, ...] = (
    QuickModelSpec(
        id="gemini-4-live",
        model_id_prefix="model-gemini-4-live",
        name="Gemini 4 Live",
        route="google-gemini:gemini-4-live",
        provider="google",
        default_base_url="https://generativelanguage.googleapis.com",
        recommended=True,
    ),
    QuickModelSpec(
        id="gpt-realtime",
        model_id_prefix="model-gpt-realtime",
        name="GPT Realtime",
        route="openai:gpt-realtime",
        provider="openai",
        default_base_url="https://api.openai.com/v1",
    ),
    QuickModelSpec(
        id="gpt-realtime-2.1",
        model_id_prefix="model-gpt-realtime-2-1",
        name="GPT Realtime 2.1",
        route="openai:gpt-realtime-2.1",
        provider="openai",
        default_base_url="https://api.openai.com/v1",
    ),
    QuickModelSpec(
        id="gpt-live-1",
        model_id_prefix="model-gpt-live-1",
        name="GPT Live 1",
        route="openai:gpt-live-1",
        provider="openai",
        default_base_url="https://api.openai.com/v1",
    ),
)
QUICK_MODEL_SPECS_BY_ID: dict[ComputerQuickModelPresetId, QuickModelSpec] = {
    spec.id: spec for spec in QUICK_MODEL_SPECS
}


class ComputerModelChoice(SurfaceModel):
    id: ResourceId
    name: str
    route: str
    provider: ComputerModelProvider
    supports_live_screen: bool = True
    supports_thinking: bool = False
    supports_audio_output: bool = True


class ComputerQuickModelPreset(SurfaceModel):
    id: ComputerQuickModelPresetId
    name: str
    route: str
    provider: ComputerModelProvider
    default_base_url: str
    recommended: bool = False
    supports_live_screen: bool = True
    supports_thinking: bool = False
    supports_audio_output: bool = True
    existing_model_id: ResourceId | None = None
    credential_source: ComputerCredentialSource = "none"
    credential_hint: str | None = None
    reusable_base_url: str | None = None


class ComputerQuickModelRequest(SurfaceModel):
    preset: ComputerQuickModelPresetId = "gemini-4-live"
    api_key: SecretStr | None = Field(default=None, min_length=1, max_length=32768, repr=False)
    credential_ref: ResourceId | None = None
    base_url: str | None = Field(default=None, min_length=1, max_length=2048)


def provider_key_source(provider: ComputerModelProvider) -> str | None:
    return next((name for name in PROVIDER_KEY_VARS[provider] if os.environ.get(name)), None)


def google_key_source() -> str | None:
    return provider_key_source("google")


def _is_openai_live_name(name: str) -> bool:
    live_model, _, _ = name.partition("+")
    return bool(live_model) and is_openai_live_model(live_model)


def _normalize_route(route: str) -> tuple[ComputerModelProvider, str] | None:
    provider, _, model_id = route.partition(":")
    name = model_id.removeprefix("models/")
    if (
        provider in GOOGLE_ROUTE_PREFIXES
        and name.startswith(
            (
                "gemini-4-live",
                "gemini-3.8-live",
                "gemini-3.1-flash-live",
                "gemini-2.5-flash-native-audio",
                "gemini-robotics-er",
            )
        )
        and "-translate" not in name
    ):
        return "google", name
    if provider in OPENAI_ROUTE_PREFIXES and (name.startswith("gpt-realtime") or _is_openai_live_name(name)):
        return "openai", name
    return None


def is_computer_model(route: str) -> bool:
    return _normalize_route(route) is not None


def route_matches_preset(route: str, spec: QuickModelSpec) -> bool:
    return _normalize_route(route) == _normalize_route(spec.route)


def _model_capabilities(provider: ComputerModelProvider, name: str) -> tuple[bool, bool, bool]:
    """Return (supports_live_screen, supports_thinking, supports_audio_output)."""
    if provider == "google":
        try:
            from a13n_harness.providers.model.realtime import google_live_profile

            profile = google_live_profile(
                name, cast(RealtimeModelSettings, {"google_thinking_config": {"thinking_level": "LOW"}})
            )
        except ImportError:
            from pydantic_ai.profiles.google import google_realtime_model_profile

            profile = google_realtime_model_profile(name)
        live_screen = bool(profile.get("supports_image_input")) and not bool(
            profile.get("image_input_requires_response", False)
        )
        thinking = bool(profile.get("google_thinking_levels"))
        audio_output = bool(profile.get("supports_audio_output", True))
        return live_screen, thinking, audio_output
    if _is_openai_live_name(name):
        return False, True, True
    return False, False, True


def computer_model_choice(model: ModelResource) -> ComputerModelChoice | None:
    if not isinstance(model.authentication, ApiKeyAuthentication):
        return None
    normalized = _normalize_route(model.route)
    if normalized is None:
        return None
    provider, name = normalized
    supports_live_screen, supports_thinking, supports_audio_output = _model_capabilities(provider, name)
    return ComputerModelChoice(
        id=model.id,
        name=model.name,
        route=model.route,
        provider=provider,
        supports_live_screen=supports_live_screen,
        supports_thinking=supports_thinking,
        supports_audio_output=supports_audio_output,
    )


async def computer_api_key(authentication: ApiKeyAuthentication, api_keys: ApiKeyStore) -> str | None:
    if authentication.env is not None:
        return os.environ.get(authentication.env)
    if authentication.credential_ref is not None:
        return await api_keys.load(authentication.credential_ref)
    return None


async def provider_reusable_model(
    models: Iterable[ModelResource], provider: ComputerModelProvider, api_keys: ApiKeyStore
) -> ModelResource | None:
    prefixes = PROVIDER_ROUTE_PREFIXES[provider]
    for model in models:
        if (
            model.route.partition(":")[0] in prefixes
            and isinstance(model.authentication, ApiKeyAuthentication)
            and await computer_api_key(model.authentication, api_keys)
        ):
            return model
    return None


async def computer_presets(
    models: Iterable[ModelResource], api_keys: ApiKeyStore
) -> tuple[ComputerQuickModelPreset, ...]:
    model_list = tuple(models)
    existing_by_key: dict[tuple[ComputerModelProvider, str], ResourceId] = {}
    for model in model_list:
        if not isinstance(model.authentication, ApiKeyAuthentication):
            continue
        normalized = _normalize_route(model.route)
        if normalized is None or normalized in existing_by_key:
            continue
        if await computer_api_key(model.authentication, api_keys):
            existing_by_key[normalized] = model.id

    provider_credentials: dict[ComputerModelProvider, tuple[ComputerCredentialSource, str | None, str | None]] = {}
    for provider in ("google", "openai"):
        if env := provider_key_source(provider):
            provider_credentials[provider] = ("env", env, None)
        elif reusable := await provider_reusable_model(model_list, provider, api_keys):
            raw_url = reusable.model_configuration.get("base_url")
            reusable_url = raw_url if isinstance(raw_url, str) and raw_url.strip() else None
            provider_credentials[provider] = ("existing_model", reusable.name, reusable_url)
        else:
            provider_credentials[provider] = ("none", None, None)

    presets: list[ComputerQuickModelPreset] = []
    for spec in QUICK_MODEL_SPECS:
        normalized = _normalize_route(spec.route)
        assert normalized is not None
        supports_live_screen, supports_thinking, supports_audio_output = _model_capabilities(*normalized)
        credential_source, credential_hint, reusable_base_url = provider_credentials[spec.provider]
        presets.append(
            ComputerQuickModelPreset(
                id=spec.id,
                name=spec.name,
                route=spec.route,
                provider=spec.provider,
                default_base_url=spec.default_base_url,
                recommended=spec.recommended,
                supports_live_screen=supports_live_screen,
                supports_thinking=supports_thinking,
                supports_audio_output=supports_audio_output,
                existing_model_id=existing_by_key.get(normalized),
                credential_source=credential_source,
                credential_hint=credential_hint,
                reusable_base_url=reusable_base_url,
            )
        )
    return tuple(presets)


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

    if _is_openai_live_name(name):
        from pydantic_ai.realtime.openai_live import OpenAILiveModel, OpenAILiveModelSettings

        live_settings: OpenAILiveModelSettings = {
            "openai_live_idle_audio": True,
            "thinking": config.thinking,
        }
        if config.voice:
            live_settings["openai_voice"] = config.voice
        return OpenAILiveModel(name, provider=OpenAIProvider(api_key=key, base_url=base_url)), live_settings

    from pydantic_ai.realtime.openai import OpenAIRealtimeModel, OpenAIRealtimeModelSettings

    openai_settings: OpenAIRealtimeModelSettings = {"openai_voice": config.voice} if config.voice else {}
    return OpenAIRealtimeModel(name, provider=OpenAIProvider(api_key=key, base_url=base_url)), openai_settings
