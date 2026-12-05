"""Request-only video compatibility and Base64 byte-budget projection."""

from __future__ import annotations

from copy import copy, deepcopy
from dataclasses import replace
from typing import TYPE_CHECKING, Any, cast

from pydantic_ai import BinaryContent, VideoUrl
from pydantic_ai.messages import ModelMessage, ModelRequest, ToolReturnPart, UserPromptPart
from pydantic_ai.profiles import ModelProfile

from a13n_harness._video_urls import video_url_error
from a13n_harness.media_profile import explicitly_unsupported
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
    """Bound provider-bound videos without modifying retained history or bytes."""
    from a13n_harness.spec import ModelCapability

    limits = characteristics.video_input if characteristics else VideoInputPolicy()
    configured_support = (
        characteristics is not None and ModelCapability.VIDEO_UNDERSTANDING in characteristics.capabilities
    )
    projected = list(messages)
    detach = False
    total = 0
    for message_index, message in enumerate(messages):
        if not isinstance(message, ModelRequest):
            continue
        parts = list(message.parts)
        message_changed = False
        for index, part in enumerate(parts):
            if not isinstance(part, UserPromptPart) and type(part) is not ToolReturnPart:
                continue
            if isinstance(part.content, (list, tuple)):
                items = list(part.content)
            elif isinstance(part.content, (VideoUrl, BinaryContent)):
                items = [part.content]
            else:
                continue
            replacements: list[Any] = []
            part_changed = False
            for item in items:
                error = None
                if isinstance(item, VideoUrl):
                    error = video_url_error(item, characteristics)
                elif isinstance(item, BinaryContent) and item.media_type.startswith("video/"):
                    # Exact-error healing mutates its input. Detach even unchanged
                    # inline videos, while sharing their immutable bytes.
                    detach = True
                    size = encoded_video_bytes(len(item.data))
                    supported = configured_support and (
                        profile is None or not explicitly_unsupported(profile, "video", item.media_type)
                    )
                    if total + size > limits.max_video_bytes:
                        error = "video_input_too_large"
                    elif not supported and not allow_file_understanding:
                        error = "video_input_unsupported"
                    else:
                        total += size
                if error is None:
                    replacements.append(item)
                else:
                    reason = (
                        "Use read_media_url to acquire this direct URL within the video byte budget."
                        if error == "video_url_requires_materialization"
                        else "This video is invalid, unsupported, or exceeds the request's Base64 video byte budget."
                    )
                    replacements.append(f"<filtered-content type='video' reason='{error}'>{reason}</filtered-content>")
                    detach = part_changed = True
            if part_changed:
                content = (
                    tuple(replacements)
                    if isinstance(part.content, tuple)
                    else replacements
                    if isinstance(part.content, list)
                    else replacements[0]
                )
                parts[index] = replace(part, content=content)
                message_changed = True
        if message_changed:
            projected[message_index] = replace(message, parts=parts)
    return _detach_media_envelopes(projected) if detach else None


def _detach_media_envelopes(messages: list[ModelMessage]) -> list[ModelMessage]:
    # Recovery assigns request and response fields, but never mutates unrelated
    # tool JSON. Copy envelopes, not the entire recursively structured history.
    detached = [replace(message, parts=[copy(part) for part in message.parts]) for message in messages]
    for message in detached:
        if not isinstance(message, ModelRequest):
            continue
        for part in message.parts:
            if not isinstance(part, UserPromptPart) and type(part) is not ToolReturnPart:
                continue
            content = part.content
            if isinstance(part, ToolReturnPart) and isinstance(content, (BinaryContent, VideoUrl)):
                part.content = deepcopy(content)
            elif isinstance(content, (list, tuple)) and any(
                isinstance(item, (BinaryContent, VideoUrl)) for item in content
            ):
                items = [deepcopy(item) if isinstance(item, (BinaryContent, VideoUrl)) else item for item in content]
                media_part = cast(UserPromptPart | ToolReturnPart, part)
                media_part.content = tuple(items) if isinstance(content, tuple) else items
    return detached
