"""Deterministic, bounded conversation excerpts; never continuation authority."""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Literal

from a13n_harness import HarnessEvent, HarnessExtensionEvent, HarnessRunResult
from a13n_harness.content import ContentItem, ContentMetadata, request_input_content
from a13n_harness.events import InputMediaEvent, InputTextEvent
from a13n_stream_protocol.citations import UNRESOLVED_CITATION_PATTERN
from a13n_stream_protocol.messages import project_input_content
from pydantic import BaseModel, ConfigDict, Field
from pydantic_ai.messages import (
    ModelRequest,
    ModelResponse,
    PartDeltaEvent,
    PartEndEvent,
    PartStartEvent,
    TextPart,
    TextPartDelta,
    UserContent,
    UserPromptPart,
)

from a13n_harness_ui.background_input import ACTIVITY_SOURCES
from a13n_harness_ui.control_markers import strip_control_markers

EXCERPT_LIMIT = 2048
TRANSCRIPT_TEXT_LIMIT = 64 * 1024
TRANSCRIPT_TRUNCATION = "\n...[content truncated]"
TRANSCRIPT_PREFIX_LIMIT = TRANSCRIPT_TEXT_LIMIT - len(TRANSCRIPT_TRUNCATION)
_UNRESOLVED_CITATION = re.compile(UNRESOLVED_CITATION_PATTERN)


class ConversationExcerpt(BaseModel):
    """Small saved display values, independent of model-history compaction."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)
    first_input: str = Field(default="", max_length=512)
    latest_input: str = Field(default="", max_length=EXCERPT_LIMIT)
    latest_reply: str = Field(default="", max_length=EXCERPT_LIMIT)
    reply_kind: Literal["none", "progress", "final"] = "none"


def excerpt_text(text: str, limit: int = EXCERPT_LIMIT) -> str:
    # Discard controls and normalize whitespace, but stop once truncation is
    # certain. A bounded preview must not scan a multi-megabyte tool answer.
    characters: list[str] = []
    pending_space = False
    skip_until = 0
    for index, char in enumerate(text):
        if index < skip_until:
            continue
        if char == "\ue200" and (marker := _UNRESOLVED_CITATION.match(text, index)):
            skip_until = marker.end()
            continue
        if char.isspace():
            pending_space = bool(characters)
        elif char.isprintable():
            if pending_space:
                characters.append(" ")
                pending_space = False
            characters.append(char)
            if limit > 0 and len(characters) > limit:
                break
    normalized = "".join(characters)
    return normalized if len(normalized) <= limit else normalized[: limit - 1] + "…"


def input_excerpt(content: Iterable[UserContent | ContentItem], *, include_long_text_preview: bool = True) -> str:
    return _projected_excerpt(
        (projected for item in content if (projected := project_input_content(item)) is not None),
        include_long_text_preview=include_long_text_preview,
    )


def _projected_excerpt(
    content: Iterable[tuple[str | dict, ContentMetadata]], *, include_long_text_preview: bool = True
) -> str:
    text: list[str] = []
    attachments: list[str] = []
    for value, metadata in content:
        extra = metadata.model_extra or {}
        source = extra.get("a13n.steering-source")
        # Parent-authored tasks still supply the child conversation's preview.
        if not metadata.display or (source in ACTIVITY_SOURCES and source != "parent_agent"):
            continue
        ui = extra.get("harness_ui")
        if isinstance(ui, dict) and isinstance(attachment := ui.get("attachment"), dict):
            if (
                include_long_text_preview
                and ui.get("long_text") is True
                and (preview := excerpt_text(metadata.preview or ""))
            ):
                text.append(preview)
            elif isinstance(name := attachment.get("name"), str) and name not in attachments:
                attachments.append(name)
        elif isinstance(value, str):
            if value.strip():
                text.append(excerpt_text(value))
        elif metadata.media:
            media_type = value.get("media_type", "media")
            attachments.append(f"[{media_type}]")
    return excerpt_text(" ".join(text or attachments))


def _request_excerpt(message: ModelRequest) -> str:
    if (message.metadata or {}).get("a13n.context") in {"handoff", "compaction"}:
        return ""
    if not any(isinstance(part, UserPromptPart) for part in message.parts):
        return ""
    return input_excerpt(request_input_content(message))


def assistant_excerpt_text(text: str, limit: int = EXCERPT_LIMIT) -> str:
    cleaned, _ = strip_control_markers(text)
    return excerpt_text(cleaned, limit=limit) if cleaned else ""


def _response_excerpt(message: ModelResponse) -> str:
    texts = [part.content for part in message.parts if isinstance(part, TextPart) and part.content]
    return assistant_excerpt_text("\n".join(texts)) if texts else ""


def checkpoint_excerpt(previous: ConversationExcerpt, history: Iterable[object]) -> ConversationExcerpt:
    """Derive display excerpts from a complete checkpoint without waiting for stream delivery."""
    messages = history if isinstance(history, list | tuple) else list(history)
    if not messages:
        return previous
    first_input = previous.first_input
    if not first_input:
        for message in messages:
            if isinstance(message, ModelRequest) and (text := _request_excerpt(message)):
                first_input = excerpt_text(text, 512)
                break
    latest_reply = ""
    for message in reversed(messages):
        if isinstance(message, ModelRequest):
            if text := _request_excerpt(message):
                if latest_reply:
                    return ConversationExcerpt(
                        first_input=first_input or excerpt_text(text, 512),
                        latest_input=text,
                        latest_reply=latest_reply,
                        reply_kind="progress",
                    )
                return ConversationExcerpt(
                    first_input=first_input or excerpt_text(text, 512),
                    latest_input=text,
                )
        elif not latest_reply and isinstance(message, ModelResponse):
            latest_reply = _response_excerpt(message)
    if latest_reply:
        return previous.model_copy(update={"latest_reply": latest_reply, "reply_kind": "progress"})
    return previous


class ExcerptCollector:
    """Observe root source events before best-effort live delivery; commit only with state."""

    def __init__(self, previous: ConversationExcerpt, *, run_id: str) -> None:
        self.value = previous
        self.run_id = run_id
        self.changed = False
        self.visible_reply = ""
        self._reply = ""
        self._segment = ""
        self._input_id: str | None = None
        self._input_parts: list[tuple[str | dict, ContentMetadata]] = []
        self._first_group = False

    def _input(self, event: InputTextEvent | InputMediaEvent) -> None:
        if event.source not in {"user", "steering"} or not event.metadata.display:
            return
        if event.input_id != self._input_id:
            self._input_id = event.input_id
            self._input_parts = []
            self._first_group = not self.value.first_input
        content = excerpt_text(event.content) if isinstance(event.content, str) else event.content
        self._input_parts.append((content, event.metadata))
        text = _projected_excerpt(self._input_parts)
        if not text:
            return
        self.value = ConversationExcerpt(
            first_input=excerpt_text(text, 512) if self._first_group else self.value.first_input,
            latest_input=text,
        )
        self._reply = ""
        self._segment = ""
        self.changed = True

    def observe(self, item: object) -> None:
        if not isinstance(item, HarnessEvent) or item.run_id != self.run_id:
            return
        event = item.event
        if isinstance(event, InputTextEvent | InputMediaEvent):
            self._input(event)
        elif isinstance(event, HarnessExtensionEvent):
            if isinstance(event.payload, dict) and event.payload.get("type") == "model_request_started":
                self._reply = ""
                self._segment = ""
        elif isinstance(event, PartStartEvent) and isinstance(event.part, TextPart):
            self._segment = event.part.content
            if text := assistant_excerpt_text(f"{self._reply}\n{self._segment}" if self._reply else self._segment):
                self.visible_reply = text
        elif isinstance(event, PartDeltaEvent) and isinstance(event.delta, TextPartDelta):
            # Keep the live segment separately from the closed-part excerpt. A
            # recovering provider can leave visible text without a PartEndEvent.
            self._segment = (self._segment + event.delta.content_delta)[:TRANSCRIPT_TEXT_LIMIT]
            if text := assistant_excerpt_text(f"{self._reply}\n{self._segment}" if self._reply else self._segment):
                self.visible_reply = text
        elif isinstance(event, PartEndEvent) and isinstance(event.part, TextPart):
            cleaned_part = assistant_excerpt_text(event.part.content)
            self._reply = excerpt_text(
                f"{self._reply} {cleaned_part}" if self._reply and cleaned_part else self._reply or cleaned_part
            )
            if self._reply:
                self.visible_reply = self._reply
                self.value = self.value.model_copy(update={"latest_reply": self._reply, "reply_kind": "progress"})
                self.changed = True

    def finish(self, result: HarnessRunResult[str | None] | None) -> ConversationExcerpt:
        if result is not None and result.status == "completed" and isinstance(result.output, str):
            text = assistant_excerpt_text(result.output)
            if text:
                self.value = self.value.model_copy(update={"latest_reply": text, "reply_kind": "final"})
                self.changed = True
        return self.value
