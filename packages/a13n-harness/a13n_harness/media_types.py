"""Media type facts shared by Harness content paths and their Hosts."""

from typing import Literal

type NativeInputMediaKind = Literal["image", "video", "audio", "document"]


_AUDIO_MEDIA_TYPES_BY_EXTENSION = {
    ".wav": "audio/wav",
    ".mp3": "audio/mpeg",
    ".ogg": "audio/ogg",
    ".oga": "audio/ogg",
    ".flac": "audio/flac",
    ".aif": "audio/aiff",
    ".aiff": "audio/aiff",
    ".aac": "audio/aac",
    ".m4a": "audio/mp4",
    ".weba": "audio/webm",
}
NATIVE_AUDIO_MEDIA_TYPES = frozenset(_AUDIO_MEDIA_TYPES_BY_EXTENSION.values())
_AUDIO_MEDIA_ALIASES = {
    "audio/x-wav": "audio/wav",
    "audio/mp3": "audio/mpeg",
    "audio/m4a": "audio/mp4",
    "audio/x-aac": "audio/aac",
    "audio/x-m4a": "audio/mp4",
    "audio/x-aiff": "audio/aiff",
    "audio/x-flac": "audio/flac",
}


def audio_mime_for_extension(extension: str) -> str | None:
    """Infer an audio type from an unambiguous audio extension, independent of the OS MIME database."""
    return _AUDIO_MEDIA_TYPES_BY_EXTENSION.get(extension.casefold())


def normalize_audio_media_type(media_type: str) -> str:
    """Normalize MIME spelling and standard audio aliases."""
    canonical = media_type.partition(";")[0].strip().casefold()
    return _AUDIO_MEDIA_ALIASES.get(canonical, canonical) if canonical.startswith("audio/") else media_type


def base64_encoded_bytes(raw_bytes: int) -> int:
    """Calculate Base64 size without allocating an encoded copy."""
    return 4 * ((raw_bytes + 2) // 3)


# Text types outside `text/*`; the `+json` and `+xml` structured syntax suffixes are text too.
_TEXT_TYPES = frozenset(
    {"application/json", "application/xml", "application/yaml", "application/x-yaml", "application/javascript"}
)


def is_text_media_type(media_type: str) -> bool:
    """Whether content of `media_type` is text: `text/*`, JSON, XML, YAML, JavaScript and the `+json` and `+xml`
    suffixes. Parameters and case are ignored."""
    canonical = media_type.partition(";")[0].strip().casefold()
    return canonical.startswith("text/") or canonical in _TEXT_TYPES or canonical.endswith(("+json", "+xml"))


def text_charset(content_type: str) -> str:
    """The text encoding a `Content-Type` value declares, or UTF-8 when it declares none that decodes text."""
    for parameter in content_type.split(";")[1:]:
        key, separator, value = parameter.partition("=")
        if separator and key.strip().casefold() == "charset":
            charset = value.strip().strip('"')
            try:
                # Decoding nothing skips the lookup; unknown names and codecs that do not decode bytes to text raise.
                b"\x00".decode(charset, errors="replace")
            except (LookupError, UnicodeError):
                break
            return charset
    return "utf-8"


__all__ = [
    "NATIVE_AUDIO_MEDIA_TYPES",
    "audio_mime_for_extension",
    "is_text_media_type",
    "normalize_audio_media_type",
    "text_charset",
]
