"""Model-driven policy for realtime context input."""

from __future__ import annotations

import sys
from collections.abc import Iterator
from dataclasses import dataclass
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from google.genai import types as genai_types
    from pydantic_ai.realtime import RealtimeModel, RealtimeModelSettings
    from pydantic_ai.realtime.google import GoogleRealtimeModelProfile, GoogleRealtimeModelSettings


def context_chunks(model: RealtimeModel, text: str) -> Iterator[str]:
    # An instance's adapter is already loaded. Don't import an unrelated SDK to check its type.
    if "pydantic_ai.realtime.openai_live" in sys.modules:
        from pydantic_ai.realtime.openai_live import OpenAILiveModel

        if isinstance(model, OpenAILiveModel):
            # Each GPT-Live thinking append accepts 500 tokens. UTF-8 bytes bound its tokenizer conservatively.
            data = text.encode()
            while data:
                chunk = data[:500].decode(errors="ignore")
                yield chunk
                data = data[len(chunk.encode()) :]
            return
    yield text


@dataclass(frozen=True, slots=True)
class LiveDesktopMediaPolicy:
    enabled: bool
    min_interval_ms: int = 1000
    max_dimension: int = 1280
    diff_skip: bool = True


def live_desktop_media_policy(model: RealtimeModel) -> LiveDesktopMediaPolicy:
    # OpenAI Realtime supports individual context images. Live Desktop does not continuously feed that adapter.
    if "pydantic_ai.realtime.openai" in sys.modules:
        from pydantic_ai.realtime.openai import OpenAIRealtimeModel

        if isinstance(model, OpenAIRealtimeModel):
            return LiveDesktopMediaPolicy(enabled=False)
    profile = model.profile
    return LiveDesktopMediaPolicy(
        enabled=bool(profile.get("supports_image_input")) and not profile.get("image_input_requires_response", False),
    )


def google_live_profile(
    model_name: str,
    settings: RealtimeModelSettings | None = None,
) -> GoogleRealtimeModelProfile:
    """Resolve the Google profile for the selected Gemini Live thinking mode."""
    from pydantic_ai.profiles.google import google_realtime_model_profile

    profile = cast("GoogleRealtimeModelProfile", google_realtime_model_profile(model_name))
    name = model_name.rsplit("/", 1)[-1]
    thinking = cast("GoogleRealtimeModelSettings", settings or {}).get("google_thinking_config", {})
    level = thinking.get("thinking_level")
    if (
        name.startswith("gemini-4-live")
        and not name.startswith("gemini-4-live-translate")
        and (level is not None and level.upper() in {"LOW", "MEDIUM", "HIGH"})
    ):
        profile.update(
            google_thinking_levels=frozenset(("MINIMAL", "LOW", "MEDIUM", "HIGH")),
            async_tool_call_mode="always",
            google_supports_async_tool_call_scheduling=False,
        )
    return profile


def prepare_live_desktop_settings(
    model: RealtimeModel,
    settings: RealtimeModelSettings | None = None,
) -> RealtimeModelSettings:
    """Keep optional tools non-blocking and include Google video in typed turns."""
    result: RealtimeModelSettings = {**(model.settings or {}), **(settings or {})}
    if model.profile.get("async_tool_call_mode") == "optional":
        result["async_tool_calls"] = True
    if "pydantic_ai.realtime.google" in sys.modules:
        from pydantic_ai.realtime.google import GoogleRealtimeModel

        if isinstance(model, GoogleRealtimeModel):
            google = cast("GoogleRealtimeModelSettings", result)
            google.setdefault("google_turn_coverage", "all_video")
            if config := google.get("google_thinking_config"):
                # Google's wire enum uses uppercase levels even when a Host setting does not.
                if (level := config.get("thinking_level")) is not None:
                    google["google_thinking_config"] = {
                        **config,
                        "thinking_level": cast("genai_types.ThinkingLevel", level.upper()),
                    }
    return result
