"""Request-only image preparation for model inputs."""

from __future__ import annotations

import io
from contextlib import ExitStack, closing
from copy import copy, deepcopy
from dataclasses import dataclass, replace
from math import ceil, sqrt
from typing import Any, Literal

import anyio.to_thread
from PIL import ExifTags, Image, ImageOps
from pydantic_ai import BinaryContent, BinaryImage, ImageUrl, RunContext
from pydantic_ai.capabilities import AbstractCapability, CapabilityOrdering, ModelFallback
from pydantic_ai.messages import ModelMessage, ModelRequest, ToolReturnPart, UserPromptPart
from pydantic_ai.models import Model, ModelRequestContext

from a13n_harness.content import ContentItem, annotate_prompt, prompt_content
from a13n_harness.context import AgentContext
from a13n_harness.errors import DefinitionError
from a13n_harness.image_formats import (
    ALLOWED_RASTER_FORMATS,
    SUPPORTED_RASTER_IMAGE_MEDIA_TYPES,
    raster_frames_fit,
    raster_is_multiframe,
    raster_media_type,
    register_heif_opener,
)
from a13n_harness.image_input import ImageInputPolicy
from a13n_harness.model_context import ModelContextCoordinatorCapability
from a13n_harness.observation import observe_phase

IMAGE_FILTER_CAPABILITY_ID = "a13n.filter.image"
_MAX_PROCESSING_PIXELS = 80_000_000
_MAX_CACHE_ENTRIES = 256
_MAX_CACHE_BYTES = 64 * 1024 * 1024
_PHOTO_FORMATS = frozenset({"image/jpeg", "image/avif", "image/heic", "image/heif"})
_PNG_MODES = frozenset({"1", "L", "LA", "I;16", "I;16B", "I;16L", "RGB", "RGBA"})
_EXIF_TRANSPOSE = (2, 3, 4, 5, 6, 7, 8)
_REMOVED_INVALID = "<system-reminder>This image was removed because it is broken or corrupted.</system-reminder>"
_REMOVED_LIMIT = (
    "<system-reminder>This image was removed because it could not be prepared within the configured image limits. "
    "Try resizing or converting it before viewing it again.</system-reminder>"
)
_RECAPTURE_PIXEL = (
    "<system-reminder>This screenshot exceeds the image limits at its original pixel size. "
    "Call computer_observe again with a smaller max_dimension.</system-reminder>"
)
_REMOVED_GIF = (
    "<system-reminder>This GIF image was removed because the image policy does not support GIF.</system-reminder>"
)


@dataclass(init=False)
class ImageFilterCapability(AbstractCapability[AgentContext]):
    """Split, compress and prune images without changing retained history."""

    id = IMAGE_FILTER_CAPABILITY_ID

    def __init__(self, configuration: ImageInputPolicy | None = None) -> None:
        self.configuration = (configuration or ImageInputPolicy()).model_copy(deep=True)
        self._preparation_cache = _ImagePreparationCache(self.configuration)

    async def for_run(self, ctx: RunContext[AgentContext]) -> AbstractCapability[AgentContext]:
        if isinstance(ctx.deps, AgentContext):
            existing = ctx.deps._run_capability(IMAGE_FILTER_CAPABILITY_ID)
            if existing is not None:
                if not isinstance(existing, ImageFilterCapability):
                    raise DefinitionError(
                        "Image filter has an incompatible run replacement.", code="capability_type_mismatch"
                    )
                return existing
        replacement = ImageFilterCapability(self.configuration)
        if isinstance(ctx.deps, AgentContext):
            ctx.deps._record_run_capability(IMAGE_FILTER_CAPABILITY_ID, replacement)
        return replacement

    def get_ordering(self) -> CapabilityOrdering:
        return CapabilityOrdering(position="innermost", wrapped_by=(ModelContextCoordinatorCapability, ModelFallback))

    async def prepare_model_request(
        self, ctx: RunContext[AgentContext], request_context: ModelRequestContext
    ) -> ModelRequestContext:
        messages = await self.project_for_model(request_context.messages, request_context.model)
        return request_context if messages is request_context.messages else replace(request_context, messages=messages)

    async def project_for_model(self, messages: list[ModelMessage], model: Model) -> list[ModelMessage]:
        """Project images for the model that will receive these messages."""
        types = _image_format_constraint(model)
        projected = await anyio.to_thread.run_sync(
            _project_images, messages, self.configuration, self._preparation_cache, types
        )
        return messages if projected is None else projected


def _image_format_constraint(model: Model) -> frozenset[str] | None:
    try:
        profile = model.profile
    except NotImplementedError:
        # The legacy FallbackModel wrapper has no profile of its own.
        return None
    types = profile.get("supported_image_media_types")
    if profile.get("supports_image_input") is False or types is None:
        return None
    return types & SUPPORTED_RASTER_IMAGE_MEDIA_TYPES


# Metadata is reapplied from the current input, never retained in the cache.
_ImageKey = tuple[type[BinaryContent], bytes, str, str]
_ImageGeometry = Literal["pixel", "normalized"]


def _image_key(item: BinaryContent) -> _ImageKey:
    return type(item), item.data, item.media_type, item.identifier


class _ImagePreparationCache:
    def __init__(self, configuration: ImageInputPolicy) -> None:
        self.configuration = configuration
        self.entries: dict[
            tuple[_ImageKey, frozenset[str] | None, _ImageGeometry | None], tuple[list[BinaryContent | str], int]
        ] = {}
        self.size = 0

    def prune(self, messages: list[ModelMessage], configuration: ImageInputPolicy) -> None:
        if configuration != self.configuration:
            self.entries.clear()
            self.size = 0
            self.configuration = configuration
        if not self.entries:
            return
        live = {
            _image_key(item)
            for message in messages
            if isinstance(message, ModelRequest)
            for part in message.parts
            for item in (_image_content_items(part) or ())
            if isinstance(item, BinaryContent) and item.is_image
        }
        for key in list(self.entries):
            if key[0] not in live:
                _, size = self.entries.pop(key)
                self.size -= size

    def prepare(
        self,
        item: BinaryContent,
        configuration: ImageInputPolicy,
        types: frozenset[str] | None,
        geometry: _ImageGeometry | None = None,
    ) -> list[BinaryContent | str]:
        key = _image_key(item), types, geometry
        entry = self.entries.get(key)
        if entry is None:
            source = copy(item)
            source.vendor_metadata = None
            prepared = _prepare_binary_image(source, configuration, types, geometry=geometry)
            size = len(item.data) + sum(len(value.data) for value in prepared if isinstance(value, BinaryContent))
            # Keep live entries rather than evicting them during a forward scan:
            # histories larger than the cache must not thrash on every request.
            if len(self.entries) < _MAX_CACHE_ENTRIES and self.size + size <= _MAX_CACHE_BYTES:
                self.entries[key] = prepared, size
                self.size += size
        else:
            prepared, _ = entry
        _observe_conversion(item, prepared, cache_hit=entry is not None)
        result = deepcopy(prepared)
        for value in result:
            if isinstance(value, BinaryContent):
                value.vendor_metadata = deepcopy(item.vendor_metadata)
        return result


def _screenshot_geometry(message: ModelRequest) -> dict[str, _ImageGeometry]:
    # Native ToolReturn.content is emitted in separate user parts after the batch of tool returns.
    result: dict[str, _ImageGeometry] = {}
    for part in message.parts:
        if isinstance(part, ToolReturnPart) and isinstance(part.metadata, dict):
            geometries = part.metadata.get("a13n.image.geometries")
            if isinstance(geometries, dict):
                for image_id, mode in geometries.items():
                    if isinstance(image_id, str) and mode in ("pixel", "normalized"):
                        result[image_id] = mode
            identifier = part.metadata.get("a13n.image.identifier")
            geometry = part.metadata.get("a13n.image.geometry")
            if isinstance(identifier, str) and geometry in ("pixel", "normalized"):
                result[identifier] = geometry
    return result


def _project_images(
    messages: list[ModelMessage],
    configuration: ImageInputPolicy,
    cache: _ImagePreparationCache | None = None,
    types: frozenset[str] | None = None,
) -> list[ModelMessage] | None:
    if cache is not None:
        cache.prune(messages, configuration)
    if not _needs_image_projection(messages, configuration):
        return None
    # Recovery assigns message/part fields, so detach every envelope, including
    # response parts. Unrelated tool JSON and other read-only payloads are shared:
    # recursively copying the full history on every screenshot is unnecessary.
    projected = [replace(message, parts=[copy(part) for part in message.parts]) for message in messages]
    image_count = 0
    for message in projected:
        if not isinstance(message, ModelRequest):
            continue
        geometries = _screenshot_geometry(message)
        parts = list(message.parts)
        for index, part in enumerate(parts):
            items = _image_content_items(part)
            if items is None or not any(_is_image(item) for item in items):
                continue
            assert isinstance(part, (UserPromptPart, ToolReturnPart))
            annotated = prompt_content(message, index) if isinstance(part, UserPromptPart) else None
            prepared: list[Any] = []
            prepared_annotations: list[ContentItem] = []
            for item_index, item in enumerate(items):
                if isinstance(item, BinaryContent) and item.is_image:
                    # Copy only native image envelopes/metadata; immutable bytes
                    # stay shared. Preparation and adapters cannot modify originals.
                    geometry = geometries.get(item.identifier)
                    replacements = (
                        cache.prepare(item, configuration, types, geometry)
                        if cache is not None
                        else _prepare_binary_image(deepcopy(item), configuration, types, geometry=geometry)
                    )
                else:
                    replacements = [deepcopy(item) if isinstance(item, ImageUrl) else item]
                image_count += sum(_is_image(replacement) for replacement in replacements)
                prepared.extend(replacements)
                if annotated is not None:
                    prepared_annotations.extend(
                        ContentItem(replacement, annotated[item_index].metadata) for replacement in replacements
                    )
            parts[index] = replace(part, content=_restore_shape(part.content, prepared))
            if annotated is not None and len(prepared) != len(items):
                # Splitting changes request-local slots, not canonical provenance.
                message.metadata = annotate_prompt(message, index, prepared_annotations).metadata
        message.parts = parts

    retained_count = _retained_image_count(image_count, configuration)
    count = 0
    for message in reversed(projected):
        if not isinstance(message, ModelRequest):
            continue
        parts = list(message.parts)
        for index in range(len(parts) - 1, -1, -1):
            part = parts[index]
            items = _image_content_items(part)
            if items is None:
                continue
            assert isinstance(part, (UserPromptPart, ToolReturnPart))
            for item_index in range(len(items) - 1, -1, -1):
                item = items[item_index]
                if not _is_image(item):
                    continue
                count += 1
                if count > retained_count:
                    items[item_index] = (
                        "<system-reminder>This image was removed because it exceeds the maximum allowed images "
                        f"(max_images={configuration.max_images}).</system-reminder>"
                    )
                elif (
                    isinstance(item, BinaryContent) and item.media_type == "image/gif" and not configuration.support_gif
                ):
                    # Keep reference ordering: GIF policy follows image counting.
                    items[item_index] = _REMOVED_GIF
            parts[index] = replace(part, content=_restore_shape(part.content, items))
        message.parts = parts
    return projected


def _is_image(item: object) -> bool:
    return isinstance(item, ImageUrl) or (isinstance(item, BinaryContent) and item.is_image)


def _retained_image_count(count: int, configuration: ImageInputPolicy) -> int:
    maximum = configuration.max_images
    if maximum == 0 or count <= maximum:
        return min(count, maximum)
    target = ceil(maximum * configuration.image_retention_ratio)
    batch = maximum - target + 1
    # Quantize the oldest-image boundary from the complete prepared history.
    # This reproduces it after reconstruction without persisting a cursor or
    # reintroducing previously removed images on the next request.
    batches = (count - maximum + batch - 1) // batch
    return count - batches * batch


def _needs_image_projection(messages: list[ModelMessage], configuration: ImageInputPolicy) -> bool:
    url_count = 0
    for message in messages:
        if not isinstance(message, ModelRequest):
            continue
        for part in message.parts:
            items = _image_content_items(part)
            if items is None:
                continue
            for item in items:
                if isinstance(item, BinaryContent) and item.is_image:
                    return True
                if isinstance(item, ImageUrl):
                    url_count += 1
                    if url_count > configuration.max_images:
                        return True
    return False


def _image_content_items(part: object) -> list[Any] | None:
    if isinstance(part, UserPromptPart):
        if isinstance(part.content, (list, tuple)):
            return list(part.content)
    elif type(part) is ToolReturnPart:
        # Pydantic renders only scalar native media and top-level list media as
        # files. Arbitrary nested tool JSON is not another image-input surface.
        if isinstance(part.content, list):
            return list(part.content)
        if isinstance(part.content, (BinaryContent, ImageUrl)):
            return [part.content]
    return None


def _restore_shape(original: Any, items: list[Any]) -> Any:
    if isinstance(original, tuple):
        return tuple(items)
    if isinstance(original, list) or len(items) != 1:
        return items
    return items[0]


def _prepare_binary_image(
    item: BinaryContent,
    configuration: ImageInputPolicy,
    types: frozenset[str] | None = None,
    *,
    geometry: _ImageGeometry | None = None,
) -> list[BinaryContent | str]:
    pixel = geometry == "pixel"
    removed_limit = _RECAPTURE_PIXEL if pixel else _REMOVED_LIMIT
    register_heif_opener()
    try:
        with closing(Image.open(io.BytesIO(item.data), formats=ALLOWED_RASTER_FORMATS)) as source:
            if source.width * source.height > _MAX_PROCESSING_PIXELS:
                return [removed_limit]
            source.verify()
    except (OSError, ValueError, SyntaxError, EOFError, Image.DecompressionBombError):
        return [_REMOVED_INVALID]
    with ExitStack() as stack:
        try:
            source = stack.enter_context(closing(Image.open(io.BytesIO(item.data), formats=ALLOWED_RASTER_FORMATS)))
            media_type = raster_media_type(source.format, item.media_type)
            assert media_type is not None  # The decoder allowlist and media map describe the same formats.
            animated = raster_is_multiframe(source)
            # Pillow applies TIFF orientation while loading; HEIF may also be oriented by its decoder.
            orientation = (
                source.getexif().get(ExifTags.Base.Orientation)
                if source.format == "TIFF"
                else source.info.get("original_orientation")
                if source.format == "HEIF"
                else None
            )
            # Header verification does not check all formats' pixel data (e.g. JPEG and HEIF).
            source.load()
        except (OSError, ValueError, SyntaxError, EOFError, Image.DecompressionBombError):
            return [_REMOVED_INVALID]
        try:
            # Some decoders can report updated dimensions after loading pixels.
            if source.width * source.height > _MAX_PROCESSING_PIXELS:
                return [removed_limit]
            raw_limit = (configuration.max_image_bytes // 4) * 3 if configuration.max_image_bytes else None
            dimension = configuration.max_image_dimension
            if pixel and 0 < dimension < max(source.size):
                return [removed_limit]
            oversized = (raw_limit is not None and len(item.data) > raw_limit) or (0 < dimension < max(source.size))
            exif = source.getexif().get(ExifTags.Base.Orientation)
            oriented = exif in _EXIF_TRANSPOSE or orientation in _EXIF_TRANSPOSE
            if geometry is not None and (orientation in _EXIF_TRANSPOSE or (animated and oriented)):
                return [removed_limit]
            if animated or (media_type == "image/gif" and not configuration.support_gif):
                # Keep all frames. GIF exclusion is applied later, after counting.
                if oversized or (
                    animated
                    and not raster_frames_fit(
                        source, item.data, max_pixels=_MAX_PROCESSING_PIXELS, max_dimension=dimension
                    )
                ):
                    return [removed_limit]
                return [_replace_image(item, item.data, media_type)]
            transpose = geometry is None and exif in _EXIF_TRANSPOSE
            height = source.width if exif in (5, 6, 7, 8) else source.height
            split = (
                geometry is None and configuration.split_large_images and height > configuration.image_split_max_height
            )
            if not (split or oversized or oriented or (types is not None and media_type not in types)):
                return [_replace_image(item, item.data, media_type)]
            target = _target_media_type(media_type, types)
            if types is not None and target is None:
                if (pixel and oversized) or (geometry is not None and oriented):
                    return [removed_limit]
                return [_replace_image(item, item.data, media_type)]

            quality = 95 if types is None else 90
            allow_jpeg = types is None or "image/jpeg" in types
            if transpose:
                ImageOps.exif_transpose(source, in_place=True)
            if split:
                height = configuration.image_split_max_height
                step = height - configuration.image_split_overlap
                segments: list[BinaryContent | str] = []
                for top in range(0, source.height, step):
                    bottom = min(top + height, source.height)
                    with closing(source.crop((0, top, source.width, bottom))) as segment:
                        kind, data = _encode_with_limits(
                            segment, target or "image/png", allow_jpeg, raw_limit, dimension, quality
                        )
                        identifier = f"{item.identifier}-segment-{len(segments) + 1}"
                        segments.append(
                            _replace_image(item, data, kind, identifier=identifier)
                            if data is not None
                            else _REMOVED_LIMIT
                        )
                    if bottom == source.height:
                        break
                return segments
            if oversized and allow_jpeg:
                target = "image/jpeg"
            elif target is None:
                target = "image/jpeg" if media_type == "image/jpeg" else "image/png"
            if not transpose and source.format in {"JPEG", "MPO"} and 0 < dimension < max(source.size):
                # Keep Pillow's decoder-level thumbnail scaling for JPEG dimension limits.
                source = stack.enter_context(closing(Image.open(io.BytesIO(item.data), formats=ALLOWED_RASTER_FORMATS)))
                source.thumbnail((dimension, dimension), Image.Resampling.LANCZOS)
            kind, data = _encode_with_limits(
                source, target, allow_jpeg, raw_limit, dimension, quality, resize=not pixel
            )
            return [_replace_image(item, data, kind) if data is not None else removed_limit]
        except (OSError, ValueError, SyntaxError, EOFError, Image.DecompressionBombError):
            return [removed_limit]


def _target_media_type(source: str, types: frozenset[str] | None) -> str | None:
    if types is None:
        return None
    if source in _PHOTO_FORMATS:
        preferred = ("image/jpeg", "image/png")
    else:
        preferred = ("image/png", "image/jpeg")
    return next((media_type for media_type in preferred if media_type in types), None)


def _encode_with_limits(
    source: Image.Image,
    target: str,
    allow_jpeg: bool,
    raw_limit: int | None,
    dimension: int,
    quality: int,
    *,
    resize: bool = True,
) -> tuple[str, bytes | None]:
    if target == "image/png" and allow_jpeg:
        # Keep a lossless conversion or segment when it fits. Try JPEG before losing resolution.
        if not 0 < dimension < max(source.size):
            with closing(_encoding_pixels(source, target)) as pixels:
                data = _encode_segment(pixels, target, quality)
            if raw_limit is None or len(data) <= raw_limit:
                return target, data
        target = "image/jpeg"
    return target, _compress_image(source, target, raw_limit, dimension, quality, resize=resize)


def _replace_image(
    item: BinaryContent, data: bytes, media_type: str, *, identifier: str | None = None
) -> BinaryContent:
    if identifier is None:
        if data is item.data and media_type == item.media_type:
            return item
        # Dataclass replacement carries an explicit identifier and recomputes a derived one from the new bytes.
        return replace(item, data=data, media_type=media_type)
    content_type = BinaryImage if isinstance(item, BinaryImage) else BinaryContent
    return content_type(data, media_type=media_type, identifier=identifier, vendor_metadata=item.vendor_metadata)


def _encoding_pixels(source: Image.Image, target: str) -> Image.Image:
    if source.has_transparency_data:
        if target == "image/jpeg":
            with source.convert("RGBA") as rgba, rgba.getchannel("A") as alpha:
                pixels = Image.new("RGB", source.size, "white")
                pixels.paste(rgba, mask=alpha)
        else:
            pixels = source.convert("RGBA")
    elif target == "image/png" and source.mode in _PNG_MODES:
        pixels = source.copy()
    else:
        pixels = source.convert("RGB")
    pixels.info.clear()
    return pixels


def _encode_segment(image: Image.Image, target: str, quality: int) -> bytes:
    buffer = io.BytesIO()
    if target == "image/png":
        image.save(buffer, format="PNG")
    else:
        image.save(buffer, format="JPEG", quality=quality, optimize=True)
    return buffer.getvalue()


def _compress_image(
    source: Image.Image, target: str, raw_limit: int | None, dimension: int, quality: int, *, resize: bool
) -> bytes | None:
    image = _encoding_pixels(source, target)
    try:
        if resize and 0 < dimension < max(image.size):
            image.thumbnail((dimension, dimension), Image.Resampling.LANCZOS)
        for resize_pass in range(6):
            if target == "image/png":
                data = _encode_segment(image, target, quality)
                if raw_limit is None or len(data) <= raw_limit:
                    return data
                scale = min(0.85, sqrt(raw_limit / len(data)))
            else:
                qualities = (20,) if resize_pass == 5 else (quality, 85, 75, 60, 45, 30, 20)
                for current_quality in qualities:
                    data = _encode_segment(image, target, current_quality)
                    if raw_limit is None or len(data) <= raw_limit:
                        return data
                scale = 0.5
            if not resize or image.size == (1, 1):
                return None
            if resize_pass < 5:
                resized = image.resize(
                    (max(1, int(image.width * scale)), max(1, int(image.height * scale))), Image.Resampling.LANCZOS
                )
                image.close()
                image = resized
        return None
    finally:
        image.close()


def _observe_conversion(item: BinaryContent, prepared: list[BinaryContent | str], *, cache_hit: bool) -> None:
    images = [value for value in prepared if isinstance(value, BinaryContent)]
    if not images or (len(images) == 1 and images[0].data is item.data and images[0].media_type == item.media_type):
        return
    with observe_phase("image.prepare") as span:
        span.set_attribute("source_media_type", item.media_type)
        target_types = sorted({image.media_type for image in images})
        if len(target_types) == 1:
            span.set_attribute("target_media_type", target_types[0])
        else:
            span.set_attribute("target_media_types", target_types)
        span.set_attribute("source_bytes", len(item.data))
        span.set_attribute("target_bytes", sum(len(image.data) for image in images))
        span.set_attribute("cache_hit", cache_hit)


__all__ = ["ImageFilterCapability", "ImageInputPolicy"]
