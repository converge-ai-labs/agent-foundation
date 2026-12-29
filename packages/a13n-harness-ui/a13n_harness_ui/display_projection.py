"""Present compact items through the existing transcript contract."""

from __future__ import annotations

import json
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal, cast

from a13n_stream_protocol.citations import project_citations
from a13n_stream_protocol.display import Item

from a13n_harness_ui.app_cards import APP_CARD_EVENT, parse_app_card
from a13n_harness_ui.background_input import TOOL_COMPLETION_SOURCE, thread_message_metadata
from a13n_harness_ui.conversation import (
    TRANSCRIPT_PREFIX_LIMIT,
    TRANSCRIPT_TEXT_LIMIT,
    TRANSCRIPT_TRUNCATION,
    assistant_excerpt_text,
    excerpt_text,
)
from a13n_harness_ui.display_history import DisplayHistory, display_turn_key, ordinary_input
from a13n_harness_ui.question_receipts import question_receipts_from_metadata
from a13n_harness_ui.schedules.models import ScheduleOrigin
from a13n_harness_ui.storage import Thread
from a13n_harness_ui.surfaces import TranscriptEntry, TranscriptFailure, TranscriptPart, TranscriptTurn


@dataclass
class _Row:
    items: list[Item] = field(default_factory=list)
    parts: list[dict[str, Any]] = field(default_factory=list)
    kind: Literal["request", "response"] = "response"
    failures: list[TranscriptFailure] = field(default_factory=list)


def _parts(item: Item) -> list[dict[str, Any]]:
    content = item.content
    raw_metadata = content.get("metadata")
    metadata = raw_metadata if isinstance(raw_metadata, dict) else {}
    duration = max(0, round((item.ended_at - item.started_at).total_seconds() * 1000)) if item.ended_at else None
    if item.kind in {"text_message", "reasoning_message"}:
        media = content.get("input_media")
        text = str(content.get("text", ""))
        citations = content.get("citations")
        if item.kind == "reasoning_message" and content.get("acpReasoningSummary") is True:
            metadata = {**metadata, "a13n.acp.thought": content.get("messageId") or item.id}
        return [
            {
                "kind": "media"
                if media is not None
                else "thinking"
                if item.kind == "reasoning_message"
                else "user"
                if content.get("role") == "user"
                else "assistant",
                "text": json.dumps(media, ensure_ascii=False) if media is not None else text,
                "citations": project_citations(citations, text_length=len(text)) if isinstance(citations, list) else (),
                "metadata": metadata,
                "display_id": item.id,
                "duration_ms": duration,
            }
        ]
    if item.kind == "tool_call":
        if isinstance(acp := content.get("acp"), dict):
            metadata = {**metadata, "acp": acp}
        if isinstance(codeact := content.get("codeact"), dict):
            metadata = {**metadata, "codeact": codeact}
        if content.get("acpPeerTool"):
            metadata = {**metadata, "a13n.acp.peer_tool": True}
        common = {
            "metadata": metadata,
            "tool_name": content.get("toolCallName"),
            "tool_call_id": content.get("toolCallId"),
            "provider": content.get("provider"),
            "duration_ms": duration,
        }
        parts = [{"kind": "tool_call", "value": content.get("arguments"), **common}]
        # Older saved items predate the native retried outcome's retry flag.
        retry = content.get("retry") or content.get("outcome") == "retried"
        # Reserve the result coordinate with the call: a later result must not
        # renumber assistant parts that already have saved transcript positions.
        parts.append(
            {
                "kind": "retry" if retry else "tool_result",
                **common,
                "outcome": content.get("outcome")
                or ("failed" if item.state == "failed" else "success" if item.state == "completed" else None),
                "value": content.get("value", content.get("result", content.get("failure"))),
                "content_parts": content.get("result_parts", []),
                "text": str(content.get("value", "")) if retry else None,
                "applied_edit": content.get("applied_edit"),
                "host_locations": content.get("host_locations", []),
                "tool_images": content.get("tool_images", []),
                "mcp_apps": content.get("mcp_apps", []),
                "tool_image_unavailable": content.get("tool_image_unavailable", False),
                "value_omitted": content.get("truncated", False),
            }
        )
        return parts
    name = content.get("name")
    value = content.get("value")
    if name == APP_CARD_EVENT:
        card = parse_app_card(value)
        if card is not None:
            return [{"kind": "app_card", "display_id": item.id, "app_card": card, "text": "App card"}]
        return []
    if name == "a13n.harness-ui.acp_thought" and isinstance(value, dict):
        event = value.get("event")
        if isinstance(event, dict) and isinstance(text := event.get("text"), str):
            return [
                {
                    "kind": "thinking",
                    "text": text,
                    "metadata": {"display": False, "a13n.acp.thought": event.get("message_id", item.id)},
                }
            ]
        return []
    if name in {"a13n.acp.plan", "a13n.acp.notice", "a13n.acp.subagent", "a13n.acp.session_message"}:
        if not isinstance(value, dict) or value.get("type") == "removed" or value.get("omitted") is True:
            return []
        return [{"kind": "other", "display_id": item.id, "value": value, "metadata": {"a13n.acp.observation": name}}]
    if name == "a13n.acp.compaction" and isinstance(value, dict):
        compaction_id = value.get("compactionId")
        raw_status = value.get("status")
        mapped_state = {
            "in_progress": "in-progress",
            "completed": "completed",
            "failed": "failed",
            "cancelled": "cancelled",
        }.get(raw_status if isinstance(raw_status, str) else "", "in-progress")
        compaction_metadata: dict[str, Any] = {
            "a13n.context": "compaction",
            "operation_id": compaction_id if isinstance(compaction_id, str) and compaction_id else item.id,
            "a13n.context.state": mapped_state,
            "a13n.acp.observation": name,
        }
        error = value.get("error")
        if isinstance(error, str) and error:
            compaction_metadata["a13n.context.diagnostics"] = [error]
        summary = value.get("summary")
        return [
            {
                "kind": "assistant",
                "text": summary if isinstance(summary, str) else "",
                "metadata": compaction_metadata,
            }
        ]
    event = value.get("event") if isinstance(value, dict) else None
    if isinstance(name, str) and name.startswith("a13n.input."):
        if isinstance(event, dict):
            return [{"kind": "user", "text": str(event.get("content", "")), "metadata": metadata}]
        if question_receipts_from_metadata(metadata):
            return [{"kind": "user", "text": "", "metadata": metadata}]
        return []
    if not isinstance(event, dict):
        return []
    if name == "a13n.harness.context":
        payload = event.get("payload")
        if (
            isinstance(payload, dict)
            and payload.get("type") == "environment_changed"
            and payload.get("kind") == "availability_changed"
        ):
            return [
                {
                    "kind": "other",
                    "display_id": item.id,
                    "value": payload,
                    "metadata": {"a13n.environment.status": True},
                }
            ]
    if name in {"a13n.context.handoff_summary", "a13n.context.compaction_summary"}:
        return [
            {
                "kind": "assistant",
                "text": event.get("summary", ""),
                "metadata": {
                    "a13n.context": "handoff" if name == "a13n.context.handoff_summary" else "compaction",
                    "operation_id": event.get("operation_id"),
                },
            }
        ]
    if name == "a13n.harness.recovery":
        recovery = event.get("payload")
        if isinstance(recovery, dict) and recovery.get("type") == "context_recovery":
            return [
                {
                    "kind": "other",
                    "text": f"{recovery.get('warning', '')} Outcome: {recovery.get('outcome', 'unknown')}.",
                    "metadata": {"a13n.recovery": "context_recovery"},
                }
            ]
    return []


def _rows(display: DisplayHistory) -> list[_Row]:
    rows: OrderedDict[str, _Row] = OrderedDict()
    run_id: str | None = None
    for item in display.items:
        content = item.content
        scope = content.get("acpSessionId")
        if content.get("subagentRunId") and not isinstance(scope, str):
            continue
        if content.get("type") == "RUN_STARTED":
            value = content.get("runId")
            run_id = value if isinstance(value, str) else None
        if content.get("type") == "RUN_ERROR" and rows:
            # Attach inspection facts without introducing rows or parts: previously
            # published message/part coordinates must never be renumbered.
            next(reversed(rows.values())).failures.append(
                TranscriptFailure(
                    id=item.id,
                    run_id=run_id,
                    message=str(content.get("message") or "The Run failed.")[:4096],
                    code=str(content["code"])[:256] if content.get("code") else None,
                )
            )
            continue
        imported = content.get("entry")
        if isinstance(imported, dict):
            rows[f"response:{item.id}"] = _Row(
                [item],
                list(cast(list[dict[str, Any]], imported["parts"])),
                "request" if imported["message_kind"] == "request" else "response",
            )
            continue
        parts = _parts(item)
        if not parts:
            continue
        if isinstance(scope, str):
            for part in parts:
                part["metadata"] = {**part.get("metadata", {}), "a13n.acp.scope": scope}
                if part["kind"] in {"assistant", "thinking", "user"}:
                    part["metadata"]["a13n.acp.role"] = part["kind"]
                    part["kind"] = "other"
        group = str(content.get("input_group") or content.get("responseGroup") or item.id)
        # Input and response identifiers are separate identity domains.
        user = item.kind == "text_message" and content.get("role") == "user"
        key = f"{'input' if user else 'response'}:{group}"
        row = rows.setdefault(key, _Row(kind="request" if user else "response"))
        row.items.append(item)
        row.parts.extend(parts)
    return list(rows.values())


def _timestamp(row: _Row) -> datetime | None:
    imported = row.items[0].content.get("entry")
    # A legacy message without a timestamp must not acquire its read time.
    return None if isinstance(imported, dict) and imported.get("timestamp") is None else row.items[0].started_at


def original_text(display: DisplayHistory, message: int, part: int) -> str | None:
    return original_window_text([display], message, part)


def original_window_text(windows: list[DisplayHistory], message: int, part: int) -> str | None:
    for window in windows:
        rows = _rows(window)
        if message < len(rows):
            break
        message -= len(rows)
    else:
        return None
    if part >= len(rows[message].parts):
        return None
    source = rows[message].parts[part]
    metadata = source.get("metadata") or {}
    if source["kind"] != "assistant" or metadata.get("a13n.context") or metadata.get("display") is False:
        return None
    text = source.get("text")
    return text if isinstance(text, str) else None


def _display_entry(position: int, row: _Row) -> TranscriptEntry:
    parts = []
    for source in row.parts:
        data = dict(source)
        data.pop("comment_target", None)  # Retired field in imported historical display rows.
        metadata = data.get("metadata") or {}
        text = data.get("text")
        if isinstance(text, str) and len(text) > TRANSCRIPT_TEXT_LIMIT and not metadata.get("a13n.context"):
            data.update(text=text[:TRANSCRIPT_PREFIX_LIMIT] + TRANSCRIPT_TRUNCATION, text_truncated=True)
            if data.get("citations"):
                data["citations"] = project_citations(data["citations"], text_length=TRANSCRIPT_PREFIX_LIMIT)
        parts.append(TranscriptPart.model_validate(data, strict=False))
    return TranscriptEntry(
        position=position,
        message_kind=row.kind,
        timestamp=_timestamp(row),
        parts=tuple(parts),
        failures=tuple(row.failures),
    )


def display_entries(display: DisplayHistory, thread: Thread | None = None) -> tuple[TranscriptEntry, ...]:
    return tuple(_display_entry(position, row) for position, row in enumerate(_rows(display)))


def _run_timings(display: DisplayHistory) -> dict[str, tuple[str, int]]:
    """Associate items with their observed root Run; never time human pauses."""
    timings: dict[str, tuple[str, int]] = {}
    started: Item | None = None
    members: list[str] = []
    for item in display.items:
        if item.content.get("subagentRunId"):
            continue
        event = item.content.get("type")
        if event == "RUN_STARTED":
            started, members = item, []
        elif event in {"RUN_FINISHED", "RUN_ERROR"} and started is not None:
            duration = max(0, round((item.started_at - started.started_at).total_seconds() * 1000))
            for member in members:
                timings[member] = (started.id, duration)
            started, members = None, []
        elif started is not None:
            members.append(item.id)
    return timings


def _input_preview(part: dict[str, Any]) -> str:
    metadata = part.get("metadata") or {}
    ui = metadata.get("harness_ui")
    if isinstance(ui, dict) and ui.get("long_text") is True:
        if isinstance(preview := metadata.get("preview"), str) and (excerpt := excerpt_text(preview)):
            return excerpt
        attachment = ui.get("attachment")
        name = attachment.get("name") if isinstance(attachment, dict) else None
        return name if isinstance(name, str) and name else "[attachment]"
    return str(part.get("text") or "[attachment]")


def display_turns(display: DisplayHistory, *, rows: list[_Row] | None = None) -> tuple[TranscriptTurn, ...]:
    completed = set(display.completed)
    timings = _run_timings(display)
    if rows is None:
        rows = _rows(display)
    inputs = [(index, row) for index, row in enumerate(rows) if any(ordinary_input(item) for item in row.items)]
    turns = []
    for index, (start, first) in enumerate(inputs):
        end = inputs[index + 1][0] if index + 1 < len(inputs) else len(rows)
        section = rows[start:end]
        closing_position = next(
            (
                position
                for position in range(end - 1, start, -1)
                if not all(
                    (part.get("metadata") or {}).get("a13n.acp.observation")
                    or (part.get("metadata") or {}).get("a13n.acp.scope")
                    or (part.get("metadata") or {}).get("source_id") == TOOL_COMPLETION_SOURCE
                    for part in rows[position].parts
                )
            ),
            start,
        )
        closing = rows[closing_position]
        # A completion belongs to the closing row, not an earlier answer that
        # was subsequently resumed or followed by steering.
        final = closing_position if any(item.id in completed for item in closing.items) else None
        output = (
            closing_position
            if (
                any(
                    part["kind"] == "assistant"
                    and str(part.get("text") or "").strip()
                    and not (part.get("metadata") or {}).get("a13n.context")
                    and (part.get("metadata") or {}).get("display") is not False
                    for part in closing.parts
                )
                and not any(part["kind"] == "tool_call" for part in closing.parts)
                and not any(
                    item.id == display.pending_response or item.content.get("response_state", "complete") != "complete"
                    for item in closing.items
                )
            )
            else None
        )
        if final is not None:
            output = final
        runs = dict(timings[item.id] for row in section for item in row.items if item.id in timings)
        source = first.items[0].content
        imported = source.get("turn")
        preview = " ".join(
            _input_preview(part)
            for part in first.parts
            if part["kind"] in {"user", "media"} and (part.get("metadata") or {}).get("display") is not False
        )
        turns.append(
            TranscriptTurn(
                turn_id=display_turn_key(first.items[0]),
                thread_message=any(thread_message_metadata(part.get("metadata")) for part in first.parts),
                schedule_origin=ScheduleOrigin.model_validate(origin)
                if isinstance(origin := source.get("schedule_origin"), dict)
                else None,
                schedule_quiet=source.get("schedule_quiet") is True,
                input_position=start,
                end_position=end,
                final_position=final,
                output_position=output,
                output_preview=assistant_excerpt_text(
                    "\n".join(
                        str(part.get("text") or "") for part in rows[output].parts if part["kind"] == "assistant"
                    ),
                    512,
                )
                if output is not None
                else None,
                preview=str(imported["preview"]) if isinstance(imported, dict) else excerpt_text(preview, 512),
                timestamp=_timestamp(first),
                duration_ms=sum(runs.values()) if runs else None,
                tool_count=sum(part["kind"] == "tool_call" for row in section for part in row.parts),
                steering_count=sum(
                    cast(int, item.content.get("steering_count", 0)) for row in section for item in row.items
                )
                + len(
                    {
                        str(item.content.get("input_group") or item.id)
                        for row in section
                        for item in row.items
                        if item.content.get("input_source") == "steering"
                        and not (
                            isinstance(meta := item.content.get("metadata"), dict)
                            and (meta.get("source_id") == TOOL_COMPLETION_SOURCE or meta.get("display") is False)
                        )
                    }
                ),
                app_positions=tuple(
                    start + offset
                    for offset, row in enumerate(section)
                    if any(part.get("mcp_apps") for part in row.parts)
                ),
            )
        )
    return tuple(turns)
