"""Deterministic Chat Completions peer for the disposable SDK Service."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from uuid import uuid4

if TYPE_CHECKING:
    from dev.fixtures.scripted_model import Turn

HELLO = "Hello from a13n scripted model."
JSON_TOOL = "sdk_answer"
JSON_ANSWER = {"ok": True, "answer": 42}
BLOCKING_TOOL = "local_review"
ASYNC_TOOL = "async_review"
HOLD_GATE = "sdk-hold"


def next_turn(body: dict[str, Any]) -> Turn:
    from dev.fixtures.scripted_model import Turn, latest_user_input

    index, latest = latest_user_input(body)
    if "[fail]" in latest:
        return Turn(error_status=400)
    if "[hold]" in latest:
        return Turn(hold=HOLD_GATE, text=HELLO, chunks=4, delay=0.05)
    if "[json]" in latest:
        return tool_turn(JSON_TOOL, JSON_ANSWER)
    if "[tool]" in latest or "[async_tool]" in latest:
        name = ASYNC_TOOL if "[async_tool]" in latest else BLOCKING_TOOL
        calls: set[str] = set()
        for message in body["messages"][index + 1 :]:
            if message["role"] == "assistant":
                calls.update(call["id"] for call in message.get("tool_calls", []) if call["function"]["name"] == name)
            elif message["role"] == "tool" and message.get("tool_call_id") in calls:
                text = "Async review requested." if name == ASYNC_TOOL else f"Reviewed: {message['content']}"
                return Turn(text=text, chunks=3, delay=0.05)
        return tool_turn(name, {})
    return Turn(text=HELLO, chunks=4, delay=0.05)


def tool_turn(name: str, arguments: dict[str, Any]) -> Turn:
    from dev.fixtures.scripted_model import ToolCall, Turn

    return Turn(tool_calls=[ToolCall(id=f"call_{uuid4().hex}", name=name, arguments=arguments)])


def create_app():
    from dev.fixtures.scripted_model import app

    app.state.default_turn = next_turn
    app.state.record_requests = False
    return app
