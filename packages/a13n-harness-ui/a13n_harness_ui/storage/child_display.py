"""Map retained child observations to the shared display writer."""

from datetime import datetime
from typing import Literal

from a13n_stream_protocol.display import Item, ItemKind
from pydantic import JsonValue

from a13n_harness_ui.display_history import DisplayHistory
from a13n_harness_ui.errors import ObjectIntegrityError

from .continuations import DisplayPayload, PagedDisplay
from .contracts import EXPIRED_CHILD_SOURCE_PREFIX, CompactChildDisplay
from .display_pages import read_page, read_value
from .objects import ImmutableObjectStore, ObjectRef


async def read_child_outcome(objects: ImmutableObjectStore, ref: ObjectRef, execution_id: str) -> PagedDisplay:
    display = (await objects.read_model(ref, DisplayPayload)).root
    if not isinstance(display, PagedDisplay) or display.checkpoint_id != EXPIRED_CHILD_SOURCE_PREFIX + execution_id:
        raise ObjectIntegrityError("Child outcome belongs to another execution.", code="object_payload_incompatible")
    return display


async def child_outcome_answer(objects: ImmutableObjectStore, ref: ObjectRef, execution_id: str) -> str | None:
    """Resolve the final answer through the verified receipt's display content edge."""
    display = await read_child_outcome(objects, ref, execution_id)
    # The receipt has no history prefix and writes the final answer last.
    pointer = await anext(display.view(objects).pages(reverse=True), None)
    if pointer is None:
        return None
    page = await read_page(objects, pointer)
    item = page.items[-1]
    if item.content.get("child_final") is not True:
        return None
    value = item.content.get("text")
    if (public := item.content_refs.get("text")) is not None:
        edge = next((edge for edge in page.fields.get(item.id, ()) if edge.field == "text"), None)
        if edge is None:
            raise ObjectIntegrityError("Child outcome answer is missing.", code="object_payload_incompatible")
        value = await read_value(objects, edge, public)
    if not isinstance(value, str):
        raise ObjectIntegrityError("Child outcome answer is invalid.", code="object_payload_incompatible")
    return value


def child_history(display: CompactChildDisplay, run_id: str, created_at: datetime) -> DisplayHistory:
    items: list[Item] = []

    def add(kind: ItemKind, content: dict[str, JsonValue], state: Literal["completed", "failed"] = "completed") -> None:
        position = len(items) + 1
        items.append(
            Item(
                id=f"child:{run_id}:{position}",
                ordinal=position,
                kind=kind,
                state=state,
                started_at=created_at,
                first_stream_id="0-0",
                last_stream_id="0-0",
                content=content,
            )
        )

    for activity in display.activities:
        if activity.kind == "tool":
            add(
                "tool_call",
                {
                    "toolCallName": activity.tool_name,
                    "arguments": activity.arguments,
                    "result": activity.result,
                    "result_parts": list(activity.content_parts),
                    "subagentRunId": activity.subagent_run_id,
                },
            )
        elif activity.kind in ("text", "thinking"):
            add(
                "text_message" if activity.kind == "text" else "reasoning_message",
                {
                    "role": "assistant",
                    "text": activity.text,
                    "subagentRunId": activity.subagent_run_id,
                },
            )
        elif activity.kind == "failure":
            add("observation", {"type": "RUN_ERROR", "message": activity.text, "runId": run_id}, "failed")
        else:
            add("observation", {"type": "RUN_FINISHED", "runId": run_id})
    if display.mcp_apps:
        add(
            "observation", {"type": "CHILD_APPS", "mcp_apps": [app.model_dump(mode="json") for app in display.mcp_apps]}
        )
    completed: tuple[str, ...] = ()
    if display.final_answer is not None:
        add("text_message", {"role": "assistant", "text": display.final_answer, "child_final": True})
        completed = (items[-1].id,)
    return DisplayHistory(run_id=run_id, items=tuple(items), completed=completed)
