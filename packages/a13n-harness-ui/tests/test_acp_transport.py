"""ACP stdio transport, flow control, and extension negotiation tests."""

from __future__ import annotations

import asyncio
import json
import os
import socket
from contextlib import ExitStack, asynccontextmanager, suppress
from sys import platform
from types import SimpleNamespace
from typing import cast

import pytest
from a13n_harness_ui.acp_server import AcpAgent, _Turn
from a13n_harness_ui.app import HarnessUiApp
from acp import Client
from acp.schema import TextContentBlock

from .acp_test_support import (
    PROFILE,
    Rpc,
    ToolPermissionsCapability,
    _agent,
    _in_process_agent,
    _initialize,
    _model,
    codex,
    observe_backpressured_eof,
    review,
)
from .test_interactive import _seed

pytestmark = pytest.mark.usefixtures("migrated_databases")


@asynccontextmanager
async def _posix_stdio_agent(path, tmp_path, monkeypatch, *, use_socket=False, init_meta=None, output_high_water=None):
    """Run production stdio over test-owned descriptors without touching the worker's stdio."""
    from a13n_harness_ui import acp_stdio
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.settings_loader import load_harness_ui_settings

    monkeypatch.setattr(codex, "SubscriptionCodexModel", lambda name, **kwargs: _model(name, workspace=tmp_path))
    monkeypatch.setattr(ToolPermissionsCapability, "review", review)
    if output_high_water is not None:
        original_stdio = acp_stdio._stdio

        @asynccontextmanager
        async def stdio(protocol):
            async with original_stdio(protocol) as (reader, writer):
                writer.transport.set_write_buffer_limits(high=output_high_water)
                yield reader, writer

        monkeypatch.setattr(acp_stdio, "_stdio", stdio)
    source = await load_harness_ui_settings(path, data_root=tmp_path / "data")
    loop = asyncio.get_running_loop()
    with ExitStack() as files:
        peer = None
        writer = None
        if use_socket:
            peer, server = socket.socketpair()
            files.enter_context(peer)
            peer.setblocking(False)
            stdin = files.enter_context(os.fdopen(server.detach(), "rb", buffering=0))
        else:
            read_fd, write_fd = os.pipe()
            stdin = files.enter_context(os.fdopen(read_fd, "rb", buffering=0))
            peer_input = files.enter_context(os.fdopen(write_fd, "wb", buffering=0))
            transport, protocol = await loop.connect_write_pipe(
                lambda: asyncio.StreamReaderProtocol(asyncio.StreamReader()), peer_input
            )

            def abort_input():
                if not transport.is_closing():
                    transport.abort()

            files.callback(abort_input)
            writer = asyncio.StreamWriter(transport, protocol, None, loop)
        read_fd, write_fd = os.pipe()
        peer_output = files.enter_context(os.fdopen(read_fd, "rb", buffering=0))
        stdout = files.enter_context(os.fdopen(write_fd, "wb", buffering=0))
        stderr = files.enter_context(open(os.devnull, "wb", buffering=0))
        monkeypatch.setattr(
            acp_stdio, "sys", SimpleNamespace(platform=platform, stdin=stdin, stdout=stdout, stderr=stderr)
        )
        # Don't let the asyncio reader absorb a whole output frame after the test stops reading.
        reader = asyncio.StreamReader(limit=8192)
        output_transport, _ = await loop.connect_read_pipe(lambda: asyncio.StreamReaderProtocol(reader), peer_output)
        files.callback(output_transport.close)
        app = open_harness_ui_app(source.settings, configuration_path=source.path)
        served = asyncio.create_task(acp_stdio.serve(app))
        rpc = Rpc(reader, writer, peer)
        try:
            await _initialize(rpc, unattended=False, init_meta=init_meta)
            yield rpc, served
        finally:
            if writer is None or not writer.is_closing():
                with suppress(OSError):
                    rpc.shutdown_input()
            await asyncio.wait_for(served, 30)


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
                writer.write(frame)
                await writer.drain()
                assert peer_reader.read(2 * len(frame)) == frame * 2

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
    from a13n_harness_ui.acp_stdio import _StdinReader
    from a13n_harness_ui.root_run import RootRunCoordinator

    original_start = RootRunCoordinator.start
    original_ext_method = AcpAgent.ext_method
    original_readuntil = _StdinReader.readuntil
    original_feed_data = _StdinReader.feed_data
    handler_waiting = asyncio.Event()
    handler_gate = asyncio.Event()
    reader_paused = asyncio.Event()
    reader_gate = asyncio.Event()
    startup_input_paused = asyncio.Event()
    gate_next_read = False

    async def readuntil(self, separator):
        nonlocal gate_next_read
        if gate_next_read and not reader_gate.is_set():
            await reader_gate.wait()
        line = await original_readuntil(self, separator)
        if line.startswith(b"{") and json.loads(line).get("id") == 3:
            gate_next_read = True
        return line

    def feed_data(self, data):
        original_feed_data(self, data)
        if self._pipe is not None and not self._pipe.is_reading():
            (reader_paused if gate_next_read else startup_input_paused).set()

    async def start(self):
        # The startup reader hits high water before the SDK listener starts.
        await asyncio.wait_for(startup_input_paused.wait(), 10)
        return await original_start(self)

    async def ext_method(self, method, params):
        if method == "a13n/inspect" and not handler_waiting.is_set():
            handler_waiting.set()
            await handler_gate.wait()
        return await original_ext_method(self, method, params)

    monkeypatch.setattr(RootRunCoordinator, "start", start)
    monkeypatch.setattr(AcpAgent, "ext_method", ext_method)
    monkeypatch.setattr(_StdinReader, "readuntil", readuntil)
    monkeypatch.setattr(_StdinReader, "feed_data", feed_data)
    async with _posix_stdio_agent(
        path, tmp_path, monkeypatch, init_meta={"workspaceContext": "x" * (3 * 1024 * 1024)}
    ) as (rpc, _):
        await rpc.send("session/new", id=2, cwd=str(tmp_path), mcpServers=[])
        reply, _ = await rpc.response(2)
        session_id = reply["result"]["sessionId"]
        for expected in ("available_commands_update", "session_info_update"):
            frame = await rpc.receive()
            assert frame["params"]["update"]["sessionUpdate"] == expected
        await rpc.send("_a13n/inspect", id=3, sessionId=session_id, sections=["inventory"])
        await asyncio.wait_for(handler_waiting.wait(), 20)
        ids = set(range(4, 12))
        burst = b"".join(
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": id,
                    "method": "_a13n/inspect",
                    "params": {
                        "sessionId": session_id,
                        "sections": ["inventory"],
                    },
                }
            ).encode()
            + b" " * (320 * 1024)
            + b"\n"
            for id in sorted(ids)
        )
        sender = asyncio.create_task(rpc.send_bytes(burst))
        try:
            await asyncio.wait_for(reader_paused.wait(), 20)
            reader_gate.set()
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
        handler_gate.set()
        reply, _ = await rpc.response(3)
        assert "result" in reply, reply


_PIPE_EOF_HOOKS = """
import atexit
import os
import socket
from acp_test_support import observe_backpressured_eof

barrier = socket.socket(fileno=int(os.environ['ACP_TEST_BARRIER_FD']))

def announce(event):
    barrier.sendall(event.encode() + b'\\n')

observe_backpressured_eof(setattr, announce)
atexit.register(announce, 'app-exited')
"""


@asynccontextmanager
async def _pipe_eof_agent(path, tmp_path, migrated_database_template):
    peer, child = socket.socketpair()
    with peer, child:
        peer.setblocking(False)
        reader, writer = await asyncio.open_connection(sock=peer)

        async def expect(event):
            async with asyncio.timeout(20):
                assert await reader.readline() == event.encode() + b"\n"

        try:
            async with _agent(
                path,
                tmp_path,
                migrated_database_template,
                hooks=_PIPE_EOF_HOOKS,
                barrier_fd=child.fileno(),
                discard_stdout=True,
            ) as rpc:
                child.close()
                yield rpc, expect
        finally:
            writer.close()
            await writer.wait_closed()


async def _assert_backpressured_eof(rpc, cwd, expect):
    await rpc.send("session/new", id=2, cwd=str(cwd), mcpServers=[])
    reply, _ = await rpc.response(2)
    await rpc.send("_a13n/inspect", id=3, sessionId=reply["result"]["sessionId"], sections=["inventory"])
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
    # Keep the socket's read side open and stdout unread through shutdown.
    rpc.shutdown_input()
    await expect("app-stopping")
    await expect("app-exited")


@pytest.mark.skipif(os.name == "nt", reason="Exercises POSIX stdio backpressure")
@pytest.mark.parametrize(
    "use_socket",
    [
        pytest.param(False, id="pipe", marks=pytest.mark.real_acp_transport),
        pytest.param(
            True, id="unix-socket-half-close", marks=pytest.mark.xdist_group("harness-ui-acp-eof-backpressure-socket")
        ),
    ],
)
@pytest.mark.anyio
async def test_eof_aborts_backpressured_stdout(tmp_path, monkeypatch, use_socket, migrated_database_template):
    path = await _seed(tmp_path, monkeypatch)
    if not use_socket:
        # Keep one real interpreter exit with unread stdout (including SDK and
        # event loop teardown after the App context itself has finished).
        async with _pipe_eof_agent(path, tmp_path, migrated_database_template) as (rpc, expect):
            await _assert_backpressured_eof(rpc, tmp_path, expect)
        return

    events = {
        name: asyncio.Event() for name in ("stdout-blocked", "parse-error-read", "stdin-high-water", "app-stopping")
    }
    observe_backpressured_eof(monkeypatch.setattr, lambda event: events[event].set())
    async with _posix_stdio_agent(path, tmp_path, monkeypatch, use_socket=True) as (rpc, served):

        async def expect(event):
            async with asyncio.timeout(20):
                if event == "app-exited":
                    # The fixture owns teardown if the assertion times out.
                    await asyncio.shield(served)
                else:
                    await events[event].wait()

        await _assert_backpressured_eof(rpc, tmp_path, expect)


@pytest.mark.xdist_group("harness-ui-acp-summary-backpressure")
@pytest.mark.anyio
async def test_run_progress_with_summary_backpressure(tmp_path, monkeypatch, migrated_database_template):
    path = await _seed(tmp_path, monkeypatch)
    if os.name != "nt":
        from a13n_harness_ui import acp_server
        from a13n_harness_ui.root_checkpoint import RootCheckpointCapability
        from pydantic_ai.models.function import DeltaThinkingPart, FunctionModel
        from pydantic_ai.models.wrapper import WrapperModel

        monkeypatch.setattr(acp_server, "CodexRequestModel", FunctionModel)
        original = RootCheckpointCapability._checkpoint
        checkpoint_emitted = asyncio.Event()
        model_finished = asyncio.Event()

        async def checkpoint(self, ctx, state):
            await original(self, ctx, state)
            checkpoint_emitted.set()

        async def thinking(messages, info):
            yield {0: DeltaThinkingPart(content="public summary" + "x" * (40 * 1024), signature="private signature")}
            yield "final answer"
            model_finished.set()

        monkeypatch.setattr(RootCheckpointCapability, "_checkpoint", checkpoint)
        async with _posix_stdio_agent(path, tmp_path, monkeypatch, output_high_water=4096) as (rpc, _):
            monkeypatch.setattr(
                codex,
                "SubscriptionCodexModel",
                lambda *a, **kw: WrapperModel(WrapperModel(FunctionModel(stream_function=thinking))),
            )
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
                await asyncio.gather(checkpoint_emitted.wait(), model_finished.wait())
            reply, _ = await rpc.response(3)
            assert reply["result"]["stopReason"] == "end_turn", reply
        return

    hooks = """
from a13n_harness_ui import acp_server
from a13n_harness_ui.root_checkpoint import RootCheckpointCapability
from pydantic_ai.models.function import DeltaThinkingPart
from pydantic_ai.models.wrapper import WrapperModel

acp_server.CodexRequestModel = FunctionModel
original = RootCheckpointCapability._checkpoint
reported = set()

def report(event):
    if event in reported:
        return
    reported.add(event)
    barrier.sendall(event + b'\\n')
    if len(reported) == 2:
        barrier.shutdown(socket.SHUT_WR)
        barrier.close()

async def checkpoint(self, ctx, state):
    await original(self, ctx, state)
    report(b'checkpoint-emitted')

async def thinking(messages, info):
    yield {0: DeltaThinkingPart(content='public summary' + 'x' * (40 * 1024), signature='private signature')}
    yield 'final answer'
    report(b'model-finished')

RootCheckpointCapability._checkpoint = checkpoint
codex.SubscriptionCodexModel = lambda *a, **kw: WrapperModel(WrapperModel(FunctionModel(stream_function=thinking)))
"""
    # A separate loopback channel also works on Windows, where the child does not inherit pass_fds.
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        listener.setblocking(False)
        bootstrap = f"import socket\nbarrier = socket.create_connection({listener.getsockname()!r})\n"
        async with _agent(
            path, tmp_path, migrated_database_template, hooks=bootstrap + hooks, discard_stdout=True
        ) as rpc:
            await rpc.send("session/new", id=2, cwd=str(tmp_path), mcpServers=[])
            reply, _ = await rpc.response(2)
            await rpc.send(
                "session/prompt",
                id=3,
                sessionId=reply["result"]["sessionId"],
                prompt=[{"type": "text", "text": "think"}],
                _meta={PROFILE: {"inputIds": ["initial"]}},
            )
            # Observe both milestones and EOF before allowing the child to exit.
            async with asyncio.timeout(20):
                peer, _ = await asyncio.get_running_loop().sock_accept(listener)
                with peer:
                    reader, writer = await asyncio.open_connection(sock=peer)
                    try:
                        assert sorted((await reader.read()).splitlines()) == [b"checkpoint-emitted", b"model-finished"]
                    finally:
                        writer.close()
                        await writer.wait_closed()
            # Release stdout backpressure and finish the prompt before closing stdin.
            reply, _ = await rpc.response(3)
            assert reply["result"]["stopReason"] == "end_turn", reply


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
        (summary,) = [
            update
            for frame in frames
            if (update := frame.get("params", {}).get("update", {})).get("sessionUpdate") == "agent_thought_chunk"
        ]
        assert summary["content"]["text"] == "public summary"
        assert summary["messageId"]
        assert "private signature" not in json.dumps(frames)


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
    assert updates[4].summary == updates[3].summary
    assert updates[5].error == "compaction_summary_invalid: empty summary"
