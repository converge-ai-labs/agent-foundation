import asyncio
import json
from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any, cast

import pytest
from fastapi import Request

from dev.fixtures import scripted_model as fixture
from dev.sdk_env import model


def user(text: str) -> dict:
    return {"role": "user", "content": text}


def test_default_is_chunked_and_ignores_historical_triggers(monkeypatch):
    async def no_sleep(_seconds: float) -> None:
        return None

    monkeypatch.setattr(fixture.asyncio, "sleep", no_sleep)
    turn = model.next_turn({"messages": [user("[fail]"), user("say hello"), user("<service-context [tool]")]})

    async def collect() -> list[str]:
        stream: AsyncIterator[str] = fixture._stream(turn, include_usage=False)
        return [frame async for frame in stream]

    content = [json.loads(frame[6:])["choices"][0]["delta"].get("content") for frame in asyncio.run(collect())[:-1]]
    chunks = [text for text in content if text]
    assert len(chunks) > 1 and "".join(chunks) == model.HELLO


def test_json_is_structured_output_tool():
    [call] = model.next_turn({"messages": [user("[json]")]}).tool_calls
    assert (call.name, call.arguments) == (model.JSON_TOOL, {"ok": True, "answer": 42})


@pytest.mark.parametrize(
    ("prompt", "name", "expected"),
    [("[tool]", model.BLOCKING_TOOL, "Reviewed: done"), ("[async_tool]", model.ASYNC_TOOL, "Async review requested.")],
)
def test_tool_turn_waits_for_its_own_result(prompt, name, expected):
    body = {"messages": [user(prompt), {"role": "tool", "tool_call_id": "other_call", "content": "ignore me"}]}
    [call] = model.next_turn(body).tool_calls
    assert call.name == name
    body["messages"].extend(
        [
            {"role": "assistant", "tool_calls": [{"id": call.id, "function": {"name": call.name}}]},
            {"role": "tool", "tool_call_id": call.id, "content": "done"},
        ]
    )
    assert model.next_turn(body).text == expected
    body["messages"].append(user("Hello again"))
    assert model.next_turn(body).text == model.HELLO


def request(prompt: str) -> Request:
    class ModelRequest:
        async def json(self) -> dict[str, Any]:
            return {"messages": [user(prompt)]}

        async def is_disconnected(self) -> bool:
            return False

    return cast(Request, ModelRequest())


@pytest.fixture
def sdk_model_state(monkeypatch):
    monkeypatch.setattr(fixture.app, "state", SimpleNamespace(record_requests=False, default_turn=model.next_turn))


@pytest.mark.usefixtures("sdk_model_state")
def test_hold_waits_for_gate(monkeypatch):
    monkeypatch.setattr(fixture, "gates", {})
    monkeypatch.setattr(fixture, "POLL_SECONDS", 0.001)

    async def hold() -> None:
        waiting = asyncio.create_task(fixture.complete(request("[hold]")))
        try:
            await asyncio.sleep(0)  # Let the coroutine enter the gate before opening it.
            assert not waiting.done() and model.HOLD_GATE in fixture.gates
            await fixture.open_gate(model.HOLD_GATE)
            response = await asyncio.wait_for(waiting, 1)
            assert response["choices"][0]["message"]["content"] == model.HELLO
        finally:
            waiting.cancel()

    asyncio.run(hold())


@pytest.mark.usefixtures("sdk_model_state")
def test_fail_is_immediate_provider_error():

    async def fail() -> None:
        response = await asyncio.wait_for(fixture.complete(request("[fail]")), 1)
        assert response.status_code == 400

    asyncio.run(fail())


def test_manual_fixture_can_opt_in_to_latest_user_matching(monkeypatch):
    monkeypatch.setattr(
        fixture, "turns", {1: fixture.Turn(to="marker", latest_user=True), 2: fixture.Turn(to="marker")}
    )
    assert fixture._match("history has marker", "new input") == 2
    assert fixture._match("new input has marker", "new input has marker") == 1
