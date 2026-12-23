"""ACP projection of public tool arguments, outcomes, and confirmed file changes."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from acp.schema import (
    ContentToolCallContent,
    FileEditToolCallContent,
    TextContentBlock,
    ToolCallContentSession,
    ToolCallLocation,
    ToolCallStart,
    ToolCallStatus,
    ToolCallUpdate,
    ToolKind,
)

from a13n_harness_ui.public_tool_values import public_tool_value
from a13n_harness_ui.session_mcp import PROFILE

_INLINE_BYTES = 32 * 1024


def json_preview(value: Any, *, limit: int = _INLINE_BYTES, decode_json_text: bool = False) -> tuple[Any, bool]:
    """Truncate by encoded wire bytes and avoid exposing a partial JSON object as raw input."""
    if decode_json_text and isinstance(value, str):
        original = value
        if value.lstrip().startswith(("{", "[")):
            try:
                value = json.loads(value)
            except (ValueError, RecursionError):
                # A bounded display copy can stop mid-object. Its unfinished
                # fields cannot be validated or redacted reliably.
                return None, bool(original)
    try:
        value = public_tool_value(value)
        if json_size(value) <= limit:
            return value, False
        if isinstance(value, str) and limit >= 2:
            return _json_string_prefix(value, limit), True
        return None, True
    except (TypeError, ValueError, RecursionError):
        return None, True


def json_size(value: Any) -> int:
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode())


def _json_string_prefix(value: str, limit: int) -> str:
    low, high = 0, min(len(value), limit - 2)
    while low < high:
        mid = (low + high + 1) // 2
        if json_size(value[:mid]) <= limit:
            low = mid
        else:
            high = mid - 1
    return value[:low]


def tool_kind(name: str, tool_id: str | None = None) -> ToolKind:
    prefix, _, leaf = (tool_id or name).rpartition(".")
    if prefix in {"filesystem", "environment.files"} or not prefix:
        match leaf:
            case "view" | "read" | "read_file" | "read_text_file" | "ls":
                return "read"
            case "write" | "edit" | "multi_edit" | "write_file" | "write_text_file" | "mkdir" | "copy":
                return "edit"
            case "delete" | "remove" | "delete_file":
                return "delete"
            case "move" | "rename":
                return "move"
            case "glob" | "grep" | "search" | "search_files":
                return "search"
    match leaf:
        case "shell_exec" | "execute" | "codeact" | "run_command" | "bash" | "run_code":
            return "execute"
        case "fetch" | "web_fetch" | "read_url" | "http_request":
            return "fetch"
        case "search" | "web_search" | "search_tools":
            return "search"
        case "think":
            return "think"
        case _:
            return "other"


def client_path(value: object, roots: tuple[Path, ...]) -> str | None:
    if not roots or not isinstance(value, str) or len(value) > 4096 or "\x00" in value:
        return None
    path = Path(value)
    # Resolve relative paths from cwd; only captured direct-local roots are client-visible.
    try:
        resolved = (roots[0] / path).resolve()
    except (OSError, RuntimeError, ValueError):
        return None
    return str(resolved) if any(resolved.is_relative_to(root) for root in roots) else None


@dataclass(slots=True)
class AcpTool:
    call_id: str
    name: str
    roots: tuple[Path, ...]
    tool_id: str | None = None
    display_id: str | None = None
    started_at: datetime | None = None
    status: ToolCallStatus = "pending"
    raw_input: Any = None
    locations: list[ToolCallLocation] = field(default_factory=list)
    truncated: bool = False
    output_truncated: bool = False
    sent: bool = False
    duration_ms: int | None = None
    outcome: str | None = None
    output: Any = None
    diff: FileEditToolCallContent | None = None
    child_session_id: str | None = None
    subagent_execution_id: str | None = None
    link_child: bool = False
    saved_output_target: dict[str, Any] | None = None
    _argument_chunks: bytearray | None = field(default_factory=bytearray)

    def append_argument(self, delta: str) -> None:
        if self._argument_chunks is not None:
            encoded = delta.encode("utf-8")
            if len(self._argument_chunks) + len(encoded) <= _INLINE_BYTES:
                self._argument_chunks.extend(encoded)
            else:
                self._argument_chunks = None
                self.truncated = True

    def complete_arguments(self) -> None:
        if self._argument_chunks:
            self.argument(self._argument_chunks.decode("utf-8"))
        self._argument_chunks = None

    def argument(self, value: Any) -> None:
        self.raw_input, clipped = json_preview(value, decode_json_text=True)
        self.truncated |= clipped
        if isinstance(value := self.raw_input, dict) and tool_kind(self.name, self.tool_id) in {
            "read",
            "edit",
            "move",
            "delete",
            "search",
        }:
            for key in ("file_path", "path", "source", "destination"):
                self.add_location(value.get(key), line=value.get("offset") if key in {"file_path", "path"} else None)

    def add_location(self, path_value: Any, *, line: Any = None) -> None:
        if len(self.locations) >= 8 or (path := client_path(path_value, self.roots)) is None:
            return
        line = line if type(line) is int and line > 0 else None
        candidate = ToolCallLocation(path=path, line=line)
        if candidate not in self.locations:
            self.locations.append(candidate)

    def applied_edit(self, value: dict[str, Any]) -> None:
        self.add_location(value.get("file_path"))
        before, after = value.get("before"), value.get("after")
        if not isinstance(before, str) or not isinstance(after, str):
            self.truncated = True
            return
        if (path := client_path(value.get("file_path"), self.roots)) is None:
            return
        if json_size([before, after]) > _INLINE_BYTES:
            self.truncated = True
            return
        self.diff = FileEditToolCallContent(path=path, old_text=before, new_text=after)

    def finish(self, value: Any, *, outcome: str, ended_at: datetime | None = None) -> None:
        self.outcome = outcome
        self.status = "completed" if outcome == "success" else "failed"
        if ended_at is not None and self.started_at is not None:
            self.duration_ms = max(0, int((ended_at - self.started_at).total_seconds() * 1000))
        self.output, self.output_truncated = json_preview(value, limit=_INLINE_BYTES // 4, decode_json_text=True)
        self.truncated |= self.output_truncated
        if isinstance(value := self.output, dict) and tool_kind(self.name, self.tool_id) in {
            "read",
            "edit",
            "move",
            "delete",
            "search",
        }:
            self.add_location(value.get("file_path"))
            if isinstance(matches := value.get("matches"), list):
                for match in matches[:8]:
                    if isinstance(match, dict):
                        self.add_location(match.get("file_path"), line=match.get("line_number"))

    def fields(self, *, only_status: bool = False, metadata: dict[str, Any] | None = None) -> dict[str, Any]:
        extra = {
            "displayId": self.display_id,
            "toolId": self.tool_id,
            "outcome": self.outcome,
            "durationMs": self.duration_ms,
            "truncated": True if self.truncated else None,
            "savedOutputTarget": self.saved_output_target,
            "subagentExecutionId": self.subagent_execution_id,
            "childSessionId": self.child_session_id,
            **(metadata or {}),
        }
        meta = {key: value for key, value in extra.items() if value is not None}
        fields: dict[str, Any] = {
            "tool_call_id": self.call_id,
            "status": self.status,
            "field_meta": {PROFILE: meta} if meta else None,
        }
        if only_status:
            return fields
        content: list[FileEditToolCallContent | ContentToolCallContent | ToolCallContentSession] = []
        if self.link_child and self.child_session_id:
            content.append(ToolCallContentSession(session_id=self.child_session_id))
        if self.diff is not None:
            content.append(self.diff)
        elif isinstance(self.output, str) and self.output:
            content.append(ContentToolCallContent(content=TextContentBlock(type="text", text=self.output)))
        return fields | {
            "name": self.name,
            "title": self.name.replace("_", " ")[:128],
            "kind": tool_kind(self.name, self.tool_id),
            "raw_input": self.raw_input,
            "raw_output": self.output,
            "locations": self.locations or None,
            "content": content or None,
        }

    def start(self) -> ToolCallStart:
        return ToolCallStart(**self.fields())

    def approval(self, metadata: dict[str, Any]) -> ToolCallUpdate:
        return ToolCallUpdate(**self.fields(metadata=metadata))
