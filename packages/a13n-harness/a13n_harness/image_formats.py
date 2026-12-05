"""Raster formats accepted by Harness image input and its hosts."""

from __future__ import annotations

from threading import Lock
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from PIL.Image import Image

# Pillow's JPEG opener detects MPO. Pillow has no separately registered MPO opener.
ALLOWED_RASTER_FORMATS = ("PNG", "JPEG", "WEBP", "GIF", "AVIF", "BMP", "TIFF", "HEIF")

_FORMAT_MEDIA_TYPES = {
    "PNG": "image/png",
    "JPEG": "image/jpeg",
    "MPO": "image/jpeg",
    "WEBP": "image/webp",
    "GIF": "image/gif",
    "AVIF": "image/avif",
    "BMP": "image/bmp",
    "TIFF": "image/tiff",
    "HEIF": "image/heic",
}
_EXTENSION_FORMATS = {
    ".png": "PNG",
    ".jpg": "JPEG",
    ".jpeg": "JPEG",
    ".webp": "WEBP",
    ".gif": "GIF",
    ".avif": "AVIF",
    ".bmp": "BMP",
    ".tif": "TIFF",
    ".tiff": "TIFF",
    ".heic": "HEIF",
    ".heif": "HEIF",
}
SUPPORTED_RASTER_IMAGE_MEDIA_TYPES = frozenset((*_FORMAT_MEDIA_TYPES.values(), "image/heif"))

_heif_registration_lock = Lock()
_heif_registered = False


def register_heif_opener() -> None:
    """Lazily add HEIF to Pillow's decoders, leaving AVIF with Pillow."""
    global _heif_registered
    if _heif_registered:
        return
    with _heif_registration_lock:
        if not _heif_registered:
            import pillow_heif

            pillow_heif.register_heif_opener()
            _heif_registered = True


def raster_mime_for_extension(ext: str) -> str | None:
    """Return the image media type for a filename suffix, including its dot."""
    ext = ext.lower()
    return raster_media_type(_EXTENSION_FORMATS.get(ext), "image/heif" if ext == ".heif" else None)


def raster_media_type(format_name: str | None, declared_mime: str | None = None) -> str | None:
    """Map a decoded Pillow format to its media type, retaining an explicit HEIF type."""
    if format_name == "HEIF" and declared_mime == "image/heif":
        return declared_mime
    return _FORMAT_MEDIA_TYPES.get(format_name) if format_name is not None else None


def raster_is_multiframe(image: Image) -> bool:
    """Recognize both Pillow frame collections and HEIF sequences with a single still item."""
    return getattr(image, "n_frames", 1) > 1 or (
        image.format == "HEIF"
        and getattr(image, "custom_mimetype", None) in {"image/heic-sequence", "image/heif-sequence"}
    )


def raster_frames_fit(image: Image, data: bytes, *, max_pixels: int, max_dimension: int = 0) -> bool:
    """Check the raster's canvas and any separately sized pages exposed by the decoder."""

    def fits(size: tuple[int, int]) -> bool:
        width, height = size
        return width * height <= max_pixels and not 0 < max_dimension < max(size)

    frames = getattr(image, "n_frames", 1)
    if not fits(image.size):
        return False
    if frames <= 1:
        return True
    if image.format == "HEIF":
        from pillow_heif import open_heif

        # The Pillow HEIF plugin allocates pixel storage on seek. Read item sizes without that allocation.
        return all(fits(frame.size) for frame in open_heif(data))
    if image.format in {"TIFF", "MPO"}:
        for index in range(1, frames):
            image.seek(index)
            if not fits(image.size):
                return False
    return True
