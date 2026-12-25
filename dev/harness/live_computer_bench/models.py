"""Pinned Pydantic AI realtime adapters plus field-presence-aware usage accounting."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any, Literal

from a13n_harness.providers.model.realtime import google_live_profile, prepare_live_desktop_settings
from google.genai.types import LiveServerMessage, ThinkingLevel
from openai.types.realtime import RealtimeResponseUsage
from pydantic_ai.messages import ModelMessage
from pydantic_ai.models import ModelRequestParameters
from pydantic_ai.providers.google import GoogleProvider
from pydantic_ai.providers.openai import OpenAIProvider
from pydantic_ai.realtime import RealtimeModel, RealtimeModelSettings
from pydantic_ai.realtime.google import GoogleRealtimeConnection, GoogleRealtimeModel, GoogleRealtimeModelSettings
from pydantic_ai.realtime.openai import OpenAIRealtimeConnection, OpenAIRealtimeModel, OpenAIRealtimeModelSettings
from pydantic_ai.usage import RequestUsage

MODELS = ("gemini-3.8-live", "gemini-4-live", "gpt-realtime", "gpt-realtime-2.1")
DEFAULT_MODELS = ("gpt-realtime-2.1", "gemini-3.8-live", "gemini-4-live")
Thinking = Literal["minimal", "low", "medium", "high"]
TOKEN_KEYS = ("input_tokens", "cached_tokens", "output_tokens")


@dataclass
class ObservedUsage:
    samples: list[tuple[int | None, int | None, int | None]] = field(default_factory=list)

    def add(self, inputs: Any, cached: Any, outputs: Any) -> None:
        def integer(value: Any) -> int | None:
            return value if type(value) is int else None

        self.samples.append((integer(inputs), integer(cached), integer(outputs)))

    def totals(self) -> dict[str, int | None]:
        totals: dict[str, int | None] = {}
        for index, key in enumerate(TOKEN_KEYS):
            known = [value for sample in self.samples if (value := sample[index]) is not None]
            totals[key] = sum(known) if known else None
        return totals


class MeteredGoogle(GoogleRealtimeModel):
    meter: ObservedUsage

    @asynccontextmanager
    async def connect(
        self,
        *,
        messages: Sequence[ModelMessage],
        model_settings: RealtimeModelSettings | None,
        model_request_parameters: ModelRequestParameters,
    ) -> AsyncIterator[GoogleRealtimeConnection]:
        async with super().connect(
            messages=messages, model_settings=model_settings, model_request_parameters=model_request_parameters
        ) as connection:
            mapper = connection._map_message

            def observe(message: LiveServerMessage):
                if (usage := message.usage_metadata) is not None:
                    self.meter.add(
                        usage.prompt_token_count, usage.cached_content_token_count, usage.response_token_count
                    )
                return mapper(message)

            # Inspect the native object before the adapter converts omissions to 0.
            connection._map_message = observe
            yield connection


class MeteredOpenAI(OpenAIRealtimeModel):
    meter: ObservedUsage

    def _connection_class(self, model_settings: OpenAIRealtimeModelSettings) -> type[OpenAIRealtimeConnection]:
        meter = self.meter
        base = super()._connection_class(model_settings)

        class MeteredConnection(base):
            def _map_response_usage(self, usage: RealtimeResponseUsage | None) -> RequestUsage | None:
                if usage is not None:
                    details = usage.input_token_details
                    meter.add(
                        usage.input_tokens, None if details is None else details.cached_tokens, usage.output_tokens
                    )
                return super()._map_response_usage(usage)

        return MeteredConnection


def key_env(model: str) -> str:
    return "GEMINI_API_KEY" if model.startswith("gemini-") else "OPENAI_API_KEY"


def model_adapter(
    name: str, thinking: Thinking | None, *, offline: bool = False
) -> tuple[RealtimeModel, ObservedUsage]:
    key = "offline-placeholder" if offline else os.environ[key_env(name)]
    meter = ObservedUsage()
    if name.startswith("gemini-"):
        settings: GoogleRealtimeModelSettings = {"output_modality": "audio"}
        if name == "gemini-4-live" and thinking is not None:
            settings["google_thinking_config"] = {"thinking_level": ThinkingLevel[thinking.upper()]}
        model = MeteredGoogle(
            name,
            provider=GoogleProvider(api_key=key, base_url=os.getenv("GEMINI_BASE_URL", "").strip() or None),
            profile=google_live_profile(name, settings),
            settings=settings,
        )
        model.settings = prepare_live_desktop_settings(model, settings)
        model.meter = meter
        return model, meter
    # The OpenAI SDK consults the environment again if given None, including an empty override.
    base_url = os.getenv("OPENAI_BASE_URL", "").strip() or "https://api.openai.com/v1"
    model_openai = MeteredOpenAI(
        name,
        provider=OpenAIProvider(api_key=key, base_url=base_url),
        settings={"turn_detection": False, "output_modality": "text"},
    )
    model_openai.meter = meter
    return model_openai, meter
