"""Isolated ACP subprocess and JSON-RPC helpers for wire tests."""

from __future__ import annotations

import asyncio
import json
import os
import socket
import sys
from collections.abc import Callable, Iterable
from contextlib import asynccontextmanager, suppress
from functools import partial
from pathlib import Path
from typing import Any

import a13n_harness_ui.model_accounts.codex_transport as codex
from a13n_harness.acp import LocalStdioTransport
from a13n_harness.capabilities.tool_review import ToolReviewAssessment, ToolReviewResult
from a13n_harness.tools.permissions import ToolPermissionsCapability
from pydantic_ai.messages import ToolCallPart, ToolReturnPart, UserPromptPart
from pydantic_ai.models.function import DeltaToolCall, FunctionModel

PROFILE = "dev.a13n.harness-ui"


async def review(self, request, *, context):
    return ToolReviewResult(assessment=ToolReviewAssessment(risk="extra_high", reason="flagged by test reviewer"))


async def stream(model, messages, info, *, workspace):
    prompts = [str(p.content) for m in messages for p in m.parts if isinstance(p, UserPromptPart)]
    if any("model check" in p for p in prompts):
        yield f"{model} {info.model_request_parameters.thinking}"
        return
    if any("shell check" in p for p in prompts):
        (workspace / "shell-tool-surface").write_text(
            json.dumps(sorted(t.name for t in info.function_tools)), encoding="utf-8"
        )
        (workspace / "shell-instructions").write_text(info.instructions or "", encoding="utf-8")
        returns = [
            p for m in messages for p in m.parts if isinstance(p, ToolReturnPart) and p.tool_name == "shell_exec"
        ]
        if not returns:
            command = "echo ran > shell-marker"
            yield {0: DeltaToolCall(name="shell_exec", json_args=json.dumps({"command": command}))}
            return
        result = str(returns[0].content)
        if "denied in unattended mode" in result:
            yield "denied automatically"
        elif returns[0].outcome == "denied":
            yield "denied by client"
        else:
            yield "command finished"
        return
    if any("wait here" in p for p in prompts) and not any("steer now" in p for p in prompts):
        yield "waiting"
        await asyncio.Event().wait()
    tool_names = {t.name for t in info.function_tools}
    if any("show tools" in p for p in prompts):
        assert "post_to_inbox" not in tool_names, "WebUI Inbox tool was exposed in ACP"
    if any("show tools" in p for p in prompts) and "opted_opt_echo" in tool_names:
        assert "opted_opt_forbidden" not in tool_names, "Explicit ask escaped pre-exposure filtering"
        if not any(isinstance(p, ToolCallPart) and p.tool_name == "opted_opt_echo" for m in messages for p in m.parts):
            yield {0: DeltaToolCall(name="opted_opt_echo", json_args="{}")}
            return
        if any(isinstance(p, ToolReturnPart) and "tool returned" in str(p.content) for m in messages for p in m.parts):
            yield "MCP worked"
            return
    yield "final answer"


def _model(name, *, workspace: Path):
    return FunctionModel(
        stream_function=partial(stream, name, workspace=workspace), profile={"supports_thinking": True}
    )


_FAKE = f"""
import asyncio
import importlib.metadata
import json
import os
import sys
from pathlib import Path
os.fsync = lambda fd: None
sys.path.insert(0, {str(Path(__file__).parent)!r})
_EPS = importlib.metadata.entry_points()
def _cached_entry_points(**params):
    return _EPS.select(**params) if params else _EPS
importlib.metadata.entry_points = _cached_entry_points
from a13n_harness_ui import app_plugins
from a13n_harness_ui.connectors import catalog as _conn_catalog
from a13n_harness_ui.model_providers import catalog as _mp_catalog
app_plugins.entry_points = _cached_entry_points
_conn_catalog.entry_points = _cached_entry_points
_mp_catalog.entry_points = _cached_entry_points
from acp_test_support import codex, FunctionModel, ToolPermissionsCapability, _model, review
from a13n_harness_ui.cli import main
ToolPermissionsCapability.review = review
codex.SubscriptionCodexModel = lambda name, **kw: _model(name, workspace=Path.cwd())
main()
"""


class FramePeer:
    """Inject scripted ACP messages while exercising the real SDK session and notification handlers."""

    def __init__(self, handle: Callable[[dict[str, Any]], Iterable[dict[str, Any]]]) -> None:
        self.handle = handle
        self.incoming: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()

    @asynccontextmanager
    async def open(self):
        try:
            yield self
        finally:
            await self.close()

    async def send(self, message: dict[str, Any]) -> None:
        for reply in self.handle(message):
            self.incoming.put_nowait(reply)

    async def receive(self) -> dict[str, Any] | None:
        return await self.incoming.get()

    async def close(self) -> None:
        self.incoming.put_nowait(None)


def script_local_peer(monkeypatch, arguments: tuple[str, ...], create: Callable[[], FramePeer]) -> None:
    original = LocalStdioTransport.open

    def open_peer(self: LocalStdioTransport):
        if self.arguments == arguments:
            return create().open()
        return original(self)

    monkeypatch.setattr(LocalStdioTransport, "open", open_peer)


class Rpc:
    def __init__(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter | None, stdin_peer: socket.socket | None = None
    ):
        self.reader = reader
        self.writer = writer
        self.stdin_peer = stdin_peer

    async def send_bytes(self, data: bytes) -> None:
        if self.stdin_peer is not None:
            await asyncio.get_running_loop().sock_sendall(self.stdin_peer, data)
        else:
            assert self.writer is not None
            self.writer.write(data)
            await self.writer.drain()

    def shutdown_input(self) -> None:
        if self.stdin_peer is not None:
            self.stdin_peer.shutdown(socket.SHUT_WR)
        else:
            assert self.writer is not None
            self.writer.transport.abort()

    async def send(self, method, *, id=None, **params):
        msg = {"jsonrpc": "2.0", "method": method, "params": params}
        if id is not None:
            msg["id"] = id
        await self.send_bytes(json.dumps(msg).encode() + b"\n")

    async def receive(self):
        # The reader's backpressure limit can be smaller than one ACP frame.
        frame = bytearray()
        async with asyncio.timeout(45):
            while True:
                try:
                    frame.extend(await self.reader.readuntil(b"\n"))
                except asyncio.LimitOverrunError as error:
                    frame.extend(await self.reader.readexactly(error.consumed))
                except asyncio.IncompleteReadError as error:
                    raise AssertionError("Unexpected EOF on the ACP pipe") from error
                else:
                    return json.loads(frame)

    async def response(self, id):
        frames = []
        async with asyncio.timeout(60):
            while (frame := await self.receive()).get("id") != id:
                frames.append(frame)
                assert len(frames) <= 256
        return frame, frames


class ProcessRpc(Rpc):
    def __init__(self, process: asyncio.subprocess.Process, stdin_peer: socket.socket | None):
        assert process.stdout is not None
        super().__init__(process.stdout, process.stdin, stdin_peer)
        self.process = process
        self.diagnostics = ""


async def _initialize(rpc: Rpc, *, unattended: bool, init_meta: dict[str, str] | None = None) -> None:
    params = {"_meta": init_meta} if init_meta else {}
    await rpc.send("initialize", id=1, protocolVersion=1, clientCapabilities={}, **params)
    result, frames = await rpc.response(1)
    assert not frames
    assert result["result"]["protocolVersion"] == 1
    profile = result["result"]["_meta"][PROFILE]
    assert profile["version"] == 2 and profile["unattended"] is unattended
    assert "inspect" in profile["features"]
    assert "resume" in result["result"]["agentCapabilities"]["sessionCapabilities"]


@asynccontextmanager
async def _in_process_agent(
    path: Path, tmp_path: Path, monkeypatch, *, unattended: bool = False, model_factory=None, initialize: bool = True
):
    """Run the real App and SDK dispatch without the CLI's global stdio setup."""

    from a13n_harness_ui.acp_server import AcpAgent
    from a13n_harness_ui.acp_stdio import agent_connection
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.settings_loader import load_harness_ui_settings

    def default_model(name, **kwargs):
        return _model(name, workspace=tmp_path)

    monkeypatch.setattr(codex, "SubscriptionCodexModel", model_factory or default_model)
    monkeypatch.setattr(ToolPermissionsCapability, "review", review)
    source = await load_harness_ui_settings(path, data_root=tmp_path / "data")

    async def serve(server_reader: asyncio.StreamReader, server_writer: asyncio.StreamWriter) -> None:
        closing = None
        try:
            async with open_harness_ui_app(
                source.settings, configuration_path=source.path, unattended=unattended, mcp_input_enabled=not unattended
            ) as app:
                agent = AcpAgent(app, unattended=unattended)
                connection = agent_connection(agent, server_writer, server_reader)
                info = asyncio.create_task(agent.watch_session_info())
                try:
                    with suppress(BrokenPipeError, ConnectionResetError):
                        await connection.listen()
                finally:
                    agent.disconnect()
                    server_writer.transport.abort()
                    info.cancel()
                    await asyncio.gather(info, return_exceptions=True)
                    await agent.join_child_observers()
                    closing = asyncio.create_task(connection.close())
        finally:
            if closing is not None:
                with suppress(ConnectionError):
                    await closing

    client, server = socket.socketpair()
    with client, server:
        reader, writer = await asyncio.open_connection(sock=client)
        server_reader, server_writer = await asyncio.open_connection(sock=server)
        task = asyncio.create_task(serve(server_reader, server_writer))
        rpc = Rpc(reader, writer)
        try:
            if initialize:
                await _initialize(rpc, unattended=unattended)
            yield rpc
        finally:
            writer.close()
            with suppress(ConnectionError):
                await writer.wait_closed()
            await asyncio.wait_for(task, 45)


@asynccontextmanager
async def _agent(
    path: Path,
    tmp_path: Path,
    migrated_database_template: bytes,
    *,
    unattended: bool = False,
    hooks: str = "",
    discard_stdout: bool = False,
    init_meta: dict[str, str] | None = None,
    stdin_sockets: tuple[socket.socket, socket.socket] | None = None,
    barrier_fd: int | None = None,
    zygote=None,
):
    barrier = {"pass_fds": (barrier_fd,)} if barrier_fd is not None else {}
    environment = os.environ.copy()
    if barrier_fd is not None:
        environment["ACP_TEST_BARRIER_FD"] = str(barrier_fd)
    # The worker's migration fixtures do not reach the subprocess. Start it
    # with the same pre-migrated DB; these tests exercise transport, not DDL.
    data_root = tmp_path / "data"
    data_root.mkdir(exist_ok=True)
    (data_root / "metadata.sqlite3").write_bytes(migrated_database_template)
    code = _FAKE.removesuffix("main()\n") + hooks + "\nmain()\n"
    cli_args = [
        "--config",
        str(path),
        "--data-root",
        str(tmp_path / "data"),
        "acp",
        *(("--unattended",) if unattended else ()),
    ]
    if zygote is not None:
        process = await zygote.open_async(
            code,
            argv=["-c", *cli_args],
            env=environment,
            cwd=tmp_path,
            stdin_fd=stdin_sockets[1].fileno() if stdin_sockets else None,
            extra_fds=(barrier_fd,) if barrier_fd is not None else (),
            extra_fd_env=[("ACP_TEST_BARRIER_FD", 0)] if barrier_fd is not None else [],
            limit=8192 if discard_stdout else 65536,
        )
    else:
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-c",
            code,
            *cli_args,
            env=environment,
            cwd=tmp_path,
            stdin=stdin_sockets[1] if stdin_sockets else asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            limit=8192 if discard_stdout else 65536,
            **barrier,
        )
    if stdin_sockets:
        stdin_sockets[1].close()
        stdin_sockets[0].setblocking(False)
    assert process.stderr and process.stdout
    stderr = asyncio.create_task(process.stderr.read())
    try:
        rpc = ProcessRpc(process, stdin_sockets[0] if stdin_sockets else None)
        await _initialize(rpc, unattended=unattended, init_meta=init_meta)
        yield rpc
    finally:
        if process.stdin is not None:
            process.stdin.close()
        if stdin_sockets and process.returncode is None:
            stdin_sockets[0].close()
        stdout = asyncio.create_task(process.stdout.read()) if discard_stdout else None
        try:
            await asyncio.wait_for(process.wait(), 30)
        except TimeoutError:
            process.kill()
            await process.wait()
        if stdout is not None:
            await stdout
        diagnostics = (await stderr).decode()
        if sys.exc_info()[0] is not None:
            print(diagnostics)
        rpc.diagnostics = diagnostics
        assert process.returncode == 0, diagnostics
        assert not await process.stdout.read(), "Unexpected trailing stdout"


def observe_backpressured_eof(set_attribute, announce: Callable[[str], None]) -> None:
    """Observe the production transport on either side of the process boundary."""
    from a13n_harness_ui.acp_server import AcpAgent
    from a13n_harness_ui.acp_stdio import _StdinReader
    from a13n_harness_ui.app import HarnessUiApp

    original_drain = asyncio.StreamWriter.drain
    original_ext_method = AcpAgent.ext_method
    original_readuntil = _StdinReader.readuntil
    original_feed_data = _StdinReader.feed_data
    original_stop = HarnessUiApp._stop
    announced: set[str] = set()

    def notify(event: str) -> None:
        if event not in announced:
            announced.add(event)
            announce(event)

    async def drain(self):
        _, high = self.transport.get_write_buffer_limits()
        if self.transport.get_write_buffer_size() > high:
            notify("stdout-blocked")
        await original_drain(self)

    async def ext_method(self, method, params):
        if method == "a13n/inspect":
            return {"fixture": "x" * (1024 * 1024)}
        return await original_ext_method(self, method, params)

    async def readuntil(self, separator):
        line = await original_readuntil(self, separator)
        if line == b"not JSON\n":
            notify("parse-error-read")
        return line

    def feed_data(self, data):
        original_feed_data(self, data)
        if self._pipe is not None and not self._pipe.is_reading():
            notify("stdin-high-water")

    async def stop(self, **kwargs):
        notify("app-stopping")
        await original_stop(self, **kwargs)

    set_attribute(asyncio.StreamWriter, "drain", drain)
    set_attribute(AcpAgent, "ext_method", ext_method)
    set_attribute(_StdinReader, "readuntil", readuntil)
    set_attribute(_StdinReader, "feed_data", feed_data)
    set_attribute(HarnessUiApp, "_stop", stop)


async def _wait_for_marker(path: Path, *, timeout: float = 45) -> None:
    async with asyncio.timeout(timeout):
        while not path.exists():
            await asyncio.sleep(0.02)
