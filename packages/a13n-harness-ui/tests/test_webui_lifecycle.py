"""Listener exit is observable and does not wait for infinite browser streams."""

from __future__ import annotations

import base64
import json
import logging
import os
import re
import signal
import socket
import subprocess
import sys
import time
from contextlib import ExitStack, asynccontextmanager
from datetime import datetime
from pathlib import Path

import httpx
import psutil
import pytest
import uvicorn
from a13n_harness_ui.app import open_harness_ui_app
from a13n_harness_ui.webui import create_webui, run
from a13n_harness_ui.webui_lifecycle import RequestLog, WebUIServer
from anyio import Event, fail_after, sleep, sleep_forever
from starlette.routing import Route
from starlette.websockets import WebSocket, WebSocketDisconnect, WebSocketState
from websockets.exceptions import ConnectionClosed
from websockets.sync.client import connect

from ._webui_subprocess import INHERITED_LISTENER
from .test_app import _settings, _write_configuration

pytestmark = pytest.mark.usefixtures("migrated_databases")


@pytest.mark.anyio
async def test_realtime_shutdown_serializes_close_with_pending_channel_send(tmp_path: Path) -> None:
    stopping, close_started, channel_started = Event(), Event(), Event()
    stopping.set()
    messages = []
    received = 0

    @asynccontextmanager
    async def opened_app():
        async with open_harness_ui_app(_settings(tmp_path / "state")) as app:
            yield app

    async def receive():
        nonlocal received
        received += 1
        if received == 1:
            return {"type": "websocket.connect"}
        if received == 2:
            return {"type": "websocket.receive", "text": "{}"}
        if received == 3:
            await close_started.wait()
            return {
                "type": "websocket.receive",
                "text": json.dumps({"version": 1, "kind": "subscribe", "channel": "summary", "stream": "summary"}),
            }
        channel_started.set()
        await sleep_forever()

    async def send(message):
        messages.append(message)
        if message["type"] == "websocket.close":
            # Starlette has entered DISCONNECTED, but the ASGI close is still
            # pending. Force an observer to send in precisely this interval.
            close_started.set()
            await channel_started.wait()
            await sleep(0)

    server = create_webui(opened_app, api_key=None, stopping=stopping)
    endpoint = next(route.endpoint for route in server.routes if route.path == "/api/realtime/connect")
    async with server.router.lifespan_context(server):
        with fail_after(2):
            await endpoint(WebSocket({"type": "websocket"}, receive, send))
    assert [message["type"] for message in messages] == ["websocket.accept", "websocket.close"]
    assert messages[-1]["code"] == 1001


@pytest.mark.anyio
async def test_realtime_shutdown_does_not_close_after_a_failed_channel_send(tmp_path) -> None:
    stopping, ping_sent, failed = Event(), Event(), Event()
    messages = []
    received = 0

    @asynccontextmanager
    async def opened_app():
        async with open_harness_ui_app(_settings(tmp_path / "state")) as app:
            yield app

    async def receive():
        nonlocal received
        received += 1
        if received == 1:
            return {"type": "websocket.connect"}
        if received == 2:
            return {"type": "websocket.receive", "text": "{}"}
        await ping_sent.wait()
        # Reproduce the state left by a failed observer send before the task
        # group propagates its disconnect and cancels the shutdown heartbeat.
        with pytest.raises(WebSocketDisconnect):
            await socket.send_text('{"channel":"summary"}')
        assert socket.application_state is WebSocketState.DISCONNECTED
        failed.set()
        stopping.set()
        await sleep_forever()

    async def send(message):
        messages.append(message)
        if message["type"] == "websocket.send":
            if "channel" in json.loads(message["text"]):
                raise OSError("The server transport closed during shutdown")
            ping_sent.set()

    socket = WebSocket({"type": "websocket"}, receive, send)
    server = create_webui(opened_app, api_key=None, stopping=stopping)
    endpoint = next(route.endpoint for route in server.routes if route.path == "/api/realtime/connect")
    async with server.router.lifespan_context(server):
        with fail_after(2):
            await endpoint(socket)
    assert failed.is_set()
    assert not any(message["type"] == "websocket.close" for message in messages)


@pytest.mark.anyio
async def test_request_logs_use_route_template_not_private_inputs(caplog: pytest.LogCaptureFixture) -> None:
    async def endpoint(request):
        pass

    async def app(scope, receive, send):
        scope["route"] = Route("/api/threads/{thread_id}", endpoint)
        await send({"type": "http.response.start", "status": 404, "headers": []})
        await send({"type": "http.response.body", "body": b"private response"})

    async def receive():
        return {"type": "http.request", "body": b"private request"}

    async def send(message):
        pass

    with caplog.at_level(logging.INFO, logger="a13n_harness_ui.webui"):
        await RequestLog(app)(
            {
                "type": "http",
                "method": "GET",
                "path": "/api/threads/private-thread",
                "query_string": b"api_key=private-secret&path=/private/folder",
            },
            receive,
            send,
        )
    assert "GET /api/threads/{thread_id} → 404" in caplog.text
    assert "private" not in caplog.text


@pytest.mark.anyio
async def test_slow_cleanup_remains_observable_without_abandoning_it(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    stopping = Event()
    cleaned = False
    reported = Event()
    ticks = 0

    async def report_tick(seconds):
        nonlocal ticks
        assert seconds == 2
        ticks += 1
        if ticks > 1:
            # Entering the next tick proves the preceding log was emitted.
            reported.set()
            await sleep_forever()

    async def cleanup(self, sockets=None):
        nonlocal cleaned
        assert stopping.is_set()
        await reported.wait()
        assert "Still stopping WebUI" in caplog.text
        assert "WebUI stopped." not in caplog.text
        cleaned = True

    monkeypatch.setattr("a13n_harness_ui.webui_lifecycle.sleep", report_tick)
    monkeypatch.setattr(uvicorn.Server, "shutdown", cleanup)
    server = WebUIServer(uvicorn.Config("unused:app", log_config=None), stopping=stopping)
    with caplog.at_level(logging.INFO, logger="a13n_harness_ui.webui"), fail_after(5):
        await server.shutdown()
    assert cleaned
    assert "Still stopping WebUI" in caplog.text
    assert "WebUI stopped." in caplog.text


@pytest.mark.anyio
async def test_failed_startup_is_not_reported_as_success(caplog: pytest.LogCaptureFixture) -> None:
    @asynccontextmanager
    async def broken_app():
        raise RuntimeError("Fixture startup failure")
        yield  # pragma: no cover

    with caplog.at_level(logging.INFO, logger="a13n_harness_ui.webui"):
        with pytest.raises(SystemExit) as failure:
            await run(broken_app, port=0, api_key="test-key")
    assert failure.value.code == 3
    assert "WebUI ready" not in caplog.text


def test_stop_request_is_visible_even_during_startup(caplog: pytest.LogCaptureFixture) -> None:
    server = WebUIServer(uvicorn.Config("unused:app", log_config=None), stopping=Event())
    with caplog.at_level(logging.INFO, logger="a13n_harness_ui.webui"):
        server.handle_exit(signal.SIGINT, None)
    assert server.should_exit
    assert "Stop requested. Waiting for WebUI startup or cleanup" in caplog.text


_SERVER = """
import asyncio
import importlib.metadata
import os
import sys
from pathlib import Path
# A log file keeps the server and its PTY independent of when the parent drains output.
with open(Path(sys.argv[1]) / 'server.log', 'wb') as log:
    os.dup2(log.fileno(), 1)
    os.dup2(log.fileno(), 2)
os.fsync = lambda fd: None
_EPS = importlib.metadata.entry_points()
def _cached_ep(**params):
    return _EPS.select(**params) if params else _EPS
importlib.metadata.entry_points = _cached_ep
from a13n_logging import configure_logging, LogFormat
from a13n_harness_ui import app_plugins
from a13n_harness_ui.connectors import catalog as _conn_catalog
from a13n_harness_ui.model_providers import catalog as _mp_catalog
from a13n_harness_ui.storage import database as _db_mod
app_plugins.entry_points = _cached_ep
_conn_catalog.entry_points = _cached_ep
_mp_catalog.entry_points = _cached_ep
class _NoopMigrator:
    def __init__(self, path, *, busy_timeout_seconds=5.0): pass
    def upgrade(self): pass
    def verify_current(self): pass
_db_mod.DatabaseMigrator = _NoopMigrator
_db_mod._run_protected = lambda path, op: None
from a13n_harness_ui.app import HarnessUiApp, open_harness_ui_app
from anyio import sleep_forever
async def _idle(self):
    await sleep_forever()
HarnessUiApp._prune_storage_periodically = _idle
HarnessUiApp._maintain_read_models = _idle
from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
from a13n_harness_ui.model_runtime import HarnessUiModelResolver
from a13n_harness_ui.webui import WebUIServer, run
from pydantic_ai.models.function import FunctionModel

root = Path(sys.argv[1])
events = socket.socket(fileno=int(sys.argv[5]))
startup = WebUIServer.startup
async def ready(self, sockets=None):
    await startup(self, sockets)
    if self.started:
        events.sendall(b'R')
WebUIServer.startup = ready
async def stream(messages, info):
    try:
        yield 'Working'
        events.sendall(b'S')
        await asyncio.Event().wait()
    finally:
        (root / 'run-stopped').touch()
async def resolve(self, context, model_id):
    return FunctionModel(stream_function=stream)
from a13n_harness_ui import model_catalog
async def bundled():
    return model_catalog.bundled_models()
model_catalog.fetch_directory = bundled
HarnessUiModelResolver.__call__ = resolve
configure_logging(logger_names=('a13n_harness_ui', 'uvicorn'), log_format=LogFormat.json)
from a13n_harness_ui.shutdown import Shutdown
original_enter = Shutdown.enter
def enter(self, phase):
    original_enter(self, phase)
    if phase == 'saving restart boundaries':
        events.sendall(b'D')
Shutdown.enter = enter
settings = HarnessUiSettings(storage=StorageSettings(data_root=root / 'data'), pricing_auto_update=False, shutdown_timeout_seconds=float(sys.argv[3]))
try:
    asyncio.run(run(
        lambda: open_harness_ui_app(settings, configuration_path=root / 'a13n-harness-ui.yaml', host_mode='webui', share_computer=True, instrumentation=None),
        port=int(sys.argv[4]), api_key='lifecycle-test-key',
    ))
except KeyboardInterrupt:
    pass
"""


@pytest.mark.xdist_group("harness-ui-posix-zygote")
@pytest.mark.skipif(os.name != "posix", reason="POSIX signals and native PTY")
def test_signals_close_live_browser_streams_and_owned_run_and_pty(
    tmp_path: Path, migrated_database_template: bytes, posix_zygote
) -> None:
    configuration = _write_configuration(tmp_path)
    configuration.write_text(configuration.read_text() + "browser:\n  mode: disabled\n")
    (tmp_path / "data").mkdir(parents=True, exist_ok=True)
    (tmp_path / "data" / "metadata.sqlite3").write_bytes(migrated_database_template)
    # No personal shell startup files, provider traffic or browser dependency.
    env = {
        **os.environ,
        "HOME": str(tmp_path),
        "SHELL": "/bin/sh",
        "ENV": "/dev/null",
        "BASH_ENV": "/dev/null",
    }
    reader, writer = socket.socketpair()
    with writer, socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        if posix_zygote is not None:
            process = posix_zygote.popen(
                INHERITED_LISTENER + _SERVER,
                argv=["-c", str(tmp_path), "0", "60", str(port), "0"],
                env=env,
                merge_stderr=True,
                extra_fds=(sock.fileno(), writer.fileno()),
                extra_fd_argv=[(2, 0), (5, 1)],
            )
        else:
            process = subprocess.Popen(
                [
                    sys.executable,
                    "-u",
                    "-c",
                    INHERITED_LISTENER + _SERVER,
                    str(tmp_path),
                    str(sock.fileno()),
                    "60",
                    str(port),
                    str(writer.fileno()),
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                env=env,
                pass_fds=(sock.fileno(), writer.fileno()),
            )
    terminal_pid = None
    output = ""
    try:
        with (
            reader,
            httpx.Client(
                base_url=f"http://127.0.0.1:{port}",
                headers={"Authorization": "Bearer lifecycle-test-key"},
                trust_env=False,
                timeout=5,
            ) as api,
            ExitStack() as clients,
        ):
            reader.settimeout(60)
            assert reader.recv(1) == b"R", "Listener closed before startup"
            assert api.get("/readyz").status_code == 200
            created = api.post("/api/threads", json={})
            assert created.status_code == 200, created.text
            thread = created.json()["thread_id"]
            submitted = api.post(f"/api/threads/{thread}/submit", json={"parts": ["Keep working until shutdown"]})
            assert submitted.status_code == 200, submitted.text
            terminal = api.post("/api/host/terminals", json={"cwd": str(tmp_path)}).json()
            assert "terminal_id" in terminal, terminal
            realtime = clients.enter_context(connect(f"ws://127.0.0.1:{port}/api/realtime/connect", proxy=None))
            realtime.send(json.dumps({"api_key": "lifecycle-test-key"}))
            for stream in ("summary", "focus"):
                realtime.send(
                    json.dumps(
                        {
                            "version": 1,
                            "kind": "subscribe",
                            "channel": stream,
                            "stream": stream,
                            "root_thread_id": thread if stream == "focus" else None,
                        }
                    )
                )
                while json.loads(realtime.recv(timeout=5)).get("channel") != stream:
                    pass
            ws = clients.enter_context(
                connect(f"ws://127.0.0.1:{port}/api/host/terminals/{terminal['terminal_id']}/connect", proxy=None)
            )
            ws.send(json.dumps({"api_key": "lifecycle-test-key"}))
            initial = json.loads(ws.recv(timeout=5))
            assert initial["kind"] == "terminal"
            ws.send(json.dumps({"kind": "control", "control_epoch": 0}))
            while True:
                controlled = json.loads(ws.recv(timeout=5))
                if controlled.get("terminal", {}).get("controller") == initial["participant_id"]:
                    break
            ws.send(
                json.dumps(
                    {
                        "kind": "input",
                        "control_epoch": controlled["terminal"]["control_epoch"],
                        "text": "printf '\\n__PID_%s__\\n' \"$$\"\n",
                    }
                )
            )
            output_bytes = bytearray()
            deadline = time.monotonic() + 10
            while (match := re.search(rb"__PID_(\d+)__", output_bytes)) is None:
                frame = json.loads(ws.recv(timeout=max(0, deadline - time.monotonic())))
                output_bytes.extend(base64.b64decode(frame.get("data_base64", "")))
            terminal_pid = int(match[1])
            assert psutil.pid_exists(terminal_pid)
            reader.settimeout(15)
            assert reader.recv(1) == b"S", "Run did not start"
            process.send_signal(signal.SIGTERM)
            assert reader.recv(1) == b"D", "App did not enter lifespan shutdown"
            process.send_signal(signal.SIGINT)
            # Confirm the live clients see the server's close before waiting for
            # interpreter exit. Drain any updates queued before the close frame.
            deadline = time.monotonic() + 5
            for stream in (realtime, ws):
                with pytest.raises(ConnectionClosed):
                    while True:
                        stream.recv(timeout=max(0, deadline - time.monotonic()))
            process.wait(timeout=8)
        output = (tmp_path / "server.log").read_text(encoding="utf-8")
        # Bound the server's own stop; interpreter teardown is slowed by load and coverage saves.
        logged = {
            record["message"]: datetime.fromisoformat(record["timestamp"])
            for record in (json.loads(line) for line in output.splitlines() if line.startswith("{"))
        }
        requested = next(timestamp for message, timestamp in logged.items() if message.startswith("Stop requested."))
        assert (logged["WebUI stopped."] - requested).total_seconds() < 3, output
        assert "Stop requested again: ending App grace" in output
        assert (tmp_path / "run-stopped").exists(), output
        assert not psutil.pid_exists(terminal_pid), output
        for message in (
            "Starting WebUI",
            "WebUI ready",
            "Stop requested.",
            "Stopping WebUI",
            "WebUI stopped",
        ):
            assert message in output
        assert "POST /api/threads/{thread_id}/submit" in output
        assert "timeout graceful shutdown exceeded" not in output
        assert "Traceback" not in output
        assert "lifecycle-test-key" not in output
        assert str(tmp_path) not in output
        assert process.returncode in (0, -signal.SIGTERM), output
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)
        if sys.exc_info()[0] is not None and (tmp_path / "server.log").exists():
            print((tmp_path / "server.log").read_text(encoding="utf-8"))
        if terminal_pid and psutil.pid_exists(terminal_pid):
            os.killpg(terminal_pid, signal.SIGKILL)


@pytest.mark.anyio
async def test_projection_errors_log_safe_reasons_and_thread_identity(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
    from a13n_harness_ui.webui import create_webui

    _write_configuration(tmp_path)
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    server = create_webui(
        lambda: open_harness_ui_app(settings, configuration_path=tmp_path / "a13n-harness-ui.yaml"),
        api_key="private-test-key",
    )
    async with server.router.lifespan_context(server):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=server),
            base_url="http://127.0.0.1",
            headers={"Authorization": "Bearer private-test-key"},
        ) as client:
            thread = (await client.post("/api/threads", json={})).json()
            thread_id = thread["thread_id"]
            for endpoint, status, code, reason in (
                ("transcript", 400, "thread_history_continuation_changed", "Saved history changed"),
                ("decisions", 409, "thread_continuation_conflict", "selected continuation changed"),
            ):
                caplog.clear()
                with caplog.at_level(logging.WARNING, logger="a13n_harness_ui.webui"):
                    response = await client.get(
                        f"/api/threads/{thread_id}/{endpoint}",
                        params={"expected_continuation_id": "private-stale-continuation"},
                    )
                assert response.status_code == status
                assert response.json()["error"]["code"] == code
                records = [record for record in caplog.records if record.name == "a13n_harness_ui.webui"]
                assert len(records) == 1
                assert records[0].error_code == code
                assert records[0].thread_id == thread_id
                assert reason in records[0].reason
                assert "error_code=" not in records[0].getMessage()
                assert "private" not in caplog.text


@pytest.mark.anyio
async def test_error_diagnostics_do_not_log_dynamic_messages_or_arbitrary_route_values(
    caplog: pytest.LogCaptureFixture,
) -> None:
    from a13n_harness_ui.webui import _error

    async def endpoint(request):
        pass

    async def app(scope, receive, send):
        scope["route"] = Route("/api/threads/{thread_id}/transcript", endpoint)
        scope["path_params"] = {"thread_id": "/private/folder", "path": "/private/config"}
        await _error("configuration_invalid", "private-secret and /private/folder", 400)(scope, receive, send)

    async def receive():
        return {"type": "http.request", "body": b"private request"}

    messages = []

    async def send(message):
        messages.append(message)

    with caplog.at_level(logging.WARNING, logger="a13n_harness_ui.webui"):
        await RequestLog(app)({"type": "http", "method": "GET", "path": "/private/folder"}, receive, send)
    assert caplog.records[-1].error_code == "configuration_invalid"
    assert "private" not in caplog.text
    # The response body remains available to its authenticated caller, unmodified.
    assert b"private-secret" in messages[-1]["body"]


@pytest.mark.parametrize("separator", ["_", "-"])
def test_ordered_prompt_preserves_presentation_source_identity(separator: str) -> None:
    from a13n_harness_ui.app import ComposerInput
    from a13n_harness_ui.webui import PromptRequest

    source_id = f"input{separator}{'a' * 32}"
    request = PromptRequest(parts=("hello",), source_id=source_id)
    captured = request.input()
    assert isinstance(captured, ComposerInput)
    assert captured.source_id == source_id
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        PromptRequest.model_validate({"prompt": "legacy"})


@pytest.mark.parametrize(
    "values",
    [
        {"prompt": "legacy", "source_id": "input_" + "a" * 32},
        {"parts": ["hello"], "source_id": "not-an-input-id"},
        {"parts": ["hello"], "source_id": "input_" + "A" * 32},
    ],
)
def test_prompt_rejects_invalid_presentation_identity(values: dict[str, object]) -> None:
    from a13n_harness_ui.webui import PromptRequest
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        PromptRequest.model_validate(values)


@pytest.mark.anyio
@pytest.mark.parametrize(
    "route,failure",
    [
        # Both routes share InteractiveOutput's closed-transport classification.
        ("/api/realtime/connect", 'Cannot call "send" once a close message has been sent.'),
        (
            "/api/presence/connect",
            "Unexpected ASGI message 'websocket.send', after sending 'websocket.close' or response already completed.",
        ),
    ],
)
async def test_interactive_output_handles_transport_close_before_disconnect_is_received(tmp_path, route, failure):
    received = 0
    applications = []

    @asynccontextmanager
    async def opened_app():
        async with open_harness_ui_app(_settings(tmp_path / "state")) as app:
            applications.append(app)
            yield app

    async def receive():
        nonlocal received
        received += 1
        if received == 1:
            return {"type": "websocket.connect"}
        if received == 2:
            return {"type": "websocket.receive", "text": "{}"}
        await sleep_forever()

    async def send(message):
        if message["type"] == "websocket.send":
            # A server-side transport close can precede Starlette's receive
            # observation. Its application state still says CONNECTED here.
            raise RuntimeError(failure)

    server = create_webui(opened_app, api_key=None)
    endpoint = next(item.endpoint for item in server.routes if item.path == route)
    async with server.router.lifespan_context(server):
        with fail_after(2):
            await endpoint(WebSocket({"type": "websocket"}, receive, send))
        assert applications[0].page_presence().participants == {}


@pytest.mark.anyio
async def test_interactive_output_serializes_producers_with_close_and_preserves_unrelated_errors():
    from a13n_harness_ui.interactive_transport import InteractiveOutput
    from a13n_harness_ui.page_presence import PresenceFrame
    from anyio import create_task_group, wait_all_tasks_blocked

    started, release = Event(), Event()
    messages = []

    async def receive():
        return {"type": "websocket.connect"}

    async def send(message):
        messages.append(message)
        if message["type"] == "websocket.send":
            started.set()
            await release.wait()

    socket = WebSocket({"type": "websocket"}, receive, send)
    await socket.accept()
    output = InteractiveOutput(socket)
    async with create_task_group() as group:
        group.start_soon(output.send, PresenceFrame(participants=()))
        await started.wait()
        group.start_soon(output.close)
        await wait_all_tasks_blocked()
        assert [message["type"] for message in messages] == ["websocket.accept", "websocket.send"]
        release.set()
    with pytest.raises(WebSocketDisconnect):
        await output.send(PresenceFrame(participants=()))
    await output.close()
    assert [message["type"] for message in messages] == ["websocket.accept", "websocket.send", "websocket.close"]

    async def broken(message):
        if message["type"] == "websocket.send":
            raise RuntimeError("Unrelated application defect")

    socket = WebSocket({"type": "websocket"}, receive, broken)
    await socket.accept()
    with pytest.raises(RuntimeError, match="Unrelated application defect"):
        await InteractiveOutput(socket).send(PresenceFrame(participants=()))
