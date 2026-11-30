"""Guest presentation of owner-only questions and retained result readers."""

from __future__ import annotations

from a13n_harness.toolsets.interaction import ASK_USER_QUESTION_ASYNC_TOOL_NAME
from a13n_stream_protocol.display import Item
from pydantic import JsonValue

_PRIVATE_TOOL_NAMES = (ASK_USER_QUESTION_ASYNC_TOOL_NAME, "tool_execution_result", "tool_execution_wait")


def private_tool_name(name: JsonValue) -> bool:
    # Native, Tool Search group, and ACP MCP bridge names use the same local suffix.
    return isinstance(name, str) and name.endswith(_PRIVATE_TOOL_NAMES)


def private_tool_payload(value: JsonValue) -> bool:
    """Identify forwarded targets and Host-supplied completion input."""
    if isinstance(value, str):
        return any(name in value for name in _PRIVATE_TOOL_NAMES)
    if isinstance(value, list):
        return any(private_tool_payload(item) for item in value)
    if isinstance(value, dict):
        return value.get("source_id") == "tool_execution.completion" or any(
            private_tool_payload(item) for item in value.values()
        )
    return False


def uncorrelated_tool_observation(payload: dict[str, JsonValue]) -> bool:
    """Raw argument deltas may precede a tool's stable presentation identity."""
    name, value = payload.get("name"), payload.get("value")
    if name == "a13n.stream.fragment":
        return True
    if name in {
        "a13n.pydantic_ai.part_start",
        "a13n.pydantic_ai.part_delta",
        "a13n.pydantic_ai.part_end",
    } and isinstance(value, dict):
        event = value.get("event")
        if isinstance(event, dict):
            delta = event.get("delta")
            part = event.get("part")
            return (isinstance(delta, dict) and delta.get("part_delta_kind") == "tool_call") or (
                isinstance(part, dict) and part.get("part_kind") == "tool-call"
            )
    return False


def guest_item(item: Item) -> Item | None:
    """Strip private fields before a compact snapshot is serialized or fragmented."""
    content = item.content
    if item.kind == "tool_call":
        if (
            private_tool_name(content.get("toolCallName"))
            or private_tool_payload(content.get("arguments"))
            or (content.get("truncated"))
        ):
            return item.model_copy(
                update={
                    "content": {
                        key: content[key]
                        for key in ("toolCallId", "toolCallName", "responseGroup", "subagentRunId", "outcome")
                        if key in content
                    },
                    "content_refs": {},
                }
            )
    elif private_tool_payload(content) or uncorrelated_tool_observation(content):
        return None
    return item
