"""Stdio transport and disconnect handling for ACP."""

from __future__ import annotations

import asyncio
import os
import select
import sys
from collections.abc import AsyncIterator, Callable, Coroutine, Iterable
from contextlib import AbstractAsyncContextManager, asynccontextmanager, contextmanager, suppress
from hashlib import sha256
from pathlib import Path
from queue import SimpleQueue
from threading import Thread
from typing import IO, Any, SupportsIndex, cast

import click
from acp import Agent
from acp.agent import AgentSideConnection
from acp.connection import Connection, StreamDirection, StreamEvent
from pydantic import BaseModel, Field, StrictBool

from a13n_harness_ui.acp_server import AcpAgent
from a13n_harness_ui.app import HarnessUiApp
from a13n_harness_ui.thread_service import RootThreadDefaults

_INSTANCE_CHAIN_ENV = "A13N_HARNESS_UI_ACP_INSTANCE_CHAIN"
_MAX_INSTANCE_CHAIN = 8


@contextmanager
def acp_instance(data_root: Path):
    """Fence recursive Host instances without disclosing configuration paths."""
    identity = sha256(os.fsencode(os.path.normcase(data_root.resolve()))).hexdigest()[:24]
    inherited = os.environ.get(_INSTANCE_CHAIN_ENV)
    # Only accept the bounded format produced by an ancestor Host.
    chain = tuple(inherited.split(":")) if inherited and len(inherited) <= 25 * _MAX_INSTANCE_CHAIN else ()
    if identity in chain or len(chain) >= _MAX_INSTANCE_CHAIN:
        raise click.ClickException("Recursive Harness UI ACP instance or ACP nesting limit reached.")
    os.environ[_INSTANCE_CHAIN_ENV] = ":".join((*chain, identity))
    try:
        yield
    finally:
        if inherited is None:
            os.environ.pop(_INSTANCE_CHAIN_ENV, None)
        else:
            os.environ[_INSTANCE_CHAIN_ENV] = inherited


class _StdinReader(asyncio.StreamReader):
    def __init__(self) -> None:
        # StreamReader pauses above twice this pending-input limit. The SDK
        # can still consume larger individual frames in chunks.
        super().__init__(limit=1024 * 1024)
        self._read_changed = asyncio.Event()
        self._eof_received = False
        self._pipe: asyncio.ReadTransport | None = None

    def set_transport(self, transport: asyncio.BaseTransport) -> None:
        super().set_transport(transport)
        self._pipe = cast(asyncio.ReadTransport, transport)

    def feed_data(self, data: Iterable[SupportsIndex]) -> None:
        super().feed_data(data)
        if self._pipe is not None and not self._pipe.is_reading():
            self._read_changed.set()

    def feed_eof(self) -> None:
        super().feed_eof()
        self._eof_received = True
        self._read_changed.set()

    async def wait_disconnected(self, stdin_fd: int) -> None:
        # Poll only while asyncio has paused reads. POLLHUP reports a closed
        # writer even with unread bytes in the pipe, without consuming them.
        hangup = select.poll()
        # Linux can report a socket peer's write-side shutdown as RDHUP
        # without HUP if that peer is still reading.
        hangup.register(stdin_fd, select.POLLHUP | getattr(select, "POLLRDHUP", 0))
        while not self._eof_received:
            if self._pipe is not None and not self._pipe.is_reading():
                try:
                    if hangup.poll(0):
                        return
                except OSError:
                    return
                await asyncio.sleep(0.05)
            else:
                await self._read_changed.wait()
                self._read_changed.clear()


@asynccontextmanager
async def _stdio(protocol: IO[str]) -> AsyncIterator[tuple[_StdinReader, asyncio.StreamWriter]]:
    loop = asyncio.get_running_loop()
    reader = _StdinReader()
    input_pipe, _ = await loop.connect_read_pipe(lambda: asyncio.StreamReaderProtocol(reader), sys.stdin)
    try:
        # asyncio's pipe flow control wakes drain() when abort() closes the
        # connection. The SDK's stdout protocol only wakes on resume_writing().
        unused_reader = asyncio.StreamReader()
        output_protocol = asyncio.StreamReaderProtocol(unused_reader)
        output_pipe, _ = await loop.connect_write_pipe(lambda: output_protocol, protocol)
        try:
            yield reader, asyncio.StreamWriter(output_pipe, output_protocol, None, loop)
        finally:
            if not output_pipe.is_closing():
                output_pipe.abort()
    finally:
        input_pipe.close()


class _WindowsStdout(asyncio.WriteTransport):
    def __init__(self, fd: int, protocol: asyncio.StreamReaderProtocol) -> None:
        self._loop = asyncio.get_running_loop()
        self._protocol = protocol
        self._closing = False
        self._pending = 0
        self._writes: SimpleQueue[bytes | None] = SimpleQueue()
        # Inherited Windows stdio handles use blocking I/O. Own a separate
        # binary descriptor in the worker so shutdown never closes it from
        # the event loop while a write is blocked.
        pipe = os.fdopen(os.dup(fd), "wb")
        Thread(target=self._pump, args=(pipe,), daemon=True).start()

    def _pump(self, pipe: IO[bytes]) -> None:
        with suppress(RuntimeError):  # The event loop can close before the worker exits.
            try:
                with pipe:
                    while (data := self._writes.get()) is not None:
                        pipe.write(data)
                        pipe.flush()
                        self._loop.call_soon_threadsafe(self._resume)
            except OSError:
                self._loop.call_soon_threadsafe(self._close, ConnectionResetError("ACP stdout write failed"))

    def _resume(self) -> None:
        self._pending -= 1
        if self._pending == 0 and not self._closing:
            self._protocol.resume_writing()

    def write(self, data: bytes | bytearray | memoryview) -> None:
        if self._closing:
            raise ConnectionResetError("ACP stdout is closed")
        self._pending += 1
        if self._pending == 1:
            self._protocol.pause_writing()
        self._writes.put(bytes(data))

    def is_closing(self) -> bool:
        return self._closing

    def _close(self, error: ConnectionError | None) -> None:
        if not self._closing:
            self._closing = True
            self._writes.put(None)
            self._protocol.connection_lost(error)

    def abort(self) -> None:
        self._close(None)

    close = abort


@asynccontextmanager
async def _windows_stdio(
    stdin_fd: int,
    stdout_fd: int,
) -> AsyncIterator[tuple[asyncio.StreamReader, asyncio.StreamWriter, asyncio.Event]]:
    loop = asyncio.get_running_loop()
    reader = asyncio.StreamReader(limit=1024 * 1024)
    disconnected = asyncio.Event()

    def feed_stdin() -> None:
        with suppress(RuntimeError):  # The event loop can close before the worker exits.
            try:
                # A private binary descriptor avoids text decoding and owns
                # the read until EOF, independently of interpreter stdio cleanup.
                with os.fdopen(os.dup(stdin_fd), "rb", buffering=0) as pipe:
                    while data := pipe.read(65536):
                        loop.call_soon_threadsafe(reader.feed_data, data)
            except OSError as exc:
                loop.call_soon_threadsafe(reader.set_exception, exc)
            finally:
                loop.call_soon_threadsafe(reader.feed_eof)
                loop.call_soon_threadsafe(disconnected.set)

    output_protocol = asyncio.StreamReaderProtocol(asyncio.StreamReader())
    output = _WindowsStdout(stdout_fd, output_protocol)
    writer = asyncio.StreamWriter(output, output_protocol, None, loop)
    try:
        Thread(target=feed_stdin, daemon=True).start()
        yield reader, writer, disconnected
    finally:
        output.abort()
        with suppress(ConnectionError):
            await writer.wait_closed()


async def _listen(connection: AgentSideConnection, wait_disconnected: Coroutine[object, object, object]) -> None:
    # A receive can be waiting to send a parse-error response. Observe
    # stdin closing even if the SDK listener cannot read more bytes.
    listener = asyncio.create_task(connection.listen())
    disconnect = asyncio.create_task(wait_disconnected)
    try:
        await asyncio.wait((listener, disconnect), return_when=asyncio.FIRST_COMPLETED)
        if listener.done():
            listener.result()
        if disconnect.done():
            disconnect.result()
    finally:
        for task in (listener, disconnect):
            task.cancel()
        await asyncio.gather(listener, disconnect, return_exceptions=True)


@asynccontextmanager
async def _stdio_with_disconnect(
    protocol: IO[str],
) -> AsyncIterator[tuple[asyncio.StreamReader, asyncio.StreamWriter, Callable[[], Coroutine[object, object, object]]]]:
    if sys.platform == "win32":
        stdin_fd = sys.stdin.fileno()
        # A child inheriting the Windows input pipe can block on startup while
        # the feeder reads it (CPython #78961). Only the feeder uses that pipe.
        with os.fdopen(os.dup(stdin_fd), "rb", buffering=0) as stdin, open(os.devnull, "rb", buffering=0) as null:
            os.dup2(null.fileno(), stdin_fd)
            try:
                async with _windows_stdio(stdin.fileno(), protocol.fileno()) as (reader, writer, disconnected):
                    yield reader, writer, disconnected.wait
            finally:
                os.dup2(stdin.fileno(), stdin_fd)
    else:
        stdin_fd = sys.stdin.fileno()
        async with _stdio(protocol) as (reader, writer):
            yield reader, writer, lambda: reader.wait_disconnected(stdin_fd)


class _SessionSetupObserver:
    """Publish initial updates only after the SDK has written a successful response."""

    def __init__(self, agent: AcpAgent) -> None:
        self.agent = agent
        self.pending: dict[int | str | None, str | None] = {}

    def __call__(self, event: StreamEvent) -> Coroutine[object, object, None] | None:
        frame = event.message
        if "id" not in frame or not isinstance(frame["id"], (int, str, type(None))):
            return None
        request_id = frame["id"]
        if event.direction is StreamDirection.INCOMING:
            if frame.get("method") in {"session/new", "session/fork"}:
                self.pending[request_id] = None
            elif frame.get("method") in {"session/resume", "session/load"} and isinstance(
                params := frame.get("params"), dict
            ):
                if isinstance(session_id := params.get("sessionId"), str):
                    self.pending[request_id] = session_id
            return None
        if "method" in frame or request_id not in self.pending:
            return None
        session_id = self.pending.pop(request_id)
        if not isinstance(result := frame.get("result"), dict):
            return None
        if session_id is None:
            session_id = result.get("sessionId")
        if isinstance(session_id, str):
            return self.agent.publish_session_setup(session_id)
        return None


class _BooleanConfigWrite(BaseModel):
    session_id: str = Field(alias="sessionId")
    config_id: str = Field(alias="configId")
    value: StrictBool


def agent_connection(
    agent: AcpAgent, writer: asyncio.StreamWriter, reader: asyncio.StreamReader
) -> AgentSideConnection:
    async def handle(method: str, params: Any, notification: bool) -> Any:
        # ACP 1.1 models boolean option readback, but its write request is
        # string-only. Preserve the JSON boolean while leaving all other SDK
        # routes, validation, serialization and lifecycle unchanged.
        if (
            method == "session/set_config_option"
            and not notification
            and isinstance(params, dict)
            and type(params.get("value")) is bool
        ):
            request = _BooleanConfigWrite.model_validate(params)
            return await agent.set_config_option(request.session_id, request.config_id, request.value)
        return await route(method, params, notification)

    connection = Connection(handle, writer, reader, listening=False, observers=[_SessionSetupObserver(agent)])
    attached, route = AgentSideConnection.attach(cast(Agent, agent), connection, use_unstable_protocol=True)
    return attached


async def serve(
    app_factory: AbstractAsyncContextManager[HarnessUiApp],
    *,
    unattended: bool = False,
    defaults: RootThreadDefaults | None = None,
) -> None:
    """Keep even subprocess and extension diagnostics away from the protocol descriptor."""
    sys.stdout.flush()
    with os.fdopen(os.dup(sys.stdout.fileno()), "w", encoding="utf-8") as original_stdout:
        os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
        try:
            with os.fdopen(os.dup(original_stdout.fileno()), "w", encoding="utf-8") as protocol:
                async with _stdio_with_disconnect(protocol) as (reader, writer, wait_disconnected):
                    closing = None
                    try:
                        async with app_factory as app:
                            if count := app.app_plugins.attention_count:
                                click.echo(
                                    f"App Plugin startup: {count} App(s) need attention. Run 'extensions' for details.",
                                    err=True,
                                )
                            agent = AcpAgent(app, unattended=unattended, defaults=defaults)
                            connection = agent_connection(agent, writer, reader)
                            session_info = asyncio.create_task(agent.watch_session_info())
                            try:
                                await _listen(connection, wait_disconnected())
                            finally:
                                agent.disconnect()
                                session_info.cancel()
                                if not writer.is_closing():
                                    writer.transport.abort()
                                await asyncio.gather(session_info, return_exceptions=True)
                                await agent.join_child_observers()
                                # Handlers must release independently of App Run settlement.
                                closing = asyncio.create_task(connection.close())
                    finally:
                        if closing is not None:
                            # An aborted writer can report connection loss when
                            # SDK close joins its sender. The client is gone.
                            with suppress(ConnectionError):
                                await closing
        finally:
            sys.stdout.flush()
            os.dup2(original_stdout.fileno(), sys.stdout.fileno())
