"""ACP session and client interoperability contract tests."""

from __future__ import annotations

import asyncio
import json
import sys
from unittest.mock import AsyncMock, Mock

import pytest

from .acp_execution_support import _ui_peer_config
from .acp_test_support import PROFILE, _in_process_agent
from .test_interactive import _seed

pytestmark = pytest.mark.usefixtures("migrated_databases")


def test_acp_setup_uses_the_setup_entrypoint(tmp_path, monkeypatch) -> None:
    from a13n_harness_ui import cli, terminal
    from click.testing import CliRunner

    start = Mock()
    monkeypatch.setattr(terminal, "start", start)
    config = tmp_path / "config.yaml"
    data_root = tmp_path / "data"
    args = ["--config", str(config), "--data-root", str(data_root), "--no-update-check"]
    runner = CliRunner()
    for command in (["setup"], ["acp", "--setup"]):
        result = runner.invoke(cli.cli, [*args, *command])
        assert result.exit_code == 0, result.output
        start.assert_called_once_with(
            cli.CliRequest(command="setup", config_path=config, data_root=data_root, no_update_check=True)
        )
        start.reset_mock()
    result = runner.invoke(cli.cli, ["acp", "--setup", "--unattended"])
    assert result.exit_code == 2
    assert "--setup cannot be combined with --unattended" in result.stderr
    start.assert_not_called()


@pytest.mark.parametrize("acp_options", [[], ["--setup"]])
def test_acp_rejects_thread_selection(acp_options, monkeypatch) -> None:
    from a13n_harness_ui import cli
    from click.testing import CliRunner

    execute = Mock()
    monkeypatch.setattr(cli, "_execute", execute)
    result = CliRunner().invoke(cli.cli, ["--resume", "thread-test", "acp", *acp_options])
    assert result.exit_code == 2
    assert "ACP selects Threads over the protocol" in result.stderr
    execute.assert_not_called()


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("capabilities", "unattended", "offered"),
    [
        ({"auth": {"terminal": True}}, False, True),
        ({"_meta": {"terminal-auth": True}}, False, False),
        ({"terminal": True}, False, False),
        ({"auth": {"terminal": False}, "_meta": {"terminal-auth": False}}, False, False),
        ({"auth": {"terminal": True}, "_meta": {"terminal-auth": True}}, True, False),
    ],
)
async def test_initialize_terminal_auth(capabilities, unattended, offered):
    from typing import cast

    from a13n_harness_ui.acp_server import AcpAgent
    from a13n_harness_ui.app import HarnessUiApp
    from acp.schema import ClientCapabilities, TerminalAuthMethod

    agent = AcpAgent(cast(HarnessUiApp, None), unattended=unattended)
    response = await agent.initialize(1, ClientCapabilities.model_validate(capabilities))
    profile = response.field_meta[PROFILE]
    assert profile["version"] == 2 and profile["unattended"] is unattended
    assert set(profile["features"]) >= {"inspect", "events", "slash_commands"}
    if offered:
        assert response.auth_methods is not None
        (method,) = response.auth_methods
        assert isinstance(method, TerminalAuthMethod)
        assert (method.id, method.type, method.args) == ("setup", "terminal", ["--setup"])
    else:
        assert response.auth_methods is None


@pytest.mark.anyio
async def test_terminal_auth_reloads_setup_before_creating_a_thread(tmp_path, monkeypatch):
    from a13n_harness_ui.acp_server import AcpAgent
    from a13n_harness_ui.app import HarnessUiApp, open_harness_ui_app
    from a13n_harness_ui.settings_loader import load_harness_ui_settings
    from acp import RequestError
    from acp.schema import TextContentBlock

    path = await _seed(tmp_path, monkeypatch)
    agent_path = path.parent / "agents/codex.yaml"
    configured = agent_path.read_text(encoding="utf-8")
    unconfigured = configured.replace("model: model-codex\n", "")
    assert configured != unconfigured
    agent_path.write_text(unconfigured, encoding="utf-8")
    monkeypatch.setattr(HarnessUiApp, "_observe_configuration", AsyncMock())
    source = await load_harness_ui_settings(path, data_root=tmp_path / "data")
    async with open_harness_ui_app(source.settings, configuration_path=source.path) as app:
        reload = AsyncMock(wraps=app.reload_configuration)
        monkeypatch.setattr(app, "reload_configuration", reload)
        agent = AcpAgent(app)
        await agent.initialize(1, {"auth": {"terminal": True}})
        with pytest.raises(RequestError) as error:
            await agent.new_session(str(tmp_path))
        assert error.value.code == -32000
        assert (await app.list_threads()).total == 0
        reload.assert_awaited_once()

        agent_path.write_text(configured, encoding="utf-8")
        reload.reset_mock()
        session = await agent.new_session(str(tmp_path))
        reload.assert_awaited_once()
        assert (await app.list_threads()).total == 1
        assert any(
            option.id == "model" and option.current_value == "default" for option in session.config_options or []
        )

        agent_path.write_text(unconfigured, encoding="utf-8")
        await app.reload_configuration()
        prompt = [TextContentBlock(type="text", text="hello")]
        with pytest.raises(RequestError) as error:
            await agent.prompt(session.session_id, prompt)
        assert error.value.code == -32000
        assert error.value.data["code"] == "agent_model_required"

        legacy = AcpAgent(app)
        await legacy.initialize(1, {"_meta": {"terminal-auth": True}})
        reload.reset_mock()
        session = await legacy.new_session(str(tmp_path))
        reload.assert_not_awaited()
        with pytest.raises(RequestError) as error:
            await legacy.prompt(session.session_id, prompt)
        assert error.value.code == -32600
        assert error.value.data["code"] == "agent_model_required"


@pytest.mark.anyio
async def test_inbound_acp_external_session_options_is_non_spawning(tmp_path):
    from a13n_harness_ui.acp_server import AcpAgent
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.settings_loader import load_harness_ui_settings

    path = tmp_path / "a13n-harness-ui.yaml"
    path.write_text('schema_version: "1"\ndefaults:\n  agent: acp-test\n', encoding="utf-8")
    resources = tmp_path / "acp_agents"
    resources.mkdir()
    marker = tmp_path / "spawned"
    (resources / "test.yaml").write_text(
        json.dumps(
            {
                "schema_version": "1",
                "kind": "acp_agent",
                "id": "acp-test",
                "name": "Test",
                "command": sys.executable,
                "args": ["-c", f"from pathlib import Path; Path({str(marker)!r}).touch()"],
            }
        ),
        encoding="utf-8",
    )
    source = await load_harness_ui_settings(path, data_root=tmp_path / "data")
    async with open_harness_ui_app(source.settings, configuration_path=source.path) as app:
        agent = AcpAgent(app)
        await agent.initialize(1)
        options = await agent.session_options(str(tmp_path))
        assert options.field_meta[PROFILE]["peerOptionsKnown"] is False
        assert {opt.id: opt.current_value for opt in options.config_options} == {
            "agent": "acp-test",
            "environment": "environment-native",
        }
        assert not marker.exists()
        assert (await app.list_threads()).total == 0


@pytest.mark.anyio
async def test_inbound_btw_uses_disposable_external_session_without_fork(tmp_path, monkeypatch):
    journal = tmp_path / "peer.jsonl"
    # The peer advertises close, but not fork. Keep the inbound wire dispatch and the actual outbound peer.
    path = _ui_peer_config(tmp_path, "unique-session", "close-session", f"steer-journal={journal}")
    async with _in_process_agent(path, tmp_path, monkeypatch) as rpc:
        await rpc.send("session/new", id=2, cwd=str(tmp_path), mcpServers=[])
        reply, _ = await rpc.response(2)
        session = reply["result"]["sessionId"]

        for request_id, prompt, expected in (
            (3, "parent question", "done:parent question"),
            (4, "/btw side question", "done:side question"),
            (5, "parent follow-up", "done:parent follow-up"),
        ):
            await rpc.send(
                "session/prompt", id=request_id, sessionId=session, prompt=[{"type": "text", "text": prompt}]
            )
            reply, frames = await rpc.response(request_id)
            assert reply["result"]["stopReason"] == "end_turn", reply
            answer = "".join(
                update["content"]["text"]
                for frame in frames
                if (update := frame.get("params", {}).get("update", {})).get("sessionUpdate") == "agent_message_chunk"
            )
            assert answer == expected

        await rpc.send("session/load", id=6, cwd=str(tmp_path), sessionId=session, mcpServers=[])
        reply, frames = await rpc.response(6)
        assert "result" in reply, reply
        history = [
            update["content"]["text"]
            for frame in frames
            if (update := frame.get("params", {}).get("update", {})).get("sessionUpdate") == "user_message_chunk"
        ]
        assert history == ["parent question", "parent follow-up"]

        calls = [json.loads(line) for line in journal.read_text(encoding="utf-8").splitlines()]
        prompts = [call for call in calls if call["kind"] == "session/prompt"]
        parent, side, follow_up = (call["sessionId"] for call in prompts)
        assert parent == follow_up and side != parent
        assert any("User: parent question" in block.get("text", "") for block in prompts[1]["prompt"])
        assert sum(call["kind"] == "session/new" for call in calls) == 2
        assert all(call["kind"] != "session/fork" for call in calls)
        assert [call["sessionId"] for call in calls if call["kind"] == "session/close"] == [side]


@pytest.mark.xdist_group("harness-ui-posix-zygote")
@pytest.mark.anyio
async def test_acp_stdio_wire(tmp_path, migrated_database_template, posix_zygote):

    # Exercise the platform's actual inherited pipes and both Python and native
    # descriptor diagnostics while the protocol retains binary stdout.
    data_root = tmp_path / "data"
    data_root.mkdir(parents=True, exist_ok=True)
    (data_root / "metadata.sqlite3").write_bytes(migrated_database_template)
    entrypoint = """
import os
import subprocess
import sys
os.fsync = lambda fd: None
from a13n_harness_ui.storage import database as _db_mod
class _NoopMigrator:
    def __init__(self, path, *, busy_timeout_seconds=5.0): pass
    def upgrade(self): pass
    def verify_current(self): pass
_db_mod.DatabaseMigrator = _NoopMigrator
_db_mod._run_protected = lambda path, op: None
from a13n_harness_ui.acp_server import AcpAgent
from a13n_harness_ui.cli import main

original_initialize = AcpAgent.initialize

async def initialize(self, *args, **kwargs):
    print('Python diagnostic', flush=True)
    os.write(sys.stdout.fileno(), b'Native diagnostic\\n')
    child = 'print("Child diagnostic")'
    if sys.platform == 'win32':
        child = 'import sys; assert sys.stdin.read() == ""; ' + child
    subprocess.run([sys.executable, '-S', '-c', child], stderr=sys.stderr, check=True, timeout=15)
    return await original_initialize(self, *args, **kwargs)

AcpAgent.initialize = initialize
main()
"""
    config = tmp_path / "config" / "a13n-harness-ui.yaml"
    cli_args = ["--config", str(config), "--data-root", str(data_root), "acp"]
    if posix_zygote is not None:
        process = await posix_zygote.open_async(entrypoint, argv=["-c", *cli_args])
    else:
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-c",
            entrypoint,
            *cli_args,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    assert process.stdin is not None and process.stdout is not None

    async def request(method, id, **params):
        process.stdin.write(
            json.dumps({"jsonrpc": "2.0", "id": id, "method": method, "params": params}).encode() + b"\n"
        )
        await process.stdin.drain()
        line = await asyncio.wait_for(process.stdout.readline(), 45)
        assert line.endswith(b"\n") and not line.endswith(b"\r\n"), line
        reply = json.loads(line)
        assert reply["id"] == id
        return reply

    try:
        reply = await request("initialize", 1, protocolVersion=1, clientCapabilities={"auth": {"terminal": True}})
        (method,) = reply["result"]["authMethods"]
        assert (method["type"], method["id"], method["args"]) == ("terminal", "setup", ["--setup"])
        assert "terminal-auth" not in reply["result"]["_meta"]
        reply = await request("session/new", 2, cwd=str(tmp_path), mcpServers=[])
        assert reply["error"]["code"] == -32000, reply
        process.stdin.close()
        stdout, stderr = await asyncio.wait_for(process.communicate(), 10)
        assert process.returncode == 0, stderr
        assert not stdout
        assert all(marker in stderr for marker in (b"Python diagnostic", b"Native diagnostic", b"Child diagnostic"))
    finally:
        if process.returncode is None:
            process.kill()
            await process.communicate()


@pytest.mark.anyio
async def test_acp_rejects_nonordinary_resume_and_dangling_model(tmp_path):
    from types import SimpleNamespace
    from typing import cast

    from a13n_harness_ui.acp_options import ModelOptions
    from a13n_harness_ui.acp_server import AcpAgent
    from a13n_harness_ui.app import HarnessUiApp
    from a13n_harness_ui.surfaces import RunModelOverrides
    from acp import RequestError

    thread = SimpleNamespace(
        role="coordinator",
        coordinator_thread_id=None,
        parent_thread_id=None,
        archived=False,
        memory_scope=None,
        configuration=SimpleNamespace(agent_source=SimpleNamespace(kind="agent")),
    )

    class App:
        async def get_thread(self, thread_id):
            return SimpleNamespace(thread=thread)

        async def current_configuration(self):
            return SimpleNamespace(models={"available": SimpleNamespace(name="Available")})

    agent = AcpAgent(cast(HarnessUiApp, App()))
    await agent.initialize(1)
    with pytest.raises(RequestError) as error:
        await agent.resume_session("session", str(tmp_path))
    assert error.value.code == -32602
    thread.role = "ordinary"
    thread.configuration.agent_source.kind = "live"
    with pytest.raises(RequestError) as error:
        await agent.resume_session("session", str(tmp_path))
    assert error.value.code == -32602
    (model_option,) = ModelOptions(await agent.app.current_configuration(), "removed").render(
        RunModelOverrides(model_id="also-removed")
    )
    assert model_option.current_value == "default"
    assert model_option.current_value in {option.value for option in model_option.options}


@pytest.mark.anyio
async def test_unknown_usage_window_reports_in_extension_notification(tmp_path, monkeypatch):
    path = await _seed(tmp_path, monkeypatch)
    from a13n_harness_ui.app import HarnessUiApp

    original_usage = HarnessUiApp.context_usage

    async def context_usage(self, thread_id):
        context = await original_usage(self, thread_id)
        return context.model_copy(update={"context_window": None})

    monkeypatch.setattr(HarnessUiApp, "context_usage", context_usage)
    async with _in_process_agent(path, tmp_path, monkeypatch, initialize=False) as rpc:
        await rpc.send("initialize", id=1, protocolVersion=1, clientCapabilities={"_meta": {PROFILE: {"events": True}}})
        assert "result" in (await rpc.response(1))[0]
        await rpc.send("session/new", id=2, cwd=str(tmp_path), mcpServers=[])
        reply, _ = await rpc.response(2)
        session_id = reply["result"]["sessionId"]
        await rpc.send("session/prompt", id=3, sessionId=session_id, prompt=[{"type": "text", "text": "hello"}])
        reply, frames = await rpc.response(3)
        assert reply["result"]["stopReason"] == "end_turn", reply
        updates = [
            frame["params"]["update"]["sessionUpdate"] for frame in frames if frame.get("method") == "session/update"
        ]
        assert "notice" not in updates and "usage_update" not in updates
        reports = [frame["params"] for frame in frames if frame.get("method") == "_a13n/usage_report"]
        assert reports
        for report in reports:
            assert report["version"] == 2 and report["sessionId"] == session_id and report["usageReport"]["records"]


@pytest.mark.anyio
async def test_new_prompt_acceptance_stream_and_resume(tmp_path, monkeypatch):
    path = await _seed(tmp_path, monkeypatch)
    other = tmp_path / "other"
    other.mkdir()
    model_path = path.parent / "models" / "codex.yaml"
    model_source = model_path.read_text(encoding="utf-8")
    (model_path.parent / "second.yaml").write_text(
        model_source.replace("model-codex", "model-second").replace("gpt-5.6-sol", "gpt-5.6-luna"), encoding="utf-8"
    )
    async with _in_process_agent(path, tmp_path, monkeypatch, initialize=False) as rpc:
        await rpc.send(
            "initialize",
            id=1,
            protocolVersion=1,
            clientCapabilities={"_meta": {PROFILE: {"version": 2, "events": True}}},
        )
        assert "result" in (await rpc.response(1))[0]
        await rpc.send("session/new", id=2, cwd=str(tmp_path), mcpServers=[])
        reply, _ = await rpc.response(2)
        session_id = reply["result"]["sessionId"]
        await rpc.send(
            "session/prompt",
            id=3,
            sessionId=session_id,
            prompt=[{"type": "text", "text": "hello"}],
            _meta={PROFILE: {"inputIds": ["abc"]}},
        )
        reply, frames = await rpc.response(3)
        assert reply.get("result", {}).get("stopReason") == "end_turn", reply
        final = reply["result"]["_meta"][PROFILE]
        assert final["finalOutput"] == "final answer"
        assert final["finalOutputOmitted"] is False
        assert len(final["finalMessage"]["continuationId"]) == 64
        assert final["finalMessage"]["position"] > 0
        assert any(
            frame["method"] == "_a13n/input_accepted" and frame["params"]["inputId"] == "abc" for frame in frames
        )
        assert any(
            frame["method"] == "session/update"
            and frame["params"]["update"].get("sessionUpdate") == "agent_message_chunk"
            for frame in frames
        )
        assert any(
            "usageReport" in f.get("params", {}).get("update", {}).get("_meta", {}).get(PROFILE, {}) for f in frames
        )
        await rpc.send("_a13n/steer", id=4, sessionId=session_id, turnId="first", inputId="late", text="too late")
        reply, _ = await rpc.response(4)
        assert reply["result"]["delivery"] == "not_delivered"
        await rpc.send("_a13n/inspect", id=5, sessionId=session_id, sections=["inventory"])
        reply, _ = await rpc.response(5)
        assert reply["result"]["inventory"]["defaultModel"] == "model-codex"
        assert {model["id"] for model in reply["result"]["inventory"]["models"]} == {"model-codex", "model-second"}
        for id, option, value in [(6, "model", "model-second"), (7, "thought_level", "low")]:
            await rpc.send("session/set_config_option", id=id, sessionId=session_id, configId=option, value=value)
            reply, _ = await rpc.response(id)
            assert any(o["id"] == option and o["currentValue"] == value for o in reply["result"]["configOptions"])
        await rpc.send("session/prompt", id=8, sessionId=session_id, prompt=[{"type": "text", "text": "model check"}])
        reply, _ = await rpc.response(8)
        assert reply["result"]["_meta"][PROFILE]["finalOutput"] == "gpt-5.6-luna low"
    async with _in_process_agent(path, tmp_path, monkeypatch) as rpc:
        await rpc.send("session/resume", id=2, sessionId=session_id, cwd=str(other), mcpServers=[])
        reply, _ = await rpc.response(2)
        assert "error" in reply
        await rpc.send("session/resume", id=3, sessionId=session_id, cwd=str(tmp_path), mcpServers=[])
        reply, frames = await rpc.response(3)
        assert "result" in reply and not frames
        assert {
            option["id"]: option["currentValue"]
            for option in reply["result"]["configOptions"]
            if option["id"] in {"model", "thought_level"}
        } == {
            "model": "model-second",
            "thought_level": "low",
        }
        await rpc.send("session/prompt", id=4, sessionId=session_id, prompt=[{"type": "text", "text": "model check"}])
        reply, _ = await rpc.response(4)
        assert reply["result"]["_meta"][PROFILE]["finalOutput"] == "gpt-5.6-luna low"
        assert reply["result"]["_meta"][PROFILE]["finalMessage"]["position"] > final["finalMessage"]["position"]
    assert model_source == model_path.read_text(encoding="utf-8")


@pytest.mark.anyio
async def test_list_sessions_by_cwd_without_admitting_them(tmp_path, monkeypatch):
    path = await _seed(tmp_path, monkeypatch)
    cwd = str(tmp_path.resolve())
    other = tmp_path / "other"
    other.mkdir()
    async with _in_process_agent(path, tmp_path, monkeypatch) as rpc:
        await rpc.send("session/new", id=2, cwd=cwd, mcpServers=[])
        session_id = (await rpc.response(2))[0]["result"]["sessionId"]

    async with _in_process_agent(path, tmp_path, monkeypatch, initialize=False) as rpc:
        await rpc.send("initialize", id=1, protocolVersion=1)
        capabilities = (await rpc.response(1))[0]["result"]["agentCapabilities"]
        assert capabilities["loadSession"] is True
        assert {"list", "resume"} <= capabilities["sessionCapabilities"].keys()
        await rpc.send("session/list", id=2, cwd=str(other))
        assert (await rpc.response(2))[0]["result"]["sessions"] == []
        await rpc.send("session/list", id=3, cwd=cwd)
        (session,) = (await rpc.response(3))[0]["result"]["sessions"]
        assert (session["sessionId"], session["cwd"]) == (session_id, cwd)
        await rpc.send("session/prompt", id=4, sessionId=session_id, prompt=[{"type": "text", "text": "hello"}])
        assert (await rpc.response(4))[0]["error"]["code"] == -32002
        for id, method in [(5, "session/resume"), (6, "session/load")]:
            await rpc.send(method, id=id, sessionId="thread-missing", cwd=cwd, mcpServers=[])
            assert (await rpc.response(id))[0]["error"]["code"] == -32002


@pytest.mark.anyio
async def test_harness_acp_client_interoperates_with_ui_agent(tmp_path, monkeypatch):
    from a13n_harness.acp import AcpRunBinding, AcpSessionRuntime, AcpSessionSetup
    from a13n_harness.acp.transport import StreamChannel
    from acp.schema import AgentMessageChunk, TextContentBlock

    path = await _seed(tmp_path, monkeypatch)
    setup = AcpSessionSetup(str(tmp_path))
    async with asyncio.timeout(45), _in_process_agent(path, tmp_path, monkeypatch, initialize=False) as rpc:
        assert rpc.writer is not None
        async with AcpSessionRuntime.open(StreamChannel(rpc.reader, rpc.writer)) as runtime:
            assert await runtime.open_session(setup)
            updates = []
            response = await runtime.prompt(
                [TextContentBlock(text="model check")], binding=AcpRunBinding(on_update=updates.append)
            )
            assert response.stop_reason == "end_turn"
            assert "gpt-5.6-sol high" in "".join(
                update.content.text
                for update in updates
                if isinstance(update, AgentMessageChunk) and isinstance(update.content, TextContentBlock)
            )
