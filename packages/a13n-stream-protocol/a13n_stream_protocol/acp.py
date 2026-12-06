"""Project one ACP turn into the shared AG-UI display stream."""

import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from a13n_harness._json import redact_json
from a13n_harness.acp import AcpUpdate, acp_host_tool_name
from a13n_harness.acp.profile import PROFILE
from a13n_harness.tools.diagnostics import SYSTEM_FAILURE_METADATA_KEY
from acp import schema

from .citations import TEXT_CITATIONS_EVENT, project_citations

MAX_COMPACTION_SUMMARY_BYTES = 64 * 1024


def _bound_utf8(text: str, limit: int = MAX_COMPACTION_SUMMARY_BYTES) -> str:
    if len(text) <= limit // 4:
        return text
    encoded = text.encode("utf-8")
    if len(encoded) <= limit:
        return text
    return encoded[:limit].decode("utf-8", errors="ignore")


def _content_block_text(block: object) -> str:
    if isinstance(block, schema.TextContentBlock):
        return block.text
    if isinstance(block, schema.EmbeddedResourceContentBlock) and isinstance(
        block.resource, schema.TextResourceContents
    ):
        return block.resource.text
    return ""


@dataclass
class _Tool:
    metadata: dict[str, Any] = field(default_factory=dict)
    arguments_sent: bool = False
    result: Any = None


@dataclass
class _Compaction:
    status: str = "in_progress"
    summary: str = ""
    error: str | None = None


class AcpRunStream:
    """Pass ``update`` as the binding observer; the host owns run settlement."""

    def __init__(
        self,
        thread_id: str,
        run_id: str,
        emit: Callable[[dict[str, Any]], None],
        *,
        child_session_id: str | None = None,
    ) -> None:
        self.thread_id = thread_id
        self.run_id = run_id
        self.emit = emit
        self.child_session_id = child_session_id
        self.final_text = ""
        self.last_text = ""
        self._message: tuple[str, str] | None = None
        self._peer_message_id: str | None = None
        self._peer_messages: dict[str, str] = {}
        self._sequence = 0
        self._tools: dict[str, _Tool] = {}
        self._host_tools: set[str] = set()
        self._completed: set[str] = set()
        self._compactions: dict[str, _Compaction] = {}
        self._started = self._finished = False

    def _event(self, event_type: str, **fields: Any) -> None:
        if self.child_session_id is not None:
            fields.setdefault("subagentRunId", self.child_session_id)
        self.emit({"type": event_type, "timestamp": round(time.time() * 1000), **fields})

    def start(self) -> None:
        if not self._started:
            self._started = True
            if self.child_session_id is None:
                self._event("RUN_STARTED", threadId=self.thread_id, runId=self.run_id)

    def _close_message(self) -> None:
        if self._message is not None:
            kind, message_id = self._message
            self._event(f"{kind}_END", messageId=message_id)
            self._message = None

    def split_reply(self) -> None:
        """Start a new reply after an injection without settling active tools."""
        self._close_message()
        self.last_text = ""

    def settle_prompt(self) -> None:
        """Close the current prompt's display without settling the Run."""
        self._close_message()
        for call_id, tool in tuple(self._tools.items()):
            self._close_tool(call_id, tool, failed=True)

    def reset_reply(self) -> None:
        """Keep streamed history while starting a new candidate reply."""
        self.settle_prompt()
        self.last_text = ""

    def _chunk(self, kind: str, text: str, peer_message_id: str | None) -> None:
        if not text:
            return
        if self._message is None or self._message[0] != kind or self._peer_message_id != peer_message_id:
            self._close_message()
            self._sequence += 1
            namespace = self.child_session_id or self.run_id
            message_id = f"{namespace}:message:{self._sequence}"
            self._peer_message_id = peer_message_id
            if peer_message_id and len(peer_message_id) <= 256:
                if len(self._peer_messages) >= 256:
                    self._peer_messages.pop(next(iter(self._peer_messages)))
                self._peer_messages[peer_message_id] = message_id
            self._message = kind, message_id
            role = "assistant" if kind == "TEXT_MESSAGE" else "reasoning"
            self._event(f"{kind}_START", messageId=message_id, role=role)
        self._event(f"{kind}_CONTENT", messageId=self._message[1], delta=text)

    def update(self, update: AcpUpdate) -> None:
        if self._finished:
            return
        self.start()
        if isinstance(update, schema.AgentMessageChunk) and isinstance(update.content, schema.TextContentBlock):
            if update.content.text:
                if (
                    self._message is None
                    or self._message[0] != "TEXT_MESSAGE"
                    or self._peer_message_id != update.message_id
                ):
                    self.last_text = ""
                self.last_text += update.content.text
                self.final_text += update.content.text
                self._chunk("TEXT_MESSAGE", update.content.text, update.message_id)
            extension = (update.field_meta or {}).get(PROFILE)
            if isinstance(extension, dict) and isinstance(items := extension.get("citations"), list):
                if (
                    update.message_id is not None
                    and (message_id := self._peer_messages.get(update.message_id)) is not None
                ):
                    citations = project_citations(items)
                    replace = extension.get("replace") is True
                    if citations or (replace and not items):
                        self._event(
                            "CUSTOM",
                            name=TEXT_CITATIONS_EVENT,
                            value={
                                "event": {
                                    "message_id": message_id,
                                    "citations": [item.model_dump(mode="json") for item in citations],
                                    "replace": replace,
                                },
                            },
                        )
        elif isinstance(update, schema.AgentThoughtChunk) and isinstance(update.content, schema.TextContentBlock):
            self._chunk("REASONING_MESSAGE", update.content.text, update.message_id)
        elif isinstance(update, schema.ToolCallStart | schema.ToolCallProgress):
            self._tool(update)
        elif isinstance(update, schema.AgentPlanUpdate | schema.AgentPlanContentUpdate | schema.AgentPlanRemovedUpdate):
            self._event(
                "CUSTOM", name="a13n.acp.plan", value=update.model_dump(mode="json", by_alias=True, exclude_none=True)
            )
        elif isinstance(update, schema.UsageUpdate):
            value: dict[str, Any] = {"used": update.used, "size": update.size}
            if update.cost is not None:
                value["cost"] = update.cost.model_dump(mode="json", include={"amount", "currency"})
            self._event("CUSTOM", name="a13n.acp.usage", value=value)
        elif isinstance(update, schema.SessionUpdateNotice):
            self._event(
                "CUSTOM",
                name="a13n.acp.notice",
                value=redact_json(
                    {
                        "severity": update.severity,
                        "title": _bound_utf8(update.title, 1024),
                        "description": _bound_utf8(update.description, 4096)
                        if update.description is not None
                        else None,
                    }
                ),
            )
        elif isinstance(update, schema.SessionUpdateSubagentUpdate):
            self._event(
                "CUSTOM",
                name="a13n.acp.subagent",
                value=update.model_dump(
                    mode="json",
                    by_alias=True,
                    include={"session_id", "title", "state"},
                    exclude_none=True,
                ),
            )
        elif isinstance(
            update,
            (
                schema.SessionUpdatePromptSuggestionsUpdate,
                schema.SessionUpdateCursorUpdate,
                schema.SessionUpdateSessionMessage,
                schema.SessionUpdateSessionMessageChunk,
            ),
        ):
            value = update.model_dump(mode="json", by_alias=True, exclude={"field_meta"}, exclude_none=True)
            if len(json.dumps(value, ensure_ascii=False).encode()) <= MAX_COMPACTION_SUMMARY_BYTES:
                self._event("CUSTOM", name="a13n.acp." + update.session_update, value=redact_json(value))
        elif isinstance(update, schema.SessionUpdateCompactionUpdate):
            self._compaction_update(update)
        elif isinstance(update, schema.SessionUpdateCompactionSummaryChunk):
            self._compaction_chunk(update)
        # Authored input comes from the host. ACP user chunks may echo hidden context.

    def _emit_compaction(self, compaction_id: str, state: _Compaction) -> None:
        payload: dict[str, Any] = {"compactionId": compaction_id, "status": state.status}
        if state.summary:
            payload["summary"] = state.summary
        if state.error:
            payload["error"] = state.error
        self._event("CUSTOM", name="a13n.acp.compaction", value=payload)

    def _compaction_update(self, update: schema.SessionUpdateCompactionUpdate) -> None:
        self._close_message()
        state = self._compactions.setdefault(update.compaction_id, _Compaction())
        state.status = update.status
        if update.summary is not None:
            parts = [text for block in update.summary if (text := _content_block_text(block))]
            state.summary = _bound_utf8("\n".join(parts))
        if update.error is not None:
            state.error = update.error
        elif update.status == "completed":
            state.error = None
        self._emit_compaction(update.compaction_id, state)
        if update.status == "completed":
            self._event("CUSTOM", name="a13n.acp.usage", value={"cleared": True})

    def _compaction_chunk(self, update: schema.SessionUpdateCompactionSummaryChunk) -> None:
        self._close_message()
        state = self._compactions.setdefault(update.compaction_id, _Compaction())
        text = _content_block_text(update.content)
        if text:
            state.summary = _bound_utf8(state.summary + text)
        self._emit_compaction(update.compaction_id, state)

    def mark_host_tool(self, call_id: str) -> None:
        """Identify an ACP call matched to a Host invocation in either arrival order."""
        self._host_tools.add(call_id)
        if (tool := self._tools.get(call_id)) is not None:
            tool.metadata["hostTool"] = True
            self._event("CUSTOM", name="a13n.acp.tool", value={"toolCallId": call_id, **tool.metadata})

    def _tool(self, update: schema.ToolCallStart | schema.ToolCallProgress) -> None:
        self._close_message()
        call_id = update.tool_call_id
        if call_id in self._completed:
            return
        new = call_id not in self._tools
        tool = self._tools.setdefault(call_id, _Tool())
        values = update.model_dump(mode="json", by_alias=True, exclude_none=True)
        tool.metadata.update(
            {key: values[key] for key in ("title", "kind", "status", "locations", "content") if key in values}
        )
        if new:
            title = update.title or "Tool"
            name = update.name or title.removeprefix("Run ")
            canonical = acp_host_tool_name(name)
            if canonical != name or call_id in self._host_tools:
                tool.metadata["hostTool"] = True
            self._event(
                "TOOL_CALL_START",
                toolCallId=call_id,
                toolCallName=canonical if canonical != name else update.name or title,
            )
        if not tool.arguments_sent and update.raw_input is not None:
            tool.arguments_sent = True
            self._event("TOOL_CALL_ARGS", toolCallId=call_id, delta=json.dumps(values["rawInput"], ensure_ascii=False))
        if update.raw_output is not None:
            tool.result = values["rawOutput"]
        if tool.metadata:
            self._event("CUSTOM", name="a13n.acp.tool", value={"toolCallId": call_id, **tool.metadata})
        if update.status in {"completed", "failed"}:
            self._close_tool(call_id, tool, failed=update.status == "failed")

    def _close_tool(self, call_id: str, tool: _Tool, *, failed: bool) -> None:
        del self._tools[call_id]
        self._completed.add(call_id)
        self._event("TOOL_CALL_END", toolCallId=call_id)
        result = tool.result
        if result is None:
            result = "\n".join(
                entry["content"]["text"]
                for entry in tool.metadata.get("content", [])
                if entry["type"] == "content" and entry["content"]["type"] == "text"
            )
        if not isinstance(result, str):
            result = json.dumps(result, ensure_ascii=False)
        self._event(
            "TOOL_CALL_RESULT",
            messageId=f"{self.run_id}:{call_id}:result",
            role="tool",
            toolCallId=call_id,
            content=result,
            **({"metadata": {SYSTEM_FAILURE_METADATA_KEY: True}} if failed else {}),
        )

    def finish(self, *, error: str | None = None) -> None:
        if self._finished:
            return
        self.start()
        self._finished = True
        self.settle_prompt()
        # Only the root owns the AG-UI Run lifecycle. A child has its own ACP state.
        if self.child_session_id is not None:
            return
        if error is not None:
            self._event("RUN_ERROR", message=error)
        else:
            self._event("RUN_FINISHED", threadId=self.thread_id, runId=self.run_id)
