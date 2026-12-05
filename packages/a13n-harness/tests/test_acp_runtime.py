from __future__ import annotations

import asyncio
import json
import os
import queue
import sys
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest
from a13n_harness.acp import (
    AcpEnvironmentClient,
    AcpError,
    AcpHostToolBridge,
    AcpRunBinding,
    AcpSessionRuntime,
    AcpSessionSetup,
    LocalStdioTransport,
    acp_host_tool_turn_id,
)
from a13n_harness.context import AgentContext
from a13n_harness.environment.advanced import create_environment_runtime
from a13n_harness.providers.environment.direct_local.provider import DIRECT_LOCAL
from acp import schema
from pydantic_ai import BinaryContent, FunctionToolset, RunContext, TextContent, ToolReturn
from pydantic_ai.models.test import TestModel
from pydantic_ai.usage import RunUsage

from .environment_helpers import Source
from .test_environment_connectors import bind

pytestmark = pytest.mark.anyio
_FIXTURE = Path(__file__).parent / "fixtures" / "acp_peer.py"
_PEER_CODE = compile(
    _FIXTURE.read_text(encoding="utf-8").replace("import sys\n", "", 1).replace("from pathlib import Path\n", "", 1),
    str(_FIXTURE),
    "exec",
)


class _QueueReader:
    def __init__(self) -> None:
        self._q: queue.Queue[bytes | None] = queue.Queue()

    def push(self, line: bytes | None) -> None:
        self._q.put(line)

    def readline(self) -> bytes:
        item = self._q.get()
        return b"" if item is None else item

    def __iter__(self):
        while (item := self._q.get()) is not None:
            yield item


class _QueueWriter:
    def __init__(self, loop: asyncio.AbstractEventLoop, out: asyncio.Queue[dict | None]) -> None:
        self._loop = loop
        self._out = out
        self._buf = bytearray()

    def write(self, data: bytes) -> int:
        self._buf.extend(data)
        while (idx := self._buf.find(b"\n")) != -1:
            line = bytes(self._buf[:idx])
            del self._buf[: idx + 1]
            if line.strip():
                self._loop.call_soon_threadsafe(self._out.put_nowait, json.loads(line))
        return len(data)

    def flush(self) -> None:
        pass


class _InProcessPeerTransport:
    def __init__(self, path: Path, mode: str, flags: tuple[str, ...]) -> None:
        self._path = path
        self._mode = mode
        self._flags = flags

    @asynccontextmanager
    async def open(self):
        loop = asyncio.get_running_loop()
        reader = _QueueReader()
        out: asyncio.Queue[dict | None] = asyncio.Queue()
        writer = _QueueWriter(loop, out)
        base_path = self._path

        class _BoundPath(type(Path())):
            @classmethod
            def cwd(cls) -> Path:
                return base_path

        fake_sys = SimpleNamespace(
            argv=[str(_FIXTURE), self._mode, *self._flags],
            executable=sys.executable,
            stdin=SimpleNamespace(buffer=reader),
            stdout=SimpleNamespace(buffer=writer),
            excepthook=None,
        )

        def run_peer() -> None:
            ns = {"__name__": "__main__", "sys": fake_sys, "Path": _BoundPath}
            try:
                exec(_PEER_CODE, ns)
            except BaseException as exc:
                if fake_sys.excepthook:
                    fake_sys.excepthook(type(exc), exc, exc.__traceback__)
            finally:
                loop.call_soon_threadsafe(out.put_nowait, None)

        thread = threading.Thread(target=run_peer, daemon=True)
        thread.start()

        class _Channel:
            async def send(self, message: dict) -> None:
                reader.push(json.dumps(message, ensure_ascii=False).encode("utf-8") + b"\n")

            async def receive(self) -> dict | None:
                return await out.get()

            async def close(self) -> None:
                reader.push(None)

        channel = _Channel()
        try:
            yield channel
        finally:
            await channel.close()
            await asyncio.to_thread(thread.join, 2.0)


def local(path, mode, *flags, subprocess_peer: bool = False):
    if subprocess_peer:
        return LocalStdioTransport(sys.executable, str(path), (str(_FIXTURE), mode, *flags), inherit_environment=True)
    return _InProcessPeerTransport(Path(path), mode, flags)


@asynccontextmanager
async def peer_diagnostics(path: Path):
    try:
        yield
    except ConnectionError as exc:
        log = path / "peer-error.log"
        if log.is_file():
            exc.add_note(log.read_text(encoding="utf-8", errors="replace"))
        raise


def setup(path):
    return AcpSessionSetup(str(path), instructions=("guide",))


def source(path):
    return Source(
        DIRECT_LOCAL.execution_connector({"root": {"path": str(path)}, "allowed_executables": [sys.executable]})
    )


async def test_environment_run_callbacks(tmp_path, monkeypatch):
    # ACP frames must remain UTF-8 even when the peer's default text streams are not.
    monkeypatch.setenv("PYTHONIOENCODING", "cp1252")
    callbacks = create_environment_runtime(mounts={"workspace": source(tmp_path)}, default_mount="workspace")
    reviewed = []

    async def review(request):
        reviewed.append(request.command.executable)
        return request.command.executable != "denied"

    async with peer_diagnostics(tmp_path), bind(callbacks, "turn") as turn, asyncio.timeout(10):
        transport = local(tmp_path, "callbacks", subprocess_peer=True)
        async with AcpSessionRuntime.open(transport) as acp:
            await acp.open_session(setup(tmp_path))
            starts = []
            response = await acp.prompt(
                [schema.TextContentBlock(text="callbacks")],
                binding=AcpRunBinding(
                    environment=turn,
                    review_command=review,
                    on_update=starts.append,
                ),
            )
            assert response.stop_reason == "end_turn"
            assert [u.content.text for u in starts if isinstance(u, schema.AgentMessageChunk)] == ["done:callbacks"]
            assert [Path(executable).resolve() for executable in reviewed[:-1]] == [Path(sys.executable).resolve()] * 2
            assert reviewed[-1:] == ["denied"]


@pytest.mark.parametrize("mode", ["load"])
async def test_recovery_permission_steer_and_cancel(tmp_path, mode):
    requested = asyncio.Event()
    ended = asyncio.Event()
    updates = []

    async def permission(_, __):
        requested.set()
        try:
            await asyncio.Future()
        finally:
            ended.set()

    async with asyncio.timeout(10), AcpSessionRuntime.open(local(tmp_path, mode)) as acp:
        assert await acp.open_session(setup(tmp_path), saved_session_id="fixture-session") == "fixture-session"
        first = asyncio.create_task(
            acp.prompt(
                [schema.TextContentBlock(text="wait")],
                binding=AcpRunBinding(
                    permission=permission,
                    on_update=updates.append,
                ),
            )
        )
        await requested.wait()
        assert await acp.steer("interrupt") == ("unsupported" if mode == "load" else "accepted")
        if mode == "standard-steer":
            assert await acp.steer("next turn") == "not_delivered"
        assert await acp.cancel()
        assert (await first).stop_reason == "cancelled"
        assert ended.is_set()
        await acp.prompt([schema.TextContentBlock(text="again")], binding=AcpRunBinding(on_update=updates.append))
        assert [u.content.text for u in updates if isinstance(u, schema.AgentMessageChunk)] == ["done:again"]


async def test_close_session_clears_state_and_reopens_on_same_connection(tmp_path):
    async with (
        asyncio.timeout(10),
        AcpSessionRuntime.open(
            local(tmp_path, "ui", "unique-session", "close-session", "null-model", "usage-on-open")
        ) as runtime,
    ):
        first = await runtime.open_session(setup(tmp_path))
        await runtime.set_config_option("model", "b")
        await runtime.client.session_update(
            first, schema.SessionInfoUpdate(session_update="session_info_update", title="First")
        )
        assert runtime.client.context_window == (12, 1000)
        assert runtime.client.available_commands
        assert await runtime.close_session()
        assert runtime.connected and runtime.session_id is None
        assert runtime.config_options == ()
        assert (
            runtime.client.session_title is runtime.client.available_commands is runtime.client.context_window is None
        )
        assert runtime.client.context_window_version == 0

        second = await runtime.open_session(setup(tmp_path))
        assert second != first
        assert {option.id: option.current_value for option in runtime.config_options} == {"model": "", "mode": "chat"}
        assert runtime.client.context_window_version == 1
        await runtime.client.session_update(
            first, schema.SessionInfoUpdate(session_update="session_info_update", title="Late")
        )
        assert runtime.client.session_title is None


@pytest.mark.parametrize(("mode", "recover"), [("load", True)])
async def test_shared_dispatch_and_call_correlation(tmp_path, mode, recover):
    toolset: FunctionToolset[AgentContext] = FunctionToolset()

    @toolset.tool
    async def identify(ctx: RunContext[AgentContext]) -> str:
        assert ctx.deps.thread_id == "thread-owner"
        assert ctx.tool_call_id is not None
        return ctx.tool_call_id

    bridge = AcpHostToolBridge([], toolsets=[toolset])
    deps = cast(AgentContext, SimpleNamespace(run_id="run-owner", thread_id="thread-owner"))
    ctx = RunContext(deps=deps, model=TestModel(), usage=RunUsage())
    async with (
        asyncio.timeout(12),
        AcpSessionRuntime.open(
            local(tmp_path, mode),
            host_tools=bridge,
            same_network=mode != "remote",
        ) as acp,
        bridge.prepare(ctx) as scope,
    ):
        await acp.open_session(
            setup(tmp_path), discovery=scope, saved_session_id="fixture-session" if recover else None
        )
        await acp.connection.ext_method("fixture/discover", {})
        updates = []
        await acp.prompt(
            [schema.TextContentBlock(text="tools")], binding=AcpRunBinding(host_tools=scope, on_update=updates.append)
        )
        one, exact, ambiguous, unannounced, final = [
            u.content.text for u in updates if isinstance(u, schema.AgentMessageChunk)
        ]
        assert (one, exact, final) == ("one", "exact", "done:tools")
        assert acp_host_tool_turn_id(exact) is None
        assert acp_host_tool_turn_id(unannounced) == deps.run_id
        if mode == "remote":
            assert ambiguous == "explicit"
        else:
            assert acp_host_tool_turn_id(ambiguous) == deps.run_id
            assert ambiguous != unannounced


@pytest.mark.skipif(os.name == "nt", reason="POSIX process-group probe")
async def test_abandoned_agent_descendant_stops(tmp_path, monkeypatch):
    from a13n_harness.providers.environment.direct_local import processes as dl_processes

    orig_init = dl_processes.NativeProcessTrees.__init__
    monkeypatch.setattr(
        dl_processes.NativeProcessTrees,
        "__init__",
        lambda self, terminate_grace_seconds=0.25: orig_init(self, 0.02),
    )
    real_timeout = asyncio.timeout
    real_sleep = asyncio.sleep

    class _FastAsyncio:
        def __getattr__(self, name):
            return getattr(asyncio, name)

        def timeout(self, delay):
            return real_timeout(0.02 if delay == 0.25 else delay)

        async def sleep(self, delay, result=None):
            return await real_sleep(min(delay, 0.002), result=result)

    monkeypatch.setattr(dl_processes, "asyncio", _FastAsyncio())
    pid_file = tmp_path / "child.pid"
    code = (
        "import subprocess,sys,time; from pathlib import Path; "
        f"p = subprocess.Popen([sys.executable,'-c',sys.argv[1]]); "
        f"Path({str(pid_file)!r}).write_text(str(p.pid)); "
        "print('{}',flush=True); time.sleep(30)"
    )
    marker = tmp_path / "survived"
    child = f"import time; from pathlib import Path; time.sleep(10); Path({str(marker)!r}).touch()"
    transport = LocalStdioTransport(sys.executable, str(tmp_path), ("-c", code, child))
    async with asyncio.timeout(6), transport.open() as channel:
        assert await channel.receive() == {}
    child_pid = int(pid_file.read_text())
    async with asyncio.timeout(2):
        while True:
            try:
                os.kill(child_pid, 0)
            except ProcessLookupError:
                break
            await asyncio.sleep(0.002)
    assert not marker.exists()


async def test_native_stdio_round_trips_utf8_json(tmp_path):
    script = (
        "import json, sys\n"
        "for ending in (b'\\n', b'\\r\\n'):\n"
        "    message = json.loads(sys.stdin.buffer.readline().decode('utf-8'))\n"
        "    encoded = json.dumps(message, ensure_ascii=False).encode('utf-8')\n"
        "    sys.stdout.buffer.write(encoded + ending)\n"
        "    sys.stdout.buffer.flush()\n"
    )
    transport = LocalStdioTransport(sys.executable, str(tmp_path), ("-c", script))
    message = {"text": "café 界 😀"}
    async with asyncio.timeout(6), transport.open() as channel:
        for _ in range(2):
            await channel.send(message)
            assert await channel.receive() == message
        assert await channel.receive() is None


async def test_terminal_release_joins_tree_cleanup_when_turn_is_revoked():
    from a13n_harness.acp.client import _Terminal

    waiting = asyncio.Event()
    proceed = asyncio.Event()
    calls = []

    async def close_stdin(_):
        pass

    async def wait(_, **__):
        waiting.set()
        await proceed.wait()
        return SimpleNamespace(status=SimpleNamespace(cleanup="complete"))

    async def inspect(_):
        return SimpleNamespace(status=SimpleNamespace(phase="running", cleanup="pending"))

    async def kill(_):
        calls.append("kill")

    async def release(_):
        calls.append("release")

    processes = SimpleNamespace(close_stdin=close_stdin, wait=wait, inspect=inspect, kill=kill, release=release)
    client = AcpEnvironmentClient()
    client.session_id = "session"
    binding = AcpRunBinding(environment=SimpleNamespace(processes=processes))
    client.binding = binding
    client._terminals["terminal"] = _Terminal(object(), 100)
    async with asyncio.timeout(6):
        callback = asyncio.create_task(client.release_terminal("session", "terminal"))
        await waiting.wait()
        unbind = asyncio.create_task(client._unbind(binding))
        await asyncio.sleep(0)
        assert not unbind.done()
        assert "terminal" in client._terminals
        proceed.set()
        await unbind
        assert callback.cancelled()
        assert calls == ["kill", "release"]
        assert not client._terminals


async def test_host_tool_bridge_preserves_tool_return_binary_and_text_content(tmp_path):
    import json
    from base64 import b64encode

    jpeg = b"\xff\xd8\xff\xe0fixture-jpeg"
    audio = b"RIFFfixture-audio"
    toolset: FunctionToolset[AgentContext] = FunctionToolset()

    @toolset.tool_plain
    async def screenshot() -> ToolReturn:
        return ToolReturn(
            return_value={"ref": "s1", "width": 640},
            content=[
                BinaryContent(data=jpeg, media_type="image/jpeg"),
                BinaryContent(data=audio, media_type="audio/wav"),
                TextContent("captured viewport"),
                "plain note",
            ],
        )

    bridge = AcpHostToolBridge([], toolsets=[toolset])
    deps = cast(AgentContext, SimpleNamespace(run_id="run-owner", thread_id="thread-owner"))
    ctx = RunContext(deps=deps, model=TestModel(), usage=RunUsage())
    async with (
        asyncio.timeout(12),
        AcpSessionRuntime.open(local(tmp_path, "ui", "use-http"), host_tools=bridge, same_network=True) as acp,
        bridge.prepare(ctx) as scope,
    ):
        await acp.open_session(setup(tmp_path), discovery=scope)
        updates = []
        await acp.prompt(
            [schema.TextContentBlock(text="call-screenshot")],
            binding=AcpRunBinding(host_tools=scope, on_update=updates.append),
        )
        reply = "".join(u.content.text for u in updates if isinstance(u, schema.AgentMessageChunk))
        payload = json.loads(reply)
        assert payload["isError"] is False
        assert payload["content"] == [
            {"type": "text", "text": json.dumps({"ref": "s1", "width": 640})},
            {"type": "image", "data": b64encode(jpeg).decode("ascii"), "mimeType": "image/jpeg"},
            {"type": "audio", "data": b64encode(audio).decode("ascii"), "mimeType": "audio/wav"},
            {"type": "text", "text": "captured viewport"},
            {"type": "text", "text": "plain note"},
        ]


async def test_multimodal_session_steering_and_prompt_block_separation(tmp_path):
    import json
    from base64 import b64encode

    png = b"\x89PNG\r\n\x1a\nfixture"
    updates = []
    ready = asyncio.Event()

    def observe(update):
        updates.append(update)
        if isinstance(update, schema.AgentMessageChunk) and update.content.text == "waiting":
            ready.set()

    async with asyncio.timeout(10), AcpSessionRuntime.open(local(tmp_path, "ui", "standard-steer")) as acp:
        await acp.open_session(setup(tmp_path))
        assert acp.supports_multimodal_steering
        first = asyncio.create_task(
            acp.prompt(
                [schema.TextContentBlock(text="wait-steer")],
                binding=AcpRunBinding(on_update=observe),
            )
        )
        await ready.wait()
        outcome = await acp.steer(
            [
                schema.TextContentBlock(text="Inspect image"),
                schema.ImageContentBlock(data=b64encode(png).decode("ascii"), mime_type="image/png"),
            ]
        )
        assert outcome == "accepted"
        assert (await first).stop_reason == "end_turn"
        steer_payload = json.loads(
            "".join(
                u.content.text
                for u in updates
                if isinstance(u, schema.AgentMessageChunk) and u.content.text != "waiting"
            )
        )
        assert steer_payload == [
            {"type": "text", "text": "Inspect image"},
            {"type": "image", "data": b64encode(png).decode("ascii"), "mimeType": "image/png"},
        ]

        updates.clear()
        await acp.prompt(
            [schema.TextContentBlock(text="prefix"), schema.TextContentBlock(text="echo-prompt")],
            binding=AcpRunBinding(on_update=updates.append),
            context=("ctx-1", "ctx-2"),
        )
        prompt_payload = json.loads("".join(u.content.text for u in updates if isinstance(u, schema.AgentMessageChunk)))
        assert prompt_payload == [
            {"type": "text", "text": "ctx-1\n\nctx-2\n\n"},
            {"type": "text", "text": "prefix\n\n"},
            {"type": "text", "text": "echo-prompt"},
        ]


async def test_stdio_mcp_forwarder_uses_isolated_script_without_package_import():
    import json
    import subprocess

    from a13n_harness.acp import _stdio

    toolset: FunctionToolset[AgentContext] = FunctionToolset()

    @toolset.tool_plain
    async def echo(value: str) -> str:
        return f"echo:{value}"

    bridge = AcpHostToolBridge([], toolsets=[toolset])
    deps = cast(AgentContext, SimpleNamespace(run_id="run-owner", thread_id="thread-owner"))
    ctx = RunContext(deps=deps, model=TestModel(), usage=RunUsage())
    expected_script = str(Path(_stdio.__file__))

    async with asyncio.timeout(12), bridge._connection(), bridge.prepare(ctx) as scope:
        await bridge._discover(scope)
        bridge._bind(scope, "turn-1")
        try:
            async with bridge._loopback(http=False) as server:
                assert isinstance(server, schema.McpServerStdio)
                assert server.command == sys.executable
                assert server.args == ["-I", expected_script]

                env = {**os.environ, **{var.name: var.value for var in server.env}}

                async def run_isolated() -> None:
                    proc = await asyncio.create_subprocess_exec(
                        server.command,
                        *server.args,
                        stdin=asyncio.subprocess.PIPE,
                        stdout=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.PIPE,
                        env=env,
                    )
                    assert proc.stdin is not None and proc.stdout is not None and proc.stderr is not None

                    async def rpc(payload: dict[str, object]) -> dict[str, object]:
                        assert proc.stdin is not None and proc.stdout is not None
                        proc.stdin.write((json.dumps(payload) + "\n").encode())
                        await proc.stdin.drain()
                        return json.loads(await proc.stdout.readline())

                    init = await rpc(
                        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}}
                    )
                    assert init["result"]["capabilities"] == {"tools": {}}

                    proc.stdin.write(
                        (json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n").encode()
                    )
                    await proc.stdin.drain()

                    listed = await rpc({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
                    assert [tool["name"] for tool in listed["result"]["tools"]] == ["echo"]

                    called = await rpc(
                        {
                            "jsonrpc": "2.0",
                            "id": 3,
                            "method": "tools/call",
                            "params": {"name": "echo", "arguments": {"value": "fast"}},
                        }
                    )
                    assert called["result"] == {"content": [{"type": "text", "text": "echo:fast"}], "isError": False}

                    proc.stdin.close()
                    await proc.stdin.wait_closed()
                    assert await proc.wait() == 0
                    assert await proc.stderr.read() == b""

                async def run_probe() -> None:
                    # Verify isolated direct execution does not import a13n_harness or heavy runtime packages.
                    probe_code = (
                        "import json, runpy, sys; "
                        f"runpy.run_path({expected_script!r}, run_name='__main__'); "
                        "loaded = sorted(m for m in sys.modules if m.startswith(('a13n_harness', 'pydantic', 'aiohttp'))); "
                        "print(json.dumps(loaded))"
                    )
                    probe = await asyncio.to_thread(
                        subprocess.run,
                        [sys.executable, "-I", "-c", probe_code],
                        input="",
                        env=env,
                        capture_output=True,
                        text=True,
                        check=True,
                    )
                    assert json.loads(probe.stdout) == []

                await asyncio.gather(run_isolated(), run_probe())
                assert callable(_stdio.main)
        finally:
            await bridge._unbind()


@pytest.mark.parametrize("supported", [True, False])
async def test_side_fork_only_uses_advertised_capability_on_a_distinct_connection(tmp_path, supported):
    flags = ("fork-session", "close-session") if supported else ()
    chunks = []
    async with asyncio.timeout(10), AcpSessionRuntime.open(local(tmp_path, "ui")) as parent:
        parent_id = await parent.open_session(setup(tmp_path))
        async with AcpSessionRuntime.open(local(tmp_path, "ui", *flags)) as side:
            if not supported:
                with pytest.raises(AcpError, match="does not support session forks") as error:
                    await side.fork_session(parent_id, setup(tmp_path))
                assert error.value.code == "acp_fork_unsupported" and side.session_id is None
            else:
                fork_id = await side.fork_session(parent_id, setup(tmp_path))
                assert fork_id == side.session_id and fork_id != parent_id
                response = await side.prompt(
                    [schema.TextContentBlock(text="side only")], binding=AcpRunBinding(on_update=chunks.append)
                )
                assert response.stop_reason == "end_turn"
                assert any(isinstance(chunk, schema.AgentMessageChunk) for chunk in chunks)
                assert await side.close_session()
                assert side.session_id is None
        assert parent.session_id == parent_id
