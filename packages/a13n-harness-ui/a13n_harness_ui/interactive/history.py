"""Render one detached recent-history page, never replay execution events."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING

from a13n_harness_ui.background_input import ACTIVITY_SOURCES
from a13n_harness_ui.control_markers import (
    format_tui_goal_marker,
    quiet_completion_part_ids,
    remap_citations,
    strip_control_markers_with_ranges,
)
from a13n_harness_ui.question_receipts import format_tui_question_receipt, question_receipts_from_metadata
from a13n_harness_ui.surfaces import TranscriptFailure, TranscriptPart

from .citations import cited_text
from .input_display import composer_history
from .panels import tool_arguments, tool_preview, tool_result
from .peer_display import peer_observation_text, peer_tool_text
from .rendering import Status, StreamRenderer, skill_ranges, terminal_text
from .transcript import TranscriptControl, bounded_text

if TYPE_CHECKING:
    from a13n_harness_ui.surfaces import TranscriptPage


_HISTORY_BYTES = 256 * 1024
_HISTORY_PARTS = 100
_PART_BYTES = 32 * 1024


def _peer_part(part: TranscriptPart) -> str | None:
    metadata = part.metadata.model_extra or {}
    name = metadata.get("a13n.acp.observation")
    if name == "a13n.acp.compaction":
        return peer_observation_text(name, {"status": metadata.get("a13n.context.state"), "summary": part.text})
    if name:
        return peer_observation_text(name, part.value)
    if metadata.get("a13n.acp.role") and part.text:
        return f"Peer session · {part.text}"
    return None


def restore_transcript(renderer: StreamRenderer, page: TranscriptPage) -> None:
    """Append a recent visible tail with independent byte/part and per-part bounds."""
    from a13n_harness_ui.question_receipts import AsyncQuestionReceipt

    selected: list[tuple[TranscriptPart | TranscriptFailure | AsyncQuestionReceipt, str]] = []
    size = 0
    omitted = page.next_cursor is not None
    quiet_part_ids = quiet_completion_part_ids(page.entries)
    parts = (
        part for entry in reversed(page.entries) for part in reversed((*composer_history(entry.parts), *entry.failures))
    )
    for part in parts:
        peer = _peer_part(part) if isinstance(part, TranscriptPart) else None
        receipts = () if isinstance(part, TranscriptFailure) else question_receipts_from_metadata(part.metadata)
        if not isinstance(part, TranscriptFailure) and not receipts:
            extra = part.metadata.model_extra or {}
            recovery_warning = extra.get("a13n.recovery") == "context_recovery"
            if (
                not part.metadata.display
                or part.kind == "system"
                or (part.kind == "other" and not (recovery_warning or peer))
            ):
                continue
            if id(part) in quiet_part_ids:
                continue
        if receipts:
            budget_exhausted = False
            for receipt in reversed(receipts):
                if len(selected) >= _HISTORY_PARTS or _HISTORY_BYTES - size < 128:
                    omitted = True
                    budget_exhausted = True
                    break
                receipt_bytes = len(terminal_text(format_tui_question_receipt(receipt)[1]).encode("utf-8"))
                if size + receipt_bytes > _HISTORY_BYTES:
                    omitted = True
                    budget_exhausted = True
                    break
                size += receipt_bytes
                selected.append((receipt, ""))
            if budget_exhausted:
                break
            continue
        if len(selected) >= _HISTORY_PARTS or _HISTORY_BYTES - size < 128:
            omitted = True
            break
        text = (
            part.message
            if isinstance(part, TranscriptFailure)
            else (
                part.text
                if part.text is not None
                else (
                    "[Content omitted from history projection]"
                    if part.value_omitted
                    else part.value
                    if isinstance(part.value, str)
                    else json.dumps(part.value, ensure_ascii=False)
                )
            )
        )
        if peer is not None:
            text = peer
        elif not isinstance(part, TranscriptFailure) and part.kind == "assistant":
            cleaned, _, removed_ranges = strip_control_markers_with_ranges(text)
            adjusted_citations = remap_citations(part.citations, removed_ranges, len(cleaned))
            text = cited_text(cleaned, adjusted_citations)
            if not text and part.text:
                # Preserve marker-only replies so the render loop emits the styled status line.
                text = part.text
        safe = terminal_text(text)
        bounded = bounded_text(safe, min(_PART_BYTES, _HISTORY_BYTES - size))
        omitted |= bounded != safe or (not isinstance(part, TranscriptFailure) and part.value_omitted)
        size += len(bounded.encode("utf-8"))
        selected.append((part, bounded))
    renderer.transcript.evicted |= omitted
    if omitted:
        renderer.append(
            "Recent history only · older or oversized content omitted · Ctrl+T to browse retained messages\n",
            kind="notice",
        )
    for part, text in reversed(selected):
        if isinstance(part, AsyncQuestionReceipt):
            renderer.render_async_question_receipts((part,))
        elif isinstance(part, TranscriptFailure):
            renderer.append(f"Error: {text}\n", kind="notice")
        elif _peer_part(part) is not None:
            renderer.append(f"{text}\n", kind="notice", collapsed_lines=5)
        elif part.kind == "other":
            renderer.append(f"Warning: {text}\n", kind="notice")
        elif part.kind == "tool_call":
            name = part.tool_name or "tool"
            block = renderer.transcript.append(f"{name}\n{tool_arguments(name, text)}", kind="tool")
            renderer.transcript.preview(block, f"{name} · {tool_preview(text)}", 2)
            metadata = part.metadata.model_extra or {}
            if details := peer_tool_text(metadata.get("acp")):
                renderer.append(details, kind="tool", collapsed_lines=5)
            if isinstance(codeact := metadata.get("codeact"), dict) and isinstance(
                count := codeact.get("call_count"), int
            ):
                status = terminal_text(str(codeact.get("status", "")))
                renderer.append(f"CodeAct · {status} · {count} calls\n", kind="tool")
        elif part.kind == "tool_result":
            name = part.tool_name or "tool"
            renderer.append(
                f"{name} · {tool_result(name, text)}",
                kind="tool",
                collapsed_lines=renderer.status.max_tool_result_lines,
            )
        elif (
            part.kind in {"user", "media"}
            and (part.metadata.model_extra or {}).get("a13n.steering-source") in ACTIVITY_SOURCES
        ):
            renderer.append("Activity · " + text, kind="tool")
        else:
            user = part.kind in {"user", "media"}
            if part.kind == "assistant":
                cleaned, goal_marker, _ = strip_control_markers_with_ranges(text)
                if goal_marker is None and part.text:
                    _, goal_marker, _ = strip_control_markers_with_ranges(part.text)
                if cleaned:
                    renderer.append(cleaned, markdown=True, kind="text")
                if goal_marker is not None:
                    renderer.append(format_tui_goal_marker(goal_marker) + "\n", kind="notice")
            else:
                renderer.append(
                    ("> " if user else "") + text,
                    markdown=part.kind == "thinking",
                    kind="user" if user else "thinking" if part.kind == "thinking" else "text",
                    skills=skill_ranges(part.text or "", part.metadata, 2)
                    if user and text == terminal_text(part.text or "")
                    else (),
                )


class HistoryControl(TranscriptControl):
    def is_focusable(self) -> bool:
        return True


class HistoryBrowser:
    """One bounded display page; navigation never appends old messages to live output."""

    def __init__(
        self,
        status: Status,
        load: Callable[[str | None, str | None], Awaitable[TranscriptPage]],
        invalidate: Callable[[], None],
    ) -> None:
        self.status = status
        self.load = load
        self.invalidate = invalidate
        self.renderer = StreamRenderer(status)
        self.view = HistoryControl(self.renderer.transcript)
        self.page: TranscriptPage | None = None
        self.cursors: list[str | None] = [None]
        self.index = 0
        self.message = "Loading retained messages…"
        self.closed = False
        self.loading = False

    def title(self) -> str:
        return " Retained messages · " + self.message

    async def navigate(self, direction: int = 0) -> None:
        if self.loading or self.closed:
            return
        cursor = None
        index = 0
        if direction < 0:
            if self.page is None or self.page.next_cursor is None:
                return
            if self.index >= 127:
                self.message = "Navigation limit reached · End returns to latest"
                self.invalidate()
                return
            cursor, index = self.page.next_cursor, self.index + 1
            if cursor in self.cursors[:index]:
                self.message = "History cursor did not advance · End reloads"
                self.invalidate()
                return
        elif direction > 0:
            if self.index == 0:
                return
            index = self.index - 1
            cursor = self.cursors[index]
        self.loading = True
        self.message = "Loading…"
        self.invalidate()
        try:
            page = await self.load(cursor, self.page.continuation_id if direction and self.page else None)
            if self.closed:
                return
            renderer = StreamRenderer(self.status)
            renderer.transcript.theme = self.renderer.transcript.theme
            renderer.transcript.detailed = self.renderer.transcript.detailed
            try:
                restore_transcript(renderer, page)
            except BaseException:
                renderer.transcript.close()
                raise
            self.renderer.transcript.close()
            self.renderer = renderer
            self.view.transcript = renderer.transcript
            self.view.latest()
            if direction > 0:
                self.view.follow = False
                self.view.position = None
                self.view.top = 0
            if not direction:
                self.cursors = [None]
            elif index == len(self.cursors):
                self.cursors.append(cursor)
            self.index, self.page = index, page
            self.message = "PgUp at top loads older" if page.next_cursor else "Beginning of retained history"
            if index:
                self.message += " · PgDn at bottom loads newer"
            if not page.entries:
                self.message = "No retained messages"
        except Exception as exc:
            self.message = f"{exc} · End reloads latest"
        finally:
            self.loading = False
            self.invalidate()

    async def scroll(self, amount: int) -> None:
        at_top = self.view.top == 0
        at_bottom = self.view.top >= max(0, len(self.view.transcript.rows) - self.view.height)
        if amount < 0 and at_top:
            await self.navigate(-1)
        elif amount > 0 and at_bottom and self.index:
            await self.navigate(1)
        else:
            self.view.scroll(amount)
            self.invalidate()

    def close(self) -> None:
        self.closed = True
        self.renderer.transcript.close()
