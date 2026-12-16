"""Native calling APIs; SDK modules load only when constructing or inspecting a Model."""

from __future__ import annotations

from dataclasses import dataclass
from importlib import import_module
from types import MappingProxyType
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from pydantic_ai.models import Model
    from pydantic_ai.profiles import ModelProfile, ModelProfileSpec
    from pydantic_ai.providers import Provider


@dataclass(frozen=True, slots=True)
class ModelApi:
    key: str
    display_name: str
    model_module: str
    model_name: str
    settings_module: str
    settings_name: str

    @property
    def settings_type(self) -> Any:
        return getattr(import_module(self.settings_module), self.settings_name)

    @property
    def _model_type(self) -> Any:
        return getattr(import_module(self.model_module), self.model_name)

    def transport_media_profile(
        self, profile: ModelProfile, *, provider_profile: ModelProfile | None = None
    ) -> ModelProfile:
        """Resolve native audio/video profile fields and adapter file limits without opening a provider."""
        from pydantic_ai.models import _narrowed_file_input

        resolved: ModelProfile = {}
        if provider_profile is not None:
            if "supported_audio_media_types" in provider_profile:
                resolved["supported_audio_media_types"] = provider_profile["supported_audio_media_types"]
            if "supports_audio_file_input" in provider_profile:
                resolved["supports_audio_file_input"] = provider_profile["supports_audio_file_input"]
            if "supports_video_input" in provider_profile:
                resolved["supports_video_input"] = provider_profile["supports_video_input"]
        if self.key in {"openai.responses", "bedrock_mantle.responses"}:
            resolved["supports_audio_file_input"] = bool(
                (provider_profile or {}).get("openai_responses_supports_audio_input", False)
            )
        resolved.update(profile)
        if self.key == "typesafe.system_one":
            # DecisionModel's runtime profile rejects these inputs even with overrides.
            resolved.update(supports_audio_file_input=False, supports_video_input=False)

        adapter: type[Model[Any]] = self._model_type
        if adapter._unsupported_file_inputs or adapter._supported_media_types:
            resolved.update(
                _narrowed_file_input(resolved, adapter._unsupported_file_inputs, adapter._supported_media_types)
            )
        return resolved

    def build(self, model_name: str, provider: Provider[Any], *, profile: ModelProfileSpec | None = None) -> Model[Any]:
        constructor = self._model_type
        if profile is None:
            return constructor(model_name, provider=provider)
        return constructor(model_name, provider=provider, profile=profile)


MODEL_APIS = MappingProxyType(
    {
        "openai.responses": ModelApi(
            "openai.responses",
            "OpenAI Responses",
            "a13n_harness.models.responses",
            "ResponsesModel",
            "pydantic_ai.models.openai",
            "OpenAIResponsesModelSettings",
        ),
        "openai.chat_completions": ModelApi(
            "openai.chat_completions",
            "OpenAI Chat Completions",
            "pydantic_ai.models.openai",
            "OpenAIChatModel",
            "pydantic_ai.models.openai",
            "OpenAIChatModelSettings",
        ),
        "anthropic.messages": ModelApi(
            "anthropic.messages",
            "Anthropic Messages",
            "pydantic_ai.models.anthropic",
            "AnthropicModel",
            "pydantic_ai.models.anthropic",
            "AnthropicModelSettings",
        ),
        "google.interactions": ModelApi(
            "google.interactions",
            "Google Interactions",
            "a13n_harness.models.google_ai_plan",
            "GoogleAIPlanModel",
            "a13n_harness.models.google_ai_plan",
            "GoogleAIPlanSettings",
        ),
        "google.generate_content": ModelApi(
            "google.generate_content",
            "Google Generate Content",
            "pydantic_ai.models.google",
            "GoogleModel",
            "pydantic_ai.models.google",
            "GoogleModelSettings",
        ),
        "bedrock.converse": ModelApi(
            "bedrock.converse",
            "Amazon Bedrock Converse",
            "pydantic_ai.models.bedrock",
            "BedrockConverseModel",
            "pydantic_ai.models.bedrock",
            "BedrockModelSettings",
        ),
        "bedrock_mantle.responses": ModelApi(
            "bedrock_mantle.responses",
            "Amazon Bedrock Mantle Responses",
            "pydantic_ai.models.bedrock_mantle",
            "BedrockMantleResponsesModel",
            "pydantic_ai.models.openai",
            "OpenAIResponsesModelSettings",
        ),
        "bedrock_mantle.chat_completions": ModelApi(
            "bedrock_mantle.chat_completions",
            "Amazon Bedrock Mantle Chat Completions",
            "pydantic_ai.models.bedrock_mantle",
            "BedrockMantleChatModel",
            "pydantic_ai.models.openai",
            "OpenAIChatModelSettings",
        ),
        "openrouter.chat_completions": ModelApi(
            "openrouter.chat_completions",
            "OpenRouter Chat Completions",
            "pydantic_ai.models.openrouter",
            "OpenRouterModel",
            "pydantic_ai.models.openrouter",
            "OpenRouterModelSettings",
        ),
        "typesafe.system_one": ModelApi(
            "typesafe.system_one",
            "TypeSafe System One",
            "pydantic_ai.models.typesafe",
            "TypeSafeModel",
            "pydantic_ai.models.typesafe",
            "TypeSafeModelSettings",
        ),
        "ollama.chat_completions": ModelApi(
            "ollama.chat_completions",
            "Ollama Chat Completions",
            "pydantic_ai.models.ollama",
            "OllamaModel",
            "pydantic_ai.models.openai",
            "OpenAIChatModelSettings",
        ),
    }
)
