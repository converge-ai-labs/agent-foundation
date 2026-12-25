"""Model-driven policy for realtime context input."""

from __future__ import annotations

import sys
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, cast

from pydantic_ai.exceptions import UserError
from pydantic_ai.messages import (
    BinaryContent,
    CachePoint,
    FilePart,
    ImageUrl,
    ModelMessage,
    ModelRequest,
    ModelRequestPart,
    SpeechPart,
    TextPart,
    ToolReturnPart,
    UserPromptPart,
    is_multi_modal_content,
)
from pydantic_ai.realtime import RealtimeError, ReconnectPolicy
from pydantic_ai.realtime._utils import seed_pcm_audio

if TYPE_CHECKING:
    from google.genai import types as genai_types
    from pydantic_ai.realtime import RealtimeModel, RealtimeModelSettings, RealtimeSession
    from pydantic_ai.realtime.google import GoogleRealtimeModelProfile, GoogleRealtimeModelSettings
    from pydantic_ai.realtime.openai import OpenAIRealtimeModelSettings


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


def prepare_live_settings(model: RealtimeModel, settings: RealtimeModelSettings) -> RealtimeModelSettings:
    """Apply provider defaults to the merged settings without loading unrelated SDKs."""
    result = settings.copy()
    if "pydantic_ai.realtime.google" in sys.modules:
        from pydantic_ai.realtime.google import GoogleRealtimeModel

        if isinstance(model, GoogleRealtimeModel):
            google = cast("GoogleRealtimeModelSettings", result)
            google.setdefault("google_context_compression", {})
            if google.get("google_enable_session_resumption") is not False:
                google.setdefault("reconnect", ReconnectPolicy())
            return google
    if "pydantic_ai.realtime.openai" in sys.modules:
        from pydantic_ai.realtime.openai import OpenAIRealtimeModel

        if isinstance(model, OpenAIRealtimeModel):
            openai = cast("OpenAIRealtimeModelSettings", result)
            openai.setdefault("openai_truncation", {"type": "retention_ratio", "retention_ratio": 0.8})
            openai.setdefault("reconnect", ReconnectPolicy())
            return openai
    if "pydantic_ai.realtime.openai_live" in sys.modules:
        from pydantic_ai.realtime.openai_live import OpenAILiveModel

        if isinstance(model, OpenAILiveModel):
            result.setdefault("reconnect", ReconnectPolicy())
    if "pydantic_ai.realtime.xai" in sys.modules:
        from pydantic_ai.realtime.xai import XaiRealtimeModel

        if isinstance(model, XaiRealtimeModel):
            result.setdefault("reconnect", ReconnectPolicy())
    return result


def prepare_live_desktop_settings(
    model: RealtimeModel,
    settings: RealtimeModelSettings | None = None,
) -> RealtimeModelSettings:
    """Keep optional tools non-blocking and include Google video in typed turns."""
    result: RealtimeModelSettings = {**(settings or {})}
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


def reconnecting_send(session: RealtimeSession, error: BaseException) -> bool:
    # Match RealtimeSession.send_audio in Pydantic AI 2.82. There is no public reconnect-in-progress flag.
    connection = session._connection
    return (
        isinstance(error, RealtimeError)
        and isinstance(error.__cause__, connection.transport_errors)
        and connection._can_reconnect
        and not (session._pump_finished or session._receive_ending)
    )


def prepare_live_history(model: RealtimeModel, messages: Sequence[ModelMessage]) -> list[ModelMessage]:
    """Project only the provider seed. Keep roles, tool pairs and transcripts in their original order."""
    images = model.profile.get("supports_seeding_images", False)
    audio = model.profile.get("supports_seeding_audio", False)

    def unsupported(item: object) -> bool:
        return is_multi_modal_content(item) and not (
            images and (isinstance(item, ImageUrl) or (isinstance(item, BinaryContent) and item.is_image))
        )

    def request_part(part: ModelRequestPart) -> ModelRequestPart:
        if isinstance(part, UserPromptPart) and not isinstance(part.content, str):
            return replace(
                part,
                content=[
                    "[Media omitted]" if unsupported(item) else item
                    for item in part.content
                    if not isinstance(item, CachePoint)
                ],
            )
        if isinstance(part, ToolReturnPart) and any(unsupported(item) for item in part.files):
            return replace(
                part, content=["[Media omitted]" if unsupported(item) else item for item in part.content_items()]
            )
        if isinstance(part, SpeechPart):
            if not part.transcript and audio and part.audio is not None:
                # Even audio-capable targets reject retained speech recorded at another input rate.
                try:
                    seed_pcm_audio(
                        audio=part.audio, provider_name=model.system, sample_rate=model.audio_input_sample_rate
                    )
                except UserError:
                    pass
                else:
                    return part
            return replace(part, audio=None, transcript=part.transcript or "[User audio omitted]")
        return part

    result: list[ModelMessage] = []
    for message in messages:
        if isinstance(message, ModelRequest):
            result.append(replace(message, parts=[request_part(part) for part in message.parts]))
        else:
            parts = []
            for part in message.parts:
                if isinstance(part, FilePart):
                    parts.append(TextPart("[Assistant file omitted]"))
                elif isinstance(part, SpeechPart):
                    parts.append(replace(part, audio=None, transcript=part.transcript or "[Assistant audio omitted]"))
                else:
                    parts.append(part)
            result.append(replace(message, parts=parts))
    return result
