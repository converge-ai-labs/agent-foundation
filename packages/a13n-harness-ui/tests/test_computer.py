"""Run Live Computer through the real Host and Harness with deterministic media."""

from __future__ import annotations

import asyncio
import io
import json
import struct
import sys
from contextlib import asynccontextmanager
from types import SimpleNamespace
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
    EnvironmentError,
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
from pydantic_ai.messages import RealtimeSessionReconnectEvent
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

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.usefixtures("migrated_databases"),
    pytest.mark.filterwarnings("error:Capability .* implements .*which realtime sessions never call:UserWarning"),
]

DISPLAY = ComputerTarget(target_id="display-one", name="Main display", width=640, height=480)
SECOND_DISPLAY = DISPLAY.model_copy(update={"target_id": "display-two", "name": "Second display"})


class DesktopFixture(EnvironmentConnector, EnvironmentExecution):
    provider_key = "test-desktop"
    environment_id = "environment-desktop"
    execution_id = "exec-computer-1"
    state = None
    descriptor = EnvironmentDescriptor(
        generation="desktop-1",
        working_directory="/",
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

    def __init__(self, *, image_input=False):
        super().__init__(
            profile={
                "supports_session_seeding": True,
                "supports_audio_output": True,
                "supports_image_input": image_input,
            }
        )
        self.connection = Connection()
        self.tools = set()
        self.messages = []
        self.instructions = ""

    @asynccontextmanager
    async def connect(self, *, messages, model_settings, model_request_parameters):
        self.messages = messages
        self.instructions = "\n".join(part.content for part in model_request_parameters.instruction_parts or ())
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
            assert frame["type"] not in {"error", "failed", "preview", "overlay"}, frame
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
    monkeypatch.setattr(computer, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setattr(computer.browser_macos, "session_available", lambda: True)
    start_native = AsyncMock(side_effect=AssertionError("Remote session cannot start a native helper"))
    monkeypatch.setattr(NativeOverlay, "start", start_native)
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
        monkeypatch.setattr(app._envd, "synthetic_event_tag", 91)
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
            forwarded = {"Forwarded": "for=192.0.2.3"}
            assert (await app.computer.status(local_owner=True)).native_overlay_available
            assert not (await app.computer.status(local_owner=False)).native_overlay_available
            async with connect(f"{ws}/api/computer/ws", origin=http, additional_headers=forwarded) as socket:
                await socket.send(json.dumps({"api_key": key}))
                await socket.send(json.dumps({"type": "start", "mode": "control", "target_id": DISPLAY.target_id}))
                state = await receive_frame(socket, "state")
                assert state["mode"] == "control" and not state["native_overlay"]
                assert state["target_id"] == DISPLAY.target_id
                assert {"computer_click", "computer_zoom", "memory_file_view"} <= model.tools
                codeact = {"run_code", "store", "load", "forget"}
                assert codeact <= model.tools
                assert all(
                    name.startswith(("computer_", "accessibility_", "memory_file_")) for name in model.tools - codeact
                )
                assert "overlay_set" not in model.instructions
                start_native.assert_not_awaited()
                with monkeypatch.context() as patch:
                    patch.setattr(Connection, "transport_errors", (OSError,))
                    patch.setattr(Connection, "_can_reconnect", True)
                    failed_send = AsyncMock(side_effect=OSError("offline"))
                    patch.setattr(model.connection, "send", failed_send)
                    await socket.send(json.dumps({"type": "text", "text": "Unconfirmed instruction"}))
                    async with asyncio.timeout(5):
                        while (error := json.loads(await socket.recv()))["type"] == "display":
                            pass
                    assert error["type"] == "error" and error["code"] == "delivery_unconfirmed"
                    failed_send.assert_awaited_once()
                for restored in (True, False):
                    model.connection.events.put_nowait(RealtimeSessionReconnectEvent(state_restored=restored))
                    await receive_frame(socket, "interrupted")
                    previous = state
                    state = await receive_frame(socket, "state")
                    assert state["share_epoch"] > previous["share_epoch"]
                    assert state["mode"] == ("control" if restored else "guide")
                    assert state["yielded"] is not restored
                await socket.send(json.dumps({"type": "text", "text": "Find the chart."}))
                await socket.send(b"\x01\x00" * 200)
                await socket.send('{"type":"yield"}')
                state = await receive_frame(socket, "state")
                assert state["mode"] == "guide" and state["yielded"]
                await model.connection.events.put(AudioDelta(b"\x02\x00" * 240, item_id="interrupted"))
                assert await receive_frame(socket, "binary") == b"\x02\x00" * 240
                await socket.send('{"type":"interrupt"}')
                await receive_frame(socket, "interrupted")
                model.connection.events.put_nowait(AudioDelta(b"\x03\x00" * 240, item_id="interrupted"))
                model.connection.events.put_nowait(OutputTranscript("The chart is on the right."))
                model.connection.events.put_nowait(ResponseDone())
                model.connection.events.put_nowait(AudioDelta(b"\x04\x00" * 240, item_id="next"))
                async with asyncio.timeout(5):
                    while True:
                        frame = await socket.recv()
                        if isinstance(frame, bytes):
                            assert frame == b"\x04\x00" * 240
                            break
                        assert json.loads(frame)["type"] not in {"error", "failed", "preview", "overlay"}
                await socket.send('{"type":"stop"}')
                await receive_frame(socket, "stopped")
                assert any("Find the chart." in str(text) for text in model.connection.texts)
                assert model.connection.audio == [b"\x01\x00" * 200]
            thread = await app._store.threads.get("thread_computer")
            assert thread is not None and thread.hidden and thread.continuation is not None
            saved = await app._store.read_continuation(thread.thread_id, thread.continuation, include_display=True)
            assert "The chart is on the right." in str(saved.harness_state.message_history)
            assert saved.display_history is not None
            transcript = await client.get("/api/threads/thread_computer/transcript")
            assert transcript.status_code == 200, transcript.text
            assert "The chart is on the right." in transcript.text
            assert "Find the chart." in transcript.text
            assert "Unconfirmed instruction" not in transcript.text
            disabled = root.replace("enabled: true", "enabled: true, model: model-gemini-4-live")
            disabled += "tools: {enable_codeact: false}\n"
            (await client.put("/api/configuration/sources/config.yaml", json={"content": disabled})).raise_for_status()
            async with connect(f"{ws}/api/computer/ws", origin=http, additional_headers=forwarded) as socket:
                await socket.send(json.dumps({"api_key": key}))
                await socket.send('{"type":"start","mode":"guide","target_id":"display-one"}')
                await receive_frame(socket, "state")
                assert "Find the chart." in str(second.messages)
                assert second.tools.isdisjoint(codeact | {"run_program"})
                off = root.replace("enabled: true", "enabled: true, model: model-gemini-4-live, native_overlay: 'off'")
                (await client.put("/api/configuration/sources/config.yaml", json={"content": off})).raise_for_status()
                await receive_frame(socket, "stopped")
                assert not (await app.computer.status(local_owner=True)).native_overlay_available

            entered = asyncio.Event()
            release = asyncio.Event()

            async def pending_mount(*args):
                entered.set()
                await release.wait()
                return mount(*args)

            monkeypatch.setattr(computer, "computer_workspace_mount", pending_mount)
            async with connect(f"{ws}/api/computer/ws", origin=http, additional_headers=forwarded) as socket:
                await socket.send(json.dumps({"api_key": key}))
                await socket.send('{"type":"start","mode":"guide","target_id":"display-one"}')
                async with asyncio.timeout(5):
                    await entered.wait()
                    app.computer.revoke()
                    release.set()
                    failure = json.loads(await socket.recv())
                assert failure["type"] == "failed" and failure["code"] == "computer_revoked"
                assert not pending.tools


@pytest.mark.parametrize("failure", ["open", "read"])
async def test_live_computer_websocket_fails_when_desktop_capture_stops(tmp_path, monkeypatch, failure):
    model = RealtimeFixture(image_input=True)
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key")
    monkeypatch.setattr(computer, "realtime_model", AsyncMock(return_value=(model, {})))
    desktop = DesktopFixture()
    monkeypatch.setattr(
        computer,
        "computer_workspace_mount",
        AsyncMock(return_value=EnvironmentMount(desktop, desktop.descriptor.permissions)),
    )
    opened = asyncio.Event()
    fail_read = asyncio.Event()

    @asynccontextmanager
    async def broken_stream(*, target_id, **_):
        if failure == "open":
            raise EnvironmentError("Capture did not open.", code="environment_unavailable")

        async def frames():
            yield ComputerScreenFrame(1, 0, 640, 480, b"fixture-jpeg")
            opened.set()
            await fail_read.wait()
            raise EnvironmentError("Capture did not continue.", code="environment_unavailable")

        yield ComputerScreenStream(target_id, frames(), desktop.execution_id, desktop.descriptor.generation)

    monkeypatch.setattr(desktop, "open_screen_stream", broken_stream)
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
        monkeypatch.setattr(app._envd, "desktop_readiness", lambda: (readiness, (DISPLAY,)))
        async with httpx.AsyncClient(base_url=http, headers={"Authorization": "Bearer test-only-key"}) as client:
            (await client.post("/api/computer/quick-model", json={})).raise_for_status()
            (
                await client.put(
                    "/api/configuration/sources/config.yaml",
                    json={"content": root.replace("enabled: true", "enabled: true, model: model-gemini-4-live")},
                )
            ).raise_for_status()
        async with connect(f"{ws}/api/computer/ws", origin=http) as socket, asyncio.timeout(5):
            await socket.send('{"api_key":"test-only-key"}')
            await socket.send('{"type":"start","mode":"guide","target_id":"display-one"}')
            assert json.loads(await socket.recv())["type"] == "state"
            if failure == "read":
                await opened.wait()
                fail_read.set()
            frames = [json.loads(message) async for message in socket]
            assert frames[-1]["type"] == "failed" and frames[-1]["code"] == "computer_session_failed"
            assert all(frame["type"] not in {"preview", "overlay", "stopped"} for frame in frames)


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
    monkeypatch.setattr(computer, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setattr(computer.browser_macos, "session_available", lambda: True)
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
    rendered = asyncio.Queue()
    session = asyncio.Future()
    arrived = asyncio.Event()
    release = asyncio.Event()
    configure = computer.ComputerRun.configure
    observe_overlay = computer.ComputerRun._observe_overlay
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

    async def capture_overlay(run, source):
        await observe_overlay(run, source)
        if source.payload.items and not first_overlay.done():
            first_overlay.set_result(source)

    async def update_helper(helper, **kwargs):
        snapshot = kwargs["overlay"]
        native_snapshots.append(snapshot)
        result = False if fail_update else await update(helper, **kwargs)
        if snapshot and snapshot["items"]:
            rendered.put_nowait(snapshot)
        return result

    monkeypatch.setattr(computer.ComputerRun, "configure", intercept_configure)
    monkeypatch.setattr(computer.ComputerRun, "_observe_overlay", capture_overlay)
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
            assert "overlay_set" in model.tools and "overlay_set" in model.instructions
            assert {"run_code", "run_program"} <= model.tools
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
            first = await rendered.get()
            assert [item["id"] for item in first["items"]] == ["first"]
            assert first["target"] == {
                "mount": "environment-desktop",
                "target_id": first_state["target_id"],
                "share_epoch": first_state["share_epoch"],
            }
            stale = await first_overlay
            await socket.send('{"type":"switch","target_id":"display-two"}')
            await arrived.wait()
            await run.native_events.put((helper, "yield"))
            assert (await receive_frame(socket, "state"))["yielded"]
            release.set()
            switched = await receive_frame(socket, "state", predicate=lambda frame: frame["target_id"] == "display-two")
            assert switched["mode"] == "guide" and switched["yielded"]
            await socket.send('{"type":"switch","target_id":"display-one"}')
            reselected = await receive_frame(
                socket, "state", predicate=lambda frame: frame["target_id"] == "display-one"
            )
            assert reselected["mode"] == "guide" and reselected["yielded"] and reselected["native_overlay"]
            assert reselected["share_epoch"] > switched["share_epoch"] > first_state["share_epoch"]
            native_snapshots.clear()
            await run.stream.context.events.emit(stale)
            model.connection.events.put_nowait(
                ToolCall(
                    "call-current",
                    tool_name="overlay_set",
                    args='{"upsert":[{"kind":"point","id":"current","x":300,"y":450}]}',
                )
            )
            assert [item["id"] for item in (await rendered.get())["items"]] == ["current"]
            assert any(snapshot and snapshot["items"] for snapshot in native_snapshots)
            assert all(
                snapshot["target"]["share_epoch"] == reselected["share_epoch"]
                for snapshot in native_snapshots
                if snapshot
            )
            helper.report_unavailable()
            retired = await receive_frame(socket, "state", predicate=lambda frame: not frame["native_overlay"])
            assert retired["mode"] == "guide" and retired["yielded"]
            await socket.send('{"type":"switch","mode":"control"}')
            armed = await receive_frame(socket, "state")
            assert armed["mode"] == "control" and not armed["yielded"] and armed["native_overlay"]
            await run.native_events.put((helper, "unavailable"))  # A notification from the retired helper is stale.
            if failure == "write":
                fail_update = True
                await socket.send('{"type":"switch","mode":"control"}')
            else:
                assert processes[-1].stdin is not None
                processes[-1].stdin.close()
            lost = await receive_frame(socket, "state", predicate=lambda frame: frame["mode"] == "guide")
            assert lost["yielded"] and not lost["native_overlay"]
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


async def test_realtime_model_supports_openai_live_and_gemini_3_1_flash_live(tmp_path, monkeypatch):
    from a13n_harness_ui.computer_models import computer_model_choice
    from pydantic_ai.realtime.openai_live import OpenAILiveModel

    monkeypatch.setenv("TEST_OPENAI_KEY", "test-openai-key")
    monkeypatch.setenv("TEST_GEMINI_KEY", "test-gemini-key")
    live_resource = ModelResource(
        schema_version="1",
        kind="model",
        id="model-gpt-live-1",
        name="OpenAI GPT-Live (gpt-live-1)",
        route="openai:gpt-live-1",
        authentication=ApiKeyAuthentication(kind="api_key", env="TEST_OPENAI_KEY"),
    )
    live_choice = computer_model_choice(live_resource)
    assert live_choice is not None
    assert live_choice.provider == "openai"
    assert live_choice.supports_live_screen is False
    assert live_choice.supports_thinking is True
    assert live_choice.supports_audio_output is True

    model, settings = await realtime_model(
        live_resource, ComputerConfiguration(thinking="high", voice="marin"), ApiKeyStore(tmp_path / "auth.json")
    )
    assert isinstance(model, OpenAILiveModel)
    assert settings == {"openai_live_idle_audio": True, "thinking": "high", "openai_voice": "marin"}

    flash_resource = ModelResource(
        schema_version="1",
        kind="model",
        id="model-gemini-flash-live",
        name="Gemini 3.1 Flash Live",
        route="google-gemini:gemini-3.1-flash-live-preview",
        authentication=ApiKeyAuthentication(kind="api_key", env="TEST_GEMINI_KEY"),
    )
    flash_choice = computer_model_choice(flash_resource)
    assert flash_choice is not None
    assert flash_choice.provider == "google"
    assert flash_choice.supports_live_screen is True
    assert flash_choice.supports_thinking is False
    assert flash_choice.supports_audio_output is True


async def test_computer_presets_and_quick_model_for_openai_and_google(tmp_path, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "test-openai-key")
    path = tmp_path / "config.yaml"
    path.write_text('schema_version: "1"\n')
    async with listener_with_app(tmp_path, configuration_path=path) as (http, _, _app):
        async with httpx.AsyncClient(base_url=http, headers={"Authorization": "Bearer test-only-key"}) as client:
            status = (await client.get("/api/computer")).raise_for_status().json()
            presets = {item["id"]: item for item in status["presets"]}
            assert list(presets) == ["gemini-4-live", "gpt-realtime", "gpt-realtime-2.1", "gpt-live-1"]
            assert presets["gemini-4-live"]["recommended"] is True
            assert presets["gemini-4-live"]["supports_live_screen"] is True
            assert presets["gemini-4-live"]["supports_thinking"] is True
            assert presets["gemini-4-live"]["credential_source"] == "none"
            assert presets["gpt-realtime"]["supports_live_screen"] is False
            assert presets["gpt-realtime"]["supports_thinking"] is False
            assert presets["gpt-realtime"]["credential_source"] == "env"
            assert presets["gpt-realtime"]["credential_hint"] == "OPENAI_API_KEY"
            assert presets["gpt-realtime-2.1"]["credential_source"] == "env"
            assert presets["gpt-live-1"]["supports_thinking"] is True
            assert presets["gpt-live-1"]["credential_source"] == "env"

            added_rt = (
                (await client.post("/api/computer/quick-model", json={"preset": "gpt-realtime"}))
                .raise_for_status()
                .json()
            )
            assert added_rt["id"] == "model-gpt-realtime"
            assert added_rt["route"] == "openai:gpt-realtime"
            assert added_rt["supports_live_screen"] is False
            assert added_rt["supports_thinking"] is False

            added_rt_v = (
                (await client.post("/api/computer/quick-model", json={"preset": "gpt-realtime-2.1"}))
                .raise_for_status()
                .json()
            )
            assert added_rt_v["id"] == "model-gpt-realtime-2-1"
            assert added_rt_v["route"] == "openai:gpt-realtime-2.1"

            added_live = (
                (await client.post("/api/computer/quick-model", json={"preset": "gpt-live-1"}))
                .raise_for_status()
                .json()
            )
            assert added_live["id"] == "model-gpt-live-1"
            assert added_live["route"] == "openai:gpt-live-1"
            assert added_live["supports_thinking"] is True

            # Adding Gemini with an explicit key and custom base_url saves both and validates base_url.
            bad_url = await client.post(
                "/api/computer/quick-model",
                json={"preset": "gemini-4-live", "api_key": "gem-secret", "base_url": "ftp://invalid.example"},
            )
            assert bad_url.status_code == 400
            assert bad_url.json()["error"]["code"] == "invalid_base_url"

            added_gemini = (
                (
                    await client.post(
                        "/api/computer/quick-model",
                        json={
                            "preset": "gemini-4-live",
                            "api_key": "gem-secret",
                            "base_url": "https://proxy.example.com/gemini",
                        },
                    )
                )
                .raise_for_status()
                .json()
            )
            assert added_gemini["id"] == "model-gemini-4-live"
            refreshed = (await client.get("/api/computer")).raise_for_status().json()
            refreshed_presets = {item["id"]: item for item in refreshed["presets"]}
            assert refreshed_presets["gemini-4-live"]["existing_model_id"] == "model-gemini-4-live"
            assert refreshed_presets["gemini-4-live"]["credential_source"] == "existing_model"
            assert refreshed_presets["gemini-4-live"]["reusable_base_url"] == "https://proxy.example.com/gemini"
            assert refreshed_presets["gpt-realtime"]["existing_model_id"] == "model-gpt-realtime"
            assert refreshed_presets["gpt-realtime-2.1"]["existing_model_id"] == "model-gpt-realtime-2-1"
            assert refreshed_presets["gpt-live-1"]["existing_model_id"] == "model-gpt-live-1"
            source = await _app._configurations.current()
            assert source is not None
            assert source.models["model-gemini-4-live"].model_configuration["base_url"] == (
                "https://proxy.example.com/gemini"
            )

            # Explicitly passing base_url=None selects the provider default instead of inheriting or reusing a custom URL.
            default_gemini = (
                (
                    await client.post(
                        "/api/computer/quick-model",
                        json={"preset": "gemini-4-live", "base_url": None},
                    )
                )
                .raise_for_status()
                .json()
            )
            assert default_gemini["id"] == "model-gemini-4-live-2"
            source = await _app._configurations.current()
            assert source is not None
            assert source.models["model-gemini-4-live-2"].model_configuration == {}

            # Omitting base_url still inherits an existing same-provider model's custom base_url when no env key is set.
            monkeypatch.delenv("OPENAI_API_KEY", raising=False)
            (
                await client.post(
                    "/api/computer/quick-model",
                    json={
                        "preset": "gpt-realtime",
                        "api_key": "sk-proxy-only",
                        "base_url": "https://proxy.example.com/openai",
                    },
                )
            ).raise_for_status()
            # Remove the default-endpoint models so only the custom-base-url OpenAI model remains reusable.
            for existing_name in ("model-gpt-realtime.yaml", "model-gpt-realtime-2-1.yaml", "model-gpt-live-1.yaml"):
                (tmp_path / "models" / existing_name).unlink()
            inherited_live = (
                (await client.post("/api/computer/quick-model", json={"preset": "gpt-live-1"}))
                .raise_for_status()
                .json()
            )
            source = await _app._configurations.current()
            assert source is not None
            assert source.models[inherited_live["id"]].model_configuration["base_url"] == (
                "https://proxy.example.com/openai"
            )
            # Clearing base_url (sending base_url=None) creates with the provider default, not the inherited URL.
            cleared_rt = (
                (await client.post("/api/computer/quick-model", json={"preset": "gpt-realtime-2.1", "base_url": None}))
                .raise_for_status()
                .json()
            )
            source = await _app._configurations.current()
            assert source is not None
            assert source.models[cleared_rt["id"]].model_configuration == {}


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


@pytest.mark.parametrize("target, stopping", [(None, False), ("model-primary", False), ("model-primary", True)])
async def test_computer_only_compacts_with_a_text_target_and_settles_at_close(tmp_path, monkeypatch, target, stopping):
    from a13n_harness_ui.model_runtime import HarnessUiModelResolver
    from pydantic_ai.messages import ModelResponse, TextPart
    from pydantic_ai.models.function import FunctionModel

    from .app_test_support import _write_configuration

    root = _write_configuration(tmp_path)
    (tmp_path / "models/live.yaml").write_text(
        'schema_version: "1"\nkind: model\nid: model-live\nname: Live\nroute: openai:gpt-realtime\nauthentication: {kind: api_key, env: OPENAI_API_KEY}\n'
    )
    config = {
        "model": "model-live",
        "enabled": True,
        "files_enabled": False,
        "shell_enabled": False,
        "compaction_model": target,
    }

    def content():
        return 'schema_version: "1"\nenvd: {computer_use: true}\nwebui: ' + json.dumps({"computer": config}) + "\n"

    root.write_text(content())
    models = [RealtimeFixture(), RealtimeFixture()]
    monkeypatch.setattr(computer, "realtime_model", AsyncMock(side_effect=[(m, {}) for m in models]))

    def mount(*_):
        desktop = DesktopFixture()
        return EnvironmentMount(desktop, desktop.descriptor.permissions)

    monkeypatch.setattr(computer, "computer_workspace_mount", AsyncMock(side_effect=mount))

    async def summarize(messages, info):
        assert "old screen" in str(messages) and not info.function_tools
        return ModelResponse(parts=[TextPart("Prior desktop summary")])

    async def resolve(self, model_id, *, thread_id):
        assert self.configured_models[model_id].model_id == target
        return FunctionModel(function=summarize)

    monkeypatch.setattr(HarnessUiModelResolver, "resolve", resolve)
    async with listener_with_app(tmp_path, configuration_path=root) as (http, _, app):
        monkeypatch.setattr(app.computer, "require_target", lambda *_: None)
        selection = computer.ComputerSelection(target_id=DISPLAY.target_id)
        async with app.computer.open(selection, local_owner=False) as run:
            await run.stream.send("old screen " + "x" * 65536, respond=False)
            if stopping:
                await app._compaction.stop_admission()
        operation = await app._compaction.inspect("thread_computer")
        if target is None or stopping:
            assert operation is None
            assert (await app._store.threads.get("thread_computer")).continuation is not None
            return
        assert operation is not None
        async with asyncio.timeout(10):
            ready = await app._compaction.wait("thread_computer", operation.input.basis.operation_id)
        assert ready.status == "ready"
        async with httpx.AsyncClient(base_url=http, headers={"Authorization": "Bearer test-only-key"}) as client:
            config["compaction_model"] = "model-live"
            invalid = await client.post(
                "/api/configuration/validate", params={"path": root.name}, json={"content": content()}
            )
            assert invalid.status_code == 400 and invalid.json()["error"]["code"] == "configuration_invalid"
            config["compaction_model"] = None
            (
                await client.put(f"/api/configuration/sources/{root.name}", json={"content": content()})
            ).raise_for_status()
        async with app.computer.open(selection, local_owner=False):
            assert "Prior desktop summary" in str(models[1].messages)
            assert (await app._compaction.inspect("thread_computer")) == ready
        assert await app._compaction.inspect("thread_computer") is None
        thread = await app._store.threads.get("thread_computer")
        saved = await app._store.read_continuation(thread.thread_id, thread.continuation)
        assert saved.harness_state.agent_context_state.get("a13n.compaction").data["restoration_pending"] is False
