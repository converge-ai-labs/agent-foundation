"""Shared bounded image validation for every Harness UI input surface."""

from __future__ import annotations

from io import BytesIO
from pathlib import PurePath

from a13n_harness.image_formats import (
    ALLOWED_RASTER_FORMATS,
    raster_frames_fit,
    raster_media_type,
    raster_mime_for_extension,
    register_heif_opener,
)
from PIL import Image

from a13n_harness_ui.thread_files import MAX_ATTACHMENT_BYTES, AttachmentUpload

MAX_IMAGE_BYTES = MAX_ATTACHMENT_BYTES
_MAX_IMAGE_PIXELS = 32_000_000
_TOO_MANY_PIXELS = "Image exceeds 32 megapixels. Resize it before attaching."


def image_bytes(name: str, data: bytes, declared_mime: str | None = None) -> AttachmentUpload:
    if len(data) > MAX_IMAGE_BYTES:
        raise ValueError("Image exceeds 10 MiB. Resize it before attaching.")
    register_heif_opener()
    try:
        with Image.open(BytesIO(data), formats=ALLOWED_RASTER_FORMATS) as image:
            if image.width * image.height > _MAX_IMAGE_PIXELS:
                raise Image.DecompressionBombError(_TOO_MANY_PIXELS)
            media_type = raster_media_type(
                image.format, declared_mime or raster_mime_for_extension(PurePath(name).suffix)
            )
            assert media_type is not None
            image.verify()
        with Image.open(BytesIO(data), formats=ALLOWED_RASTER_FORMATS) as image:
            image.load()
            if not raster_frames_fit(image, data, max_pixels=_MAX_IMAGE_PIXELS):
                raise Image.DecompressionBombError(_TOO_MANY_PIXELS)
    except Image.DecompressionBombError as exc:
        raise ValueError(_TOO_MANY_PIXELS) from exc
    except (OSError, ValueError, SyntaxError, EOFError) as exc:
        raise ValueError("This file is not a valid supported image.") from exc
    return AttachmentUpload(name, data, media_type)
