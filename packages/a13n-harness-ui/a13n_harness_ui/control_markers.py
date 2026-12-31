"""Shared control-marker parsing and quiet-completion tool matching."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Iterator, Mapping, Sequence
from typing import Any, Literal

from a13n_harness.acp import acp_wrapped_host_tool

FINISH_SILENTLY_MARKER = "[FINISH_SILENTLY]"
GOAL_COMPLETE_MARKER = "[GOAL_COMPLETE]"
GOAL_BLOCKED_MARKER = "[GOAL_BLOCKED]"


def _lines(text: str, *, keepends: bool = False) -> list[str]:
    # Match the WebUI Markdown parser: CRLF, CR and LF are line endings.
    if not keepends:
        return re.split(r"\r\n|\r|\n", text)
    return re.findall(r"[^\r\n]*(?:\r\n|\r|\n)|[^\r\n]+$", text)


GoalMarkerKind = Literal["complete", "blocked"]

_CONTROL_MARKERS = (GOAL_COMPLETE_MARKER, GOAL_BLOCKED_MARKER, FINISH_SILENTLY_MARKER)
_FENCE_OPEN_RE = re.compile(r"^[ ]{0,3}(`{3,}|~{3,})([^\r\n]*)$")
_MAX_QUIET_PREFIX_CHARS = 64


def _is_indented_code(line: str) -> bool:
    """Return True for lines with 4+ leading columns (CommonMark indented code)."""
    columns = 0
    for ch in line:
        if ch == " ":
            columns += 1
        elif ch == "\t":
            columns += 4 - (columns % 4)
        else:
            break
        if columns >= 4:
            return True
    return False


def _fence_close(line: str, char: str, length: int) -> bool:
    stripped = line.strip()
    return len(stripped) >= length and all(ch == char for ch in stripped)


def _match_single_marker_fence(
    lines: list[str],
    start: int,
    char: str,
    length: int,
    *,
    info_string: str,
) -> tuple[str, int] | None:
    """Match a fenced block whose only non-blank line is one exact control marker."""
    index = start + 1
    while index < len(lines) and not lines[index].strip():
        index += 1
    if index >= len(lines):
        return None
    candidate = lines[index].strip()
    if candidate not in _CONTROL_MARKERS:
        return None
    # Quiet completion fences must be bare so runtime prefix buffering and
    # presentation stay aligned without delaying language-tagged code blocks.
    if candidate == FINISH_SILENTLY_MARKER and info_string.strip():
        return None
    index += 1
    while index < len(lines) and not lines[index].strip():
        index += 1
    if index >= len(lines) or not _fence_close(lines[index], char, length):
        return None
    return candidate, index + 1


def is_quiet_completion_marker(text: str) -> bool:
    """Return True when text is solely a standalone [FINISH_SILENTLY] marker."""
    lines = _lines(text)
    start = 0
    while start < len(lines) and not lines[start].strip():
        start += 1
    if start >= len(lines):
        return False
    first = lines[start]
    if _is_indented_code(first):
        return False
    if first.strip() == FINISH_SILENTLY_MARKER:
        return all(not line.strip() for line in lines[start + 1 :])
    match = _FENCE_OPEN_RE.match(first)
    if match is None:
        return False
    fence, info = match.group(1), match.group(2)
    matched = _match_single_marker_fence(lines, start, fence[0], len(fence), info_string=info)
    if matched is None or matched[0] != FINISH_SILENTLY_MARKER:
        return False
    end = matched[1]
    return all(not line.strip() for line in lines[end:])


def is_quiet_completion_prefix(text: str) -> bool:
    """Return True while streamed text could still resolve to [FINISH_SILENTLY]."""
    if len(text) > _MAX_QUIET_PREFIX_CHARS:
        return False
    lines = _lines(text, keepends=True)
    start = 0
    while start < len(lines) and not lines[start].strip():
        start += 1
    if start >= len(lines):
        return True
    if _is_indented_code(lines[start]):
        return False
    stripped = "".join(lines[start:]).lstrip()
    if FINISH_SILENTLY_MARKER.startswith(stripped):
        return True
    if stripped.startswith(FINISH_SILENTLY_MARKER):
        return not stripped[len(FINISH_SILENTLY_MARKER) :].strip()
    if stripped[0] in {"`", "~"}:
        # Allow an optional bare code fence wrapping only [FINISH_SILENTLY].
        first_line, sep, remainder = stripped.partition("\n")
        fence_line = first_line.rstrip("\r").rstrip()
        if not sep:
            return all(ch == stripped[0] for ch in fence_line) and len(fence_line) <= 6
        if len(fence_line) < 3 or not all(ch == stripped[0] for ch in fence_line):
            return False
        body = remainder.lstrip()
        if not body:
            return True
        if FINISH_SILENTLY_MARKER.startswith(body):
            return True
        if not body.startswith(FINISH_SILENTLY_MARKER):
            return False
        after_marker = body[len(FINISH_SILENTLY_MARKER) :]
        if not after_marker.strip():
            return True
        if "\n" not in after_marker:
            return False
        closing = after_marker.lstrip()
        close_line, close_sep, trailing = closing.partition("\n")
        close_trimmed = close_line.rstrip("\r").rstrip()
        if not close_sep:
            return all(ch == stripped[0] for ch in close_trimmed) and len(close_trimmed) <= len(fence_line) + 3
        return _fence_close(close_trimmed, stripped[0], len(fence_line)) and not trailing.strip()
    return False


def _removed_before(position: int, removed: Sequence[tuple[int, int]]) -> int:
    total = 0
    for start, end in removed:
        if end <= position:
            total += end - start
        elif start < position:
            total += position - start
            break
        else:
            break
    return total


def _standalone_marker_spans(lines: list[str], *, streaming: bool = False) -> Iterator[tuple[int, int, str | None]]:
    """Yield half-open line spans, with None for a pending streaming marker."""
    in_fence: tuple[str, int] | None = None
    index = 0
    while index < len(lines):
        line = lines[index]
        if in_fence is not None:
            if _fence_close(line, in_fence[0], in_fence[1]):
                in_fence = None
            index += 1
            continue
        if _is_indented_code(line):
            index += 1
            continue
        match = _FENCE_OPEN_RE.match(line.rstrip("\r\n"))
        if match is not None:
            fence, info = match.group(1), match.group(2)
            if matched := _match_single_marker_fence(lines, index, fence[0], len(fence), info_string=info):
                marker, end = matched
                yield index, end, marker
                index = end
                continue
            in_fence = (fence[0], len(fence))
            index += 1
            continue
        stripped = line.strip()
        is_unterminated_last = streaming and index == len(lines) - 1 and not line.endswith(("\n", "\r"))
        if stripped in _CONTROL_MARKERS:
            # Wait for line termination or stream completion before locking in a Goal badge.
            yield index, index + 1, None if is_unterminated_last else stripped
        elif is_unterminated_last:
            tail = line.lstrip()
            if tail and any(marker.startswith(tail) and len(tail) < len(marker) for marker in _CONTROL_MARKERS):
                yield index, index + 1, None
        index += 1


def has_standalone_marker(text: str, marker: str) -> bool:
    """Check for one specific control marker independently of other markers."""
    return any(found == marker for _, _, found in _standalone_marker_spans(_lines(text, keepends=True)))


def strip_control_markers_with_ranges(
    text: str, *, streaming: bool = False
) -> tuple[str, GoalMarkerKind | None, tuple[tuple[int, int], ...]]:
    """Strip standalone control markers and return removed character ranges for citation remapping."""
    lines = _lines(text, keepends=True)
    kept_indices: list[int] = []
    goal_marker: GoalMarkerKind | None = None
    previous_end = 0
    for start, end, marker in _standalone_marker_spans(lines, streaming=streaming):
        kept_indices.extend(range(previous_end, start))
        previous_end = end
        if marker == GOAL_BLOCKED_MARKER:
            goal_marker = "blocked"
        elif marker == GOAL_COMPLETE_MARKER and goal_marker != "blocked":
            goal_marker = "complete"

    if not previous_end:
        return text, None, ()
    kept_indices.extend(range(previous_end, len(lines)))

    offsets: list[tuple[int, int]] = []
    cursor = 0
    for line in lines:
        offsets.append((cursor, cursor + len(line)))
        cursor += len(line)

    while kept_indices and not lines[kept_indices[-1]].strip():
        kept_indices.pop()
    while kept_indices and not lines[kept_indices[0]].strip():
        kept_indices.pop(0)

    kept_spans: list[tuple[int, int]] = [offsets[idx] for idx in kept_indices]
    raw_cleaned = "".join(lines[idx] for idx in kept_indices)
    cleaned = raw_cleaned.rstrip("\r\n")
    if len(cleaned) < len(raw_cleaned) and kept_spans:
        trimmed = len(raw_cleaned) - len(cleaned)
        last_start, last_end = kept_spans[-1]
        kept_spans[-1] = (last_start, max(last_start, last_end - trimmed))

    removed_ranges: list[tuple[int, int]] = []
    pos = 0
    for start, end in kept_spans:
        if start > pos:
            removed_ranges.append((pos, start))
        pos = max(pos, end)
    if pos < len(text):
        removed_ranges.append((pos, len(text)))
    return cleaned, goal_marker, tuple(removed_ranges)


def strip_control_markers(text: str, *, streaming: bool = False) -> tuple[str, GoalMarkerKind | None]:
    """Strip standalone control markers without touching inline prose or multi-line code blocks."""
    cleaned, goal_marker, _ = strip_control_markers_with_ranges(text, streaming=streaming)
    return cleaned, goal_marker


def _remap_anchor_bounds(
    start: int,
    end: int,
    removed_ranges: Sequence[tuple[int, int]],
    cleaned_length: int,
) -> tuple[int, int] | None:
    new_start = max(0, min(cleaned_length, start - _removed_before(start, removed_ranges)))
    new_end = max(0, min(cleaned_length, end - _removed_before(end, removed_ranges)))
    if new_end <= new_start:
        return None
    return new_start, new_end


def remap_citations(
    citations: Sequence[Any] | None,
    removed_ranges: Sequence[tuple[int, int]],
    cleaned_length: int,
) -> list[Any] | None:
    """Shift citation anchor code-point offsets across removed control-marker spans."""
    if not citations or not removed_ranges:
        return list(citations) if citations is not None else None
    from a13n_stream_protocol.citations import Citation

    remapped: list[Any] = []
    for item in citations:
        if isinstance(item, Mapping):
            anchor = item.get("anchor")
            if isinstance(anchor, Mapping):
                start = anchor.get("start")
                end = anchor.get("end")
                if isinstance(start, int) and isinstance(end, int):
                    bounds = _remap_anchor_bounds(start, end, removed_ranges, cleaned_length)
                    new_anchor = None if bounds is None else {**anchor, "start": bounds[0], "end": bounds[1]}
                    remapped.append({**item, "anchor": new_anchor})
                    continue
            remapped.append(item)
        elif isinstance(item, Citation):
            if item.anchor is None:
                remapped.append(item)
            else:
                bounds = _remap_anchor_bounds(item.anchor.start, item.anchor.end, removed_ranges, cleaned_length)
                new_anchor = (
                    None if bounds is None else item.anchor.model_copy(update={"start": bounds[0], "end": bounds[1]})
                )
                remapped.append(item.model_copy(update={"anchor": new_anchor}))
        else:
            remapped.append(item)
    return remapped


def is_quiet_completion_tool(
    name: str | None,
    acp: object = None,
    arguments: object = None,
    *,
    acp_peer: bool = False,
) -> bool:
    """Identify root quiet-completion tool calls, including pre-#2506 wrapped ACP records."""
    if name == "finish_silently":
        if acp is None:
            return not acp_peer
        return isinstance(acp, Mapping) and acp.get("hostTool") is True
    if name == "call_mcp_tool" and arguments is not None:
        parsed: object = arguments
        if isinstance(arguments, str):
            try:
                parsed = json.loads(arguments)
            except ValueError:
                return False
        wrapped = acp_wrapped_host_tool(name, parsed)
        return wrapped is not None and wrapped[0] == "finish_silently"
    return False


def quiet_completion_part_ids(entries: Iterable[Any]) -> set[int]:
    """Return object IDs of root quiet-completion tool calls and only their paired results."""
    hidden: set[int] = set()
    pending_by_display: dict[str, tuple[str | None, str | None]] = {}
    pending_by_call: dict[str, tuple[str | None, str | None]] = {}
    for entry in entries:
        for part in entry.parts:
            extra = part.metadata.model_extra or {}
            if extra.get("a13n.acp.scope"):
                continue
            display_id = part.display_id if isinstance(part.display_id, str) and part.display_id else None
            call_id = part.tool_call_id if isinstance(part.tool_call_id, str) and part.tool_call_id else None
            tool_name = part.tool_name if isinstance(part.tool_name, str) else None
            if part.kind == "tool_call":
                acp_peer = bool(extra.get("a13n.acp.peer_tool"))
                if is_quiet_completion_tool(tool_name, extra.get("acp"), part.value, acp_peer=acp_peer):
                    hidden.add(id(part))
                    if display_id is not None:
                        pending_by_display[display_id] = (tool_name, call_id)
                    if call_id is not None:
                        pending_by_call[call_id] = (tool_name, display_id)
                else:
                    if display_id is not None:
                        removed_display = pending_by_display.pop(display_id, None)
                        if removed_display is not None and removed_display[1] is not None:
                            pending_by_call.pop(removed_display[1], None)
                    if call_id is not None:
                        removed_call = pending_by_call.pop(call_id, None)
                        if removed_call is not None and removed_call[1] is not None:
                            pending_by_display.pop(removed_call[1], None)
            elif part.kind == "tool_result":
                matched = False
                if display_id is not None and display_id in pending_by_display:
                    expected_name, linked_call = pending_by_display[display_id]
                    if expected_name == tool_name:
                        pending_by_display.pop(display_id, None)
                        if linked_call is not None:
                            pending_by_call.pop(linked_call, None)
                        matched = True
                elif call_id is not None and call_id in pending_by_call:
                    expected_name, linked_display = pending_by_call[call_id]
                    if expected_name == tool_name:
                        pending_by_call.pop(call_id, None)
                        if linked_display is not None:
                            pending_by_display.pop(linked_display, None)
                        matched = True
                elif is_quiet_completion_tool(
                    tool_name, extra.get("acp"), part.value, acp_peer=bool(extra.get("a13n.acp.peer_tool"))
                ):
                    matched = True
                if matched:
                    hidden.add(id(part))
    return hidden


def format_tui_goal_marker(marker: GoalMarkerKind) -> str:
    """Return a concise terminal status line for a stripped Goal marker."""
    return "Agent reported complete" if marker == "complete" else "Agent reported blocked"
