"""Run Live Computer through the real Host and Harness with deterministic media."""

from __future__ import annotations

import asyncio
import io
import json
import struct
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock

import httpx
import pytest
from a13n_harness.environment import EnvironmentMount
from a13n_harness.environment.computer import (
    ComputerDescription,
    ComputerScreenFrame,
    ComputerScreenStream,
    ComputerTarget,
)
from a13n_harness.environment.execution import EnvironmentConnector, EnvironmentExecution
from a13n_harness.environment.models import (
    ACCESSIBILITY_MUTATION_ACTIONS,
    ACCESSIBILITY_READ_ACTIONS,
    COMPUTER_ACTIONS,
    EnvironmentAvailability,
    EnvironmentDescriptor,
    EnvironmentPermissionSet,
)
from a13n_harness.environment.operations import EnvironmentOperations
from a13n_harness_ui import computer
from a13n_harness_ui._native_overlay import InputGate
from a13n_harness_ui.native_overlay import MAX_MESSAGE, pack_message, read_message
from a13n_harness_ui.setup import EnvironmentReadiness
from pydantic_ai import BinaryAudio
from pydantic_ai.realtime import RealtimeModel
from pydantic_ai.realtime.codec import (
    AudioDelta,
    OutputTranscript,
    RealtimeConnection,
    ResponseDone,
    TextContext,
    ToolCall,
    ToolResult,
)
from pydantic_ai.realtime.lifecycle import InferredLifecycle
from websockets.asyncio.client import connect

from .protocol_test_support import listener_with_app

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("migrated_databases")]

DISPLAY = ComputerTarget(target_id="display-one", name="Main display", width=640, height=480)


class DesktopFixture(EnvironmentConnector, EnvironmentExecution):
    provider_key = "test-desktop"
    environment_id = "environment-desktop"
    execution_id = "exec-computer-1"
    state = None
    descriptor = EnvironmentDescriptor(
        generation="desktop-1",
        operation_families=frozenset({"computer"}),
        permissions=EnvironmentPermissionSet(
            operations=COMPUTER_ACTIONS - ACCESSIBILITY_MUTATION_ACTIONS - ACCESSIBILITY_READ_ACTIONS
        ),
    )
    availability = EnvironmentAvailability(status="available", ready_families=frozenset({"computer"}))

    def __init__(self):
        self._operations = EnvironmentOperations(computer=self)

    @property
    def operations(self):
        return self._operations

    async def ensure_ready(self):
        return self

    async def open(self):
        return self

    async def close(self):
        pass

    async def check_ready(self, operations):
        pass

    async def describe(self):
        return ComputerDescription(targets=(DISPLAY,), observe_ready=True, input_ready=True)

    async def observe(self, **_):
        raise AssertionError("Unexpected screenshot")

    async def zoom(self, *_args, **_):
        raise AssertionError("Unexpected zoom")

    async def execute(self, request):
        raise AssertionError("Unexpected input")

    async def read_clipboard(self, **_):
        raise AssertionError("Unexpected clipboard read")

    async def write_clipboard(self, text):
        raise AssertionError("Unexpected clipboard write")

    @asynccontextmanager
    async def open_screen_stream(self, *, target_id, **_):
        async def frames():
            yield ComputerScreenFrame(1, 0, 640, 480, b"fixture-jpeg")
            await asyncio.Future()

        yield ComputerScreenStream(
            target_id or DISPLAY.target_id, frames(), self.execution_id, self.descriptor.generation
        )


class Connection(RealtimeConnection):
    def __init__(self):
        self.events = asyncio.Queue()
        self.lifecycle = InferredLifecycle()
        self.texts = []
        self.audio = []
        self.returned = asyncio.Event()

    async def send(self, content):
        with self.lifecycle.sending(content):
            if isinstance(content, (str, TextContext)):
                self.texts.append(content)
            if isinstance(content, BinaryAudio):
                self.audio.append(content.data)
            if isinstance(content, ToolResult):
                self.returned.set()
        return self.lifecycle.take_pending()

    def frames(self):
        return self.lifecycle.frames(self.events_iter())

    async def events_iter(self):
        while True:
            yield await self.events.get()


class RealtimeFixture(RealtimeModel):
    model_name = "fixture"
    system = "fixture"

    def __init__(self):
        super().__init__(profile={"supports_session_seeding": True, "supports_audio_output": True})
        self.connection = Connection()
        self.tools = set()
        self.messages = []

    @asynccontextmanager
    async def connect(self, *, messages, model_settings, model_request_parameters):
        self.messages = messages
        self.tools = {tool.name for tool in model_request_parameters.declared_function_tools}
        yield self.connection


async def receive_frame(socket, kind, *, predicate=lambda _: True):
    async with asyncio.timeout(5):
        while True:
            message = await socket.recv()
            if isinstance(message, bytes):
                if kind == "binary":
                    return message
                continue
            frame = json.loads(message)
            assert frame["type"] not in {"error", "failed"}, frame
            if frame["type"] == kind and predicate(frame):
                return frame


async def test_computer_duplex_checkpoint_and_resume(tmp_path, monkeypatch):
    key = "test-only-key"
    model = RealtimeFixture()
    second = RealtimeFixture()
    pending = RealtimeFixture()
    models = iter((model, second, pending))
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key")
    monkeypatch.setattr(computer, "realtime_model", AsyncMock(side_effect=lambda *a: (next(models), {})))

    def mount(*_):
        desktop = DesktopFixture()
        return EnvironmentMount(desktop, desktop.descriptor.permissions)

    monkeypatch.setattr(computer, "computer_workspace_mount", AsyncMock(side_effect=mount))
    path = tmp_path / "config.yaml"
    root = 'schema_version: "1"\nenvd: {computer_use: true}\nwebui: {computer: {enabled: true, files_enabled: false, shell_enabled: false}}\n'
    path.write_text(root)
    async with listener_with_app(tmp_path, configuration_path=path) as (http, ws, app):
        readiness = EnvironmentReadiness(
            profile_id="environment-desktop",
            ready=True,
            observe_ready=True,
            input_ready=True,
            code="ready",
            message="Ready.",
        )
        monkeypatch.setattr(app._envd, "desktop_readiness", lambda: (readiness, (DISPLAY,)))
        async with httpx.AsyncClient(base_url=http, headers={"Authorization": f"Bearer {key}"}) as client:
            response = await client.post("/api/computer/quick-model", json={})
            assert response.status_code == 200, response.text
            choice = response.json()
            assert choice["id"] == "model-gemini-4-live"
            again = (await client.post("/api/computer/quick-model", json={})).raise_for_status().json()
            assert again == choice
            response = await client.put(
                "/api/configuration/sources/config.yaml",
                json={"content": root.replace("enabled: true", "enabled: true, model: model-gemini-4-live")},
            )
            assert response.status_code == 200, response.text
            async with connect(f"{ws}/api/computer/ws", origin=http) as socket:
                await socket.send(json.dumps({"api_key": key}))
                await socket.send(json.dumps({"type": "start", "mode": "control", "target_id": DISPLAY.target_id}))
                state = await receive_frame(socket, "state")
                assert state["mode"] == "control" and not state["native_overlay"]
                preview = await receive_frame(socket, "preview")
                assert preview["frame"]["target_id"] == DISPLAY.target_id
                assert {"computer_batch", "computer_zoom", "overlay_set", "memory_file_view"} <= model.tools
                assert all(
                    name.startswith(("computer_", "accessibility_", "overlay_", "memory_file_")) for name in model.tools
                ), model.tools
                await socket.send(json.dumps({"type": "text", "text": "Point out the chart."}))
                await socket.send(b"\x01\x00" * 200)
                await model.connection.events.put(
                    ToolCall(
                        "call-overlay",
                        tool_name="overlay_set",
                        args=json.dumps({"upsert": [{"kind": "point", "id": "chart", "x": 300, "y": 450}]}),
                    )
                )
                overlay = await receive_frame(
                    socket, "overlay", predicate=lambda frame: bool(frame["snapshot"]["items"])
                )
                assert overlay["snapshot"]["items"][0]["id"] == "chart"
                await socket.send('{"type":"yield"}')
                state = await receive_frame(socket, "state")
                assert state["mode"] == "guide" and state["yielded"]
                await model.connection.events.put(AudioDelta(b"\x02\x00" * 240))
                assert await receive_frame(socket, "binary") == b"\x02\x00" * 240
                await model.connection.events.put(OutputTranscript("The chart is highlighted."))
                await model.connection.events.put(ResponseDone())
                await receive_frame(socket, "checkpoint")
                await socket.send('{"type":"stop"}')
                await receive_frame(socket, "stopped")
                assert any("Point out the chart." in str(text) for text in model.connection.texts)
                assert model.connection.audio == [b"\x01\x00" * 200]
            thread = await app._store.threads.get("thread_computer")
            assert thread is not None and thread.hidden and thread.continuation is not None
            saved = await app._store.read_continuation(thread.thread_id, thread.continuation, include_display=True)
            assert "The chart is highlighted." in str(saved.harness_state.message_history)
            assert saved.display_history is not None
            transcript = await client.get("/api/threads/thread_computer/transcript")
            assert transcript.status_code == 200, transcript.text
            assert "The chart is highlighted." in transcript.text
            assert "Point out the chart." in transcript.text
            async with connect(f"{ws}/api/computer/ws", origin=http) as socket:
                await socket.send(json.dumps({"api_key": key}))
                await socket.send('{"type":"start","mode":"guide","target_id":"display-one"}')
                await receive_frame(socket, "state")
                assert "Point out the chart." in str(second.messages)
                app.computer.revoke()
                await receive_frame(socket, "stopped")

            entered = asyncio.Event()
            release = asyncio.Event()

            async def pending_mount(*args):
                entered.set()
                await release.wait()
                return mount(*args)

            monkeypatch.setattr(computer, "computer_workspace_mount", pending_mount)
            async with connect(f"{ws}/api/computer/ws", origin=http) as socket:
                await socket.send(json.dumps({"api_key": key}))
                await socket.send('{"type":"start","mode":"guide","target_id":"display-one"}')
                async with asyncio.timeout(5):
                    await entered.wait()
                    app.computer.revoke()
                    release.set()
                    failure = json.loads(await socket.recv())
                assert failure["type"] == "failed" and failure["code"] == "computer_revoked"
                assert not pending.tools


def test_overlay_ipc_is_bounded_and_framed():
    first = {"type": "start", "synthetic_event_tag": 91}
    second = {"type": "yield", "reason": "physical_input"}
    raw = io.BytesIO(pack_message(first) + pack_message(second))
    assert read_message(raw) == first
    assert read_message(raw) == second
    with pytest.raises(EOFError):
        read_message(raw)
    with pytest.raises(ValueError):
        read_message(io.BytesIO(struct.pack("!I", MAX_MESSAGE + 1)))


def test_native_input_filter_preserves_physical_input_and_escape():
    gate = InputGate(91)
    assert gate.event(tag=91, source_pid=51, signature=(1,), now=1.0, control=True) is None
    assert gate.event(tag=0, source_pid=51, signature=(1,), now=1.1, control=True) is None
    assert gate.event(tag=0, source_pid=0, signature=(1,), now=1.1, control=True) == "yield"
    assert gate.event(tag=0, source_pid=51, signature=(1,), now=1.2, control=True) == "yield"
    assert gate.event(tag=0, source_pid=0, signature=(1,), now=1.3, control=False) is None
    assert gate.event(tag=0, source_pid=0, signature=(2,), now=2.0, control=False, escape=True) is None
    assert gate.event(tag=0, source_pid=0, signature=(2,), now=2.1, control=False, escape=True, repeat=True) is None
    assert gate.event(tag=0, source_pid=0, signature=(2,), now=2.4, control=False, escape=True) == "stop"
