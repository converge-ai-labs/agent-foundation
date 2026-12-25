"""No-network transport fixtures for native declarations and deterministic gold replay."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from typing import Any
from unittest.mock import patch

from a13n_harness import HarnessEvent
from pydantic_ai.messages import ModelMessage, RealtimeTurnCompleteEvent
from pydantic_ai.models import ModelRequestParameters
from pydantic_ai.realtime import RealtimeModel, RealtimeModelSettings
from pydantic_ai.realtime.codec import (
    OutputTranscript,
    RealtimeCodecEvent,
    RealtimeConnection,
    RealtimeInput,
    ResponseDone,
    TextContext,
    ToolCall,
    ToolResult,
)
from pydantic_ai.realtime.lifecycle import InferredLifecycle, LifecycleEvent, RealtimeFrame

from .arms import MAX_COMMANDS, Arm
from .desktop import MOUNT, OVERLAY_TARGETS, SnapshotDesktop
from .models import ObservedUsage, Thinking, model_adapter
from .runner import SessionPlan, evaluate, open_session
from .tasks import A11Y_DESCRIPTION, A11Y_TARGET, Scene, Step, Task, load_scenes


class Socket:
    """Script inbound provider JSON frames; capture exactly what went out on the socket."""

    def __init__(self, *greetings: dict[str, Any]) -> None:
        self.inbound: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self.sent: list[dict[str, Any]] = []
        self.probe_frames: tuple[dict[str, Any], ...] = ()
        for item in greetings:
            self.inbound.put_nowait(item)

    async def __aenter__(self) -> Socket:
        return self

    async def __aexit__(self, *exc: object) -> None:
        pass

    async def send(self, content: str | bytes) -> None:
        frame = json.loads(content)
        self.sent.append(frame)
        if self.probe_frames and frame.get("type") == "conversation.item.create":
            item = frame["item"]
            self.inbound.put_nowait(
                {
                    "type": "conversation.item.added",
                    "event_id": f"ack-{len(self.sent)}",
                    "item": {"id": f"item-{len(self.sent)}", **item},
                }
            )
        if frame.get("type") == "response.create" or frame.get("client_content", {}).get("turnComplete") is True:
            for item in self.probe_frames:
                if "response" in item:
                    item["response"]["metadata"] = frame.get("response", {}).get("metadata", {})
                self.inbound.put_nowait(item)
            self.probe_frames = ()

    async def recv(self, *, decode: bool | None = None) -> str | bytes:
        data = json.dumps(await self.inbound.get())
        return data.encode() if decode is False else data

    async def __aiter__(self) -> AsyncIterator[str | bytes]:
        while True:
            yield await self.recv()


async def capture_setup(
    model: str, arm: Arm, thinking: Thinking | None = None, *, probe: bool = False
) -> tuple[list[dict[str, Any]], str, list[dict[str, Any]], dict[str, int | None]]:
    adapter, meter = model_adapter(model, thinking, offline=True)
    from .tasks import TASKS

    task = TASKS[0]
    session = open_session(arm, adapter, SnapshotDesktop(load_scenes()[task.scene]))
    google = model.startswith("gemini-")
    if google:
        socket = Socket({"setupComplete": {"sessionId": "offline-google"}})
        target = "google.genai.live.ws_connect"
        if probe:
            socket.probe_frames = (
                {
                    "serverContent": {
                        "turnComplete": True,
                        "modelTurn": {"role": "model", "parts": [{"text": "Done"}]},
                    },
                    "usageMetadata": {"promptTokenCount": 17, "responseTokenCount": 1},
                },
            )
    else:
        socket = Socket(
            {"type": "session.created", "session": {"model": model}},
            {"type": "session.updated", "session": {"model": model}},
        )
        target = "pydantic_ai.realtime._websocket.RealtimeConnect"
        if probe:
            socket.probe_frames = (
                {
                    "type": "response.created",
                    "event_id": "response-start",
                    "response": {"id": "offline-1", "status": "in_progress"},
                },
                {
                    "type": "response.done",
                    "event_id": "response-finished",
                    "response": {
                        "id": "offline-1",
                        "status": "completed",
                        "usage": {"input_tokens": 17, "output_tokens": 1},
                    },
                },
            )
    with patch(target, lambda *args, **kwargs: socket):
        async with asyncio.timeout(8), session.stream as live:
            if probe:
                await session.send_first_turn(task)
                async for event in live:
                    if isinstance(event, HarnessEvent) and isinstance(event.event, RealtimeTurnCompleteEvent):
                        await live.close()
            else:
                await live.close()
    if google:
        setup = next(frame["setup"] for frame in socket.sent if "setup" in frame)
        tools = [tool for group in setup["tools"] for tool in group["functionDeclarations"]]
        instructions = "\n".join(part.get("text", "") for part in setup["systemInstruction"]["parts"])
    else:
        setup = next(frame["session"] for frame in socket.sent if frame.get("type") == "session.update")
        tools = setup["tools"]
        instructions = setup["instructions"]
    return tools, instructions, socket.sent, meter.totals()


async def capture_declarations(model: str, arm: Arm, thinking: Thinking | None = None) -> dict[str, Any]:
    tools, instructions, _, _ = await capture_setup(model, arm, thinking)
    return {
        "model": model,
        "arm": arm,
        "tools": [tool["name"] for tool in tools],
        "declaration_bytes": len(json.dumps(tools, ensure_ascii=False, separators=(",", ":")).encode()),
        "instructions_bytes": len(instructions.encode()),
    }


class ScriptConnection(RealtimeConnection):
    def __init__(self) -> None:
        self.inbound: asyncio.Queue[RealtimeCodecEvent] = asyncio.Queue()
        self.outbound: asyncio.Queue[RealtimeInput] = asyncio.Queue()
        self.lifecycle = InferredLifecycle()
        self.calls = 0
        self.feedback: list[ToolResult] = []

    async def send(self, content: RealtimeInput) -> list[LifecycleEvent]:
        with self.lifecycle.sending(content):
            self.outbound.put_nowait(content)
        return self.lifecycle.take_pending()

    def frames(self) -> AsyncIterator[RealtimeFrame]:
        async def events() -> AsyncIterator[RealtimeCodecEvent]:
            while True:
                yield await self.inbound.get()

        return self.lifecycle.frames(events())

    async def observation(self) -> str:
        while True:
            sent = await self.outbound.get()
            if isinstance(sent, TextContext):
                sent = sent.text
            if isinstance(sent, str) and sent.startswith("Screenshot observation ID: "):
                return sent.splitlines()[0].split()[-1].removesuffix(".")

    async def call(self, name: str, args: dict[str, Any]) -> ToolResult:
        (result,) = await self.call_many([(name, args)])
        return result

    async def call_many(self, calls: Sequence[tuple[str, dict[str, Any]]]) -> list[ToolResult]:
        ids = []
        for name, args in calls:
            self.calls += 1
            call_id = f"script-{self.calls}"
            ids.append(call_id)
            self.inbound.put_nowait(
                ToolCall(
                    call_id, tool_name=name, args=json.dumps(args, ensure_ascii=False), response_usage_follows=True
                )
            )
        self.inbound.put_nowait(ResponseDone())
        results: dict[str, ToolResult] = {}
        while len(results) < len(ids):
            if isinstance(result := await self.outbound.get(), ToolResult):
                assert result.tool_call_id in ids and result.tool_call_id not in results, result
                self.feedback.append(result)
                results[result.tool_call_id] = result
        return [results[call_id] for call_id in ids]

    async def wait_for_continuation(self) -> None:
        while True:
            sent = await self.outbound.get()
            text = sent.text if isinstance(sent, TextContext) else sent
            if isinstance(text, str) and "The requested sequence is incomplete." in text:
                return

    def finish(self) -> None:
        self.inbound.put_nowait(OutputTranscript("Done.", is_final=True))
        self.inbound.put_nowait(ResponseDone())


class ScriptModel(RealtimeModel):
    model_name = "offline-script"
    system = "offline"

    def __init__(self) -> None:
        super().__init__(
            profile={
                "supports_image_input": True,
                "supports_manual_turn_control": True,
                "supports_session_seeding": True,
            }
        )
        self.connection = ScriptConnection()
        self.connections = 0

    @asynccontextmanager
    async def connect(
        self,
        *,
        messages: Sequence[ModelMessage],
        model_settings: RealtimeModelSettings | None,
        model_request_parameters: ModelRequestParameters,
    ) -> AsyncIterator[RealtimeConnection]:
        self.connections += 1
        yield self.connection


def step_arguments(step: Step, scene: Scene) -> dict[str, Any]:
    if step.target is None:
        return step.args.copy()
    x, y = scene.center(step.target)
    point = {"x": x, "y": y}
    if step.destination is not None:
        x2, y2 = scene.center(step.destination)
        return {**step.args, "start": point, "end": {"x": x2, "y": y2}}
    return {**step.args, "point": point}


def line_command(action: str, args: dict[str, Any]) -> str:
    if action == "type_text":
        return f"type {args['text']}"
    if action == "press_keys":
        return "keys " + " ".join(args["keys"])
    if action == "drag":
        start, end = args["start"], args["end"]
        return f"drag {start['x']} {start['y']} {end['x']} {end['y']} {args['duration_ms']} {args['button']}"
    x, y = args["point"]["x"], args["point"]["y"]
    if action == "click":
        return f"click {x} {y} {args['button']} {args['count']}"
    if action == "scroll":
        return f"scroll {x} {y} {args['delta_x']} {args['delta_y']} {args['unit']}"
    return f"move {x} {y}"


def overlay_args(scene: Scene) -> dict[str, Any]:
    upsert = []
    for label, target in OVERLAY_TARGETS.items():
        x0, y0, x1, y1 = map(round, scene.targets[target]["normalized_1000"])
        upsert.append(
            {"id": target, "label": label, "kind": "box", "x": x0, "y": y0, "width": x1 - x0, "height": y1 - y0}
        )
    return {"upsert": upsert}


def code_call(name: str, args: dict[str, Any]) -> str:
    return f"await {name}(" + ", ".join(f"{name}={value!r}" for name, value in args.items()) + ")"


def atomic_call(kind: str, args: dict[str, Any], ref: str) -> tuple[str, dict[str, Any]]:
    scope = {"observation_id": ref} if kind in {"click", "drag", "scroll", "move"} else {"alias": MOUNT}
    return f"computer_{kind}", args | scope


async def replay_actions(
    connection: ScriptConnection, arm: Arm, ref: str, actions: list[tuple[str, dict[str, Any]]]
) -> None:
    if arm == "atomic_codeact":
        calls = [atomic_call(kind, args, ref) for kind, args in actions]
        if len(calls) == 1:
            result = await connection.call(*calls[0])
        else:
            result = await connection.call("run_code", {"code": "\n".join(code_call(*call) for call in calls)})
        assert not result.failed, result
    else:
        for start in range(0, len(actions), MAX_COMMANDS):
            commands = [line_command(kind, args) for kind, args in actions[start : start + MAX_COMMANDS]]
            result = await connection.call("computer_batch", {"observation_id": ref, "commands": commands})
            assert not result.failed, result


def result_value(result: ToolResult, marker: str) -> Any:
    value = json.loads(result.output)
    if marker in value:
        return value
    # Native CodeAct emits the final Python result through its own result envelope.
    for key in ("value", "result", "output"):
        if isinstance(nested := value.get(key), dict) and marker in nested:
            return nested
    raise AssertionError(f"Missing {marker!r} in tool result: {result.output}")


async def replay(connection: ScriptConnection, task: Task, scene: Scene, arm: Arm, *, repair: bool = False) -> None:
    ref = await connection.observation()

    async def call(name: str, args: dict[str, Any]) -> ToolResult:
        if arm == "atomic_codeact":
            return await connection.call("run_code", {"code": code_call(name, args)})
        return await connection.call(name, args)

    if repair:
        if arm == "dsl_batch_v2":
            invalid = await connection.call(
                "computer_batch", {"observation_id": ref, "commands": ["click 100 200", "clik 100 200"]}
            )
            assert "commands[1]" in invalid.output and "none ran" in invalid.output.lower(), invalid
        else:
            invalid = await connection.call("run_code", {"code": "x = 7 / 0\nx"})
            assert "ZeroDivisionError" in invalid.output and "location" in invalid.output, invalid
        assert invalid.failed, invalid
    actions = []
    a11y_ref = None
    a11y_point = None
    clipboard_text = None
    clipboard_decision = None
    for step in task.steps:
        if step.action == "clipboard_read":
            result = await call("computer_read_clipboard", {"alias": MOUNT})
            payload = result_value(result, "text")
            parts = dict(pair.split("=", 1) for pair in payload["text"].split("; "))
            clipboard_text = f"{parts['TICKET']}: {parts['REASON']}"
            clipboard_decision = parts["DECISION"].lower()
        elif step.action == "accessibility_roots":
            result = await call("computer_accessibility_roots", {})
            a11y_ref = result_value(result, "nodes")["nodes"][0]["reference"]
        elif step.action == "accessibility_find":
            result = await call("computer_accessibility_find", {"ref": a11y_ref, "query": {"role": "tree_item"}})
            nodes = result_value(result, "nodes")["nodes"]
            bounds = next(node["bounds"] for node in nodes if node["description"] == A11Y_DESCRIPTION)
            a11y_point = {
                "x": round((bounds["x"] + bounds["width"] / 2) * 1000 / scene.width),
                "y": round((bounds["y"] + bounds["height"] / 2) * 1000 / scene.height),
            }
        elif step.action == "overlay_set":
            result = await call("overlay_set", overlay_args(scene))
            assert not result.failed, result
        else:
            args = step_arguments(step, scene)
            if step.target in {"approve", "reject"} and clipboard_decision is not None:
                x, y = scene.center(clipboard_decision)
                args["point"] = {"x": x, "y": y}
            if step.target == A11Y_TARGET and a11y_point is not None:
                args["point"] = a11y_point
            if step.action == "type_text" and clipboard_text is not None:
                args["text"] = clipboard_text
            actions.append((step.action, args))
    await replay_actions(connection, arm, ref, actions)
    connection.finish()


async def gold_session(
    task: Task, scene: Scene, arm: Arm, *, repair: bool = False
) -> tuple[dict[str, Any], ScriptModel]:
    model = ScriptModel()
    async with asyncio.timeout(10), asyncio.TaskGroup() as group:
        result = group.create_task(
            evaluate(SessionPlan(model.model_name, 1, task, arm, 1), scene, model, ObservedUsage(), timeout=8)
        )
        script = group.create_task(replay(model.connection, task, scene, arm, repair=repair))
        row = await result
        if not script.done():
            script.cancel()
    return row, model
