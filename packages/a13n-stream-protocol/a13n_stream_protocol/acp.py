"""Project one ACP turn into the shared AG-UI display stream."""

import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from math import isfinite
from typing import Any

from a13n_harness._json import redact_json
from a13n_harness.acp import AcpUpdate, acp_host_tool_name, acp_wrapped_host_tool
from a13n_harness.acp.profile import PROFILE
from a13n_harness.tools.diagnostics import SYSTEM_FAILURE_METADATA_KEY
from acp import schema
from pydantic import JsonValue

from .citations import TEXT_CITATIONS_EVENT, project_citations

MAX_COMPACTION_SUMMARY_BYTES = 64 * 1024
_RECEIPT_KEYS = {"type", "header", "execution_id", "tool_name", "status", "message"}
_RECEIPT_STATUSES = {"queued", "running", "succeeded", "failed", "cancelled", "lost"}


def _host_receipt(value: Any, *, host_tool: bool, failed: bool) -> Any:
    """Unwrap the exact Host MCP receipt envelope; preserve all other peer output."""
    if not host_tool or failed:
        return value
    envelope = value
    if isinstance(value, str):
        try:
            envelope = json.loads(value)
        except (ValueError, RecursionError):
            return value
        if not isinstance(envelope, dict):
            return value
    if isinstance(envelope, dict):
        if envelope.keys() != {"content", "isError"} or envelope["isError"] is not False:
            return value
        blocks = envelope["content"]
    else:
        blocks = envelope
    if not isinstance(blocks, list) or len(blocks) != 1:
        return value
    block = blocks[0]
    if (
        not isinstance(block, dict)
        or block.keys() != {"type", "text"}
        or block["type"] != "text"
        or not isinstance(block["text"], str)
    ):
        return value
    try:
        receipt = json.loads(block["text"])
    except (ValueError, RecursionError):
        return value
    if (
        isinstance(receipt, dict)
        and receipt.keys() == _RECEIPT_KEYS
        and all(isinstance(field, str) and field for field in receipt.values())
        and receipt["type"] == "tool_execution_receipt"
        and receipt["execution_id"].startswith("exec-")
        and len(receipt["execution_id"]) > len("exec-")
        and receipt["status"] in _RECEIPT_STATUSES
    ):
        return receipt
    return value


def _bound_utf8(text: str, limit: int = MAX_COMPACTION_SUMMARY_BYTES) -> str:
    if len(text) <= limit // 4:
        return text
    encoded = text.encode("utf-8")
    if len(encoded) <= limit:
        return text
    return encoded[:limit].decode("utf-8", errors="ignore")


def _without_meta(value: Any) -> Any:
    """Exclude extension payloads embedded in otherwise standard ACP model fields."""
    if isinstance(value, dict):
        return {key: _without_meta(child) for key, child in value.items() if key != "_meta"}
    if isinstance(value, list):
        return [_without_meta(child) for child in value]
    return value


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
    peer_name: str | None = None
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
        self._completed: dict[str, bool] = {}  # call ID -> failed
        self._compactions: dict[str, _Compaction] = {}
        self._started = self._finished = False

    def _event(self, event_type: str, **fields: Any) -> None:
        if self.child_session_id is not None:
            fields.setdefault("subagentRunId", self.child_session_id)
            fields.setdefault("acpSessionId", self.child_session_id)
        if event_type.startswith("TOOL_CALL_"):
            fields["acpPeerTool"] = True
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
            provenance = {"acpReasoningSummary": True} if kind == "REASONING_MESSAGE" else {}
            self._event(f"{kind}_START", messageId=message_id, role=role, **provenance)
        provenance = {"acpReasoningSummary": True} if kind == "REASONING_MESSAGE" else {}
        self._event(f"{kind}_CONTENT", messageId=self._message[1], delta=text, **provenance)

    def closes_text_segment(self, update: AcpUpdate) -> bool:
        """Whether this non-assistant update is a boundary for active text."""
        if isinstance(update, schema.ToolCallStart | schema.ToolCallProgress):
            return not self.has_tool(update.tool_call_id)
        if isinstance(update, schema.AgentThoughtChunk):
            return isinstance(update.content, schema.TextContentBlock) and bool(update.content.text)
        return isinstance(update, schema.SessionUpdateCompactionUpdate | schema.SessionUpdateCompactionSummaryChunk)

    def update(
        self,
        update: AcpUpdate,
        *,
        fallback_tool_name: str | None = None,
        tool_display: dict[str, Any] | None = None,
    ) -> None:
        """Project a standard update and optional Host-normalized display-only tool data."""
        if self._finished:
            return
        self.start()
        closes_segment = self.closes_text_segment(update)
        if isinstance(update, schema.AgentThoughtChunk):
            # _chunk closes active text without splitting consecutive thought chunks.
            if closes_segment and isinstance(update.content, schema.TextContentBlock):
                self._chunk("REASONING_MESSAGE", update.content.text, update.message_id)
            return
        if closes_segment:
            self._close_message()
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
        elif isinstance(update, schema.ToolCallStart | schema.ToolCallProgress):
            self._tool(update, new=closes_segment, fallback_name=fallback_tool_name, display=tool_display)
        elif isinstance(update, schema.AgentPlanUpdate | schema.AgentPlanContentUpdate | schema.AgentPlanRemovedUpdate):
            self._plan(update)
        elif isinstance(update, schema.UsageUpdate):
            value: dict[str, Any] = (
                {"used": update.used, "size": update.size} if update.used >= 0 and update.size > 0 else {}
            )
            if (
                (cost := update.cost) is not None
                and isfinite(cost.amount)
                and cost.amount >= 0
                and cost.currency.strip()
            ):
                value["cost"] = cost.model_dump(mode="json", include={"amount", "currency"})
            if value:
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
        elif isinstance(update, schema.SessionUpdateSubagentUpdate) and update.session_id:
            self._event(
                "CUSTOM",
                name="a13n.acp.subagent",
                value=redact_json(
                    _without_meta(
                        update.model_dump(
                            mode="json",
                            by_alias=True,
                            include={"session_id", "title", "description", "state"},
                            exclude_unset=True,
                        )
                    )
                ),
            )
        elif isinstance(update, schema.SessionUpdateSessionMessage | schema.SessionUpdateSessionMessageChunk):
            self._session_message(update)
        elif isinstance(
            update,
            (
                schema.SessionUpdatePromptSuggestionsUpdate,
                schema.SessionUpdateCursorUpdate,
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

    def usage_metadata(self, value: dict[str, Any]) -> None:
        """Publish optional Host-normalized peer usage coverage, separate from occupancy and cost."""
        self._event("CUSTOM", name="a13n.acp.usage_report", value=value)

    def _plan(
        self, update: schema.AgentPlanUpdate | schema.AgentPlanContentUpdate | schema.AgentPlanRemovedUpdate
    ) -> None:
        value: dict[str, Any]
        if isinstance(update, schema.AgentPlanRemovedUpdate):
            value = {"planId": update.plan_id, "type": "removed"}
        elif isinstance(update, schema.AgentPlanUpdate):
            value = {
                "type": "items",
                "entries": [entry.model_dump(mode="json", exclude={"field_meta"}) for entry in update.entries],
            }
        else:
            value = _without_meta(update.plan.model_dump(mode="json", by_alias=True, exclude_none=True))
            if isinstance(update.plan, schema.PlanUpdateMarkdown):
                value["content"] = _bound_utf8(update.plan.content, 16 * 1024)
        self._event("CUSTOM", name="a13n.acp.plan", value=redact_json(value))

    def _session_message(
        self, update: schema.SessionUpdateSessionMessage | schema.SessionUpdateSessionMessageChunk
    ) -> None:
        value: dict[str, JsonValue]
        if isinstance(update, schema.SessionUpdateSessionMessageChunk):
            text = _content_block_text(update.content)
            if not text:
                return
            value = {"messageId": update.message_id, "textDelta": _bound_utf8(text)}
            name = "a13n.acp.session_message_chunk"
        else:
            value = update.model_dump(
                mode="json",
                by_alias=True,
                exclude_unset=True,
                exclude={"field_meta", "session_update", "content"},
            )
            if "content" in update.model_fields_set:
                value["text"] = _bound_utf8("\n".join(filter(None, map(_content_block_text, update.content or ()))))
            name = "a13n.acp.session_message"
        self._event("CUSTOM", name=name, value=redact_json(value))

    def _emit_compaction(self, compaction_id: str, state: _Compaction) -> None:
        payload: dict[str, Any] = {"compactionId": compaction_id, "status": state.status}
        if state.summary:
            payload["summary"] = state.summary
        if state.error:
            payload["error"] = state.error
        self._event("CUSTOM", name="a13n.acp.compaction", value=payload)

    def _compaction_update(self, update: schema.SessionUpdateCompactionUpdate) -> None:
        state = self._compactions.setdefault(update.compaction_id, _Compaction())
        state.status = update.status
        if "summary" in update.model_fields_set:
            parts = [text for block in update.summary or () if (text := _content_block_text(block))]
            state.summary = _bound_utf8("\n".join(parts))
        if "error" in update.model_fields_set:
            state.error = update.error
        self._emit_compaction(update.compaction_id, state)
        if update.status == "completed":
            self._event("CUSTOM", name="a13n.acp.usage", value={"cleared": True})

    def _compaction_chunk(self, update: schema.SessionUpdateCompactionSummaryChunk) -> None:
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

    def has_tool(self, call_id: str) -> bool:
        """Return whether the call has already appeared in this stream."""
        return call_id in self._tools or call_id in self._completed

    def _tool(
        self,
        update: schema.ToolCallStart | schema.ToolCallProgress,
        *,
        new: bool,
        fallback_name: str | None,
        display: dict[str, Any] | None,
    ) -> None:
        call_id = update.tool_call_id
        completed = call_id in self._completed
        tool = _Tool() if completed else self._tools.setdefault(call_id, _Tool())
        values = update.model_dump(mode="json", by_alias=True, exclude_none=True)
        tool.metadata.update({key: values[key] for key in ("title", "kind", "status") if key in values})
        if update.locations is not None:
            tool.metadata["locations"] = [_without_meta(location) for location in values["locations"]]
        if update.content is not None:
            tool.metadata["content"] = [
                _without_meta(
                    item.model_dump(
                        mode="json", by_alias=True, exclude_none=not isinstance(item, schema.FileEditToolCallContent)
                    )
                )
                for item in update.content
            ]
        tool.peer_name = update.name or tool.peer_name
        reported_name = update.name
        if wrapped := acp_wrapped_host_tool(tool.peer_name, values.get("rawInput")):
            reported_name, values["rawInput"] = wrapped
            tool.metadata["hostTool"] = True
        elif (
            reported_name == "call_mcp_tool"
            and update.raw_input is None
            and (completed or tool.metadata.get("hostTool"))
        ):
            reported_name = None  # A status-only update can repeat the wrapper name.
        if reported_name:
            tool.metadata["name"] = reported_name
            tool.metadata.pop("fallbackName", None)
        elif fallback_name and "name" not in tool.metadata:
            tool.metadata["fallbackName"] = fallback_name
        if update.raw_input is not None:
            tool.metadata["rawInput"] = values["rawInput"]
        if display:
            tool.metadata.update(display)
        title = update.title or "Tool"
        name = reported_name or fallback_name or title.removeprefix("Run ")
        canonical = acp_host_tool_name(name)
        if canonical != name or call_id in self._host_tools or tool.metadata.get("hostTool") is True:
            self._host_tools.add(call_id)
            tool.metadata["hostTool"] = True
        if completed:
            tool.metadata.pop("status", None)
            if update.raw_output is not None:
                tool.metadata["rawOutput"] = _host_receipt(
                    values["rawOutput"],
                    host_tool=tool.metadata.get("hostTool") is True,
                    failed=self._completed[call_id] or update.status == "failed",
                )
            if tool.metadata:
                self._event("CUSTOM", name="a13n.acp.tool", value={"toolCallId": call_id, **tool.metadata})
            return
        if new:
            self._event(
                "TOOL_CALL_START",
                toolCallId=call_id,
                toolCallName=canonical if canonical != name else reported_name or fallback_name or title,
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
        self._completed[call_id] = failed
        self._event("TOOL_CALL_END", toolCallId=call_id)
        result = _host_receipt(tool.result, host_tool=tool.metadata.get("hostTool") is True, failed=failed)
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
