"""Retain explicitly exposed tool media without changing model content."""

from __future__ import annotations

from a13n_harness import HarnessEvent
from a13n_harness.content import ContentItem
from a13n_harness.tools._output import tool_execution_value
from ag_ui.core import CustomEvent
from pydantic import ValidationError
from pydantic_ai import BinaryContent
from pydantic_ai.messages import FunctionToolResultEvent, ToolReturnPart

from a13n_harness_ui.surfaces import ToolImageView
from a13n_harness_ui.thread_files import AttachmentUpload, ThreadFiles

_METADATA_KEY = "a13n.harness-ui.tool_images"
_ERROR_KEY = "a13n.harness-ui.tool_image_unavailable"


class ToolImageCollector:
    def __init__(
        self, *, run_id: str, thread_id: str, files: ThreadFiles | None, include_tool_media: bool = False
    ) -> None:
        self._run_id = run_id
        self._thread_id = thread_id
        self._files = files
        self._include_tool_media = include_tool_media

    async def observe(self, item: object) -> tuple[CustomEvent, ...]:
        if not isinstance(item, HarnessEvent) or item.run_id != self._run_id:
            return ()
        event = item.event
        if not isinstance(event, FunctionToolResultEvent) or not isinstance(event.part, ToolReturnPart):
            return ()
        part = event.part
        metadata = part.metadata if isinstance(part.metadata, dict) else {}
        screenshot = metadata.get("a13n.computer.screenshot") is True
        if screenshot:
            # The screenshot marker authorizes presentation independently of its lowering.
            content = part.content if isinstance(part.content, list | tuple) else event.content
        elif self._include_tool_media and part.outcome == "success":
            # Never read lowered supplemental media meant only for the model.
            content = tool_execution_value(part.content, metadata)
        else:
            return ()
        images: list[ToolImageView] = []
        unavailable = False
        candidates = content if isinstance(content, list | tuple) else (content,)
        for media in candidates:
            if isinstance(media, ContentItem):
                media = media.value if media.metadata.display else None
            if not isinstance(media, BinaryContent):
                continue
            if screenshot and media.media_type not in {"image/jpeg", "image/png"}:
                continue
            if not screenshot and (media.vendor_metadata or {}).get("display") is False:
                continue
            if not media.media_type.startswith(("image/", "audio/")):
                continue
            if self._files is None or (not screenshot and (len(images) >= 4 or len(media.data) > 1024 * 1024)):
                unavailable = True
                continue
            try:
                name = (
                    f"computer-{part.tool_call_id}.{'jpg' if media.media_type == 'image/jpeg' else 'png'}"
                    if screenshot
                    else f"tool-media-{len(images) + 1}"
                )
                attachment = await self._files.stage(
                    self._thread_id, AttachmentUpload(name=name, data=media.data, media_type=media.media_type)
                )
                images.append(ToolImageView(thread_id=self._thread_id, attachment=attachment))
            except (OSError, ValueError):
                # Retention failure does not fail or replay the tool.
                unavailable = True
        if not images and not unavailable and not screenshot:
            return ()
        projected = [image.model_dump(mode="json") for image in images]
        part.metadata = {**metadata, _METADATA_KEY: projected, _ERROR_KEY: unavailable}
        return (
            CustomEvent(
                name="a13n.harness-ui.tool_images",
                value={
                    "run_id": self._run_id,
                    "event": {"tool_call_id": part.tool_call_id, "images": projected, "unavailable": unavailable},
                },
            ),
        )


def tool_images(part: ToolReturnPart) -> tuple[ToolImageView, ...]:
    metadata = part.metadata
    if not isinstance(metadata, dict) or not isinstance(metadata.get(_METADATA_KEY), list):
        return ()
    try:
        return tuple(ToolImageView.model_validate(image) for image in metadata[_METADATA_KEY])
    except (ValidationError, TypeError):
        return ()


def tool_image_unavailable(part: ToolReturnPart) -> bool:
    return isinstance(part.metadata, dict) and part.metadata.get(_ERROR_KEY) is True
