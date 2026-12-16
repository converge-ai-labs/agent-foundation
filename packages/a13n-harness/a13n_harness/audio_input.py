"""Inline audio request limits."""

from pydantic import BaseModel, ConfigDict, Field

from a13n_harness.media_types import base64_encoded_bytes

AUDIO_OVERSIZE_GUIDANCE = (
    "If shell or media tools are available, you can inspect the duration and trim, split, "
    "or re-encode the audio into smaller segments before reading again."
)


class AudioInputPolicy(BaseModel):
    """Base64-after byte budget for one audio file and all inline audio in a request."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    max_audio_bytes: int = Field(
        default=10 * 1024 * 1024,
        gt=0,
        description="Maximum Base64-encoded bytes per audio file and in aggregate per model request.",
    )

    @property
    def max_raw_bytes(self) -> int:
        return (self.max_audio_bytes // 4) * 3


def encoded_audio_bytes(raw_bytes: int) -> int:
    return base64_encoded_bytes(raw_bytes)
