import pytest
from a13n_harness.media_types import (
    audio_mime_for_extension,
    is_text_media_type,
    normalize_audio_media_type,
    text_charset,
)


def test_text_media_types_are_text_json_xml_yaml_and_javascript() -> None:
    texts = (
        "text/csv",
        "Application/JSON; charset=utf-8",
        "application/ld+json",
        "image/svg+xml",
        "application/yaml",
        "application/javascript",
    )
    assert all(is_text_media_type(media_type) for media_type in texts)
    assert not any(is_text_media_type(media_type) for media_type in ("application/zip", "application/pdf", "image/png"))


def test_text_charset_is_the_declared_text_encoding_or_utf_8() -> None:
    assert text_charset('text/plain; Charset="GBK"') == "GBK"
    assert text_charset("text/html;charset=iso-8859-1") == "iso-8859-1"
    # No charset, an unknown one, or a codec that does not decode text.
    for content_type in ("text/plain", "text/plain; charset=no-such-charset", "text/plain; charset=zlib_codec"):
        assert text_charset(content_type) == "utf-8"


def test_audio_mime_normalization_does_not_change_other_media_types() -> None:
    assert normalize_audio_media_type("Audio/X-WAV; rate=16000") == "audio/wav"
    assert normalize_audio_media_type("Audio/X-M4A") == "audio/mp4"
    for media_type in ("text/plain; charset=utf-8", "Image/PNG", "VIDEO/WEBM; codecs=vp9"):
        assert normalize_audio_media_type(media_type) == media_type
    assert audio_mime_for_extension(".WEBA") == "audio/webm"
    assert audio_mime_for_extension(".webm") is None


@pytest.mark.parametrize("supplied,canonical", [("audio/m4a", "audio/mp4"), ("Audio/X-AAC; rate=48000", "audio/aac")])
def test_audio_mime_aliases(supplied, canonical):
    assert normalize_audio_media_type(supplied) == canonical
