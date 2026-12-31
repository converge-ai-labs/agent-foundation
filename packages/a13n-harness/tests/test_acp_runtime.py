from __future__ import annotations

import asyncio
import os
import sys
from contextlib import asynccontextmanager
from dataclasses import replace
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
    acp_wrapped_host_tool,
)
from a13n_harness.capabilities.memory import (
    FILE_MEMORY_CAPABILITY_ID,
    FileMemoryCapability,
    FileMemoryLimits,
    FileMount,
    MemoryCursors,
)
from a13n_harness.context import AgentContext
from a13n_harness.environment.advanced import create_environment_runtime
from a13n_harness.model_context import ModelContextProjection
from a13n_harness.providers.environment.direct_local.provider import DIRECT_LOCAL
from a13n_harness.providers.memory import Changes
from acp import RequestError, schema
from anyio import CancelScope, sleep_forever
from pydantic_ai import BinaryContent, FunctionToolset, RunContext, TextContent, ToolReturn
from pydantic_ai.models.test import TestModel
from pydantic_ai.usage import RunUsage

from .environment_helpers import Source
from .memory_helpers import FakeFileStore
from .test_environment_connectors import bind

pytestmark = pytest.mark.anyio
_FIXTURE = Path(__file__).parent / "fixtures" / "acp_peer.py"


def local(path, mode, *flags):
    return LocalStdioTransport(sys.executable, str(path), (str(_FIXTURE), mode, *flags), inherit_environment=True)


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


def local_path(path, operation):
    from a13n_harness.environment import EnvironmentFileRef

    return EnvironmentFileRef(alias="workspace", path=path or ".")


async def test_environment_run_callbacks(tmp_path, monkeypatch):
    # ACP frames must remain UTF-8 even when the peer's default text streams are not.
    monkeypatch.setenv("PYTHONIOENCODING", "cp1252")
    callbacks = create_environment_runtime(mounts={"workspace": source(tmp_path)}, default_mount="workspace")
    reviewed = []

    async def review(request, alias):
        assert alias == "workspace"
        reviewed.append(request.command.executable)
        return request.command.executable != "denied"

    async with peer_diagnostics(tmp_path), bind(callbacks, "turn") as turn, asyncio.timeout(10):
        transport = local(tmp_path, "callbacks")
        async with AcpSessionRuntime.open(transport) as acp:
            await acp.open_session(setup(tmp_path))
            starts = []
            response = await acp.prompt(
                [schema.TextContentBlock(text="callbacks")],
                binding=AcpRunBinding(
                    environment=turn,
                    review_command=review,
                    resolve_local_path=local_path,
                    on_update=starts.append,
                ),
            )
            assert response.stop_reason == "end_turn"
            assert [u.content.text for u in starts if isinstance(u, schema.AgentMessageChunk)] == ["done:callbacks"]
            assert [Path(executable).resolve() for executable in reviewed[:-1]] == [Path(sys.executable).resolve()] * 2
            assert reviewed[-1:] == ["denied"]


@pytest.mark.parametrize("mode", ["load", "resume", "standard-steer"])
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


async def test_busy_prompt_keeps_active_turn_evidence(tmp_path):
    progress = asyncio.Event()

    def observe(update):
        if isinstance(update, schema.AgentMessageChunk):
            progress.set()

    async with asyncio.timeout(10), AcpSessionRuntime.open(local(tmp_path, "ui")) as runtime:
        await runtime.open_session(setup(tmp_path))
        turn = asyncio.create_task(
            runtime.prompt([schema.TextContentBlock(text="wait-steer")], binding=AcpRunBinding(on_update=observe))
        )
        try:
            await progress.wait()
            assert runtime.prompt_offered and runtime.prompt_showed_progress and runtime.prompt_context_observed
            with pytest.raises(AcpError, match="active operation"):
                await runtime.prompt([schema.TextContentBlock(text="overlap")], binding=AcpRunBinding())
            assert runtime.prompt_offered and runtime.prompt_showed_progress and runtime.prompt_context_observed
        finally:
            await runtime.cancel()
            await turn


@pytest.mark.parametrize("disconnected", [False, True])
async def test_prompt_rejected_before_offer_does_not_reuse_previous_turn_evidence(tmp_path, monkeypatch, disconnected):
    async with asyncio.timeout(10), AcpSessionRuntime.open(local(tmp_path, "ui", "close-session")) as runtime:
        await runtime.open_session(setup(tmp_path))
        await runtime.prompt([schema.TextContentBlock(text="echo-prompt")], binding=AcpRunBinding())
        assert runtime.prompt_offered and runtime.prompt_showed_progress and runtime.prompt_context_observed
        if disconnected:
            monkeypatch.setattr(runtime._wire, "disconnected", True)
            error = "Recover the session"
        else:
            assert await runtime.close_session()
            error = "Open an ACP session"
        with pytest.raises(AcpError, match=error):
            await runtime.prompt([schema.TextContentBlock(text="follow-up")], binding=AcpRunBinding())
        assert not runtime.prompt_offered
        assert not runtime.prompt_showed_progress
        assert not runtime.prompt_context_observed


async def test_cancelled_prompt_breaks_connection_even_when_cancel_dispatch_fails(tmp_path, monkeypatch):
    progress = asyncio.Event()

    def observe(update):
        if isinstance(update, schema.AgentMessageChunk):
            progress.set()

    async def fail_cancel(session_id):
        raise OSError("cancel dispatch failed")

    async with asyncio.timeout(10), AcpSessionRuntime.open(local(tmp_path, "ui")) as runtime:
        await runtime.open_session(setup(tmp_path))
        monkeypatch.setattr(runtime.connection, "cancel", fail_cancel)
        turn = asyncio.create_task(
            runtime.prompt([schema.TextContentBlock(text="wait-steer")], binding=AcpRunBinding(on_update=observe))
        )
        await progress.wait()
        turn.cancel()
        with pytest.raises(OSError, match="cancel dispatch failed"):
            await turn
        assert not runtime.connected


@pytest.mark.parametrize("flag", ["null-model", "missing-model"])
@pytest.mark.parametrize("mode", ["ui", "load", "resume", "legacy"])
async def test_unselected_models_survive_session_setup(tmp_path, mode, flag):
    saved = "fixture-session" if mode in {"load", "resume"} else None
    async with asyncio.timeout(10), AcpSessionRuntime.open(local(tmp_path, mode, flag)) as acp:
        await acp.open_session(setup(tmp_path), saved_session_id=saved)
        (option,) = [item for item in acp.config_options if item.id == "model"]
        assert isinstance(option, schema.SessionConfigOptionSelect)
        assert option.current_value == ""
        assert [choice.value for choice in option.options] == ["a", "b"]
        with pytest.raises(AcpError, match="could not confirm"):
            await acp.restore_options({"model": ""}, strict=frozenset({"model"}))
        if mode in {"ui", "legacy"}:
            await acp.restore_options({"model": "b"}, strict=frozenset({"model"}))
            assert next(item for item in acp.config_options if item.id == "model").current_value == "b"


@pytest.mark.parametrize("mode", ["legacy", "load", "resume"])
async def test_legacy_mode_falls_back_to_session_modes_and_updates(tmp_path, mode):
    changes = []
    client = AcpEnvironmentClient(on_config_options_change=lambda: changes.append(mode_option().current_value))
    saved = "fixture-session" if mode != "legacy" else None
    async with asyncio.timeout(10), AcpSessionRuntime.open(local(tmp_path, mode, "legacy-modes"), client=client) as acp:
        await acp.open_session(setup(tmp_path), saved_session_id=saved)

        def mode_option():
            return next(item for item in acp.config_options if item.category == "mode")

        option = mode_option()
        assert isinstance(option, schema.SessionConfigOptionSelect)
        assert (option.id, option.name, option.current_value) == ("mode", "Mode", "chat")
        assert [(item.value, item.name, item.description) for item in option.options] == [
            ("chat", "Chat", None),
            ("plan", "Plan", "Plan before acting"),
        ]
        await acp.set_config_option("mode", "plan")
        assert mode_option().current_value == "plan"
        assert not changes
        await acp.connection.ext_method("fixture/announce_mode", {"modeId": "chat"})
        await acp.connection.ext_method("fixture/announce_mode", {"modeId": "chat"})
        assert mode_option().current_value == "chat"
        assert changes == ["chat"]


async def test_standard_mode_option_takes_precedence_over_legacy_modes(tmp_path):
    changes = []
    client = AcpEnvironmentClient(on_config_options_change=lambda: changes.append(True))
    async with asyncio.timeout(10), AcpSessionRuntime.open(local(tmp_path, "ui", "legacy-modes"), client=client) as acp:
        await acp.open_session(setup(tmp_path))
        (mode,) = [option for option in acp.config_options if option.category == "mode"]
        assert mode.name == "Session mode"
        await acp.connection.ext_method("fixture/announce_mode", {"modeId": "plan"})
        assert acp.config_options[0].current_value == "chat"
        assert not changes
        await acp.set_config_option("mode", "plan")
        assert acp.config_options[0].current_value == "plan"


@pytest.mark.parametrize("flag", ["null-model", "missing-model"])
async def test_unselected_models_survive_async_config_update(tmp_path, flag):
    async with asyncio.timeout(10), AcpSessionRuntime.open(local(tmp_path, "update", flag)) as acp:
        await acp.open_session(setup(tmp_path))
        assert not acp.config_options
        await acp.connection.ext_method("fixture/announce_options", {})
        await acp.wait_for_model_option(1)
        assert [(item.id, item.current_value) for item in acp.config_options] == [("mode", "chat"), ("model", "")]


@pytest.mark.parametrize("finish", ["catalog", "disconnect", "cancel"])
async def test_config_option_wait_observes_placeholder_and_wakes(tmp_path, finish):
    changes = []
    client = AcpEnvironmentClient(on_config_options_change=lambda: changes.append(True))
    async with asyncio.timeout(5), AcpSessionRuntime.open(local(tmp_path, "update"), client=client) as runtime:
        await runtime.open_session(setup(tmp_path))
        placeholder = schema.SessionConfigOptionSelect(
            type="select", id="model", name="Model", current_value="", options=[]
        )
        client.config_options = [placeholder]
        waiter = asyncio.create_task(
            runtime.wait_for_config_options(
                lambda options: any(
                    o.id == "model" and isinstance(o, schema.SessionConfigOptionSelect) and o.options for o in options
                ),
                30,
            )
        )
        await asyncio.sleep(0)
        assert not waiter.done()
        if finish == "cancel":
            waiter.cancel()
            with pytest.raises(asyncio.CancelledError):
                await waiter
        elif finish == "disconnect":
            await runtime.connection.ext_notification("fixture/exit", {})
            await waiter
            assert not runtime.connected and not changes
        else:
            await runtime.connection.ext_method("fixture/announce_options", {})
            await waiter
            assert changes and any(o.id == "model" for o in runtime.config_options)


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
        await runtime.prompt([schema.TextContentBlock(text="compact-and-echo")], binding=AcpRunBinding())
        assert runtime.pending_context_reset
        assert await runtime.close_session()
        assert not runtime.pending_context_reset
        assert runtime.connected and runtime.session_id is None
        assert runtime.config_options == ()
        assert (
            runtime.client.session_title is runtime.client.available_commands is runtime.client.context_window is None
        )
        assert runtime.client.context_window_version == 0

        second = await runtime.open_session(setup(tmp_path))
        assert second != first
        assert not runtime.pending_context_reset
        assert {option.id: option.current_value for option in runtime.config_options} == {"model": "", "mode": "chat"}
        assert runtime.client.context_window_version == 1
        await runtime.client.session_update(
            first, schema.SessionInfoUpdate(session_update="session_info_update", title="Late")
        )
        assert runtime.client.session_title is None


@pytest.mark.parametrize("advertised", [False, True])
async def test_unsuccessful_close_keeps_open_session_and_context_reset(tmp_path, monkeypatch, advertised):
    async def fail_close(session_id):
        raise OSError("session close failed")

    flags = ("close-session",) if advertised else ()
    async with asyncio.timeout(10), AcpSessionRuntime.open(local(tmp_path, "ui", "null-model", *flags)) as runtime:
        session_id = await runtime.open_session(setup(tmp_path))
        await runtime.prompt([schema.TextContentBlock(text="compact-and-echo")], binding=AcpRunBinding())
        assert runtime.pending_context_reset
        if advertised:
            monkeypatch.setattr(runtime.connection, "close_session", fail_close)
            with pytest.raises(OSError, match="session close failed"):
                await runtime.close_session()
        else:
            assert not await runtime.close_session()
        assert runtime.pending_context_reset
        assert runtime.connected and runtime.session_id == session_id
        await runtime.set_config_option("model", "b")
        assert any(option.current_value == "b" for option in runtime.config_options)


async def test_config_options_callback_only_fires_for_changed_catalog(tmp_path):
    seen = []
    client = AcpEnvironmentClient(lambda: seen.append(tuple(client.config_options)))
    async with (
        asyncio.timeout(10),
        AcpSessionRuntime.open(local(tmp_path, "ui", "null-model"), client=client) as runtime,
    ):
        await runtime.open_session(setup(tmp_path))
        await runtime.connection.ext_method("fixture/announce_options", {})
        assert not seen
        await runtime.connection.ext_method("fixture/announce_catalog", {})
        await runtime.connection.ext_method("fixture/announce_catalog", {})
        assert seen == [runtime.config_options]
        model = next(
            option
            for option in seen[0]
            if isinstance(option, schema.SessionConfigOptionSelect) and option.id == "model"
        )
        assert [choice.value for choice in model.options if isinstance(choice, schema.SessionConfigSelectOption)] == [
            "a",
            "b",
            "c",
        ]


async def test_vendor_system_prompt_and_legacy_model_selection(tmp_path):
    async with asyncio.timeout(10), AcpSessionRuntime.open(local(tmp_path, "legacy")) as acp:
        await acp.open_session(setup(tmp_path))
        assert [(option.id, option.current_value) for option in acp.config_options] == [("model", "a")]
        await acp.restore_options({"model": "b"})
        assert [(option.id, option.current_value) for option in acp.config_options] == [("model", "b")]


@pytest.mark.parametrize(
    ("mode", "recover"), [("remote", False), ("http", False), ("stdio", False), ("http", True), ("load", True)]
)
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


async def test_first_prompt_fallback_is_sent_once_on_new_session(tmp_path):
    async with asyncio.timeout(8), AcpSessionRuntime.open(local(tmp_path, "new-no-system")) as acp:
        await acp.open_session(setup(tmp_path))
        for message in ("first", "again"):
            result = await acp.prompt([schema.TextContentBlock(text=message)], binding=AcpRunBinding())
            assert result.stop_reason == "end_turn"


async def test_remote_without_advertised_bridge_fails_early(tmp_path):
    with pytest.raises(AcpError, match="MCP-over-ACP"):
        async with (
            asyncio.timeout(6),
            AcpSessionRuntime.open(local(tmp_path, "http"), host_tools=AcpHostToolBridge([]), same_network=False),
        ):
            pytest.fail("remote loopback fallback")


@pytest.mark.skipif(os.name == "nt", reason="POSIX process-group probe")
async def test_abandoned_agent_descendant_stops(tmp_path):
    import fcntl

    code = (
        "import signal,subprocess,sys; "
        "child = subprocess.Popen([sys.executable, '-c', sys.argv[1], sys.argv[2]], "
        "stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL); "
        "sys.stdout.buffer.write(child.stdout.readline()); sys.stdout.buffer.flush(); signal.pause()"
    )
    child = (
        "import fcntl,signal,sys; lock = open(sys.argv[1], 'rb'); "
        "fcntl.flock(lock, fcntl.LOCK_EX); signal.alarm(20); print('{}', flush=True); signal.pause()"
    )
    lock_path = tmp_path / "descendant.lock"
    lock_path.touch()
    transport = LocalStdioTransport(sys.executable, str(tmp_path), ("-c", code, child, str(lock_path)))
    with lock_path.open("rb") as lock:
        async with asyncio.timeout(6), transport.open() as channel:
            assert await channel.receive() == {}
            with pytest.raises(BlockingIOError):
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        # Signal delivery and the descendant releasing its descriptors are separate steps.
        async with asyncio.timeout(5):
            while True:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    await asyncio.sleep(0.01)
                else:
                    break


async def test_native_stdio_cancellation_preserves_pipe_cleanup(tmp_path):
    script = "import sys; print('{}', flush=True); sys.stdin.read(); open('eof', 'w').close()"
    transport = LocalStdioTransport(sys.executable, str(tmp_path), ("-c", script))
    loop = asyncio.get_running_loop()
    previous = loop.get_exception_handler()
    errors = []
    loop.set_exception_handler(lambda _, context: errors.append(context))
    try:
        async with asyncio.timeout(6):
            with CancelScope() as scope:
                async with transport.open() as channel:
                    assert await channel.receive() == {}
                    scope.cancel()
                    await channel.close()
                    await sleep_forever()
        assert scope.cancelled_caught
        assert (tmp_path / "eof").exists()
        assert not errors
    finally:
        loop.set_exception_handler(previous)


async def test_native_stdio_reads_past_command_observation_limit(tmp_path):
    script = "import json,sys; print(json.dumps({'payload': 'x' * 150000}), flush=True); sys.stdin.read()"
    transport = LocalStdioTransport(sys.executable, str(tmp_path), ("-c", script))
    async with asyncio.timeout(6), transport.open() as channel:
        assert await channel.receive() == {"payload": "x" * 150000}


@pytest.mark.parametrize("line_ending", [b"\n", b"\r\n"], ids=["lf", "crlf"])
async def test_native_stdio_round_trips_utf8_json(tmp_path, line_ending):
    script = (
        "import json, sys; "
        "message = json.loads(sys.stdin.buffer.readline().decode('utf-8')); "
        "encoded = json.dumps(message, ensure_ascii=False).encode('utf-8'); "
        f"sys.stdout.buffer.write(encoded + {line_ending!r}); "
        "sys.stdout.buffer.flush()"
    )
    transport = LocalStdioTransport(sys.executable, str(tmp_path), ("-c", script))
    message = {"text": "café 界 😀"}
    async with asyncio.timeout(6), transport.open() as channel:
        await channel.send(message)
        assert await channel.receive() == message
        assert await channel.receive() is None


async def test_terminal_release_joins_tree_cleanup_when_turn_is_revoked():
    from a13n_harness.acp import AcpEnvironmentClient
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


@pytest.mark.parametrize("operation", ["edit", "delete"])
async def test_acp_projected_file_versions_guard_the_first_tool_call(reviewer_context, operation):
    store = FakeFileStore({"MEMORY.md": "Original fact.\n"})
    cursors = MemoryCursors()
    memory = FileMemoryCapability((FileMount("global", store, "write", always_load=("MEMORY.md",)),), cursors=cursors)
    bridge = AcpHostToolBridge((memory,))
    ctx = RunContext(deps=reviewer_context, model=TestModel(), usage=RunUsage(), run_id=reviewer_context.run_id)
    async with bridge.prepare(ctx) as scope:
        (projected,) = [text for text in await scope.prompt_context() if text.startswith("<memory-context")]
        assert "Original fact." in projected
        assert cursors.snapshot() == {}  # Projection alone does not claim delivery.

        # The peer acts on the prompt's original version, while the store now
        # contains an edit which kept the text targeted by the proposed change.
        current = store.put("MEMORY.md", "Original fact.\nA concurrent edit.\n")
        bridge._bind(scope, "prompt-1")
        try:
            result = await bridge._dispatch(
                "tools/call",
                {
                    "name": f"memory_file_{operation}",
                    "arguments": {
                        "memory": "global",
                        "path": "MEMORY.md",
                        **(
                            {"old_string": "Original", "new_string": "Updated"}
                            if operation == "edit"
                            else {
                                "version": current,
                            }
                        ),
                    },
                },
            )
        finally:
            await bridge._unbind()
        assert result["isError"] and "read_conflict" in str(result["content"])
        assert store.files["MEMORY.md"].version == current
        assert cursors.snapshot() == {"global": "1"}

        (delta,) = [text for text in await scope.prompt_context() if text.startswith("<memory-context")]
        assert 'kind="changes"' in delta and "A concurrent edit." in delta
        await scope._settle_prompt_memory(delivered=False)
        assert cursors.snapshot() == {"global": "1"}

        await scope.reset_prompt_memory()
        assert cursors.snapshot() == {"global": None}
        assert 'kind="full"' in (await scope.prompt_context())[0]


@pytest.mark.parametrize("omit", ["suppress", "replace"])
async def test_acp_memory_arms_only_blocks_selected_by_host_middleware(reviewer_context, monkeypatch, omit):
    visible = FakeFileStore({"MEMORY.md": "Visible memory.\n"})
    hidden = FakeFileStore({"MEMORY.md": "Original hidden fact.\n"})
    empty = FakeFileStore()
    cursors = MemoryCursors({"empty": "0"})
    memory = FileMemoryCapability(
        (
            FileMount("visible", visible, "read"),
            FileMount("hidden", hidden, "write", always_load=("MEMORY.md",)),
            FileMount("empty", empty, "read"),
        ),
        cursors=cursors,
    )

    async def advanced_empty_feed(since):
        assert since == "0"
        return Changes(cursor="1", paths=())

    monkeypatch.setattr(empty, "changes", advanced_empty_feed)

    class HostFilter:
        async def wrap_model_context(self, ctx, request, handler):
            projection = await handler(replace(request))
            assert any(block.memory_mount == "hidden" for block in projection.blocks)
            return ModelContextProjection(
                blocks=tuple(
                    (replace(block, content="Host replacement") if block.memory_mount == "hidden" else block)
                    for block in projection.blocks
                    if omit == "replace" or block.memory_mount != "hidden"
                )
            )

    context = replace(reviewer_context, model_context=HostFilter())
    bridge = AcpHostToolBridge((memory,))
    ctx = RunContext(deps=context, model=TestModel(), usage=RunUsage(), run_id=context.run_id)
    async with bridge.prepare(ctx) as scope:
        projected = await scope.prompt_context()
        assert ("Host replacement" in projected) is (omit == "replace")
        assert "Original hidden fact" not in "\n".join(projected)
        assert cursors.snapshot() == {"empty": "0"}

        hidden.put("MEMORY.md", "Original hidden fact.\nConcurrent edit.\n")
        bridge._bind(scope, "prompt")
        try:
            result = await bridge._dispatch(
                "tools/call",
                {
                    "name": "memory_file_edit",
                    "arguments": {
                        "memory": "hidden",
                        "path": "MEMORY.md",
                        "old_string": "Original",
                        "new_string": "Updated",
                    },
                },
            )
        finally:
            await bridge._unbind()
        assert not result.get("isError")  # The filtered version did not become a read dependency.
        assert cursors.snapshot() == {"visible": "1", "empty": "1"}


async def test_acp_memory_budget_fallback_only_advances_when_selected(reviewer_context):
    cursors = MemoryCursors()
    memory = FileMemoryCapability(
        (
            FileMount("global", FakeFileStore({"MEMORY.md": "A memory.\n"}), "read"),
            FileMount("empty", FakeFileStore(), "read"),
        ),
        limits=FileMemoryLimits(context_bytes=1),
        cursors=cursors,
    )
    bridge = AcpHostToolBridge((memory,))
    ctx = RunContext(deps=reviewer_context, model=TestModel(), usage=RunUsage(), run_id=reviewer_context.run_id)
    async with bridge.prepare(ctx) as scope:
        excluded = await scope.prompt_context_blocks(exclude_sources=(FILE_MEMORY_CAPABILITY_ID,))
        assert all(block.source_id != FILE_MEMORY_CAPABILITY_ID for block in excluded)
        await scope._settle_prompt_memory(delivered=True)
        assert cursors.snapshot() == {}

        (fallback,) = [
            block for block in await scope.prompt_context_blocks() if block.source_id == FILE_MEMORY_CAPABILITY_ID
        ]
        assert fallback.memory_mount is None and "memory_file_view" in fallback.content
        await scope._settle_prompt_memory(delivered=True)
        assert cursors.snapshot() == {"global": "1", "empty": "0"}
        assert all(block.source_id != FILE_MEMORY_CAPABILITY_ID for block in await scope.prompt_context_blocks())


async def test_acp_file_tool_reads_guard_writes_without_refreshing_a_sibling_guard(reviewer_context):
    store = FakeFileStore()
    bridge = AcpHostToolBridge((FileMemoryCapability((FileMount("global", store, "write"),)),))
    ctx = RunContext(deps=reviewer_context, model=TestModel(), usage=RunUsage(), run_id=reviewer_context.run_id)
    path = {"memory": "global", "path": "unlisted.md"}
    edit = {**path, "old_string": "Original", "new_string": "Updated"}

    async def call(name, arguments):
        return await bridge._dispatch("tools/call", {"name": f"memory_file_{name}", "arguments": arguments})

    async with bridge.prepare(ctx) as scope:
        guidance = "\n".join(await scope.instructions())
        assert "<tool-name>memory-files</tool-name>" in guidance
        assert "<write-recovery>" in guidance
        await scope.prompt_context()
        store.put("unlisted.md", "Original fact.\n")
        bridge._bind(scope, "prompt-1")
        try:
            assert not (await call("view", path)).get("isError")
            store.put("unlisted.md", "Original fact.\nConcurrent change.\n")
            assert not (await call("view", path)).get("isError")
            assert "read_conflict" in str((await call("edit", edit))["content"])
        finally:
            await bridge._unbind()

        await scope.prompt_context()
        bridge._bind(scope, "prompt-2")
        try:
            assert not (await call("edit", edit)).get("isError")
        finally:
            await bridge._unbind()
        assert store.files["unlisted.md"].text == "Updated fact.\nConcurrent change.\n"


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
        AcpSessionRuntime.open(local(tmp_path, "ui", "use-http"), host_tools=bridge) as acp,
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
            epilogue=("epilogue-1", "", "epilogue-2"),
        )
        prompt_payload = json.loads("".join(u.content.text for u in updates if isinstance(u, schema.AgentMessageChunk)))
        assert prompt_payload == [
            {"type": "text", "text": "ctx-1\n\nctx-2\n\n"},
            {"type": "text", "text": "prefix\n\n"},
            {"type": "text", "text": "echo-prompt\n\n"},
            {"type": "text", "text": "epilogue-1\n\nepilogue-2"},
        ]


async def test_stdio_mcp_forwarder_uses_isolated_script_without_package_import(reviewer_context):
    import json
    import subprocess

    from a13n_harness.acp import _stdio
    from a13n_harness.capabilities import ToolExecutionCapability

    toolset: FunctionToolset[AgentContext] = FunctionToolset()

    @toolset.tool_plain(metadata={"a13n.tool-execution": "owned"})
    async def echo(value: str) -> str:
        return f"echo:{value}"

    from a13n_harness.tool_execution import ToolExecutionConfig, ToolExecutionRuntime

    bridge = AcpHostToolBridge([ToolExecutionCapability(ToolExecutionConfig(mode="auto"))], toolsets=[toolset])

    runtime = ToolExecutionRuntime()
    ctx = RunContext(deps=replace(reviewer_context, tool_execution=runtime), model=TestModel(), usage=RunUsage())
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
                assert "echo" in {tool["name"] for tool in listed["result"]["tools"]}

                called = await rpc(
                    {
                        "jsonrpc": "2.0",
                        "id": 3,
                        "method": "tools/call",
                        "params": {"name": "echo", "arguments": {"value": "fast"}},
                    }
                )
                assert called["result"] == {"content": [{"type": "text", "text": "echo:fast"}], "isError": False}

                (record,) = await runtime.summarize(ctx.deps.thread_id)
                assert record.delivery_acknowledged

                proc.stdin.close()
                await proc.stdin.wait_closed()
                assert await proc.wait() == 0
                assert await proc.stderr.read() == b""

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

                # Verify -m invocation remains compatible.
                module_proc = await asyncio.create_subprocess_exec(
                    sys.executable,
                    "-m",
                    "a13n_harness.acp._stdio",
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    env=env,
                )
                assert (
                    module_proc.stdin is not None and module_proc.stdout is not None and module_proc.stderr is not None
                )
                module_proc.stdin.write(
                    (
                        json.dumps(
                            {
                                "jsonrpc": "2.0",
                                "id": 1,
                                "method": "initialize",
                                "params": {"protocolVersion": "2025-11-25"},
                            }
                        )
                        + "\n"
                    ).encode()
                )
                await module_proc.stdin.drain()
                module_init = json.loads(await module_proc.stdout.readline())
                assert module_init["result"]["capabilities"] == {"tools": {}}
                module_proc.stdin.close()
                await module_proc.stdin.wait_closed()
                assert await module_proc.wait() == 0
                assert await module_proc.stderr.read() == b""
        finally:
            await bridge._unbind()

    assert await runtime.close() == ()


async def test_request_permission_merges_prior_tool_call_metadata():
    from a13n_harness.acp.client import AcpEnvironmentClient

    seen: list[tuple[schema.ToolCallUpdate, tuple[schema.PermissionOption, ...]]] = []

    async def permission(call: schema.ToolCallUpdate, options: tuple[schema.PermissionOption, ...]) -> str | None:
        seen.append((call, options))
        return options[0].option_id

    client = AcpEnvironmentClient()
    client.session_id = "sess-1"
    client.binding = AcpRunBinding(permission=permission)
    await client.session_update(
        "sess-1",
        schema.ToolCallStart(
            session_update="tool_call",
            tool_call_id="call-1",
            kind="execute",
            name="run_command",
            title="ps aux | grep a13n",
            locations=[schema.ToolCallLocation(path="/repo/app.py", line=12)],
            raw_input={"CommandLine": "ps aux | grep a13n", "Cwd": "/repo"},
        ),
    )
    response = await client.request_permission(
        "sess-1",
        schema.ToolCallUpdate(tool_call_id="call-1", title="ps aux | grep a13n"),
        [
            schema.PermissionOption(option_id="allow_once", name="Allow once", kind="allow_once"),
            schema.PermissionOption(option_id="reject_once", name="Reject", kind="reject_once"),
        ],
    )
    assert isinstance(response.outcome, schema.AllowedOutcome)
    assert response.outcome.option_id == "allow_once"
    assert len(seen) == 1
    merged_call, merged_options = seen[0]
    assert merged_call.kind == "execute"
    assert merged_call.name == "run_command"
    assert merged_call.raw_input == {"CommandLine": "ps aux | grep a13n", "Cwd": "/repo"}
    assert merged_call.locations == [schema.ToolCallLocation(path="/repo/app.py", line=12)]
    assert [option.option_id for option in merged_options] == ["allow_once", "reject_once"]

    await client.session_update(
        "sess-1",
        schema.ToolCallProgress(session_update="tool_call_update", tool_call_id="call-1", status="completed"),
    )
    assert "call-1" not in client._tool_calls


async def test_windows_local_transport_overlays_environment_case_insensitively(tmp_path, monkeypatch):
    from contextlib import asynccontextmanager

    from a13n_harness.acp import transport
    from a13n_harness.providers.environment.direct_local.processes import NativeProcessTrees

    monkeypatch.setattr(transport, "os", SimpleNamespace(name="nt", environ={"PATH": "baseline", "KEEP": "host"}))
    captured = {}

    @asynccontextmanager
    async def open_pipes(_owner, _argv, _cwd, environment):
        captured.update(environment)
        yield SimpleNamespace(stdin=object(), stdout=object())

    monkeypatch.setattr(NativeProcessTrees, "open_pipes", open_pipes)
    local_transport = LocalStdioTransport(
        "agent.exe", str(tmp_path), environment={"Path": "selected"}, inherit_environment=True
    )
    async with local_transport.open():
        pass
    assert captured == {"PATH": "selected", "KEEP": "host"}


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


@pytest.mark.parametrize(
    ("mode", "saved", "method"),
    [("ui", None, "new"), ("remote", "fixture-session", "resume"), ("load", "fixture-session", "load")],
)
async def test_session_response_metadata_and_extension_notifications(tmp_path, mode, saved, method):
    observed = asyncio.Queue()

    async def notification(name, params):
        observed.put_nowait((name, params))

    client = AcpEnvironmentClient(on_ext_notification=notification)
    caps = schema.ClientCapabilities(plan=schema.PlanCapabilities(), field_meta={"fixture": True})
    async with (
        asyncio.timeout(10),
        peer_diagnostics(tmp_path),
        AcpSessionRuntime.open(
            local(tmp_path, mode, "session-meta", "close-session"), client=client, capabilities=caps
        ) as runtime,
    ):
        assert runtime.session_meta is None
        session = await runtime.open_session(setup(tmp_path), saved_session_id=saved)
        metadata = runtime.session_meta
        assert metadata == {"fixture": {"method": f"session/{method}"}}
        metadata["fixture"]["method"] = "mutated"
        assert runtime.session_meta == {"fixture": {"method": f"session/{method}"}}
        await runtime.connection.ext_method("fixture/notify", {})
        assert await observed.get() == ("fixture/observation", {"sessionId": session, "flag": True})
        if await runtime.close_session():
            assert runtime.session_meta is None
    assert runtime.session_meta is None


@pytest.mark.parametrize("decision", ["allow", "deny", "unattended"])
async def test_acp_device_scope_and_inline_permissions(reviewer_context, tmp_path, decision):
    from a13n_harness.environment.dynamic import DynamicEnvironmentCapability, DynamicEnvironmentConfiguration
    from a13n_harness.tools import ToolPermissions, ToolPermissionsCapability
    from pydantic_ai.capabilities import AbstractCapability
    from pydantic_ai.tools import DeferredToolResults, ToolApproved, ToolDenied

    from .test_dynamic_environment import _two_local_bindings

    approvals = []

    class Decide(AbstractCapability[AgentContext]):
        async def handle_deferred_tool_calls(self, ctx, *, requests):
            (call,) = requests.approvals
            approvals.append(call.tool_name)
            result = ToolApproved() if decision == "allow" else ToolDenied("Rejected by user")
            return DeferredToolResults(approvals={call.tool_call_id: result})

    remote = tmp_path / "device"
    remote.mkdir()
    (remote / "text").write_text("device-only")
    runtime = _two_local_bindings(tmp_path, remote, second_process_output=True)
    async with bind(runtime) as environment:
        await runtime._activate()
        context = replace(reviewer_context, environment=environment, unattended=decision == "unattended")
        ctx = RunContext(deps=context, model=TestModel(), usage=RunUsage(), run_id=context.run_id)
        bridge = AcpHostToolBridge(
            [
                DynamicEnvironmentCapability(DynamicEnvironmentConfiguration(), mounts=frozenset({"shared"})),
                ToolPermissionsCapability(ToolPermissions(default="ask")),
                Decide(),
            ]
        )
        async with bridge.prepare(ctx) as scope:
            names = await scope.tool_names()
            if context.unattended:
                assert "view" not in names and "shell_exec" not in names
                assert not approvals
                return
            assert {"view", "shell_exec"} <= names
            guidance = "\n".join(await scope.instructions())
            assert "<tool-name>files</tool-name>" in guidance
            assert "<tool-name>environment-shell</tool-name>" in guidance
            assert "<tool-name>environment-routing</tool-name>" in guidance
            assert "alias=builtin-skills" not in guidance
            context_text = "".join(await scope.prompt_context())
            assert '"default_mount":null' in context_text and '"name":"local"' not in context_text

            async def run():
                bridge._bind(scope, "prompt")
                try:
                    return await bridge._dispatch(
                        "tools/call", {"name": "view", "arguments": {"alias": "shared", "file_path": "text"}}
                    )
                finally:
                    await bridge._unbind()

            result = await scope.wrap_run(run)
            assert approvals == ["view"]
            if decision == "allow":
                assert "device-only" in str(result)
            else:
                assert result["isError"] and "Rejected by user" in str(result)
        await context._close_run_cleanups()


@pytest.mark.parametrize("mode", ["direct", "grouped", "no_binding", "no_tools", "disabled"])
async def test_acp_bridge_forwards_browser_guidance_for_available_tools(reviewer_context, mode):
    from unittest.mock import AsyncMock

    from a13n_harness.capabilities.browser import BrowserBackend, BrowserBinding, BrowserUseCapability
    from a13n_harness.capabilities.tool_search import ToolSearchCapability, ToolSearchGroup
    from a13n_harness.guidance import load_guidance

    bindings = () if mode == "no_binding" else (BrowserBinding("browser", AsyncMock(spec=BrowserBackend)),)
    deps = replace(reviewer_context, browser_bindings=bindings, toolset_instructions=mode != "disabled")
    browser = BrowserUseCapability(enabled_tools=frozenset() if mode == "no_tools" else None)
    if mode == "grouped":
        capabilities = [ToolSearchCapability(groups={"browser": ToolSearchGroup(browser, "Browser operations")})]
    else:
        capabilities = [browser] if bindings else []
    bridge = AcpHostToolBridge(capabilities)
    ctx = RunContext(deps=deps, model=TestModel(), usage=RunUsage())

    async with bridge.prepare(ctx) as scope:
        guidance = "\n".join(await scope.instructions())
        names = await scope.tool_names()
    assert ("browser_observe" in names) is (mode in {"direct", "disabled"})
    essentials = load_guidance("browser").split("</essential-rules>", 1)[0] + "</essential-rules>"
    assert guidance.count(essentials) == (1 if mode in {"direct", "grouped"} else 0)
    assert "alias=builtin-skills" not in guidance
    if mode == "direct":
        assert "<best-practices>" in guidance
    if mode == "grouped":
        assert {"discover_tools", "call_tool"} <= names
        assert guidance.count("<tool-name>tool_search</tool-name>") == 1


@pytest.mark.parametrize("silence_first", [False, True], ids=["two-live-branches", "silenced-first"])
async def test_acp_bridge_collects_shared_toolset_guidance_once(reviewer_context, monkeypatch, silence_first):
    from unittest.mock import AsyncMock

    from a13n_harness.tools.invocation import _SilentInstructionsToolset
    from a13n_harness.toolsets._instructions import InstructionFunctionToolset

    guidance = "Shared Host toolset guidance."
    leaf = InstructionFunctionToolset(instructions=guidance)

    @leaf.tool_plain
    def lookup() -> str:
        return "found"

    @leaf.tool_plain
    def list_entries() -> list[str]:
        return ["found"]

    collect = AsyncMock(wraps=leaf.get_instructions)
    monkeypatch.setattr(leaf, "get_instructions", collect)
    first = leaf.filtered(lambda _, tool: tool.name == "lookup")
    second = leaf.filtered(lambda _, tool: tool.name == "list_entries")
    bridge = AcpHostToolBridge([], toolsets=[_SilentInstructionsToolset(first) if silence_first else first, second])
    ctx = RunContext(deps=reviewer_context, model=TestModel(), usage=RunUsage())

    async with bridge.prepare(ctx) as scope:
        assert await scope.tool_names() == {"lookup", "list_entries"}
        assert await scope.instructions() == (guidance,)
    collect.assert_awaited_once()


async def test_acp_bridge_never_reads_external_mcp_instructions(reviewer_context, monkeypatch):
    from fastmcp import Client, FastMCP
    from pydantic_ai.mcp import MCPToolset

    sentinel = "Instructions from the external server."
    server = FastMCP("external", instructions=sentinel)

    @server.tool
    def lookup() -> str:
        return "found"

    toolset = MCPToolset[AgentContext](Client(server), include_instructions=True)
    bridge = AcpHostToolBridge([], toolsets=[toolset.prefixed("external")])
    ctx = RunContext(deps=reviewer_context, model=TestModel(), usage=RunUsage())
    collected = []
    collect = MCPToolset.get_instructions

    async def track(self, ctx):
        guidance = await collect(self, ctx)
        collected.append(guidance.content if guidance is not None else None)
        return guidance

    monkeypatch.setattr(MCPToolset, "get_instructions", track)
    async with bridge.prepare(ctx) as scope:
        assert "external_lookup" in await scope.tool_names()
        assert sentinel not in "\n".join(await scope.instructions())
        assert collected == []
        # The live upstream hook would read the server's text if invoked.
        await scope.toolset.get_instructions(scope.context)
        assert collected == [sentinel]


@pytest.mark.parametrize("authority", ["operator", "user", "none"])
async def test_acp_bridge_keeps_skipped_mcp_startup_notice(authority, reviewer_context: AgentContext) -> None:
    from a13n_harness.mcp import MCPServer

    async def prepare(_ctx):
        async def factory():
            raise RuntimeError("private startup diagnostic")

        return factory

    server = MCPServer(id="missing", prepare=prepare, on_error="skip").with_authority(authority)
    bridge = AcpHostToolBridge([server])
    ctx = RunContext(deps=reviewer_context, model=TestModel(), usage=RunUsage())

    async with bridge.prepare(ctx) as scope:
        assert not await scope.tool_names()
        (notice,) = await scope.instructions()
        assert notice.startswith("MCP server missing is unavailable.")
        assert "private startup diagnostic" not in notice


async def test_acp_bridge_instructions_accept_lightweight_run_dependencies():
    from pydantic_ai.capabilities import AbstractCapability

    class Guidance(AbstractCapability[AgentContext]):
        def get_instructions(self):
            def render(ctx: RunContext[AgentContext]) -> str:
                assert ctx.tool_manager is not None
                return "Host capability guidance."

            return render

    deps = cast(AgentContext, SimpleNamespace(run_id="run-owner", thread_id="thread-owner"))
    ctx = RunContext(deps=deps, model=TestModel(), usage=RunUsage())
    async with AcpHostToolBridge([Guidance()]).prepare(ctx) as scope:
        assert await scope.instructions() == ("Host capability guidance.",)


async def test_acp_bridge_compacts_and_dispatches_original_name() -> None:
    from a13n_harness.tools import MAX_ACP_EXPORT_TOOL_NAME_LENGTH, compact_tool_name

    native = "lookup." + "x" * 60
    tools: FunctionToolset[AgentContext] = FunctionToolset()

    @tools.tool(name=native)
    def lookup(ctx: RunContext[AgentContext]) -> str:
        assert ctx.tool_name == native
        return "found"

    wire = compact_tool_name(native, max_length=MAX_ACP_EXPORT_TOOL_NAME_LENGTH)
    bridge = AcpHostToolBridge([], toolsets=[tools])
    deps = cast(AgentContext, SimpleNamespace(run_id="run-owner", thread_id="thread-owner"))
    ctx = RunContext(deps=deps, model=TestModel(), usage=RunUsage())
    async with bridge.prepare(ctx) as scope:
        assert len("mcp__harness-host__" + wire) == 64
        assert await scope.tool_names() == {wire}
        assert await scope._call({"name": wire}, None) == {
            "isError": False,
            "content": [{"type": "text", "text": "found"}],
        }


@pytest.mark.parametrize("during_run", [False, True], ids=["setup-catalog", "active-list"])
async def test_acp_bridge_distinguishes_withheld_tools_from_invalid_calls(during_run):
    tools: FunctionToolset[AgentContext] = FunctionToolset()

    @tools.tool_plain
    def lookup() -> str:
        pytest.fail("A withheld tool must not run")

    bridge = AcpHostToolBridge([])
    deps = cast(AgentContext, SimpleNamespace(run_id="run-owner", thread_id="thread-owner"))
    ctx = RunContext(deps=deps, model=TestModel(), usage=RunUsage())

    async def call(server_id, params):
        return await bridge._message(server_id, "tools/call", params, None)

    async with bridge._connection():
        server_id = bridge._acp_server().server_id
        async with bridge.prepare(ctx, toolsets=[tools]) as setup_scope:
            if during_run:
                bridge._bind(setup_scope, "first")
                try:
                    result = await bridge._message(server_id, "tools/list", {}, None)
                    assert isinstance(result, schema.McpResultResponse)
                    assert [tool["name"] for tool in result.result["tools"]] == ["lookup"]
                finally:
                    await bridge._unbind()
            else:
                await bridge._discover(setup_scope)

        idle = await call(server_id, {"name": "lookup"})
        assert isinstance(idle, schema.McpErrorResponse)
        assert (idle.error.code, idle.error.message, idle.error.data) == (
            -32600,
            "Host tool calls require an active Run.",
            {"code": "acp_run_inactive"},
        )
        async with bridge.prepare(ctx) as scope:
            bridge._bind(scope, "second")
            try:
                withheld = await call(server_id, {"name": "lookup"})
                assert isinstance(withheld, schema.McpResultResponse) and withheld.result["isError"] is True
                text = withheld.result["content"][0]["text"]
                assert "'lookup'" in text and "authority or mode" in text and "Do not retry" in text

                unknown = await call(server_id, {"name": "unknown"})
                assert isinstance(unknown, schema.McpErrorResponse)
                assert (unknown.error.code, unknown.error.message, unknown.error.data) == (
                    -32602,
                    "Unknown host tool 'unknown'.",
                    {"code": "acp_tool_unavailable"},
                )
                for params in ({"name": 1}, {"name": "lookup", "arguments": []}):
                    invalid = await call(server_id, params)
                    assert isinstance(invalid, schema.McpErrorResponse)
                    assert invalid.error.code == -32602 and "requires a string 'name'" in invalid.error.message
            finally:
                await bridge._unbind()

    async with bridge._connection(), bridge.prepare(ctx) as scope:
        server_id = bridge._acp_server().server_id
        bridge._bind(scope, "new-connection")
        try:
            stale = await call(server_id, {"name": "lookup"})
            assert isinstance(stale, schema.McpErrorResponse) and stale.error.data == {"code": "acp_tool_unavailable"}
        finally:
            await bridge._unbind()


async def test_acp_callback_errors_preserve_codes_with_descriptive_messages(tmp_path):
    client = AcpEnvironmentClient()
    client.session_id = "fixture-session"
    with pytest.raises(RequestError, match="active Run") as inactive:
        await client.read_text_file("fixture-session", str(tmp_path / "text"))
    assert (inactive.value.code, inactive.value.data) == (-32600, {"code": "acp_run_inactive"})

    client.binding = AcpRunBinding()
    with pytest.raises(RequestError, match="file or terminal access is unavailable") as unavailable:
        await client.read_text_file("fixture-session", str(tmp_path / "text"))
    assert (unavailable.value.code, unavailable.value.data) == (-32600, {"code": "acp_environment_unavailable"})

    with pytest.raises(RequestError, match="bound ACP session ID") as session:
        await client.mcp_message("host-tools", "one", "tools/call", session_id="wrong-session")
    assert (session.value.code, session.value.data) == (-32602, {"code": "acp_mcp_session_invalid"})

    callbacks = create_environment_runtime(mounts={"workspace": source(tmp_path)}, default_mount="workspace")
    path = tmp_path / "text"
    path.write_bytes(b"x" * (4 * 1024 * 1024 + 1))
    async with bind(callbacks, "turn") as turn:
        client.binding = AcpRunBinding(environment=turn, resolve_local_path=local_path)
        with pytest.raises(RequestError, match="4 MiB read limit") as oversized:
            await client.read_text_file("fixture-session", str(path))
    assert (oversized.value.code, oversized.value.data) == (-32602, {"code": "acp_file_too_large"})


def test_acp_wrapped_host_tool_requires_an_explicit_host_envelope():
    name = "call_mcp_tool"
    raw = {"ServerName": "harness-host", "ToolName": "mcp__harness-host__run_code"}
    args = {"code": "await load()"}
    assert acp_wrapped_host_tool(name, {**raw, "Arguments": args}) == ("run_code", args)
    assert acp_wrapped_host_tool(name, raw) == ("run_code", {})
    assert acp_wrapped_host_tool(name, {**raw, "Arguments": None}) == ("run_code", None)
    assert acp_wrapped_host_tool(name, {**raw, "ServerName": "other"}) is None
    assert acp_wrapped_host_tool(name, {"ServerName": "harness-host"}) is None
    assert acp_wrapped_host_tool(name, {**raw, "ToolName": ""}) is None
    assert acp_wrapped_host_tool("other", raw) is None
    assert acp_wrapped_host_tool(name, None) is None


@pytest.mark.parametrize("http", [True, False], ids=["http", "stdio"])
async def test_acp_codeact_browser_mcp_restores_values_and_anchors_diagnostics(tmp_path, http):
    import json
    from base64 import b64encode
    from hashlib import sha256
    from io import BytesIO
    from unittest.mock import AsyncMock

    from a13n_harness import HarnessBuilder, HarnessEvent, HarnessExtensionEvent, HarnessState, RunBindings
    from a13n_harness.capabilities import BrowserUseCapability, CodeActCapability
    from a13n_harness.capabilities.browser import BrowserBackend, BrowserObservation, BrowserScreenshot
    from PIL import Image
    from pydantic_ai.agent.spec import AgentSpec
    from pydantic_ai.models.function import FunctionModel

    with BytesIO() as buffer, Image.new("RGB", (16, 16), "blue") as image:
        image.save(buffer, "JPEG")
        jpeg = buffer.getvalue()
    backend = AsyncMock(spec=BrowserBackend)
    backend.navigate.return_value = '{"dispatch": "dispatched"}'
    backend.observe.return_value = BrowserObservation("Browser page", "revision", ())
    backend.screenshot.return_value = BrowserScreenshot(jpeg, "token", 16, 16)
    bridge = AcpHostToolBridge([BrowserUseCapability(backend), CodeActCapability(allow_owned_handoff=False)])

    async def model(*_):
        yield "done"

    executable = HarnessBuilder().build(AgentSpec(), output_type=str, model=FunctionModel(stream_function=model))
    state = HarnessState.new()

    transport = local(tmp_path, "ui", *(("use-http",) if http else ()))
    async with asyncio.timeout(15), AcpSessionRuntime.open(transport, host_tools=bridge) as acp:
        for call_id, wrapper, code in [
            (
                "claude-1",
                None,
                'await browser_navigate(url="https://example.test")\n'
                'await browser_observe()\nawait store(key="reference", value={"ok": True})\nawait browser_screenshot()',
            ),
            ("claude-2", None, 'state = await load(key="reference")\nawait forget(key="reference")\nstate'),
            ("x" * 300, None, "await load()"),
            ("agy-1", "start", "await load()"),
            ("agy-2", "progress", "await load()"),
        ]:
            async with executable.stream(
                "native fixture", bindings=RunBindings.embedded(), previous_state=state
            ) as stream:
                ctx = RunContext(deps=stream.context, model=TestModel(), usage=RunUsage(), run_id=stream.context.run_id)
                async with bridge.prepare(ctx) as scope:
                    if acp.session_id is None:
                        await acp.open_session(setup(tmp_path), discovery=scope)
                    reply = []
                    prompt = "codeact-mcp:" + json.dumps(
                        {"name": "run_code", "arguments": {"code": code}, "call_id": call_id, "wrapper": wrapper}
                    )
                    await acp.prompt(
                        [schema.TextContentBlock(text=prompt)],
                        binding=AcpRunBinding(host_tools=scope, on_update=reply.append),
                    )
                diagnostics = [
                    payload
                    async for event in stream
                    if isinstance(event, HarnessEvent)
                    and isinstance(event.event, HarnessExtensionEvent)
                    and event.event.kind == "diagnostic"
                    and isinstance(payload := event.event.payload, dict)
                ]
                result = stream.result
                assert result is not None
                result_state = result.state
                assert result_state is not None
                state = HarnessState.model_validate_json(result_state.model_dump_json())
            mcp = json.loads(
                "".join(update.content.text for update in reply if isinstance(update, schema.AgentMessageChunk))
            )
            assert mcp["isError"] is False
            started = next(payload for payload in diagnostics if payload["type"] == "codeact_execution_started")
            if len(call_id) <= 256:
                assert started["outer_tool_call_id"] == call_id and "outer_tool_call_id_hashed" not in started
            else:
                assert started["outer_tool_call_id"] == sha256(call_id.encode()).hexdigest()
                assert started["outer_tool_call_id_hashed"] is True
            stored = state.agent_context_state.entries["a13n.codeact"].data
            assert isinstance(stored, dict)
            if call_id == "claude-1":
                assert {"type": "image", "data": b64encode(jpeg).decode(), "mimeType": "image/jpeg"} in mcp["content"]
                assert stored["values"] == {"reference": {"ok": True}}
            else:
                assert json.loads(mcp["content"][0]["text"]) == ({"ok": True} if call_id == "claude-2" else [])
                assert stored["values"] == {}

    backend.navigate.assert_awaited_once()
    backend.observe.assert_awaited_once()
    backend.screenshot.assert_awaited_once()


async def test_acp_codeact_catalog_and_state_deduplicate_independently(reviewer_context, tmp_path):
    from a13n_harness.capabilities import CodeActCapability
    from a13n_harness.model_context import ModelContextHistory
    from a13n_harness.tools.prefix import MAX_ACP_EXPORT_TOOL_NAME_LENGTH, compact_tool_name
    from a13n_harness.toolsets.codeact import CodeActPolicyToolset, CodeActToolPolicy

    native = "lookup." + "x" * 60
    sandbox = native.replace(".", "_")
    wire = compact_tool_name(native, max_length=MAX_ACP_EXPORT_TOOL_NAME_LENGTH)
    tools: FunctionToolset[AgentContext] = FunctionToolset()

    @tools.tool_plain(name=native)
    def lookup() -> str:
        return "found"

    bridge = AcpHostToolBridge(
        [CodeActCapability(allow_owned_handoff=False)],
        toolsets=[CodeActPolicyToolset(wrapped=tools, policy=CodeActToolPolicy(default=True))],
    )
    path = tmp_path / "batch.codeact.py"
    path.write_text(f'async def main(inputs):\n    return {{"output": await {sandbox}(), "input": inputs["input"]}}\n')
    runtime = create_environment_runtime(mounts={"workspace": source(tmp_path)}, default_mount="workspace")
    async with bind(runtime) as environment:
        context = replace(reviewer_context, environment=environment)
        ctx = RunContext(deps=context, model=TestModel(), usage=RunUsage())
        async with bridge.prepare(ctx) as scope:
            blocks = {block.source_id: block for block in await scope.prompt_context_blocks()}
            catalog, keys = blocks["codeact.catalog"], blocks["codeact.stored_keys"]
            assert f"`{sandbox}` (MCP tool `{wire}`)" in catalog.content
            assert "Default mount: `workspace`" in catalog.content
            assert await scope._call(
                {"name": "run_program", "arguments": {"path": "batch.codeact.py", "inputs": {"input": 5}}}, None
            ) == {
                "content": [{"type": "text", "text": '{"output": "found", "input": 5}'}],
                "isError": False,
            }

            def history(*blocks):
                return ModelContextHistory(tuple((block.source_id, block.key, block.content_hash) for block in blocks))

            async def sources(prior):
                return {block.source_id for block in await scope.prompt_context_blocks(history=prior)}

            assert "codeact.catalog" in await sources(history(keys))
            assert "codeact.stored_keys" in await sources(history(catalog))
            assert {"codeact.catalog", "codeact.stored_keys"}.isdisjoint(await sources(history(catalog, keys)))
            await scope._call({"name": "store", "arguments": {"key": "new", "value": 1}}, None)
            assert {"codeact.stored_keys"} == (await sources(history(catalog, keys))) & {
                "codeact.catalog",
                "codeact.stored_keys",
            }
        await context._close_run_cleanups()


async def test_acp_codeact_proxy_group_only_dispatches_through_controls(reviewer_context):
    from a13n_harness.capabilities import CodeActCapability
    from a13n_harness.capabilities.tool_search import ToolSearchCapability, ToolSearchGroup
    from a13n_harness.toolsets.codeact import CodeActPolicyToolset, CodeActToolPolicy

    tools: FunctionToolset[AgentContext] = FunctionToolset()

    @tools.tool_plain
    def lookup_private() -> str:
        return "found via proxy"

    bridge = AcpHostToolBridge(
        [
            CodeActCapability(allow_owned_handoff=False),
            ToolSearchCapability(
                groups={
                    "connector": ToolSearchGroup(
                        source=CodeActPolicyToolset(wrapped=tools, policy=CodeActToolPolicy(default=True)),
                        description="Connector operations",
                    )
                }
            ),
        ]
    )
    ctx = RunContext(deps=reviewer_context, model=TestModel(), usage=RunUsage())
    async with bridge.prepare(ctx) as scope:
        names = await scope.tool_names()
        assert {"call_tool", "run_code"} <= names
        assert "lookup_private" not in names
        with pytest.raises(RequestError, match="Unknown host tool"):
            await scope._call({"name": "lookup_private"}, None)
        catalog = next(block for block in await scope.prompt_context_blocks() if block.source_id == "codeact.catalog")
        assert "`call_tool`" in catalog.content and "`lookup_private`" not in catalog.content
        result = await scope._call(
            {
                "name": "run_code",
                "arguments": {"code": 'await call_tool(group="connector", tool="lookup_private", arguments={})'},
            },
            "proxy-call",
        )
        assert result == {"isError": False, "content": [{"type": "text", "text": "found via proxy"}]}
    await reviewer_context._close_run_cleanups()


async def test_acp_codeact_concurrent_mcp_calls_are_isolated_and_cancel_drains(reviewer_context):
    from a13n_harness.capabilities import CodeActCapability, ToolExecutionCapability
    from a13n_harness.tool_execution import ToolExecutionRuntime
    from a13n_harness.toolsets.codeact import CodeActPolicyToolset, CodeActToolPolicy

    entered = asyncio.Event()
    drained = asyncio.Event()
    tools: FunctionToolset[AgentContext] = FunctionToolset()

    @tools.tool_plain
    async def wait_for_cancel() -> None:
        entered.set()
        try:
            await sleep_forever()
        finally:
            drained.set()

    bridge = AcpHostToolBridge(
        [CodeActCapability(), ToolExecutionCapability()],
        toolsets=[CodeActPolicyToolset(wrapped=tools, policy=CodeActToolPolicy(default=True))],
    )
    runtime = ToolExecutionRuntime()
    context = replace(reviewer_context, tool_execution=runtime)
    ctx = RunContext(deps=context, model=TestModel(), usage=RunUsage())
    async with asyncio.timeout(10), bridge.prepare(ctx) as scope:
        assert context._tool_executions.enabled
        bridge._bind(scope, "prompt")
        first = asyncio.create_task(
            bridge._dispatch(
                "tools/call", {"name": "run_code", "arguments": {"code": "await wait_for_cancel()"}}, "first"
            )
        )
        try:
            await entered.wait()
            result, names = await asyncio.gather(
                bridge._dispatch(
                    "tools/call", {"name": "run_code", "arguments": {"code": "1", "restart": True}}, "second"
                ),
                bridge._dispatch("tools/list", {}),
            )
            assert '"status": "busy"' in result["content"][0]["text"] and not result["isError"]
            assert "run_code" in {tool["name"] for tool in names["tools"]}
            assert scope.context.tool_manager is None
        finally:
            await bridge._unbind()
            with pytest.raises(RequestError):
                await first
        assert drained.is_set()
        assert not bridge._calls and not runtime.active
    await context._close_run_cleanups()
    await runtime.close()
