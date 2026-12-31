"""Exercise outbound ACP MCP registration, lifecycle, and Host tool policy."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any

import pytest
from a13n_harness import HarnessBuilder
from a13n_harness.acp import (
    AcpError,
    AcpSessionSetup,
)
from a13n_harness.context import AgentContext
from a13n_harness_ui.acp_execution import AcpTurn
from a13n_harness_ui.acp_sessions import (
    AcpOptionChange,
    AcpSessions,
    AcpSessionState,
)
from a13n_harness_ui.configuration.models import AcpAgentResource
from a13n_harness_ui.errors import HarnessUiError
from a13n_harness_ui.mcp_runtime.inputs import Inputs, McpInputResponse
from acp import schema
from pydantic_ai.agent.spec import AgentSpec
from pydantic_ai.toolsets import FunctionToolset

from .acp_execution_support import _PEER, _latest_reply_text, _resource, _ui_peer_config

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("migrated_databases")]


def _acp_mcp_config(tmp_path: Path, *, startup: str | None = None) -> Path:
    config = _ui_peer_config(tmp_path)
    agent = tmp_path / "acp_agents/fixture.yaml"
    resource = AcpAgentResource.model_validate_json(agent.read_text(encoding="utf-8"))
    args = (str(Path(__file__).parent / "fixtures/acp_mcp_peer.py"),)
    agent.write_text(resource.model_copy(update={"args": args}).model_dump_json(exclude_none=True), encoding="utf-8")
    if startup is not None:
        fixture = Path(__file__).parent / "mcp_apps_server.py"
        mcp = tmp_path / "mcp"
        mcp.mkdir()
        (mcp / "counter.json").write_text(
            json.dumps(
                {
                    "schema_version": "1",
                    "kind": "mcp_server",
                    "id": "mcp-counter",
                    "name": "Counter",
                    "tool_prefix": "upstream",
                    "on_error": "skip",
                    "transport": {
                        "command": sys.executable,
                        "arguments": [
                            "-c",
                            startup + f"\nimport runpy; runpy.run_path({str(fixture)!r}, run_name='__main__')",
                        ],
                    },
                }
            ),
            encoding="utf-8",
        )
    return config


async def _acp_mcp_turn(app, thread_id: str, prompt: str) -> dict:
    receipt = await app.submit_thread(thread_id=thread_id, prompt=prompt)
    settled = await app.wait_root_operation(receipt.receipt_id, timeout_seconds=20)
    assert settled.status == "completed", settled
    return json.loads(await _latest_reply_text(app, thread_id))


def _acp_counter_result(reply: dict) -> dict:
    result = reply["tool_result"]
    assert not result["isError"], result
    (block,) = result["content"]
    return json.loads(block["text"])


async def test_acp_configured_stdio_mcp_startup_has_its_own_budget(tmp_path, monkeypatch):
    from a13n_harness_ui import acp_sessions
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.thread_service import RootThreadDefaults

    from .test_app import _settings

    monkeypatch.setattr(acp_sessions, "_CATALOG_ATTEMPT_SECONDS", 1.0)
    config = _acp_mcp_config(tmp_path, startup="from time import sleep; sleep(1.25)")
    config.write_text(
        config.read_text(encoding="utf-8")
        + "webui: {mcp_apps: {enabled: true, servers: [mcp-counter]}}\n"
        + "mcp: {host_owned_servers: [mcp-counter]}\n",
        encoding="utf-8",
    )
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=config, host_mode="webui") as app:
        thread = await app.create_thread(defaults=RootThreadDefaults(mcp_server_ids=("mcp-counter",)))
        reply = await _acp_mcp_turn(app, thread.thread_id, "upstream_counter")
        assert reply["setup"] == "session/new"
        assert "upstream_counter" in reply["tools"] and "counter" not in reply["tools"]
        counter = _acp_counter_result(reply)
        assert counter["count"] == 1
        assert "io.modelcontextprotocol/ui" not in counter["capabilities"].get("extensions", {})
        with pytest.raises(HarnessUiError, match="unavailable in outbound ACP"):
            await app._mcp_app_owners.resolve(thread.thread_id)

        # A configuration reload preserves the explicitly selected generic binding,
        # even when the same server still supplies Apps to native Threads.
        server_file = tmp_path / "mcp/counter.json"
        server_file.write_text(
            server_file.read_text(encoding="utf-8").replace('"name": "Counter"', '"name": "Renamed Counter"'),
            encoding="utf-8",
        )
        await app.reload_configuration()
        after = _acp_counter_result(await _acp_mcp_turn(app, thread.thread_id, "upstream_counter"))
        assert after["pid"] == counter["pid"] and after["count"] == 2


async def test_acp_stalled_run_local_mcp_tool_listing_retires_the_peer(tmp_path, monkeypatch):
    from a13n_harness.acp.transport import StreamChannel
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.mcp_runtime import connections
    from a13n_harness_ui.thread_service import RootThreadDefaults

    from .test_app import _settings

    config = _acp_mcp_config(tmp_path)
    config.write_text(
        config.read_text(encoding="utf-8") + "mcp: {protocol_overrides: {mcp-stalled: legacy}}\n", encoding="utf-8"
    )
    stalled_server = tmp_path / "stalled_mcp.py"
    list_requested = tmp_path / "list-requested"
    stalled_server.write_text(
        """\
import json
import sys
from pathlib import Path

for line in sys.stdin:
    frame = json.loads(line)
    if frame["method"] == "initialize":
        print(json.dumps({"jsonrpc": "2.0", "id": frame["id"], "result": {
            "protocolVersion": frame["params"]["protocolVersion"],
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "stalled-server", "version": "1"},
        }}), flush=True)
    elif frame["method"] == "tools/list":
        Path(sys.argv[1]).touch()
        # Keep the connection open without answering tools/list.
""",
        encoding="utf-8",
    )
    mcp = tmp_path / "mcp"
    mcp.mkdir()
    (mcp / "stalled.json").write_text(
        json.dumps(
            {
                "schema_version": "1",
                "kind": "mcp_server",
                "id": "mcp-stalled",
                "name": "Stalled server",
                "expose_roots": False,
                "on_error": "raise",
                "transport": {"command": sys.executable, "arguments": [str(stalled_server), str(list_requested)]},
            }
        ),
        encoding="utf-8",
    )

    rpc_methods = []
    send = StreamChannel.send

    async def record_send(self, frame):
        rpc_methods.append(frame.get("method"))
        await send(self, frame)

    processes = []
    peer_script = Path(__file__).parent / "fixtures/acp_mcp_peer.py"
    scripts = {str(stalled_server), str(peer_script)}
    loop = asyncio.get_running_loop()
    subprocess_exec = loop.subprocess_exec

    async def record_subprocess(protocol_factory, program, *args, **kwargs):
        transport, protocol = await subprocess_exec(protocol_factory, program, *args, **kwargs)
        if args and args[0] in scripts:
            processes.append((args[0], transport))
        return transport, protocol

    monkeypatch.setattr(connections, "DEFAULT_REQUEST_TIMEOUT_SECONDS", 0.5)
    monkeypatch.setattr(StreamChannel, "send", record_send)
    monkeypatch.setattr(loop, "subprocess_exec", record_subprocess)
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=config, host_mode="local") as app:
        assert app._mcp_inputs is None
        thread = await app.create_thread(defaults=RootThreadDefaults(mcp_server_ids=("mcp-stalled",)))
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="Do not dispatch")
        settled = await app.wait_root_operation(receipt.receipt_id, timeout_seconds=8)
        assert list_requested.exists()
        assert settled.status == "failed", settled
        assert settled.failure is not None and settled.failure.code == "root_operation_failed"
        assert settled.failure.message.startswith(("Unexpected RequestTimeoutError.", "Unexpected MCPError.")), (
            settled.failure
        )
        assert "initialize" in rpc_methods and "session/prompt" not in rpc_methods
        assert await app._store.threads.acp_state(thread.thread_id) is None
        entry = app._acp_sessions._threads[thread.thread_id]
        assert entry.resident is None and not entry.lock.locked()
        assert {script for script, _ in processes} == scripts
        assert all(transport.get_returncode() is not None for _, transport in processes)


async def test_acp_reopens_to_advertise_a_recovered_configured_mcp_server(tmp_path):
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.thread_service import RootThreadDefaults

    from .test_app import _settings

    gate = tmp_path / "ready"
    config = _acp_mcp_config(
        tmp_path, startup=f"from pathlib import Path; assert Path({str(gate)!r}).exists(), 'not ready'"
    )
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=config) as app:
        thread = await app.create_thread(defaults=RootThreadDefaults(mcp_server_ids=("mcp-counter",)))
        before = await _acp_mcp_turn(app, thread.thread_id, "upstream_counter")
        assert before["setup"] == "session/new" and "upstream_counter" not in before["tools"]
        assert "tool_result" not in before

        gate.touch()
        after = await _acp_mcp_turn(app, thread.thread_id, "upstream_counter")
        assert after["setup"] == "session/resume" and after["session"] == before["session"]
        assert "upstream_counter" in after["tools"]
        assert after["peer_pid"] != before["peer_pid"]
        assert _acp_counter_result(after)["count"] == 1

        continued = await _acp_mcp_turn(app, thread.thread_id, "upstream_counter")
        assert continued["peer_pid"] == after["peer_pid"]
        # The upstream connection is scoped to a Run, even when the ACP session is reused.
        assert _acp_counter_result(continued)["count"] == 1


async def test_acp_downstream_mcp_is_owned_without_device_or_codeact(tmp_path):
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.thread_service import RootThreadDefaults

    from .test_app import _settings

    config = _acp_mcp_config(tmp_path, startup="pass")
    config.write_text(config.read_text() + "tools:\n  enable_codeact: false\n")
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=config) as app:
        thread = await app.create_thread(defaults=RootThreadDefaults(mcp_server_ids=("mcp-counter",)))
        for _ in range(2):
            reply = await _acp_mcp_turn(app, thread.thread_id, "upstream_counter")
            assert "run_code" not in reply["tools"]
            assert "tool_execution_result" in reply["tools"]
            assert _acp_counter_result(reply)["count"] == 1
        records = await app._tool_executions.runtime.summarize(thread.thread_id)
        assert len(records) == 2 and len({record.run_id for record in records}) == 2
        assert all(record.tool_name == "upstream_counter" and record.delivery_acknowledged for record in records)


async def test_acp_keeps_confirmed_prewarm_options_when_mcp_recovers(tmp_path):
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.thread_service import RootThreadDefaults

    from .test_app import _settings

    mcp_gate, model_gate = tmp_path / "mcp-ready", tmp_path / "model-ready"
    _acp_mcp_config(tmp_path, startup=f"from pathlib import Path; assert Path({str(mcp_gate)!r}).exists()")
    # The standard peer only offers model B in new sessions while the gate exists.
    config = _ui_peer_config(tmp_path, f"model-gate={model_gate}")
    model_gate.touch()
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=config) as app:
        thread = await app.create_thread(defaults=RootThreadDefaults(mcp_server_ids=("mcp-counter",)))
        options = await app.acp_options(thread.thread_id, AcpOptionChange(id="model", value="b"))
        assert any(option.id == "model" and option.value == "b" for option in options)
        model_gate.unlink()
        mcp_gate.touch()
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="verify-restored-model")
        settled = await app.wait_root_operation(receipt.receipt_id, timeout_seconds=20)
        assert settled.status == "completed", settled
        assert await _latest_reply_text(app, thread.thread_id) == "Model B restored"


async def test_acp_reopens_to_advertise_newly_authorized_connector_tools(tmp_path, monkeypatch):
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.configuration.models import McpRemoteTransport
    from a13n_harness_ui.connectors.github import GitHubController

    from .mcp_apps_server import create_server
    from .test_app import _settings
    from .test_connectors import save_github
    from .test_tool_search_integration import _http_mcp

    config = _acp_mcp_config(tmp_path)
    connector_tools = {"discover_connector_tools", "call_connector_tool"}
    connection = GitHubController.connection

    async with _http_mcp(create_server()) as url:

        def fixture_connection(self, configuration):
            recipe = connection(self, configuration)
            return recipe.model_copy(update={"transport": McpRemoteTransport(url=url)}) if recipe else None

        monkeypatch.setattr(GitHubController, "connection", fixture_connection)
        async with open_harness_ui_app(
            _settings(tmp_path / "data"), configuration_path=config, host_mode="webui"
        ) as app:
            thread = await app.create_thread()
            before = await _acp_mcp_turn(app, thread.thread_id, "catalog")
            assert before["setup"] == "session/new" and connector_tools.isdisjoint(before["tools"])

            await save_github(app)
            after = await _acp_mcp_turn(app, thread.thread_id, "catalog")
            assert after["setup"] == "session/resume" and after["session"] == before["session"]
            assert connector_tools.issubset(after["tools"])


@pytest.mark.real_acp_transport
async def test_acp_tool_completion_wake_gets_prompt_local_quiet_guidance(tmp_path: Path) -> None:
    from a13n_harness_ui.background_input import background_input

    sessions = AcpSessions()
    resource = _resource().model_copy(update={"args": (str(_PEER), "ui")})

    def executable(turn: AcpTurn):
        return HarnessBuilder().build(AgentSpec(), output_type=str | None, plugins=(turn,))

    try:
        setup = AcpSessionSetup(cwd=str(tmp_path))
        wake = AcpTurn(sessions, resource, "digest", setup)
        result = await executable(wake).run(
            background_input("quiet-host-tool-wake", ("execution-1",), source="tool_execution")
        )
        assert result.status == "completed" and result.output is None and wake.silent_exit
        assert result.state is not None

        human = AcpTurn(sessions, resource, "digest", setup)
        reply = await executable(human).run("echo-prompt", previous_state=result.state)
        assert reply.status == "completed" and reply.output is not None
        assert "[FINISH_SILENTLY]" not in reply.output
    finally:
        await sessions.close()


@pytest.mark.parametrize("fence_fails", [True, False], ids=["before-dispatch", "after-dispatch"])
async def test_acp_failed_completion_offer_settles_once_without_resending(tmp_path: Path, fence_fails: bool) -> None:
    import json

    from a13n_harness_ui.background_input import background_input

    journal = tmp_path / "wire.jsonl"
    resource = _resource().model_copy(update={"args": (str(_PEER), "ui", f"steer-journal={journal}")})
    sessions = AcpSessions()
    events: list[dict[str, Any]] = []
    states: list[AcpSessionState] = []
    fenced: list[tuple[str, ...]] = []
    restored: list[tuple[str, ...]] = []
    ids = ("execution-fixture",)

    async def persist(state: AcpSessionState) -> None:
        states.append(state)

    async def mark_uncertain(execution_ids: tuple[str, ...]) -> None:
        fenced.append(execution_ids)
        if fence_fails:
            raise AcpError("fixture_fence_failed", "Could not fence completion before dispatch.")

    async def restore_unoffered(execution_ids: tuple[str, ...]) -> None:
        restored.append(execution_ids)

    turn = AcpTurn(
        sessions,
        resource,
        "digest",
        AcpSessionSetup(cwd=str(tmp_path)),
        events.append,
        persist=persist,
        mark_completion_uncertain=mark_uncertain,
        restore_completion_unoffered=restore_unoffered,
    )
    executable = HarnessBuilder().build(AgentSpec(), output_type=str, plugins=(turn,))
    try:
        expected_error = AcpError if fence_fails else ConnectionError
        with pytest.raises(expected_error):
            await executable.run(background_input("disconnect-prompt", ids, source="tool_execution"))
        assert states[-1].prompted is not fence_fails
        assert fenced == [ids]
        assert restored == ([ids] if fence_fails else [])
        assert (turn.failed_state is None) is fence_fails
        frames = [json.loads(line) for line in journal.read_text(encoding="utf-8").splitlines()]
        assert sum(frame["kind"] == "session/prompt" for frame in frames) == (0 if fence_fails else 1)
        assert [event["type"] for event in events if event["type"] in {"RUN_FINISHED", "RUN_ERROR"}] == ["RUN_ERROR"]
    finally:
        await sessions.close()


@pytest.mark.parametrize("during_run", [False, True], ids=["setup-catalog", "active-list"])
async def test_resident_acp_notices_withheld_tools_and_restores_them_only_on_change(
    tmp_path: Path, during_run: bool
) -> None:
    sessions = AcpSessions()
    toolset: FunctionToolset[AgentContext] = FunctionToolset()

    @toolset.tool_plain
    def lookup() -> str:
        return "found"

    journal = tmp_path / "wire.jsonl"
    resource = _resource().model_copy(
        update={"args": (str(_PEER), "ui", "use-http", "resident", f"steer-journal={journal}")}
    )
    state = None
    notices = []
    prompts = [(available, "echo-prompt") for available in (True, False, False, True, True)]
    if during_run:
        prompts = [(False, "echo-prompt"), (True, "echo-tools"), *prompts[1:]]
    try:
        for available, prompt in prompts:
            turn = AcpTurn(
                sessions,
                resource,
                "digest",
                AcpSessionSetup(cwd=str(tmp_path)),
                lambda _: None,
                toolsets=(toolset,) if available else (),
            )
            executable = HarnessBuilder().build(AgentSpec(), output_type=str, plugins=(turn,))
            result = await executable.run(prompt, previous_state=state)
            assert result.status == "completed" and result.output is not None, result.failure
            state = result.state
            payload = json.loads(result.output)
            if prompt == "echo-tools":
                assert "lookup" in payload["tools"]
                continue
            texts = [block["text"] for block in payload if block["type"] == "text"]
            notices.append(
                [
                    text
                    for text in texts
                    if "Host tools unavailable" in text or "host tools advertised on the current connection" in text
                ]
            )
    finally:
        await sessions.close()

    assert (
        sum(json.loads(line)["kind"] == "initialize" for line in journal.read_text(encoding="utf-8").splitlines()) == 1
    )
    initial, withheld, still_withheld, restored, still_available = notices
    assert not initial and not still_withheld and not still_available
    assert len(withheld) == 1 and "lookup" in withheld[0] and "Do not call" in withheld[0]
    assert len(restored) == 1 and "available again" in restored[0]


@pytest.mark.parametrize("recoverable", [True, False], ids=["recoverable", "resident-only"])
async def test_acp_bot_policy_changes_refresh_or_fence_resident_tools(tmp_path: Path, recoverable: bool) -> None:
    from a13n_harness_ui.app import open_harness_ui_app

    from .test_app import _settings
    from .test_bot import ready
    from .test_bot_inbox import policy

    journal = tmp_path / "wire.jsonl"
    config = _ui_peer_config(
        tmp_path, "null-model", f"steer-journal={journal}", *(("resident",) if not recoverable else ())
    )
    note_tools = {"read_bot_note", "write_bot_note", "clear_bot_note"}
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=config, host_mode="webui") as app:
        bot = await ready(app)
        thread = await app.create_thread()

        async def reply(prompt: str):
            receipt = await app.submit_thread(thread_id=thread.thread_id, prompt=prompt, input_surface="webui")
            outcome = await app.wait_root_operation(receipt.receipt_id)
            assert outcome.status == "completed", outcome.failure
            return json.loads(await _latest_reply_text(app, thread.thread_id))

        await app.acp_options(thread.thread_id, AcpOptionChange(id="model", value="a"))
        off = await reply("echo-tools")
        assert note_tools.isdisjoint(off["tools"])
        await policy(app, config, enabled=True)
        on = await reply("echo-tools")
        assert note_tools <= set(on["tools"]) and on["session"] == off["session"]
        note = await bot.notes.write(caller=thread.thread_id, thread_id=thread.thread_id, content="ACP handoff")
        enabled_prompt = await reply("echo-prompt")
        assert any("ACP handoff" in block["text"] for block in enabled_prompt if block["type"] == "text")

        await policy(app, config, enabled=False)
        disabled_prompt = await reply("echo-prompt")
        texts = "\n".join(block["text"] for block in disabled_prompt if block["type"] == "text")
        assert '<bot-collaboration enabled="false"' in texts
        assert "Use write_bot_note" not in texts and "offline" not in texts
        assert "<bot-note" not in texts and "ACP handoff" not in texts
        assert ("Host tools unavailable" in texts) is not recoverable
        still_off_prompt = await reply("echo-prompt")
        still_off_texts = "\n".join(block["text"] for block in still_off_prompt if block["type"] == "text")
        assert "<bot-collaboration" not in still_off_texts and "<bot-note" not in still_off_texts
        off_again = await reply("echo-tools")
        assert note_tools.isdisjoint(off_again["tools"]) and off_again["session"] == off["session"]
        assert await bot.notes.read(caller=thread.thread_id, thread_id=thread.thread_id) == note
        await policy(app, config, enabled=True)
        reenabled_prompt = await reply("echo-prompt")
        reenabled_texts = "\n".join(block["text"] for block in reenabled_prompt if block["type"] == "text")
        assert '<bot-collaboration enabled="true"' in reenabled_texts and "Use write_bot_note early" in reenabled_texts
        back_on = await reply("echo-tools")
        assert note_tools <= set(back_on["tools"]) and back_on["session"] == off["session"]

    frames = [json.loads(line) for line in journal.read_text(encoding="utf-8").splitlines()]
    assert sum(frame["kind"] == "initialize" for frame in frames) == (4 if recoverable else 1)
    assert sum(frame["kind"] == "session/resume" for frame in frames) == (3 if recoverable else 0)


async def test_acp_promote_coordinator_retires_ordinary_session_and_refreshes_tools(tmp_path: Path) -> None:
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.environment_paths import BUILTIN_COORDINATOR_SKILLS_ROOT
    from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
    from a13n_harness_ui.surfaces import NewThreadDefaults, RootOperationStatus

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    config = _ui_peer_config(tmp_path, "unique-session")
    projects = tmp_path / "projects"
    projects.mkdir()
    (projects / "main.yaml").write_text(
        f'schema_version: "1"\nkind: project\nid: project-main\nname: Main\nroots:\n  - path: "{workspace.as_posix()}"\n',
        encoding="utf-8",
    )
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    async with open_harness_ui_app(settings, configuration_path=config, host_mode="webui") as app:
        thread = await app.create_thread(defaults=NewThreadDefaults(project_id="project-main"))
        # Select a non-default ACP option and open an ordinary session on turn one.
        changed = await app.acp_options(thread.thread_id, AcpOptionChange(id="mode", value="plan"))
        assert [(item.id, item.value) for item in changed] == [("mode", "plan")]

        first = await app.submit_thread(thread_id=thread.thread_id, prompt="echo-tools")
        assert (await app.wait_root_operation(first.receipt_id)).status is RootOperationStatus.completed
        ordinary_payload = json.loads(await _latest_reply_text(app, thread.thread_id) or "{}")
        assert {"create_thread", "stop_thread"} <= set(ordinary_payload["tools"])
        assert "create_worker" not in ordinary_payload["tools"]

        # Promote the existing ACP thread to Coordinator: retires ordinary session, preserves options.
        promoted = await app.promote_coordinator(thread.thread_id)
        assert promoted.role == "coordinator"
        assert not app._acp_sessions.matches(
            thread.thread_id,
            json.loads(await app._store.threads.acp_state(thread.thread_id) or "{}")["digest"],
            ordinary_payload["session"],
        )

        # The fresh Coordinator session keeps prior history/options and adds worker creation.
        second = await app.submit_thread(thread_id=thread.thread_id, prompt="echo-tools")
        assert (await app.wait_root_operation(second.receipt_id)).status is RootOperationStatus.completed
        coordinator_payload = json.loads(await _latest_reply_text(app, thread.thread_id) or "{}")
        assert coordinator_payload["session"] != ordinary_payload["session"]
        assert {"create_worker", "create_thread", "stop_thread"} <= set(coordinator_payload["tools"])

        options = await app.acp_options(thread.thread_id)
        assert [(item.id, item.value) for item in options] == [("mode", "plan")]

        third = await app.submit_thread(thread_id=thread.thread_id, prompt="echo-instructions")
        assert (await app.wait_root_operation(third.receipt_id)).status is RootOperationStatus.completed
        coord_instructions = json.loads(await _latest_reply_text(app, thread.thread_id) or "{}")
        coord_joined = "\n".join(block["text"] for block in coord_instructions["content"])
        assert "[FINISH_SILENTLY]" in coord_instructions["content"][0]["text"]
        assert "summarize the active assignments in a normal reply and end the turn immediately" in coord_joined
        assert "Never use sleep, timers, or polling loops to wait for workers." in coord_joined
        assert (
            str((BUILTIN_COORDINATOR_SKILLS_ROOT.resolve() / "coordinate-worktree-pr" / "SKILL.md").as_posix())
            in coord_joined
        )

        worker = await app.create_thread(
            defaults=NewThreadDefaults(project_id="project-main", agent_id=thread.configuration.agent_source.id),
            coordinator_thread_id=thread.thread_id,
        )
        await app.set_auto_followup(thread.thread_id, False)
        worker_run = await app.submit_thread(thread_id=worker.thread_id, prompt="echo-tools")
        assert (await app.wait_root_operation(worker_run.receipt_id)).status is RootOperationStatus.completed
        worker_payload = json.loads(await _latest_reply_text(app, worker.thread_id) or "{}")
        assert {"list_threads", "get_thread", "send_thread_message"} <= set(worker_payload["tools"])
        assert {"create_worker", "create_thread", "stop_thread"}.isdisjoint(worker_payload["tools"])

        # Idempotent re-promotion leaves the live Coordinator session intact.
        await app.promote_coordinator(thread.thread_id)
        fourth = await app.submit_thread(thread_id=thread.thread_id, prompt="echo-tools")
        assert (await app.wait_root_operation(fourth.receipt_id)).status is RootOperationStatus.completed
        repromoted_payload = json.loads(await _latest_reply_text(app, thread.thread_id) or "{}")
        assert repromoted_payload["session"] == coordinator_payload["session"]
        assert {"create_worker", "create_thread"} <= set(repromoted_payload["tools"])

        config.write_text(
            config.read_text(encoding="utf-8") + "\nagent_creation: {allowed_agents: []}\n", encoding="utf-8"
        )
        await app.reload_configuration()
        disabled = await app.create_thread(defaults=NewThreadDefaults(project_id="project-main"), coordinator=True)
        fifth = await app.submit_thread(thread_id=disabled.thread_id, prompt="echo-tools")
        assert (await app.wait_root_operation(fifth.receipt_id)).status is RootOperationStatus.completed
        disabled_payload = json.loads(await _latest_reply_text(app, disabled.thread_id) or "{}")
        assert {"create_worker", "create_thread"}.isdisjoint(disabled_payload["tools"])
        assert "stop_thread" in disabled_payload["tools"]


async def test_acp_permission_projection_redacts_env_validates_options_and_supports_tui() -> None:
    from a13n_harness_ui.acp_inputs import AcpInputs
    from a13n_harness_ui.interactive.mcp_inputs import McpInteraction

    changed = asyncio.Event()

    async def notify(_: str) -> None:
        changed.set()

    inputs = Inputs(notify)
    interaction = AcpInputs(
        inputs,
        "thread-perm",
        "acp-antigravity",
        lambda: None,
        run_id="run-1",
        server_name="Antigravity",
        timeout_seconds=10,
    )
    try:
        async with asyncio.TaskGroup() as group:
            pending = group.create_task(
                interaction.permission(
                    schema.ToolCallUpdate(
                        tool_call_id="call-exec",
                        kind="execute",
                        name="run_command",
                        title="ps aux | grep a13n",
                        locations=[schema.ToolCallLocation(path="/workspace/app.py", line=10)],
                        raw_input={
                            "CommandLine": "ps aux | grep a13n",
                            "Cwd": "/workspace",
                            "env": {"API_SECRET": "top-secret-value", "PATH": "/usr/bin"},
                            "SafeToAutoRun": False,
                        },
                    ),
                    (
                        schema.PermissionOption(option_id="allow_once", name="Allow once", kind="allow_once"),
                        schema.PermissionOption(option_id="allow_always", name="Allow always", kind="allow_always"),
                        schema.PermissionOption(option_id="reject_once", name="Reject", kind="reject_once"),
                    ),
                )
            )
            async with asyncio.timeout(5):
                await changed.wait()
            (view,) = inputs.requests({"thread-perm"})
            assert view.mode == "permission"
            assert view.source == "acp"
            assert view.server_name == "Antigravity"
            assert view.message == ""
            assert view.permission is not None
            assert view.permission.tool_kind == "execute"
            assert view.permission.tool_name == "run_command"
            assert view.permission.command == "ps aux | grep a13n"
            assert view.permission.cwd == "/workspace"
            assert view.permission.locations == ("/workspace/app.py:10",)
            assert view.permission.environment_keys == ("API_SECRET", "PATH")
            assert view.permission.arguments == {"SafeToAutoRun": False}
            assert "top-secret-value" not in view.model_dump_json()

            tui = McpInteraction(view)
            prompt = tui.prompt()
            assert "Permission requested (Antigravity)" in prompt
            assert "Command: ps aux | grep a13n" in prompt
            assert "1. Allow once" in prompt
            assert tui.answer("2") == McpInputResponse(action="accept", content={"option": "allow_always"})
            assert tui.answer("reject_once") == McpInputResponse(action="accept", content={"option": "reject_once"})

            with pytest.raises(HarnessUiError) as invalid:
                await inputs.respond(
                    {"thread-perm"},
                    view.request_id,
                    McpInputResponse(action="accept", content={"option": "unknown"}),
                )
            assert invalid.value.code == "mcp_input_invalid"

            await inputs.respond(
                {"thread-perm"},
                view.request_id,
                McpInputResponse(action="accept", content={"option": "allow_once"}),
            )
        assert pending.result() == "allow_once"

        changed.clear()
        async with asyncio.TaskGroup() as group:
            declined = group.create_task(
                interaction.permission(
                    schema.ToolCallUpdate(tool_call_id="call-decline", kind="edit", title="Edit README.md"),
                    (
                        schema.PermissionOption(option_id="peer-allow", name="Allow", kind="allow_once"),
                        schema.PermissionOption(option_id="peer-reject", name="Reject", kind="reject_once"),
                    ),
                )
            )
            async with asyncio.timeout(5):
                await changed.wait()
            (decline_view,) = [r for r in inputs.requests({"thread-perm"}) if r.state == "pending"]
            await inputs.respond({"thread-perm"}, decline_view.request_id, McpInputResponse(action="decline"))
        assert declined.result() == "peer-reject"

        changed.clear()
        async with asyncio.TaskGroup() as group:
            cancelled = group.create_task(
                interaction.permission(
                    schema.ToolCallUpdate(tool_call_id="call-cancel", kind="edit", title="Edit README.md"),
                    (
                        schema.PermissionOption(option_id="peer-allow", name="Allow", kind="allow_once"),
                        schema.PermissionOption(option_id="peer-reject", name="Reject", kind="reject_once"),
                    ),
                )
            )
            async with asyncio.timeout(5):
                await changed.wait()
            (cancel_view,) = [r for r in inputs.requests({"thread-perm"}) if r.state == "pending"]
            await inputs.respond({"thread-perm"}, cancel_view.request_id, McpInputResponse(action="cancel"))
        assert cancelled.result() is None
    finally:
        await inputs.close()


@pytest.mark.parametrize("native_wait", [False, True], ids=["idle", "native-deferred"])
async def test_idle_disconnected_acp_releases_its_mcp_listener(tmp_path, native_wait):
    from urllib.parse import urlsplit

    from a13n_harness_ui.storage.contracts import (
        AgentResourceSource,
        ThreadConfigurationMutation,
        ThreadConfigurationPatch,
    )

    from .test_app import _DeferredReconstructor, _write_configuration
    from .test_sharing_webui import shared_server

    if native_wait:
        _write_configuration(tmp_path)
    config = _ui_peer_config(tmp_path, "resident")
    async with shared_server(tmp_path, configuration=config) as (_, app, _):
        thread_id = (await app.create_thread()).thread_id
        if native_wait:
            await app.acp_options(thread_id, AcpOptionChange(id="mode", value="plan"))
        else:
            receipt = await app.submit_thread(thread_id=thread_id, prompt="Begin")
            assert (await app.wait_root_operation(receipt.receipt_id)).status == "completed"
        saved = await app._store.threads.acp_state(thread_id)
        resident = app._acp_sessions._threads[thread_id].resident
        assert resident is not None
        runtime = resident.runtime
        assert runtime._host_server is not None and hasattr(runtime._host_server, "url")
        address = urlsplit(runtime._host_server.url)
        await runtime._wire.channel.close()
        async with asyncio.timeout(5):
            while runtime.connected:
                await asyncio.sleep(0.01)
        _, writer = await asyncio.open_connection(address.hostname, address.port)
        writer.close()
        await writer.wait_closed()
        if native_wait:
            # Switching in submit leaves the idle ACP connection in the owner;
            # the new native Run's deferred wait does not use that connection.
            app._root_runs._executor._agents = _DeferredReconstructor()
            configuration = (await app.get_thread(thread_id)).thread.configuration
            receipt = await app.submit_thread(
                thread_id=thread_id,
                prompt="defer",
                mutation=ThreadConfigurationMutation(
                    expected_version=configuration.version,
                    patch=ThreadConfigurationPatch(agent_source=AgentResourceSource(id="agent-assistant")),
                ),
            )
            assert (await app.wait_root_operation(receipt.receipt_id)).status == "suspended"
            assert thread_id in app._root_runs._interaction_waits

        await app._root_runs._prune_idle_acp()

        assert thread_id not in app._acp_sessions._threads
        if native_wait:
            assert thread_id in app._root_runs._interaction_waits
        else:
            assert saved is not None and await app._store.threads.acp_state(thread_id) == saved
        with pytest.raises(OSError):
            await asyncio.open_connection(address.hostname, address.port)


@pytest.mark.parametrize("recoverable", [True, False], ids=["recoverable", "resident-only"])
async def test_acp_codeact_toggle_refreshes_tools_and_delivers_catalog_tombstone_once(tmp_path, recoverable):
    import yaml
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.configuration.mutation import ResourceMutationRequest

    from .test_app import _settings

    journal = tmp_path / "wire.jsonl"
    config = _ui_peer_config(tmp_path, f"steer-journal={journal}", *(("resident",) if not recoverable else ()))
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=config, host_mode="webui") as app:
        thread_id = (await app.create_thread()).thread_id

        async def reply(prompt):
            receipt = await app.submit_thread(thread_id=thread_id, prompt=prompt)
            outcome = await app.wait_root_operation(receipt.receipt_id)
            assert outcome.status == "completed", outcome.failure
            return json.loads(await _latest_reply_text(app, thread_id))

        async def toggle(enabled):
            document = yaml.safe_load(config.read_text(encoding="utf-8"))
            document["tools"] = {"enable_codeact": enabled}
            await app.mutate_configuration(
                relative_path=config.name, request=ResourceMutationRequest(content=yaml.safe_dump(document))
            )

        def prompt_text(blocks):
            return "\n".join(block["text"] for block in blocks if block["type"] == "text")

        runners = {"run_code", "run_program"}
        first_prompt = prompt_text(await reply("echo-prompt"))
        assert "CodeAct callable host tools" in first_prompt
        assert "separate from peer-native background tasks" in first_prompt
        assert "Stopping the prompt does not cancel background work" in first_prompt
        assert "Use CodeAct store/load" in first_prompt
        assert "separate from peer-native background tasks" not in prompt_text(await reply("echo-prompt"))
        baseline = await reply("echo-tools")
        assert runners <= set(baseline["tools"])
        saved = await app._store.threads.acp_state(thread_id)
        assert saved is not None
        saved_before = AcpSessionState.model_validate_json(saved)
        assert any(entry[0] == "codeact.catalog" for entry in saved_before.delivered_context)
        await toggle(False)
        assert "Do not use the previous CodeAct catalog" in prompt_text(await reply("echo-prompt"))
        assert "Do not use the previous CodeAct catalog" not in prompt_text(await reply("echo-prompt"))
        off = await reply("echo-tools")
        assert runners.isdisjoint(off["tools"])
        assert off["session"] == baseline["session"]
        await toggle(True)
        assert "CodeAct callable host tools" in prompt_text(await reply("echo-prompt"))
        on = await reply("echo-tools")
        assert runners <= set(on["tools"]) and on["session"] == baseline["session"]

    frames = [json.loads(line) for line in journal.read_text(encoding="utf-8").splitlines()]
    assert sum(frame["kind"] == "initialize" for frame in frames) == (3 if recoverable else 1)
    assert sum(frame["kind"] == "session/resume" for frame in frames) == (2 if recoverable else 0)


async def test_acp_resume_preserves_unchanged_tool_execution_guidance(tmp_path):
    from a13n_harness_ui.app import open_harness_ui_app

    from .test_app import _settings

    journal = tmp_path / "wire.jsonl"
    settings = _settings(tmp_path / "data")
    config = _ui_peer_config(tmp_path, f"steer-journal={journal}")
    guidance = "It is separate from peer-native background tasks."

    async def reply(app, thread_id):
        receipt = await app.submit_thread(thread_id=thread_id, prompt="echo-prompt")
        outcome = await app.wait_root_operation(receipt.receipt_id, timeout_seconds=15)
        assert outcome.status == "completed", outcome
        blocks = json.loads(await _latest_reply_text(app, thread_id))
        raw = await app._store.threads.acp_state(thread_id)
        assert raw is not None
        history = AcpSessionState.model_validate_json(raw).delivered_context
        return "\n".join(block["text"] for block in blocks if block["type"] == "text"), history

    async with open_harness_ui_app(settings, configuration_path=config, host_mode="webui") as app:
        thread_id = (await app.create_thread()).thread_id
        prompt, history = await reply(app, thread_id)
        assert guidance in prompt
        (delivered,) = [entry for entry in history if entry[0] == "a13n.acp.tool_execution"]

    async with open_harness_ui_app(settings, configuration_path=config, host_mode="webui") as app:
        prompt, history = await reply(app, thread_id)
        assert guidance not in prompt
        assert [entry for entry in history if entry[0] == "a13n.acp.tool_execution"] == [delivered]
    frames = [json.loads(line) for line in journal.read_text(encoding="utf-8").splitlines()]
    assert sum(frame["kind"] == "session/resume" for frame in frames) == 1


async def test_acp_codeact_state_and_display_survive_host_reload_and_clear_context(tmp_path):
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.display_reader import DisplayAccess

    from .test_app import _settings

    settings = _settings(tmp_path / "data")
    config = _ui_peer_config(tmp_path)

    async def call(app, code, call_id):
        prompt = "codeact-mcp:" + json.dumps({"name": "run_code", "arguments": {"code": code}, "call_id": call_id})
        receipt = await app.submit_thread(thread_id=thread_id, prompt=prompt)
        outcome = await app.wait_root_operation(receipt.receipt_id)
        assert outcome.status == "completed", outcome.failure
        raw = json.loads(await _latest_reply_text(app, thread_id))
        assert not raw["isError"], raw
        return json.loads(raw["content"][0]["text"])

    async def allowed(_):
        return None

    async with open_harness_ui_app(settings, configuration_path=config, host_mode="webui") as app:
        thread_id = (await app.create_thread()).thread_id
        await call(app, 'await store(key="selection", value={"item": 7})', "codeact-store")

    async with open_harness_ui_app(settings, configuration_path=config, host_mode="webui") as app:
        head = await app.get_thread(thread_id)
        assert head.continuation_id is not None
        window = await app._store.display_reader.read_window(DisplayAccess(allowed), thread_id, head.continuation_id)
        (row,) = [item for item in window.items if item.content.get("toolCallId") == "codeact-store"]
        summary = row.content["codeact"]
        assert isinstance(summary, dict) and summary["status"] == "completed" and summary["call_count"] == 1
        calls = summary["calls"]
        assert isinstance(calls, list) and len(calls) == 1 and isinstance(calls[0], dict)
        assert calls[0]["tool"] == "store" and "codeact" not in row.content_refs
        assert not any(item.content.get("name") == "a13n.harness.diagnostic" for item in window.items)
        guest = await app._store.display_reader.read_window(
            DisplayAccess(allowed, guest=True), thread_id, head.continuation_id
        )
        assert all("codeact" not in item.content for item in guest.items)
        transcript = await app.get_thread_transcript(thread_id=thread_id)
        parts = [part for entry in transcript.entries for part in entry.parts if part.tool_call_id == "codeact-store"]
        assert {part.kind for part in parts} == {"tool_call", "tool_result"}
        assert all((part.metadata.model_extra or {}).get("codeact") == summary for part in parts)

        assert await call(
            app, 'saved = await load(key="selection")\nawait forget(key="selection")\nsaved', "codeact-read"
        ) == {"item": 7}
        assert await call(app, "await load()", "codeact-empty") == []
        await call(app, 'await store(key="discard", value=1)', "codeact-discard")
        before = await app.get_thread(thread_id)
        assert before.continuation_id is not None
        await app.clear_thread_context(thread_id=thread_id, expected_continuation_id=before.continuation_id)
        assert await call(app, "await load()", "codeact-cleared") == []
        after = await app.get_thread_transcript(thread_id=thread_id)
        assert any(
            part.tool_call_id == "codeact-store" and (part.metadata.model_extra or {}).get("codeact") == summary
            for entry in after.entries
            for part in entry.parts
        )
