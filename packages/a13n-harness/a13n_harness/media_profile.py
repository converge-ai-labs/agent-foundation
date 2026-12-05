"""Native file-input profile overrides for models behind custom gateways."""

from __future__ import annotations

from typing import TYPE_CHECKING

from pydantic import BaseModel, ConfigDict, field_serializer

if TYPE_CHECKING:
    from pydantic_ai.profiles import ModelProfile


class MediaProfileOverride(BaseModel):
    """Explicit native file-input capabilities. Null fields inherit the provider's value."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    supports_image_input: bool | None = None
    supports_document_input: bool | None = None
    supports_audio_file_input: bool | None = None
    supports_video_input: bool | None = None
    supported_image_media_types: frozenset[str] | None = None
    supported_document_media_types: frozenset[str] | None = None
    supported_audio_media_types: frozenset[str] | None = None
    supported_video_media_types: frozenset[str] | None = None

    @field_serializer(
        "supported_image_media_types",
        "supported_document_media_types",
        "supported_audio_media_types",
        "supported_video_media_types",
        when_used="json-unless-none",
    )
    def _sorted_media_types(self, values: frozenset[str]) -> list[str]:
        return sorted(values)


def apply_media_profile(base: ModelProfile, override: MediaProfileOverride | None) -> ModelProfile:
    """Overlay explicit fields without modifying the provider's profile or widening adapter support."""
    if override is None:
        return base
    return {**base, **override.model_dump(exclude_none=True)}
