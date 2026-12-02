"""ACP stdio transport, flow control, and extension negotiation tests."""

from __future__ import annotations

import asyncio
import json
import os
import socket
from contextlib import ExitStack, asynccontextmanager
from types import SimpleNamespace
from typing import cast

import pytest
from a13n_harness_ui.acp_server import AcpAgent, _Turn
from a13n_harness_ui.app import HarnessUiApp
from acp import Client
from acp.schema import TextContentBlock

from .acp_test_support import PROFILE, _agent, _in_process_agent
from .test_interactive import _seed

pytestmark = pytest.mark.usefixtures("migrated_databases")


_BARRIER = """
import os
import socket

barrier = socket.socket(fileno=int(os.environ['ACP_TEST_BARRIER_FD']))

def announce(event):
    barrier.sendall(event.encode() + b'\\n')

async def await_release():
    barrier.setblocking(False)
    try:
        assert await asyncio.get_running_loop().sock_recv(barrier, 1) == b'x'
    finally:
        barrier.setblocking(True)
"""


@asynccontextmanager
async def _barrier_agent(path, tmp_path, *, hooks, **kwargs):
    peer, child = socket.socketpair()
    with peer, child:
        peer.setblocking(False)
        reader, writer = await asyncio.open_connection(sock=peer)

        async def expect(event):
            async with asyncio.timeout(20):
                assert await reader.readline() == event.encode() + b"\n"

        async def release():
            writer.write(b"x")
            await writer.drain()

        try:
            async with _agent(path, tmp_path, hooks=_BARRIER + hooks, barrier_fd=child.fileno(), **kwargs) as rpc:
                child.close()
                yield rpc, expect, release
        finally:
            writer.close()
            await writer.wait_closed()


@pytest.mark.anyio
@pytest.mark.parametrize("output", ["closed", "blocked"])
async def test_windows_stdio_pipe_transport(output):
    from a13n_harness_ui.acp_stdio import _windows_stdio

    stdin_fd, input_fd = os.pipe()
    output_fd, stdout_fd = os.pipe()
    with (
        os.fdopen(stdin_fd, "rb", buffering=0),
        os.fdopen(input_fd, "wb", buffering=0) as peer_writer,
        os.fdopen(output_fd, "rb", buffering=0) as peer_reader,
        os.fdopen(stdout_fd, "wb", buffering=0),
    ):
        async with asyncio.timeout(5):
            async with _windows_stdio(stdin_fd, stdout_fd) as (reader, writer, disconnected):
                frame = '"字"\n'.encode()
                peer_writer.write(frame)
                assert await reader.readline() == frame
                writer.write(frame)
                await writer.drain()
                assert peer_reader.read(len(frame)) == frame

                if output == "closed":
                    peer_reader.close()
                    writer.write(frame)
                    with pytest.raises(ConnectionError):
                        await writer.drain()
                    return

                # Keep the read end open but do not drain the pending frame.
                writer.write(b"x" * (2 * 1024 * 1024))
                draining = asyncio.create_task(writer.drain())
                peer_writer.close()
                await disconnected.wait()
                assert await reader.read() == b""
                assert not draining.done()
            await draining
            assert writer.is_closing()


@pytest.mark.skipif(os.name == "nt", reason="Exercises POSIX stdio backpressure")
@pytest.mark.xdist_group("harness-ui-acp-input-backpressure")
@pytest.mark.anyio
async def test_large_initialize_and_input_burst_keep_connection(tmp_path, monkeypatch):
    path = await _seed(tmp_path, monkeypatch)
    hooks = """
from a13n_harness_ui.acp_server import AcpAgent
from a13n_harness_ui.acp_stdio import _StdinReader
from a13n_harness_ui.root_run import RootRunCoordinator

original_start = RootRunCoordinator.start
original_inventory = AcpAgent._inventory
original_readuntil = _StdinReader.readuntil
original_feed_data = _StdinReader.feed_data
handler_gate = asyncio.Event()
first_inventory = True
reader_paused = False
gate_next_read = False
startup_input_paused = asyncio.Event()

async def readuntil(self, separator):
    global gate_next_read
    if gate_next_read:
        await await_release()
        gate_next_read = False
        asyncio.create_task(release_handler())
    line = await original_readuntil(self, separator)
    if line.startswith(b'{') and json.loads(line).get('id') == 3:
        gate_next_read = True
    return line

def feed_data(self, data):
    global reader_paused
    original_feed_data(self, data)
    if self._pipe is not None and not self._pipe.is_reading():
        if gate_next_read and not reader_paused:
            reader_paused = True
            announce('reader-paused')
        else:
            startup_input_paused.set()

async def start(self):
    # The startup reader hits high water before the SDK listener starts.
    await asyncio.wait_for(startup_input_paused.wait(), 10)
    return await original_start(self)

async def release_handler():
    await await_release()
    handler_gate.set()

async def inventory(self, session_id):
    global first_inventory
    if first_inventory:
        first_inventory = False
        announce('handler-waiting')
        await handler_gate.wait()
    return await original_inventory(self, session_id)

RootRunCoordinator.start = start
AcpAgent._inventory = inventory
_StdinReader.readuntil = readuntil
_StdinReader.feed_data = feed_data
"""
    async with _barrier_agent(path, tmp_path, hooks=hooks, init_meta={"workspaceContext": "x" * (3 * 1024 * 1024)}) as (
        rpc,
        expect,
        release,
    ):
        await rpc.send("session/new", id=2, cwd=str(tmp_path), mcpServers=[])
        reply, _ = await rpc.response(2)
        session_id = reply["result"]["sessionId"]
        await rpc.send("_a13n/inventory", id=3, sessionId=session_id)
        await expect("handler-waiting")
        ids = set(range(4, 12))
        burst = b"".join(
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": id,
                    "method": "_a13n/inventory",
                    "params": {
                        "sessionId": session_id,
                        "_meta": {"workspaceContext": "x" * (320 * 1024)},
                    },
                }
            ).encode()
            + b"\n"
            for id in sorted(ids)
        )
        sender = asyncio.create_task(rpc.send_bytes(burst))
        try:
            await expect("reader-paused")
            await release()
            await asyncio.wait_for(sender, 10)
        finally:
            if not sender.done():
                sender.cancel()
                await asyncio.gather(sender, return_exceptions=True)
        for _ in range(len(ids)):
            reply = await rpc.receive()
            assert "result" in reply, reply
            ids.remove(reply["id"])
        assert not ids
        await release()
        reply, _ = await rpc.response(3)
        assert "result" in reply, reply


@pytest.mark.skipif(os.name == "nt", reason="Exercises POSIX stdio backpressure")
@pytest.mark.parametrize(
    "use_socket",
    [
        pytest.param(False, id="pipe", marks=pytest.mark.xdist_group("harness-ui-acp-eof-backpressure-pipe")),
        pytest.param(
            True, id="unix-socket-half-close", marks=pytest.mark.xdist_group("harness-ui-acp-eof-backpressure-socket")
        ),
    ],
)
@pytest.mark.anyio
async def test_eof_aborts_backpressured_stdout(tmp_path, monkeypatch, use_socket):
    path = await _seed(tmp_path, monkeypatch)
    hooks = """
from a13n_harness_ui.acp_server import AcpAgent
from a13n_harness_ui.acp_stdio import _StdinReader
from a13n_harness_ui.app import HarnessUiApp

original_drain = asyncio.StreamWriter.drain
original_readuntil = _StdinReader.readuntil
original_feed_data = _StdinReader.feed_data
original_stop = HarnessUiApp._stop

import atexit
atexit.register(announce, 'app-exited')
stdout_blocked = False
stdin_high_water = False

async def drain(self):
    global stdout_blocked
    _, high = self.transport.get_write_buffer_limits()
    if not stdout_blocked and self.transport.get_write_buffer_size() > high:
        stdout_blocked = True
        announce('stdout-blocked')
    await original_drain(self)

async def inventory(self, session_id):
    return {'fixture': 'x' * (1024 * 1024)}

async def readuntil(self, separator):
    line = await original_readuntil(self, separator)
    if line == b'not JSON\\n':
        announce('parse-error-read')
    return line

def feed_data(self, data):
    original_feed_data(self, data)
    global stdin_high_water
    if not stdin_high_water and self._pipe is not None and not self._pipe.is_reading():
        stdin_high_water = True
        announce('stdin-high-water')

async def stop(self, **kwargs):
    announce('app-stopping')
    await original_stop(self, **kwargs)

asyncio.StreamWriter.drain = drain
AcpAgent._inventory = inventory
_StdinReader.readuntil = readuntil
_StdinReader.feed_data = feed_data
HarnessUiApp._stop = stop
"""
    with ExitStack() as resources:
        sockets = None
        if use_socket:
            peer, child = socket.socketpair()
            sockets = resources.enter_context(peer), resources.enter_context(child)
        async with _barrier_agent(path, tmp_path, hooks=hooks, discard_stdout=True, stdin_sockets=sockets) as (
            rpc,
            expect,
            _,
        ):
            await rpc.send("session/new", id=2, cwd=str(tmp_path), mcpServers=[])
            reply, _ = await rpc.response(2)
            await rpc.send("_a13n/inventory", id=3, sessionId=reply["result"]["sessionId"])
            await expect("stdout-blocked")
            # Pause stdin while the SDK waits to write its parse error.
            await rpc.send_bytes(b"not JSON\n")
            await expect("parse-error-read")
            sender = asyncio.create_task(rpc.send_bytes(b"\n" * (4 * 1024 * 1024)))
            try:
                await expect("stdin-high-water")
            finally:
                sender.cancel()
                await asyncio.gather(sender, return_exceptions=True)
            # Do not flush past high water or close the socket's read side.
            rpc.shutdown_input()
            await expect("app-stopping")
            # Keep stdout unread until the child has left the App and reached interpreter shutdown.
            await expect("app-exited")


@pytest.mark.xdist_group("harness-ui-acp-summary-backpressure")
@pytest.mark.anyio
async def test_run_progress_with_summary_backpressure(tmp_path, monkeypatch):
    path = await _seed(tmp_path, monkeypatch)
    hooks = """
from a13n_harness_ui import acp_server
from a13n_harness_ui.root_checkpoint import RootCheckpointCapability
from pydantic_ai.models.function import DeltaThinkingPart
from pydantic_ai.models.wrapper import WrapperModel

acp_server.CodexRequestModel = FunctionModel
original = RootCheckpointCapability._checkpoint

async def checkpoint(self, ctx, state):
    await original(self, ctx, state)
    barrier.sendall(b'checkpoint-emitted\\n')

async def thinking(messages, info):
    yield {0: DeltaThinkingPart(content='public summary' + 'x' * (256 * 1024), signature='private signature')}
    yield 'final answer'
    barrier.sendall(b'model-finished\\n')

RootCheckpointCapability._checkpoint = checkpoint
codex.SubscriptionCodexModel = lambda *a, **kw: WrapperModel(WrapperModel(FunctionModel(stream_function=thinking)))
"""
    checkpoint_emitted, model_finished = asyncio.Event(), asyncio.Event()

    async def observe(reader, writer):
        try:
            while line := await reader.readline():
                if line == b"checkpoint-emitted\n":
                    checkpoint_emitted.set()
                elif line == b"model-finished\n":
                    model_finished.set()
        finally:
            writer.close()
            await writer.wait_closed()

    # A separate loopback channel also works on Windows, where the child does not inherit pass_fds.
    async with await asyncio.start_server(observe, "127.0.0.1", 0) as barrier:
        (listener,) = barrier.sockets
        bootstrap = f"import socket\nbarrier = socket.create_connection({listener.getsockname()!r})\n"
        async with _agent(path, tmp_path, hooks=bootstrap + hooks, discard_stdout=True) as rpc:
            await rpc.send("session/new", id=2, cwd=str(tmp_path), mcpServers=[])
            reply, _ = await rpc.response(2)
            await rpc.send(
                "session/prompt",
                id=3,
                sessionId=reply["result"]["sessionId"],
                prompt=[{"type": "text", "text": "think"}],
                _meta={PROFILE: {"inputIds": ["initial"]}},
            )
            async with asyncio.timeout(20):
                await checkpoint_emitted.wait()
                await model_finished.wait()


@pytest.mark.anyio
async def test_wrapped_model_transmits_only_the_public_summary(tmp_path, monkeypatch):
    from a13n_harness_ui import acp_server
    from pydantic_ai.models.function import DeltaThinkingPart, FunctionModel
    from pydantic_ai.models.wrapper import WrapperModel

    path = await _seed(tmp_path, monkeypatch)
    monkeypatch.setattr(acp_server, "CodexRequestModel", FunctionModel)

    async def thinking(messages, info):
        yield {0: DeltaThinkingPart(content="public summary", signature="private signature")}
        yield "final answer"

    def model(*args, **kwargs):
        return WrapperModel(WrapperModel(FunctionModel(stream_function=thinking)))

    async with _in_process_agent(path, tmp_path, monkeypatch, model_factory=model) as rpc:
        await rpc.send("session/new", id=2, cwd=str(tmp_path), mcpServers=[])
        reply, _ = await rpc.response(2)
        await rpc.send(
            "session/prompt",
            id=3,
            sessionId=reply["result"]["sessionId"],
            prompt=[{"type": "text", "text": "think"}],
            _meta={PROFILE: {"inputIds": ["initial"]}},
        )
        reply, frames = await rpc.response(3)
        assert reply["result"]["stopReason"] == "end_turn", reply
        summaries = [
            update["content"]["text"]
            for frame in frames
            if (update := frame.get("params", {}).get("update", {})).get("sessionUpdate") == "agent_thought_chunk"
        ]
        assert summaries == ["public summary"]


@pytest.mark.anyio
async def test_acp_server_forwards_compaction_only_when_advertised() -> None:
    from a13n_stream_protocol.fragments import fragment_custom_event
    from acp.schema import (
        ClientCapabilities,
        ClientSessionCapabilities,
        CompactionCapabilities,
        SessionUpdateCompactionUpdate,
    )
    from ag_ui.core.events import CustomEvent

    sent: list[tuple[str, object]] = []

    class FakeClient:
        async def session_update(self, session_id: str, update: object, **_: object) -> None:
            sent.append((session_id, update))

    agent = AcpAgent(cast(HarnessUiApp, SimpleNamespace()))
    agent.on_connect(cast(Client, FakeClient()))

    # 1. Client does not advertise session.compaction -> never send compaction updates.
    await agent.initialize(1, client_capabilities=ClientCapabilities())
    assert not agent.client_supports_compaction
    turn = _Turn(turn_id="t-1")
    await agent._custom_update(
        "s-1",
        turn,
        {
            "type": "CUSTOM",
            "name": "a13n.harness.context",
            "value": {"event": {"payload": {"type": "compaction_started", "operation_id": "compaction-1"}}},
        },
    )
    await agent._custom_update(
        "s-1",
        turn,
        {
            "type": "CUSTOM",
            "name": "a13n.context.compaction_summary",
            "value": {"event": {"operation_id": "compaction-1", "summary": "Should not send"}},
        },
    )
    assert sent == []

    # 2. Dict client_capabilities advertising session.compaction works as well.
    await agent.initialize(1, client_capabilities={"session": {"compaction": {}}})
    assert agent.client_supports_compaction

    # 3. Typed ClientCapabilities advertising session.compaction forwards lifecycle & summaries in both orderings.
    await agent.initialize(
        1,
        client_capabilities=ClientCapabilities(session=ClientSessionCapabilities(compaction=CompactionCapabilities())),
    )
    assert agent.client_supports_compaction
    turn = _Turn(turn_id="t-2")

    # Ordering A: started -> completed -> summary (inline compaction).
    await agent._custom_update(
        "s-1",
        turn,
        {
            "type": "CUSTOM",
            "name": "a13n.harness.context",
            "value": {"event": {"payload": {"type": "compaction_started", "operation_id": "compaction-a"}}},
        },
    )
    await agent._custom_update(
        "s-1",
        turn,
        {
            "type": "CUSTOM",
            "name": "a13n.harness.context",
            "value": {"event": {"payload": {"type": "compaction_completed", "operation_id": "compaction-a"}}},
        },
    )
    # Fragmented summary event reassembles and preserves completed status.
    large_summary = "Summary text " * 5000
    fragments = fragment_custom_event(
        CustomEvent(
            name="a13n.context.compaction_summary",
            value={"event": {"operation_id": "compaction-a", "summary": large_summary}},
        ),
        identity="frag-a",
    )
    assert len(fragments) > 1
    for fragment in fragments:
        await agent._custom_update("s-1", turn, fragment.model_dump(mode="json", by_alias=True))

    # Ordering B: summary -> completed (background/restored compaction).
    await agent._custom_update(
        "s-1",
        turn,
        {
            "type": "CUSTOM",
            "name": "a13n.context.compaction_summary",
            "value": {"event": {"operation_id": "compaction-b", "summary": "Restored summary"}},
        },
    )
    await agent._custom_update(
        "s-1",
        turn,
        {
            "type": "CUSTOM",
            "name": "a13n.harness.context",
            "value": {"event": {"payload": {"type": "compaction_completed", "operation_id": "compaction-b"}}},
        },
    )

    # Failure maps error_code/reason into error.
    await agent._custom_update(
        "s-1",
        turn,
        {
            "type": "CUSTOM",
            "name": "a13n.harness.context",
            "value": {
                "event": {
                    "payload": {
                        "type": "compaction_failed",
                        "operation_id": "compaction-c",
                        "error_code": "compaction_summary_invalid",
                        "reason": "empty summary",
                    }
                }
            },
        },
    )

    updates = [update for _, update in sent]
    assert all(isinstance(update, SessionUpdateCompactionUpdate) for update in updates)
    assert [(u.compaction_id, u.status) for u in updates] == [
        ("compaction-a", "in_progress"),
        ("compaction-a", "completed"),
        ("compaction-a", "completed"),
        ("compaction-b", "in_progress"),
        ("compaction-b", "completed"),
        ("compaction-c", "failed"),
    ]
    assert updates[2].summary == [TextContentBlock(type="text", text=large_summary)]
    assert updates[3].summary == [TextContentBlock(type="text", text="Restored summary")]
    assert updates[4].summary is None
    assert updates[5].error == "compaction_summary_invalid: empty summary"
