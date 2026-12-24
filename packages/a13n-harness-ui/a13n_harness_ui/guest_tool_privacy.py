"""Guest presentation of owner-only questions and retained result readers."""

from __future__ import annotations

from collections.abc import Mapping

from a13n_harness.toolsets.interaction import ASK_USER_QUESTION_ASYNC_TOOL_NAME
from a13n_stream_protocol.display import Item, ItemPatch, ItemUpdate, apply_item_patch, item_change
from pydantic import JsonValue

from a13n_harness_ui.app_cards import APP_CARD_EVENT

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
    if name in {"a13n.stream.fragment", "a13n.harness-ui.host_locations", APP_CARD_EVENT} or (
        isinstance(name, str) and name.startswith("a13n.acp.") and name != "a13n.acp.compaction"
    ):
        return True
    if name == "a13n.harness.diagnostic" and isinstance(value, dict):
        event = value.get("event")
        diagnostic = event.get("payload") if isinstance(event, dict) else None
        return isinstance(diagnostic, dict) and str(diagnostic.get("type")).startswith("codeact_")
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
    if "acpSessionId" in content:
        return None
    if item.kind == "tool_call":
        if (
            content.get("acpPeerTool")
            or "acp" in content
            or private_tool_name(content.get("toolCallName"))
            or private_tool_payload(content.get("arguments"))
            or content.get("truncated")
            # Forwarded targets are identified by the complete arguments, not a partial delta.
            or ("arguments" in content and not content.get("arguments_complete"))
            or private_tool_payload(
                {key: content[key] for key in ("value", "result", "result_parts") if key in content}
            )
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
        if "host_locations" in content:
            return item.model_copy(
                update={"content": {key: value for key, value in content.items() if key != "host_locations"}}
            )
    elif item.kind in {"text_message", "reasoning_message"}:
        if private_tool_payload(content.get("metadata")):
            return None
    elif private_tool_payload(content) or uncorrelated_tool_observation(content):
        return None
    return item


def guest_append_patch(base: Item | None, patch: ItemPatch) -> tuple[bool, ItemPatch | None]:
    """O(1) guest projection for pure text/reasoning/streaming-argument appends."""
    if base is None or len(patch.changes) != 1:
        return False, None
    change = patch.changes[0]
    if (
        not isinstance(change, ItemUpdate)
        or change.id != base.id
        or change.set
        or change.unset
        or any(key != "last_stream_id" for key in change.fields)
    ):
        return False, None
    if base.kind in {"text_message", "reasoning_message"} and all(item.path == ("text",) for item in change.append):
        return True, None if "acpSessionId" in base.content or private_tool_payload(
            base.content.get("metadata")
        ) else patch
    if (
        base.kind == "tool_call"
        and not base.content.get("arguments_complete")
        and all(item.path == ("arguments",) for item in change.append)
    ):
        # The visible row advances even when arguments are private until completion.
        if "acpSessionId" in base.content:
            return True, None
        return True, ItemPatch(changes=(change.model_copy(update={"append": ()}),)) if change.fields else None
    return False, None


def guest_changes(items: Mapping[str, Item], patch: ItemPatch) -> tuple[tuple[Item, ...], ItemPatch | None]:
    """Project both sides of a live change with the same privacy rule as snapshot replay."""
    changed = apply_item_patch(items, patch)
    changes = []
    for after in changed:
        raw_before = items.get(after.id)
        before = guest_item(raw_before) if raw_before is not None else None
        visible = guest_item(after)
        if visible is None:
            if before is None:
                continue
            # Scrub an already-published row if newly attached metadata changes visibility.
            visible = after.model_copy(update={"content": {}, "content_refs": {}})
        if (change := item_change(before, visible)) is not None:
            changes.append(change)
    return changed, ItemPatch(changes=tuple(changes)) if changes else None
