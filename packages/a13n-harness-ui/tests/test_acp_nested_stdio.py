"""End-to-end ACP stdio, including an external agent and a second Harness UI process."""

from __future__ import annotations

import asyncio
import base64
import io
import json
import sys
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
import yaml
from PIL import Image

from .acp_test_support import _FAKE, PROFILE, ProcessRpc
from .test_interactive import _seed

_CLI = Path(sys.executable).with_name("a13n-harness-ui")


def _peer_resource(root: Path, command: str, args: list[str]) -> None:
    root.mkdir(exist_ok=True)
    (root / "acp_agents").mkdir()
    (root / "acp_agents/peer.yaml").write_text(
        json.dumps(
            {
                "schema_version": "1",
                "kind": "acp_agent",
                "id": "acp-peer",
                "name": "Peer",
                "command": command,
                "args": args,
            }
        ),
        encoding="utf-8",
    )


def _config(root: Path, command: str, args: list[str]) -> Path:
    _peer_resource(root, command, args)
    config = root / "a13n-harness-ui.yaml"
    config.write_text('schema_version: "1"\ndefaults: {agent: acp-peer}\n', encoding="utf-8")
    return config


def _stamp_database(data_root: Path, template: bytes) -> None:
    data_root.mkdir(exist_ok=True)
    (data_root / "metadata.sqlite3").write_bytes(template)


@asynccontextmanager
async def _wire(
    config: Path, workspace: Path, template: bytes, *, unattended: bool = False, entrypoint=None, **capabilities
):
    # Exercise the real CLI and wire protocol against an already initialized data root.
    _stamp_database(config.parent / "data", template)
    proc = await asyncio.create_subprocess_exec(
        *(entrypoint or (str(_CLI),)),
        "--config",
        str(config),
        "--data-root",
        str(config.parent / "data"),
        "--no-update-check",
        "acp",
        *(["--unattended"] if unattended else []),
        cwd=workspace,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    assert proc.stdin is not None and proc.stderr is not None
    stderr = asyncio.create_task(proc.stderr.read())
    try:
        rpc = ProcessRpc(proc, None)
        await rpc.send(
            "initialize", id=1, protocolVersion=1, clientCapabilities={"session": {"cursors": {}}, **capabilities}
        )
        reply, _ = await rpc.response(1)
        assert reply["result"]["_meta"]["steering"] == {"supported": True}
        yield rpc
    finally:
        proc.stdin.close()
        try:
            async with asyncio.timeout(20):
                await proc.wait()
        except TimeoutError:
            proc.kill()
            await proc.wait()
        diagnostics = (await stderr).decode()
        if sys.exc_info()[0] is not None:
            print(diagnostics)
        assert proc.returncode == 0, diagnostics


async def _request(rpc, method, rpc_id, **params):
    await rpc.send(method, id=rpc_id, **params)
    reply, frames = await rpc.response(rpc_id)
    assert "error" not in reply, reply
    return reply["result"], frames


def _options(result):
    return {item["id"]: item["currentValue"] for item in result["configOptions"]}


def _updates(frames, kind):
    return [
        update for frame in frames if (update := frame.get("params", {}).get("update", {})).get("sessionUpdate") == kind
    ]


def _text(frames):
    return "".join(
        update["content"]["text"]
        for frame in frames
        if (update := frame.get("params", {}).get("update", {})).get("sessionUpdate") == "agent_message_chunk"
    )


_PEER = Path(__file__).parent / "fixtures/inbound_acp_peer.py"
_MODEL = Path(__file__).parent / "fixtures/inbound_acp_model.py"


def _native_entrypoint():
    entrypoint = (
        _FAKE.removesuffix("main()\n")
        + f"exec(compile(Path({str(_MODEL)!r}).read_text(encoding='utf-8'), {str(_MODEL)!r}, 'exec'))\n"
        "codex.SubscriptionCodexModel = create_model\nmain()\n"
    )
    return sys.executable, "-c", entrypoint


# These scenarios cold-start a second full Harness UI process during discovery.
# Give the outer test process startup headroom under suite-wide worker load;
# keep the wire driver's deadline and the production timeout policy unchanged.
_NESTED_HOST = (
    sys.executable,
    "-c",
    "from a13n_harness_ui import acp_sessions\n"
    "from a13n_harness_ui.cli import main\n"
    "acp_sessions._CATALOG_ATTEMPT_SECONDS = 40.0\n"
    "main()\n",
)


def _native_tools(config, mode):
    document = yaml.safe_load(config.read_text(encoding="utf-8"))
    document["tools"]["ask_user_question_mode"] = mode
    document["subagents"] = {"include": ["explorer"]}
    config.write_text(yaml.safe_dump(document), encoding="utf-8")


async def _assert_permissions(rpc, session, *, unattended=False):
    for request_id, choice in enumerate((None,) if unattended else ("allow_once", "reject_once", None), 30):
        await rpc.send(
            "session/prompt",
            id=request_id,
            sessionId=session,
            prompt=[{"type": "text", "text": "check permission"}],
        )
        permitted = False
        updates = []
        while (frame := await rpc.receive()).get("id") != request_id:
            if frame.get("method") != "session/request_permission":
                updates.append(frame)
                continue
            assert not unattended and not permitted
            assert frame["params"]["toolCall"]["toolCallId"] == "peer-call"
            assert {option["kind"] for option in frame["params"]["options"]} == {"allow_once", "reject_once"}
            permitted = True
            outcome = {"outcome": "selected", "optionId": choice} if choice else {"outcome": "cancelled"}
            response = {"jsonrpc": "2.0", "id": frame["id"], "result": {"outcome": outcome}}
            await rpc.send_bytes(json.dumps(response).encode() + b"\n")
        assert frame["result"]["stopReason"] == "end_turn"
        assert permitted is not unattended
        peer_outcome = json.loads(_text(updates))["outcome"]
        expected = (
            {"outcome": "selected", "optionId": "peer-allow" if choice == "allow_once" else "peer-reject"}
            if choice
            else {"outcome": "cancelled"}
        )
        assert peer_outcome == expected


async def _assert_native_commands(rpc, tmp_path):
    setup, _ = await _request(rpc, "session/new", 2, cwd=str(tmp_path), mcpServers=[])
    session = setup["sessionId"]
    result, frames = await _request(
        rpc, "session/prompt", 3, sessionId=session, prompt=[{"type": "text", "text": "model check"}]
    )
    assert result["stopReason"] == "end_turn"
    cursor = _updates(frames, "cursor_update")[0]["cursorId"]
    fork, _ = await _request(
        rpc, "session/fork", 9, cwd=str(tmp_path), sessionId=session, cursorId=cursor, mcpServers=[]
    )
    fork_id = fork["sessionId"]
    assert fork_id != session
    for mode, request_id in (("goal", 10), ("normal", 11)):
        _, updates = await _request(rpc, "session/set_mode", request_id, sessionId=fork_id, modeId=mode)
        assert any(update.get("currentModeId") == mode for update in _updates(updates, "current_mode_update"))
    out, _ = await _request(
        rpc,
        "_session/steering",
        12,
        sessionId=fork_id,
        prompt=[{"type": "image", "data": "aGVsbG8=", "mimeType": "image/png"}],
    )
    assert out["outcome"] == "promptRequired"
    result, frames = await _request(
        rpc,
        "session/prompt",
        4,
        sessionId=session,
        prompt=[{"type": "text", "text": "/btw quick side question\n  keep  this"}],
    )
    assert result["stopReason"] == "end_turn" and "multiline side question retained" in _text(frames)
    result, _ = await _request(
        rpc, "session/prompt", 5, sessionId=session, prompt=[{"type": "text", "text": "/usage subscription"}]
    )
    assert result["_meta"][PROFILE]["data"]["accounts"][0]["provider"] == "codex"
    result, _ = await _request(
        rpc, "session/prompt", 6, sessionId=session, prompt=[{"type": "text", "text": "/compact"}]
    )
    assert result["_meta"][PROFILE]["data"]["status"] == "completed"
    result, _ = await _request(rpc, "session/prompt", 7, sessionId=session, prompt=[{"type": "text", "text": "/clear"}])
    assert result["stopReason"] == "end_turn"
    result, frames = await _request(rpc, "session/load", 8, cwd=str(tmp_path), sessionId=session, mcpServers=[])
    assert result["configOptions"]
    history = [frame["params"]["update"] for frame in frames if frame.get("method") == "session/update"]
    prompts = [item["content"]["text"] for item in history if item["sessionUpdate"] == "user_message_chunk"]
    assert prompts == ["model check"]
    assert "gpt-5.6-sol high" in _text(frames)


def _ephemeral_servers(tmp_path):
    script = tmp_path / "ephemeral_tool.py"
    script.write_text(
        """from fastmcp import Context, FastMCP
import os

server = FastMCP("ephemeral")

@server.tool
async def choose(ctx: Context) -> str:
    assert os.environ["HARNESS_TEST_SECRET"] == "wire-secret"
    answer = await ctx.elicit("Choose a label", response_type=str)
    return f"answer:{answer.data}" if answer.action == "accept" else answer.action

server.run(show_banner=False)
""",
        encoding="utf-8",
    )
    return [
        {
            "name": "ephemeral",
            "command": sys.executable,
            "args": [str(script)],
            "env": [{"name": "HARNESS_TEST_SECRET", "value": "wire-secret"}],
        }
    ]


async def _assert_ephemeral_bridge(rpc, session):
    await rpc.send("session/prompt", id=35, sessionId=session, prompt=[{"type": "text", "text": "check bridge"}])
    frames = []
    asked = False
    while (frame := await rpc.receive()).get("id") != 35:
        frames.append(frame)
        if "id" in frame and "method" in frame:
            assert frame["method"] == "elicitation/create", frame
            assert not asked
            asked = True
            assert frame["params"]["message"] == "Choose a label"
            answer = {
                "jsonrpc": "2.0",
                "id": frame["id"],
                "result": {
                    "action": "accept",
                    "content": {"value": "client-selected"},
                },
            }
            await rpc.send_bytes(json.dumps(answer).encode() + b"\n")
    assert asked and frame["result"]["stopReason"] == "end_turn", frame
    assert json.loads(_text(frames))["bridge"] == "answer:client-selected"


async def _assert_question(rpc, tmp_path, mode, *, session=None):
    if session is None:
        result, _ = await _request(rpc, "session/new", 2, cwd=str(tmp_path), mcpServers=[])
        session = result["sessionId"]
    await rpc.send(
        "session/prompt", id=3, sessionId=session, prompt=[{"type": "text", "text": "ask the wire question"}]
    )
    prompt_reply = request = None
    updates = []
    while prompt_reply is None or request is None:
        frame = await rpc.receive()
        updates.append(frame)
        if frame.get("method") == "elicitation/create":
            assert request is None
            request = frame
            assert request["params"]["message"].startswith("Which option?")
            if mode == "sync":
                await _answer_form(rpc, request, {"answer": "Second"})
        if frame.get("id") == 3:
            prompt_reply = frame
            assert prompt_reply["result"]["stopReason"] == "end_turn"
            if mode == "sync":
                assert request is not None, updates
            else:
                assert prompt_reply["result"]["_meta"][PROFILE]["finalOutput"] == "question pending", updates
    if mode == "sync":
        assert "answer recorded" in _text(updates)
    else:
        await _answer_form(rpc, request, {"answer": "Second"})
        async with asyncio.timeout(20):
            while True:
                frame = await rpc.receive()
                if frame.get("params", {}).get("update", {}).get("title") == "Background result available":
                    break
        status, _ = await _request(rpc, "_a13n/inspect", 4, sessionId=session, sections=["status", "executions"])
        assert status["executions"]["executions"][0]["status"] == "succeeded"
        next_turn, _ = await _request(
            rpc, "session/prompt", 5, sessionId=session, prompt=[{"type": "text", "text": "continue the wire question"}]
        )
        assert next_turn["stopReason"] == "end_turn"
        assert next_turn["_meta"][PROFILE]["finalOutput"] == "next turn accepted answer"


async def _answer_form(rpc, request, content):
    result = {"jsonrpc": "2.0", "id": request["id"], "result": {"action": "accept", "content": content}}
    await rpc.send_bytes(json.dumps(result).encode() + b"\n")


async def _assert_steering(rpc, tmp_path):
    media = io.BytesIO()
    Image.new("RGB", (2, 2)).save(media, "PNG")
    image = {"type": "image", "mimeType": "image/png", "data": base64.b64encode(media.getvalue()).decode()}
    for method, base in (("_session/steering", 2), ("_a13n/steer", 6)):
        setup, _ = await _request(rpc, "session/new", base, cwd=str(tmp_path), mcpServers=[])
        session = setup["sessionId"]
        await rpc.send(
            "session/prompt",
            id=base + 1,
            sessionId=session,
            prompt=[{"type": "text", "text": "/wire-workflow wait here"}],
            _meta={PROFILE: {"turnId": "active-turn"}},
        )
        commands = set()
        while True:
            frame = await rpc.receive()
            assert frame.get("id") != base + 1, frame
            for update in _updates([frame], "available_commands_update"):
                commands.update(command["name"] for command in update["availableCommands"])
            if text := _text([frame]):
                assert text == "waiting with skill"
                break
        assert {"wire-workflow", "executions", "compact", "goal"} <= commands
        identity = {"turnId": "active-turn", "inputId": "image-input"} if method == "_a13n/steer" else {}
        await rpc.send(
            method,
            id=base + 2,
            sessionId=session,
            prompt=[{"type": "text", "text": "steer now $wire-workflow"}, image],
            **identity,
        )
        frames = []
        expected = {"delivery": "accepted"} if identity else {"outcome": "injected"}
        while not {base + 1, base + 2} <= {frame.get("id") for frame in frames}:
            response = await rpc.receive()
            if response.get("id") == base + 2:
                assert response.get("result") == expected, response
            frames.append(response)
        responses = {frame["id"]: frame for frame in frames if "id" in frame}
        assert responses[base + 1].get("result", {}).get("stopReason") == "end_turn", responses[base + 1]
        assert "steered with image and skill" in _text(frames)


async def _assert_background(rpc, tmp_path):
    setup, _ = await _request(rpc, "session/new", 2, cwd=str(tmp_path), mcpServers=[])
    session = setup["sessionId"]
    await rpc.send("session/prompt", id=3, sessionId=session, prompt=[{"type": "text", "text": "start background"}])
    while (frame := await rpc.receive()).get("id") != 3:
        if frame.get("method") == "session/request_permission":
            permit = next(option["optionId"] for option in frame["params"]["options"] if option["kind"] == "allow_once")
            answer = {
                "jsonrpc": "2.0",
                "id": frame["id"],
                "result": {"outcome": {"outcome": "selected", "optionId": permit}},
            }
            await rpc.send_bytes(json.dumps(answer).encode() + b"\n")
    assert frame["result"]["_meta"][PROFILE]["finalOutput"] == "both started"
    assert (tmp_path / "model-requests").read_text(encoding="utf-8").splitlines() == ["request", "request"]
    (tmp_path / "release-background").touch()
    execution_ids: set[str] = set()
    async with asyncio.timeout(25):
        while len(execution_ids) < 2:
            frame = await rpc.receive()
            params = frame.get("params", {})
            update = params.get("update", {})
            if params.get("sessionId") == session and update.get("title") == "Background result available":
                execution_ids.add(update["_meta"][PROFILE]["executionId"])
    assert (tmp_path / "model-requests").read_text(encoding="utf-8").splitlines() == ["request", "request"]
    result, frames = await _request(
        rpc, "session/prompt", 4, sessionId=session, prompt=[{"type": "text", "text": "/executions"}]
    )
    assert result["stopReason"] == "end_turn" and "succeeded" in _text(frames)
    result, frames = await _request(
        rpc, "session/prompt", 5, sessionId=session, prompt=[{"type": "text", "text": "follow up"}]
    )
    assert result["stopReason"] == "end_turn"
    assert "follow-up shell=1 child=1" in _text(frames)
    result, frames = await _request(
        rpc, "session/prompt", 6, sessionId=session, prompt=[{"type": "text", "text": "follow up again"}]
    )
    assert result["stopReason"] == "end_turn"
    assert "follow-up shell=1 child=1" in _text(frames)


async def _assert_fixture_peer(rpc, tmp_path):
    cwd = str(tmp_path)
    system = {"mode": "append", "content": [{"type": "text", "text": "UNIQUE SYSTEM TEST"}]}
    scope = {"cwd": cwd, "mcpServers": [], "systemPrompt": system}
    setup, _ = await _request(rpc, "session/new", 20, **scope)
    session = setup["sessionId"]
    assert _options(setup)["agent"] == "agent-codex"
    assert not (tmp_path / "peer-started").exists()
    changed, _ = await _request(
        rpc, "session/set_config_option", 21, sessionId=session, configId="agent", value="acp-peer"
    )
    assert _options(changed)["model"] == "default"
    flag = next(key for key, value in _options(changed).items() if value is False)
    assert flag != "agent"
    changed, _ = await _request(rpc, "session/set_config_option", 22, sessionId=session, configId=flag, value=True)
    assert _options(changed)[flag] is True
    options, _ = await _request(rpc, "session/options", 25, cwd=cwd, sessionId=session)
    assert options["_meta"][PROFILE]["peerOptionsKnown"] and _options(options)[flag] is True
    result, frames = await _request(
        rpc, "session/prompt", 23, sessionId=session, prompt=[{"type": "text", "text": "wire catalog"}]
    )
    assert result["stopReason"] == "end_turn"
    peer = json.loads(_text(frames))
    assert peer["peer"] == "ready"
    assert [u["content"]["text"] for u in _updates(frames, "agent_thought_chunk")] == ["Peer-visible reasoning summary"]
    assert json.dumps(peer["systemPrompt"]).count("UNIQUE SYSTEM TEST") == 1
    assert "UNIQUE SYSTEM TEST" not in peer["prompt"]
    async with asyncio.timeout(20):
        while not (
            any("Live selection" in json.dumps(u) for u in _updates(frames, "config_option_update"))
            and any("live-info" in json.dumps(u) for u in _updates(frames, "available_commands_update"))
        ):
            frames.append(await rpc.receive())
    result, frames = await _request(
        rpc,
        "session/load",
        24,
        sessionId=session,
        **scope,
        configOptions=[{"configId": "model", "value": "not-offered"}],
    )
    assert _options(result)[flag] is True
    assert _options(result)["model"] == "default"
    assert [u["content"]["text"] for u in _updates(frames, "agent_thought_chunk")] == ["Peer-visible reasoning summary"]
    async with asyncio.timeout(20):
        while not any(u["entries"][0]["content"] == "Wire plan" for u in _updates(frames, "plan")):
            frames.append(await rpc.receive())
    await _assert_permissions(rpc, session)
    _, frames = await _request(rpc, "session/set_mode", 40, sessionId=session, modeId="goal")
    assert _updates(frames, "current_mode_update")[-1]["currentModeId"] == "goal"
    await rpc.send(
        "session/prompt",
        id=41,
        sessionId=session,
        prompt=[{"type": "image", "data": "aGVsbG8=", "mimeType": "image/png"}],
    )
    missing, _ = await rpc.response(41)
    assert missing["error"]["code"] == -32602
    result, frames = await _request(
        rpc,
        "session/prompt",
        42,
        sessionId=session,
        prompt=[{"type": "text", "text": "/goal start verify wire goal\n  retain  this"}],
    )
    assert result["stopReason"] == "end_turn"
    assert _updates(frames, "current_mode_update")[-1]["currentModeId"] == "normal"
    _, frames = await _request(
        rpc, "session/prompt", 43, sessionId=session, prompt=[{"type": "text", "text": "/goal status"}]
    )
    assert "Goal verified" in _text(frames)
    assert "verify wire goal\n  retain  this" in _text(frames)
    changed, _ = await _request(
        rpc, "session/set_config_option", 44, sessionId=session, configId="agent", value="agent-codex"
    )
    assert _options(changed)["agent"] == "agent-codex"
    result, frames = await _request(
        rpc, "session/prompt", 45, sessionId=session, prompt=[{"type": "text", "text": "model check"}]
    )
    assert result["stopReason"] == "end_turn"
    assert "gpt-5.6-sol high" in _text(frames)
    bridge, _ = await _request(
        rpc,
        "session/new",
        46,
        cwd=cwd,
        mcpServers=_ephemeral_servers(tmp_path),
        configOptions=[{"configId": "agent", "value": "acp-peer"}],
    )
    await _assert_ephemeral_bridge(rpc, bridge["sessionId"])
    await _request(rpc, "session/close", 47, sessionId=bridge["sessionId"])


# Each scenario owns its configs, data roots, and subprocesses, so the Windows
# PR shard can schedule them independently with xdist's loadgroup distributor.
@pytest.mark.xdist_group("acp-stdio-interactive")
@pytest.mark.anyio
async def test_stdio_interactive_native_and_fixture_peer(tmp_path, monkeypatch, migrated_database_template):
    config = await _seed(tmp_path, monkeypatch)
    _native_tools(config, "async")
    _peer_resource(config.parent, sys.executable, [str(_PEER), str(tmp_path / "peer-started")])
    skill = tmp_path / ".agents" / "skills" / "wire-workflow"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(
        "---\nname: wire-workflow\ndescription: Wire test skill.\n---\nWorkflow steps.\n", encoding="utf-8"
    )
    async with _wire(
        config,
        tmp_path,
        migrated_database_template,
        entrypoint=_native_entrypoint(),
        session={"cursors": {}, "notices": {}},
        subagents={},
        elicitation={"form": {}},
        _meta={PROFILE: {"version": 2}},
    ) as rpc:
        await _assert_fixture_peer(rpc, tmp_path)
        await _assert_native_commands(rpc, tmp_path)
        await _assert_question(rpc, tmp_path, "async")
        await _assert_steering(rpc, tmp_path)
        await _assert_background(rpc, tmp_path)


@pytest.mark.xdist_group("acp-stdio-unattended")
@pytest.mark.anyio
async def test_stdio_unattended_peer_has_no_interaction(tmp_path, migrated_database_template):
    marker = tmp_path / "peer-spawned"
    config = _config(tmp_path / "outer", sys.executable, [str(_PEER), str(marker)])
    async with _wire(config, tmp_path, migrated_database_template, unattended=True) as rpc:
        result, _ = await _request(rpc, "session/options", 2, cwd=str(tmp_path))
        assert result["_meta"][PROFILE]["peerOptionsKnown"] is False
        assert not marker.exists()
        result, _ = await _request(rpc, "session/new", 3, cwd=str(tmp_path), mcpServers=[])
        assert marker.exists()
        await _assert_permissions(rpc, result["sessionId"], unattended=True)


@pytest.mark.xdist_group("acp-stdio-loopback")
@pytest.mark.anyio
async def test_nested_stdio_harness_ui_with_no_outer_native_model(tmp_path, monkeypatch, migrated_database_template):
    inner = tmp_path / "inner"
    inner.mkdir()
    inner_config = await _seed(inner, monkeypatch)
    _native_tools(inner_config, "sync")
    config = _config(
        tmp_path / "outer",
        sys.executable,
        [
            *_native_entrypoint()[1:],
            "--config",
            str(inner_config),
            "--data-root",
            str(inner / "data"),
            "--no-update-check",
            "acp",
        ],
    )
    assert not (config.parent / "models").exists()
    _stamp_database(inner / "data", migrated_database_template)
    async with _wire(
        config, tmp_path, migrated_database_template, entrypoint=_NESTED_HOST, elicitation={"form": {}}
    ) as rpc:
        result, _ = await _request(rpc, "session/new", 2, cwd=str(tmp_path), mcpServers=[])
        session = result["sessionId"]
        assert _options(result)["model"] == "default"
        result, _ = await _request(
            rpc, "session/set_config_option", 3, sessionId=session, configId="model", value="default"
        )
        assert _options(result)["model"] == "default"
        result, frames = await _request(
            rpc, "session/prompt", 4, sessionId=session, prompt=[{"type": "text", "text": "model check"}]
        )
        assert result["stopReason"] == "end_turn"
        assert "gpt-5.6-sol high" in _text(frames)
        assert _updates(frames, "cursor_update")
        await _assert_question(rpc, tmp_path, "sync", session=session)


@pytest.mark.xdist_group("acp-stdio-cycle")
@pytest.mark.anyio
async def test_nested_stdio_rejects_a_cycle_on_the_same_data_root(tmp_path, migrated_database_template):
    outer = tmp_path / "outer"
    report = tmp_path / "child-diagnostics"
    command = [
        str(_CLI),
        "--config",
        str(outer / "a13n-harness-ui.yaml"),
        "--data-root",
        str(outer / "data"),
        "--no-update-check",
        "acp",
    ]
    # Preserve the real child process and its inherited ACP transport, but retain
    # stderr so that a normal launch failure cannot satisfy the cycle assertion.
    launcher = f"import subprocess; raise SystemExit(subprocess.run({command!r}, stderr=open({str(report)!r}, 'wb')).returncode)"
    config = _config(outer, sys.executable, ["-c", launcher])
    async with _wire(config, tmp_path, migrated_database_template, entrypoint=_NESTED_HOST) as rpc:
        await rpc.send("session/new", id=2, cwd=str(tmp_path), mcpServers=[])
        reply, _ = await rpc.response(2)
        assert reply["error"]["data"]["code"] == "acp_launch_failed", reply
        assert "Recursive Harness UI ACP instance" in report.read_text(encoding="utf-8")
