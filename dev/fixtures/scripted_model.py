"""A controllable OpenAI-compatible model process: each request is answered by a turn a test scripted for it.

Tests drive it over `/fixture/*`. A request takes the first scripted turn it matches: a turn scripted `to` a
marker matches the request body (or only its latest user input with `latest_user`), so concurrent agents can
get their own turns, and a `repeat` turn answers every matching request instead of being used up. A turn that `hold`s a gate answers
only after the test opens it; a request whose client disconnects first is recorded as abandoned. Every request
body is kept with what became of it, so tests can assert exactly what the model was asked.
"""

import argparse
import asyncio
import json
import time
from collections.abc import Callable
from itertools import count
from typing import Any, Literal

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

# How long a request waits for a matching turn before the fixture answers with an error.
TURN_WAIT_SECONDS = 30
POLL_SECONDS = 0.015
RUNTIME_CONTEXT = (
    "Current Environment mounts (trusted dynamic context)",
    "Tool executions requiring attention (",
    "Tool execution changes (",
    "<agent-context ",
    "<runtime-context ",
    "<memory-context ",
    "<service-context ",
    "<file-context ",
)


class ToolCall(BaseModel):
    id: str
    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)


class Turn(BaseModel):
    to: str | None = None
    latest_user: bool = False
    error_status: int | None = Field(default=None, ge=400, le=599)
    hold: str | None = None
    repeat: bool = False
    text: str | None = None
    tool_calls: list[ToolCall] = Field(default_factory=list)
    # The text streams as this many deltas, `delay` seconds apart.
    chunks: int = Field(default=1, ge=1)
    delay: float = Field(default=0, ge=0)
    pause_after_first_chunk: str | None = None


class Observed(BaseModel):
    index: int
    body: dict[str, Any]
    status: Literal["waiting", "held", "answered", "abandoned", "unscripted"] = "waiting"
    turn: int | None = None


app = FastAPI()
app.state.default_turn = None
app.state.record_requests = True
turns: dict[int, Turn] = {}
observed: list[Observed] = []
gates: dict[str, asyncio.Event] = {}
serial = count(1)


@app.get("/healthz")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/fixture/turns")
async def script(turn: Turn) -> dict[str, int]:
    turn_id = next(serial)
    turns[turn_id] = turn
    return {"id": turn_id}


@app.post("/fixture/gates/{name}")
async def open_gate(name: str) -> dict[str, str]:
    gates.setdefault(name, asyncio.Event()).set()
    return {"gate": name}


@app.get("/fixture/requests")
async def requests(marker: str | None = None) -> dict[str, list[Observed]]:
    return {"items": [item for item in observed if marker is None or marker in json.dumps(item.body)]}


def _current_generation() -> tuple[int, asyncio.Event]:
    state = app.state
    generation = getattr(state, "generation", None)
    if generation is None:
        # The SDK test fixture can supply a fresh app state with just its model settings.
        generation = state.generation = (0, asyncio.Event())
    return generation


@app.post("/fixture/reset")
async def reset() -> dict[str, str]:
    generation, reset_event = _current_generation()
    app.state.generation = (generation + 1, asyncio.Event())
    reset_event.set()
    for gate in gates.values():
        gate.set()
    turns.clear()
    observed.clear()
    gates.clear()
    app.state.default_turn = None
    app.state.record_requests = True
    return {"status": "ok"}


def _reset_response() -> JSONResponse:
    return JSONResponse({"error": {"message": "Scripted fixture was reset", "type": "server_error"}}, 503)


@app.post("/v1/chat/completions")
async def complete(request: Request):
    generation, reset_event = _current_generation()
    body = await request.json()
    if generation != _current_generation()[0]:
        return _reset_response()
    record = Observed(index=len(observed), body=body)
    if app.state.record_requests:
        observed.append(record)
    if app.state.default_turn is not None:
        turn = app.state.default_turn(body)
    else:
        text, (_, latest) = json.dumps(body), latest_user_input(body)
        turn_id = await _wait(request, lambda: _match(text, latest), reset_event, timeout=TURN_WAIT_SECONDS)
        if generation != _current_generation()[0]:
            return _reset_response()
        if turn_id is None:
            record.status = "abandoned" if await request.is_disconnected() else "unscripted"
            return JSONResponse({"error": {"message": "No scripted turn matched", "type": "server_error"}}, 503)
        turn = turns[turn_id] if turns[turn_id].repeat else turns.pop(turn_id)
        record.turn = turn_id
    if turn.hold is not None:
        record.status = "held"
        gate = gates.setdefault(turn.hold, asyncio.Event())
        opened = await _wait(request, gate.is_set, reset_event, timeout=None)
        if generation != _current_generation()[0]:
            return _reset_response()
        if not opened:
            record.status = "abandoned"
            return JSONResponse({"error": {"message": "The client left", "type": "server_error"}}, 503)
    record.status = "answered"
    if turn.error_status is not None:
        kind = "server_error" if turn.error_status >= 500 else "invalid_request_error"
        return JSONResponse(
            {"error": {"message": "Intentional scripted model failure", "type": kind}}, turn.error_status
        )
    if not body.get("stream"):
        return _message(turn)
    usage = bool(body.get("stream_options", {}).get("include_usage"))
    return StreamingResponse(
        _stream(turn, include_usage=usage, reset_event=reset_event), media_type="text/event-stream"
    )


def latest_user_input(body: dict[str, Any]) -> tuple[int, str]:
    """Index and text of the latest user message, excluding automatic runtime context."""
    messages = body.get("messages", [])
    for index in range(len(messages) - 1, -1, -1):
        entry = messages[index]
        if entry["role"] != "user":
            continue
        content = entry.get("content") or []
        parts = [content] if isinstance(content, str) else [part.get("text", "") for part in content]
        if text := "\n".join(part for part in parts if part and not part.startswith(RUNTIME_CONTEXT)):
            return index, text
    return -1, ""


def _match(body: str, latest: str) -> int | None:
    return next(
        (key for key, turn in turns.items() if turn.to is None or turn.to in (latest if turn.latest_user else body)),
        None,
    )


async def _wait[T](
    request: Request, ready: Callable[[], T], reset_event: asyncio.Event, *, timeout: float | None
) -> T | None:
    """Poll `ready()` until it is truthy; None when the client disconnects or the timeout passes.

    Disconnection is checked first, so a request whose client is gone never takes a turn meant for its retry.
    """
    deadline = None if timeout is None else time.monotonic() + timeout
    while not await request.is_disconnected() and not reset_event.is_set():
        if value := ready():
            return value
        if deadline is not None and time.monotonic() > deadline:
            return None
        await _wait_for_reset(reset_event, POLL_SECONDS)
    return None


async def _wait_for_reset(reset_event: asyncio.Event, seconds: float) -> None:
    try:
        async with asyncio.timeout(seconds):
            await reset_event.wait()
    except TimeoutError:
        pass


USAGE = {"prompt_tokens": 12, "completion_tokens": 5, "total_tokens": 17}


def _chunk(delta: dict[str, Any] | None, finish: str | None = None, *, usage: bool = False) -> str:
    choices = [] if delta is None else [{"index": 0, "delta": delta, "finish_reason": finish}]
    chunk: dict[str, Any] = {
        "id": "chatcmpl-scripted",
        "object": "chat.completion.chunk",
        "created": int(time.time()),
        "model": "scripted",
        "choices": choices,
    }
    if usage:
        chunk["usage"] = USAGE
    return f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n"


def _calls(turn: Turn) -> list[dict[str, Any]]:
    return [
        {"id": call.id, "type": "function", "function": {"name": call.name, "arguments": json.dumps(call.arguments)}}
        for call in turn.tool_calls
    ]


async def _stream(turn: Turn, *, include_usage: bool, reset_event: asyncio.Event | None = None):
    def was_reset() -> bool:
        return reset_event is not None and reset_event.is_set()

    if was_reset():
        return
    # Capture the gate before yielding so a reset can wake this stream rather than a new one.
    gate = (
        gates.setdefault(turn.pause_after_first_chunk, asyncio.Event())
        if turn.pause_after_first_chunk is not None
        else None
    )
    yield _chunk({"role": "assistant", "content": ""})
    if was_reset():
        return
    if turn.tool_calls:
        yield _chunk({"tool_calls": [{"index": index, **call} for index, call in enumerate(_calls(turn))]})
        if was_reset():
            return
        yield _chunk({}, "tool_calls")
    else:
        text = turn.text or ""
        size = -(-len(text) // turn.chunks) or 1
        for offset in range(0, len(text), size):
            if offset and turn.delay:
                if reset_event is None:
                    await asyncio.sleep(turn.delay)
                else:
                    await _wait_for_reset(reset_event, turn.delay)
            if was_reset():
                return
            yield _chunk({"content": text[offset : offset + size]})
            if offset == 0 and gate is not None:
                await gate.wait()
        if was_reset():
            return
        yield _chunk({}, "stop")
    if include_usage and not was_reset():
        yield _chunk(None, usage=True)
    if not was_reset():
        yield "data: [DONE]\n\n"


def _message(turn: Turn) -> dict[str, Any]:
    message: dict[str, Any] = {"role": "assistant", "content": None if turn.tool_calls else turn.text or ""}
    if turn.tool_calls:
        message["tool_calls"] = _calls(turn)
    return {
        "id": "chatcmpl-scripted",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": "scripted",
        "choices": [{"index": 0, "message": message, "finish_reason": "tool_calls" if turn.tool_calls else "stop"}],
        "usage": USAGE,
    }


if __name__ == "__main__":
    from .process import add_listener_arguments, serve_fixture

    parser = argparse.ArgumentParser(description=__doc__)
    add_listener_arguments(parser)
    args = parser.parse_args()
    serve_fixture(app, fd=args.fd, shared_socket=args.shared_socket)
