"""Map retained child observations to the shared display writer."""

from datetime import datetime
from typing import Literal

from a13n_stream_protocol.display import Item, ItemKind
from pydantic import JsonValue

from a13n_harness_ui.display_history import DisplayHistory

from .contracts import CompactChildDisplay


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
