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
from a13n_harness_ui.tool_evidence import file_locations, local_path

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


@dataclass(slots=True)
class AcpTool:
    call_id: str
    name: str
    roots: dict[str, Path]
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
    title: str | None = None
    kind: ToolKind | None = None
    terminal_preview: dict[str, Any] | None = None
    media: list[ContentToolCallContent] = field(default_factory=list)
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
        if self.title is None and isinstance(self.raw_input, dict):
            if isinstance(path := self.raw_input.get("file_path"), str) and self.roots:
                self.title = f"{self.name.replace('_', ' ').capitalize()} {Path(path).name}"[:128]

    def add_location(self, alias: Any, path_value: Any, *, line: Any = None) -> None:
        if len(self.locations) >= 8 or (path := local_path(self.roots, alias, path_value)) is None:
            return
        line = line if type(line) is int and line > 0 else None
        candidate = ToolCallLocation(path=path, line=line)
        if candidate not in self.locations:
            self.locations.append(candidate)

    def applied_edit(self, value: dict[str, Any]) -> None:
        self.add_location(value.get("alias"), value.get("file_path"))
        before, after = value.get("before"), value.get("after")
        if not isinstance(before, str) or not isinstance(after, str):
            self.truncated = True
            return
        if (path := local_path(self.roots, value.get("alias"), value.get("file_path"))) is None:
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
        if isinstance(value, dict) and tool_kind(self.name, self.tool_id) == "execute":
            preview = {}
            for lane in ("stdout", "stderr"):
                if isinstance(output := value.get(lane), dict) and isinstance(text := output.get("text"), str):
                    preview[lane], _ = json_preview(text, limit=4096)
            if isinstance(status := value.get("status"), dict):
                preview["status"], _ = json_preview(status, limit=2048)
            if preview:
                self.terminal_preview = preview
        self.output, self.output_truncated = json_preview(value, limit=_INLINE_BYTES // 4, decode_json_text=True)
        self.truncated |= self.output_truncated
        if self.tool_id and self.tool_id.startswith("filesystem.") and isinstance(self.output, dict):
            for location in file_locations(self.output, self.roots):
                self.add_location(location.alias, location.path, line=location.line)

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
            "terminalPreview": self.terminal_preview,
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
        content: list[FileEditToolCallContent | ContentToolCallContent | ToolCallContentSession] = [*self.media]
        if self.link_child and self.child_session_id:
            content.append(ToolCallContentSession(session_id=self.child_session_id))
        if self.diff is not None:
            content.append(self.diff)
        if self.output is not None and self.output != "":
            text = self.output if isinstance(self.output, str) else json.dumps(self.output, ensure_ascii=False)
            content.append(ContentToolCallContent(content=TextContentBlock(type="text", text=text)))
        return fields | {
            "name": self.name,
            "title": self.title or self.name.replace("_", " ").capitalize()[:128],
            "kind": self.kind or tool_kind(self.name, self.tool_id),
            "raw_input": self.raw_input,
            "raw_output": self.output,
            "locations": self.locations or None,
            "content": content or None,
        }

    def start(self, *, metadata: dict[str, Any] | None = None) -> ToolCallStart:
        return ToolCallStart(**self.fields(metadata=metadata))

    def approval(self, metadata: dict[str, Any]) -> ToolCallUpdate:
        return ToolCallUpdate(**self.fields(metadata=metadata))
