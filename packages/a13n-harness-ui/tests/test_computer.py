"""Run Live Computer through the real Host and Harness with deterministic media."""

from __future__ import annotations

import asyncio
import io
import json
import struct
import sys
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
from a13n_harness_ui.computer_models import realtime_model
from a13n_harness_ui.configuration.models import ApiKeyAuthentication, ComputerConfiguration, ModelResource
from a13n_harness_ui.model_accounts.api_keys import ApiKeyStore
from a13n_harness_ui.native_overlay import MAX_MESSAGE, NativeOverlay, pack_message, read_message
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
SECOND_DISPLAY = DISPLAY.model_copy(update={"target_id": "display-two", "name": "Second display"})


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
        return ComputerDescription(targets=(DISPLAY, SECOND_DISPLAY), observe_ready=True, input_ready=True)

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


@pytest.mark.parametrize(("missing", "enabled"), [("live_desktop", False), ("capabilities.overlay", True)])
async def test_missing_harness_reports_unavailable_and_only_allows_disabling_computer(
    tmp_path, monkeypatch, missing, enabled
):
    path = tmp_path / "config.yaml"

    def root(value: bool) -> str:
        return 'schema_version: "1"\nwebui: {computer: {enabled: ' + str(value).lower() + "}}\n"

    path.write_text(root(enabled))
    async with listener_with_app(tmp_path, configuration_path=path) as (http, _, app):
        monkeypatch.setitem(sys.modules, f"a13n_harness.{missing}", None)
        assert (await app.computer.status(local_owner=True)).harness_available is False
        async with httpx.AsyncClient(base_url=http, headers={"Authorization": "Bearer test-only-key"}) as client:
            response = await client.get("/api/computer")
            assert response.status_code == 200, response.text
            assert response.json()["harness_available"] is False
            assert response.json()["configuration"]["enabled"] is enabled
            path_url = f"/api/configuration/sources/{path.name}"
            for response in (
                await client.post(
                    "/api/configuration/validate", params={"path": path.name}, json={"content": root(True)}
                ),
                await client.put(path_url, json={"content": root(True)}),
            ):
                assert response.status_code == 400, response.text
                assert response.json()["error"]["code"] == "computer_harness_unavailable"
            assert path.read_text() == root(enabled)
            response = await client.put(path_url, json={"content": root(False)})
            assert response.status_code == 200, response.text
            assert path.read_text() == root(False)
            status = (await client.get("/api/computer")).raise_for_status().json()
            assert status["harness_available"] is False and status["configuration"]["enabled"] is False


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
        monkeypatch.setattr(app._envd, "desktop_readiness", lambda: (readiness, (DISPLAY, SECOND_DISPLAY)))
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
                assert preview["target_id"] == preview["frame"]["target_id"] == state["target_id"] == DISPLAY.target_id
                assert preview["share_epoch"] == preview["frame"]["share_epoch"] == state["share_epoch"]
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
                assert overlay["snapshot"]["target"] == {
                    "mount": "environment-desktop",
                    "target_id": state["target_id"],
                    "share_epoch": state["share_epoch"],
                }
                await socket.send('{"type":"yield"}')
                state = await receive_frame(socket, "state")
                assert state["mode"] == "guide" and state["yielded"]
                await model.connection.events.put(AudioDelta(b"\x02\x00" * 240, item_id="interrupted"))
                assert await receive_frame(socket, "binary") == b"\x02\x00" * 240
                await socket.send('{"type":"interrupt"}')
                await receive_frame(socket, "interrupted")
                model.connection.events.put_nowait(AudioDelta(b"\x03\x00" * 240, item_id="interrupted"))
                model.connection.events.put_nowait(OutputTranscript("The chart is highlighted."))
                model.connection.events.put_nowait(ResponseDone())
                model.connection.events.put_nowait(AudioDelta(b"\x04\x00" * 240, item_id="next"))
                async with asyncio.timeout(5):
                    while True:
                        frame = await socket.recv()
                        if isinstance(frame, bytes):
                            assert frame == b"\x04\x00" * 240
                            break
                        assert json.loads(frame)["type"] not in {"error", "failed"}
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


@pytest.mark.parametrize("failure", ["write", "eof"])
async def test_native_loss_yields_and_inflight_switches_preserve_physical_takeover(tmp_path, monkeypatch, failure):
    model = RealtimeFixture()
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key")
    monkeypatch.setattr(computer, "realtime_model", AsyncMock(return_value=(model, {})))
    desktop = DesktopFixture()
    monkeypatch.setattr(
        computer,
        "computer_workspace_mount",
        AsyncMock(return_value=EnvironmentMount(desktop, desktop.descriptor.permissions)),
    )
    monkeypatch.setattr(computer.ComputerService, "_allows_native", lambda *_: True)
    processes = []
    spawn = asyncio.create_subprocess_exec

    async def spawn_helper(program, *args, **kwargs):
        if args != ("-m", "a13n_harness_ui._native_overlay"):
            return await spawn(program, *args, **kwargs)
        process = await spawn(
            sys.executable,
            "-c",
            'import sys; sys.stdout.buffer.write(b\'\\x00\\x00\\x00\\x10{\\"type\\":\\"ready\\"}\'); '
            "sys.stdout.buffer.flush(); sys.stdin.buffer.read()",
            **kwargs,
        )
        processes.append(process)
        return process

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn_helper)
    first_overlay = asyncio.Future()
    session = asyncio.Future()
    arrived = asyncio.Event()
    release = asyncio.Event()
    configure = computer.ComputerRun.configure
    publish_overlay = computer.ComputerRun._publish_overlay
    update = NativeOverlay.update
    native_snapshots = []
    fail_update = False

    async def intercept_configure(run, change):
        if not session.done():
            session.set_result(run)
        if isinstance(change, computer.ComputerSwitch) and change.target_id == SECOND_DISPLAY.target_id:
            arrived.set()
            await release.wait()
        await configure(run, change)

    async def capture_overlay(run, source, send):
        if source.payload.items and not first_overlay.done():
            first_overlay.set_result(source)
        await publish_overlay(run, source, send)

    async def update_helper(helper, **kwargs):
        native_snapshots.append(kwargs["overlay"])
        return False if fail_update else await update(helper, **kwargs)

    monkeypatch.setattr(computer.ComputerRun, "configure", intercept_configure)
    monkeypatch.setattr(computer.ComputerRun, "_publish_overlay", capture_overlay)
    monkeypatch.setattr(NativeOverlay, "update", update_helper)
    path = tmp_path / "config.yaml"
    root = 'schema_version: "1"\nenvd: {computer_use: true}\nwebui: {computer: {enabled: true}}\n'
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
        monkeypatch.setattr(app._envd, "desktop_readiness", lambda: (readiness, (DISPLAY, SECOND_DISPLAY)))
        monkeypatch.setattr(app._envd, "synthetic_event_tag", 91)
        async with httpx.AsyncClient(base_url=http, headers={"Authorization": "Bearer test-only-key"}) as client:
            (await client.post("/api/computer/quick-model", json={})).raise_for_status()
            (
                await client.put(
                    "/api/configuration/sources/config.yaml",
                    json={"content": root.replace("enabled: true", "enabled: true, model: model-gemini-4-live")},
                )
            ).raise_for_status()
        async with connect(f"{ws}/api/computer/ws", origin=http) as socket, asyncio.timeout(15):
            await socket.send('{"api_key":"test-only-key"}')
            await socket.send('{"type":"start","mode":"control","target_id":"display-one"}')
            first_state = await receive_frame(socket, "state")
            assert first_state["mode"] == "control" and first_state["native_overlay"]
            run = await session
            helper = run._overlay
            assert helper is not None
            model.connection.events.put_nowait(
                ToolCall(
                    "call-first",
                    tool_name="overlay_set",
                    args='{"upsert":[{"kind":"point","id":"first","x":300,"y":450}]}',
                )
            )
            await receive_frame(socket, "overlay", predicate=lambda frame: bool(frame["snapshot"]["items"]))
            stale = await first_overlay
            await socket.send('{"type":"switch","target_id":"display-two"}')
            await arrived.wait()
            await run.native_events.put((helper, "yield"))
            assert (await receive_frame(socket, "state"))["yielded"]
            release.set()
            switched = await receive_frame(socket, "state", predicate=lambda frame: frame["target_id"] == "display-two")
            assert switched["mode"] == "guide" and switched["yielded"]
            await socket.send('{"type":"switch","native_overlay":false}')
            retired = await receive_frame(socket, "state", predicate=lambda frame: not frame["native_requested"])
            assert retired["mode"] == "guide" and retired["yielded"] and not retired["native_overlay"]
            await socket.send('{"type":"switch","target_id":"display-one","native_overlay":true}')
            reselected = await receive_frame(
                socket, "state", predicate=lambda frame: frame["target_id"] == "display-one"
            )
            assert reselected["mode"] == "guide" and reselected["yielded"]
            preview = await receive_frame(socket, "preview", predicate=lambda frame: frame["frame"] is not None)
            assert (
                preview["share_epoch"]
                == reselected["share_epoch"]
                > switched["share_epoch"]
                > first_state["share_epoch"]
            )
            assert preview["target_id"] == "display-one"
            native_snapshots.clear()
            await run.stream.context.events.emit(stale)
            model.connection.events.put_nowait(
                ToolCall(
                    "call-current",
                    tool_name="overlay_set",
                    args='{"upsert":[{"kind":"point","id":"current","x":300,"y":450}]}',
                )
            )
            overlay = await receive_frame(socket, "overlay", predicate=lambda frame: bool(frame["snapshot"]["items"]))
            assert overlay["snapshot"]["items"][0]["id"] == "current"
            assert any(snapshot and snapshot["items"] for snapshot in native_snapshots)
            assert all(
                snapshot["target"]["share_epoch"] == reselected["share_epoch"]
                for snapshot in native_snapshots
                if snapshot
            )
            await run.native_events.put((helper, "unavailable"))  # A notification from the retired helper is stale.
            await socket.send('{"type":"switch","mode":"control"}')
            armed = await receive_frame(socket, "state")
            assert armed["mode"] == "control" and not armed["yielded"] and armed["native_overlay"]
            if failure == "write":
                fail_update = True
                await socket.send('{"type":"switch","native_overlay":true}')
            else:
                assert processes[-1].stdin is not None
                processes[-1].stdin.close()
            lost = await receive_frame(socket, "state", predicate=lambda frame: frame["mode"] == "guide")
            assert lost["yielded"] and lost["native_requested"] and not lost["native_overlay"]
            assert len(processes) == 2 and all(process.returncode is not None for process in processes)
            await socket.send('{"type":"stop"}')
            await receive_frame(socket, "stopped")


async def test_realtime_model_uses_openai_voice_setting(tmp_path, monkeypatch):
    monkeypatch.setenv("TEST_OPENAI_KEY", "test-openai-key")
    resource = ModelResource(
        schema_version="1",
        kind="model",
        id="model-realtime",
        name="Realtime",
        route="openai:gpt-realtime",
        authentication=ApiKeyAuthentication(kind="api_key", env="TEST_OPENAI_KEY"),
    )
    _, settings = await realtime_model(
        resource, ComputerConfiguration(voice="marin"), ApiKeyStore(tmp_path / "auth.json")
    )
    assert settings == {"openai_voice": "marin"}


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
