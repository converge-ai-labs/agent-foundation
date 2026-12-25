"""Request-only audio and video compatibility and Base64 byte budgets."""

from __future__ import annotations

from copy import copy, deepcopy
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from pydantic_ai import AudioUrl, BinaryContent, VideoUrl
from pydantic_ai.messages import ModelMessage, ModelRequest, ToolReturnPart, UserPromptPart
from pydantic_ai.profiles import ModelProfile

from a13n_harness._video_urls import video_url_error
from a13n_harness.audio_input import AUDIO_OVERSIZE_GUIDANCE, AudioInputPolicy, encoded_audio_bytes
from a13n_harness.media_profile import explicitly_unsupported
from a13n_harness.media_types import normalize_audio_media_type
from a13n_harness.video_input import VideoInputPolicy, encoded_video_bytes

if TYPE_CHECKING:
    from a13n_harness.spec import HarnessModelCharacteristics


def project_video_urls(
    messages: list[ModelMessage],
    characteristics: HarnessModelCharacteristics | None,
    *,
    profile: ModelProfile | None = None,
    allow_file_understanding: bool = False,
) -> list[ModelMessage] | None:
    """Project video only, in encounter order."""
    return _project_media(
        messages, characteristics, profile=profile, allow_file_understanding=allow_file_understanding, audio=False
    )


def project_media_input(
    messages: list[ModelMessage],
    characteristics: HarnessModelCharacteristics | None,
    *,
    profile: ModelProfile | None = None,
    allow_file_understanding: bool = False,
) -> list[ModelMessage] | None:
    """Bound provider-bound media without modifying retained history or bytes."""
    return _project_media(
        messages, characteristics, profile=profile, allow_file_understanding=allow_file_understanding, audio=True
    )


def _project_media(
    messages: list[ModelMessage],
    characteristics: HarnessModelCharacteristics | None,
    *,
    profile: ModelProfile | None,
    allow_file_understanding: bool,
    audio: bool,
) -> list[ModelMessage] | None:
    from a13n_harness.spec import ModelCapability

    video_limit = (characteristics.video_input if characteristics else VideoInputPolicy()).max_video_bytes
    audio_limit = (characteristics.audio_input if characteristics else AudioInputPolicy()).max_audio_bytes
    capabilities = characteristics.capabilities if characteristics else frozenset()
    video_total = 0
    replacements: dict[tuple[int, int], list[Any]] = {}
    inline_audio: dict[int, list[tuple[list[Any], int, int]]] = {}
    audio_oversize = _notice(
        "audio",
        "audio_input_too_large",
        f"This audio exceeds the per-file or aggregate limit of {audio_limit:,} Base64 bytes per request. "
        f"{AUDIO_OVERSIZE_GUIDANCE}",
    )
    for message_index, message in enumerate(messages):
        if not isinstance(message, ModelRequest):
            continue
        for part_index, part in enumerate(message.parts):
            if not isinstance(part, UserPromptPart) and type(part) is not ToolReturnPart:
                continue
            content = part.content
            if not isinstance(content, (list, tuple, AudioUrl, BinaryContent, VideoUrl)):
                continue
            items: list[Any] = list(content) if isinstance(content, (list, tuple)) else [content]
            project = False
            for index, item in enumerate(items):
                if isinstance(item, VideoUrl):
                    if error := video_url_error(item, characteristics):
                        items[index] = _video_notice(error)
                        project = True
                elif isinstance(item, BinaryContent) and item.is_video:
                    rejected = profile is not None and explicitly_unsupported(profile, "video", item.media_type)
                    if rejected and allow_file_understanding:
                        continue
                    project = True
                    supported = ModelCapability.VIDEO_UNDERSTANDING in capabilities and not rejected
                    size = encoded_video_bytes(len(item.data))
                    if not supported and not allow_file_understanding:
                        items[index] = _video_notice("video_input_unsupported")
                    elif video_total + size > video_limit:
                        items[index] = _video_notice("video_input_too_large")
                    else:
                        video_total += size
                elif audio and isinstance(item, AudioUrl):
                    scheme = item.url.partition(":")[0].casefold()
                    guidance = (
                        "Use read_media_url to acquire this HTTP(S) audio."
                        if scheme in {"http", "https"}
                        else "Use a local audio file or a trusted UploadedFile."
                    )
                    items[index] = _notice("audio", "audio_url_requires_materialization", guidance)
                    project = True
                elif audio and isinstance(item, BinaryContent):
                    mime = normalize_audio_media_type(item.media_type)
                    if not mime.startswith("audio/"):
                        continue
                    project = True
                    if mime != item.media_type:
                        items[index] = replace(item, media_type=mime)
                    rejected = profile is not None and explicitly_unsupported(profile, "audio", mime)
                    if rejected and allow_file_understanding:
                        continue  # File Understanding owns this reader-bound source.
                    supported = ModelCapability.AUDIO_UNDERSTANDING in capabilities and not rejected
                    if not supported and not allow_file_understanding:
                        items[index] = _notice(
                            "audio", "audio_input_unsupported", "The selected model does not accept this inline audio."
                        )
                        continue
                    size = encoded_audio_bytes(len(item.data))
                    if size > audio_limit:
                        items[index] = audio_oversize
                    else:
                        inline_audio.setdefault(message_index, []).append((items, index, size))
            if project:
                replacements[message_index, part_index] = items

    if not replacements:
        return None
    # Budget only eligible inline audio, newest message first and in order within each message.
    remaining = audio_limit
    for group in reversed(inline_audio.values()):
        for items, index, size in group:
            if size > remaining:
                items[index] = audio_oversize
            else:
                remaining -= size
    return _detach_media_envelopes(messages, replacements)


def _notice(kind: str, error: str, reason: str) -> str:
    return f"<filtered-content type='{kind}' reason='{error}'>{reason}</filtered-content>"


def _video_notice(error: str) -> str:
    reason = (
        "Use read_media_url to acquire this direct URL within the video byte budget."
        if error == "video_url_requires_materialization"
        else "This video is invalid, unsupported, or exceeds the request's Base64 video byte budget."
    )
    return _notice("video", error, reason)


def _detach_media_envelopes(
    messages: list[ModelMessage], replacements: dict[tuple[int, int], list[Any]]
) -> list[ModelMessage]:
    # Recovery assigns request and response fields, but never mutates unrelated
    # tool JSON. Copy envelopes, sharing immutable file bytes and unrelated JSON.
    detached: list[ModelMessage] = []
    for message_index, message in enumerate(messages):
        if not isinstance(message, ModelRequest):
            detached.append(replace(message, parts=[copy(part) for part in message.parts]))
            continue
        parts = []
        for part_index, part in enumerate(message.parts):
            if not isinstance(part, UserPromptPart) and type(part) is not ToolReturnPart:
                parts.append(copy(part))
                continue
            content = part.content
            items = replacements.get((message_index, part_index))
            if (
                items is None
                and isinstance(content, (list, tuple))
                and any(isinstance(item, (BinaryContent, VideoUrl)) for item in content)
            ):
                items = list(content)
            if items is not None:
                copied = [deepcopy(item) if isinstance(item, (BinaryContent, VideoUrl)) else item for item in items]
                parts.append(
                    replace(
                        part,
                        content=(
                            tuple(copied)
                            if isinstance(content, tuple)
                            else copied
                            if isinstance(content, list)
                            else copied[0]
                        ),
                    )
                )
            elif type(part) is ToolReturnPart and isinstance(content, (BinaryContent, VideoUrl)):
                parts.append(replace(part, content=deepcopy(content)))
            else:
                parts.append(copy(part))
        detached.append(replace(message, parts=parts))
    return detached
