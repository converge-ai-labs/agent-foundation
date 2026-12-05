"""Native file-input profile overrides for models behind custom gateways."""

from __future__ import annotations

from typing import TYPE_CHECKING

from pydantic import BaseModel, ConfigDict, field_serializer

from a13n_harness.image_formats import SUPPORTED_RASTER_IMAGE_MEDIA_TYPES
from a13n_harness.media_types import NativeInputMediaKind

if TYPE_CHECKING:
    from pydantic_ai.models import Model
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


def model_profile(model: Model) -> ModelProfile | None:
    """Legacy fallback wrappers may have no profile of their own."""
    try:
        return model.profile
    except NotImplementedError:
        return None


def explicitly_unsupported(profile: ModelProfile, kind: NativeInputMediaKind, media_type: str) -> bool:
    match kind:
        case "image":
            flag, types = profile.get("supports_image_input"), profile.get("supported_image_media_types")
        case "video":
            flag, types = profile.get("supports_video_input"), profile.get("supported_video_media_types")
        case "audio":
            flag, types = profile.get("supports_audio_file_input"), profile.get("supported_audio_media_types")
        case "document":
            flag, types = profile.get("supports_document_input"), profile.get("supported_document_media_types")
    return flag is False or (types is not None and media_type not in types)


def reader_supports_media(
    profile: ModelProfile, kind: NativeInputMediaKind, media_type: str, *, prepares_images: bool
) -> bool:
    """Whether a reader can accept the source directly or after raster preparation."""
    if not explicitly_unsupported(profile, kind, media_type):
        return True
    if (
        kind == "image"
        and prepares_images
        and profile.get("supports_image_input") is not False
        and media_type in SUPPORTED_RASTER_IMAGE_MEDIA_TYPES
    ):
        types = profile.get("supported_image_media_types")
        return types is None or not types.isdisjoint({"image/jpeg", "image/png"})
    return False


def apply_media_profile(base: ModelProfile, override: MediaProfileOverride | None) -> ModelProfile:
    """Overlay explicit fields without modifying the provider's profile or widening adapter support."""
    if override is None:
        return base
    return {**base, **override.model_dump(exclude_none=True)}
