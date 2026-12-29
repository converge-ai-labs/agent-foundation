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
from PIL import Image

from .acp_test_support import PROFILE, ProcessRpc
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
        )
    )


def _config(root: Path, command: str, args: list[str]) -> Path:
    _peer_resource(root, command, args)
    config = root / "a13n-harness-ui.yaml"
    config.write_text('schema_version: "1"\ndefaults: {agent: acp-peer}\n')
    return config


@asynccontextmanager
async def _wire(config: Path, workspace: Path, *, unattended: bool = False, entrypoint=None, **capabilities):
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


@pytest.mark.anyio
@pytest.mark.parametrize("unattended", [False, True])
async def test_nested_stdio_fixture_permissions_and_persisted_configuration(tmp_path, unattended):
    marker = tmp_path / "peer-spawned"
    fixture = Path(__file__).parent / "fixtures/inbound_acp_peer.py"
    config = _config(tmp_path / "outer", sys.executable, [str(fixture), str(marker)])
    cwd = str(tmp_path)
    async with _wire(config, tmp_path, unattended=unattended) as rpc:
        result, _ = await _request(rpc, "session/options", 2, cwd=cwd)
        assert result["_meta"][PROFILE]["peerOptionsKnown"] is False
        assert not marker.exists()
        system = {"mode": "append", "content": [{"type": "text", "text": "UNIQUE SYSTEM TEST"}]}
        result, _ = await _request(rpc, "session/new", 3, cwd=cwd, mcpServers=[], systemPrompt=system)
        session = result["sessionId"]
        assert marker.exists()
        assert _options(result)["agent"] == "acp-peer"
        assert _options(result)["model"] == "default"
        flag = next(key for key, value in _options(result).items() if value is False)
        assert flag != "agent"
        result, _ = await _request(rpc, "session/set_config_option", 4, sessionId=session, configId=flag, value=True)
        assert _options(result)[flag] is True
        result, frames = await _request(
            rpc, "session/prompt", 5, sessionId=session, prompt=[{"type": "text", "text": "hello"}]
        )
        assert result["stopReason"] == "end_turn"
        peer = json.loads(_text(frames))
        assert peer["peer"] == "ready"
        assert [u["content"]["text"] for u in _updates(frames, "agent_thought_chunk")] == [
            "Peer-visible reasoning summary"
        ]
        assert json.dumps(peer["systemPrompt"]).count("UNIQUE SYSTEM TEST") == 1
        assert "UNIQUE SYSTEM TEST" not in peer["prompt"]
        for request_id, choice in enumerate(("allow_once", "reject_once", None) if not unattended else (None,), 6):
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
    async with _wire(config, tmp_path, unattended=unattended) as rpc:
        result, frames = await _request(
            rpc, "session/load", 2, cwd=cwd, sessionId=session, mcpServers=[], systemPrompt=system
        )
        assert _options(result)[flag] is True
        assert _options(result)["model"] == "default"
        assert [u["content"]["text"] for u in _updates(frames, "agent_thought_chunk")] == [
            "Peer-visible reasoning summary"
        ]
        async with asyncio.timeout(20):
            while not any(u["entries"][0]["content"] == "Wire plan" for u in _updates(frames, "plan")):
                frames.append(await rpc.receive())


@pytest.mark.anyio
async def test_nested_stdio_harness_ui_with_no_outer_native_model(tmp_path, monkeypatch):
    from .acp_test_support import _FAKE

    inner = tmp_path / "inner"
    inner.mkdir()
    inner_config = await _seed(inner, monkeypatch)
    config = _config(
        tmp_path / "outer",
        sys.executable,
        [
            "-c",
            _FAKE,
            "--config",
            str(inner_config),
            "--data-root",
            str(inner / "data"),
            "--no-update-check",
            "acp",
        ],
    )
    assert not (config.parent / "models").exists()
    async with _wire(config, tmp_path) as rpc:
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
        cursor = next(
            update["cursorId"]
            for frame in frames
            if (update := frame.get("params", {}).get("update", {})).get("sessionUpdate") == "cursor_update"
        )
        fork, _ = await _request(
            rpc, "session/fork", 5, cwd=str(tmp_path), sessionId=session, cursorId=cursor, mcpServers=[]
        )
        assert fork["sessionId"] != session
        for mode, request_id in (("goal", 6), ("normal", 7)):
            _, updates = await _request(rpc, "session/set_mode", request_id, sessionId=fork["sessionId"], modeId=mode)
            assert any(update.get("currentModeId") == mode for update in _updates(updates, "current_mode_update"))
        out, _ = await _request(
            rpc,
            "_session/steering",
            8,
            sessionId=fork["sessionId"],
            prompt=[{"type": "image", "data": "aGVsbG8=", "mimeType": "image/png"}],
        )
        assert out["outcome"] == "promptRequired"


@pytest.mark.anyio
async def test_nested_stdio_rejects_a_cycle_on_the_same_data_root(tmp_path):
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
    async with _wire(config, tmp_path) as rpc:
        await rpc.send("session/new", id=2, cwd=str(tmp_path), mcpServers=[])
        reply, _ = await rpc.response(2)
        assert reply["error"]["data"]["code"] == "acp_launch_failed", reply
        assert "Recursive Harness UI ACP instance" in report.read_text()


@pytest.mark.anyio
async def test_native_stdio_operational_commands_keep_original_exchange(tmp_path, monkeypatch):
    from .acp_test_support import _FAKE

    config = await _seed(tmp_path, monkeypatch)
    async with _wire(
        config, tmp_path, entrypoint=(sys.executable, "-c", _FAKE), _meta={PROFILE: {"version": 2}}
    ) as rpc:
        setup, _ = await _request(rpc, "session/new", 2, cwd=str(tmp_path), mcpServers=[])
        session = setup["sessionId"]
        result, _ = await _request(
            rpc, "session/prompt", 3, sessionId=session, prompt=[{"type": "text", "text": "model check"}]
        )
        assert result["stopReason"] == "end_turn"
        result, frames = await _request(
            rpc, "session/prompt", 4, sessionId=session, prompt=[{"type": "text", "text": "/btw quick side question"}]
        )
        assert result["stopReason"] == "end_turn" and _text(frames)
        result, _ = await _request(
            rpc, "session/prompt", 5, sessionId=session, prompt=[{"type": "text", "text": "/usage subscription"}]
        )
        assert result["_meta"][PROFILE]["data"]["accounts"][0]["provider"] == "codex"
        result, _ = await _request(
            rpc, "session/prompt", 6, sessionId=session, prompt=[{"type": "text", "text": "/compact"}]
        )
        assert result["_meta"][PROFILE]["data"]["status"] == "completed"
        result, _ = await _request(
            rpc, "session/prompt", 7, sessionId=session, prompt=[{"type": "text", "text": "/clear"}]
        )
        assert result["stopReason"] == "end_turn"
        result, frames = await _request(rpc, "session/load", 8, cwd=str(tmp_path), sessionId=session, mcpServers=[])
        assert result["configOptions"]
        history = [frame["params"]["update"] for frame in frames if frame.get("method") == "session/update"]
        prompts = [item["content"]["text"] for item in history if item["sessionUpdate"] == "user_message_chunk"]
        assert prompts == ["model check"]
        assert "gpt-5.6-sol high" in _text(frames)


@pytest.mark.anyio
async def test_nested_stdio_ephemeral_mcp_uses_only_host_bridge_and_elicitation(tmp_path):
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
"""
    )
    fixture = Path(__file__).parent / "fixtures/inbound_acp_peer.py"
    config = _config(tmp_path / "outer", sys.executable, [str(fixture), str(tmp_path / "spawn")])
    cwd = str(tmp_path)
    async with _wire(config, tmp_path, elicitation={"form": {}}) as rpc:
        result, _ = await _request(
            rpc,
            "session/new",
            2,
            cwd=cwd,
            mcpServers=[
                {
                    "name": "ephemeral",
                    "command": sys.executable,
                    "args": [str(script)],
                    "env": [{"name": "HARNESS_TEST_SECRET", "value": "wire-secret"}],
                }
            ],
        )
        session = result["sessionId"]
        await rpc.send("session/prompt", id=3, sessionId=session, prompt=[{"type": "text", "text": "check bridge"}])
        frames = []
        asked = False
        while (frame := await rpc.receive()).get("id") != 3:
            frames.append(frame)
            if frame.get("method") == "elicitation/create":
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


@pytest.mark.anyio
@pytest.mark.parametrize("mode", ["sync", "async"])
async def test_native_stdio_questions_use_elicitation(tmp_path, monkeypatch, mode):
    import yaml

    from .acp_test_support import _FAKE

    config = await _seed(tmp_path, monkeypatch)
    document = yaml.safe_load(config.read_text())
    document["tools"]["ask_user_question_mode"] = mode
    config.write_text(yaml.safe_dump(document))
    adapter = (
        _FAKE.removesuffix("main()\n")
        + """
from pydantic_ai.messages import ToolReturnPart, UserPromptPart
from pydantic_ai.models.function import DeltaToolCall

async def questions(messages, info):
    question = "Which option?"
    history = [part.content for message in messages for part in message.parts if isinstance(part, UserPromptPart)]
    if any("continue" in str(item) for item in history):
        yield "next turn accepted answer" if any("Second" in str(item) for item in history) else "answer missing"
        return
    if not any(isinstance(part, ToolReturnPart) for message in messages for part in message.parts):
        properties = {"questions": [{"question": question, "header": "Option", "options": [
            {"label": "First", "description": "First option"}, {"label": "Second", "description": "Second option"},
        ]}]}
        tool_name = next(tool.name for tool in info.function_tools if tool.name.startswith("ask_user_question"))
        yield {0: DeltaToolCall(name=tool_name, tool_call_id="ask-1", json_args=json.dumps(properties))}
        return
    yield "answer recorded" if "Second" in str(messages[-1]) else "question pending"

codex.SubscriptionCodexModel = lambda *args, **kwargs: FunctionModel(stream_function=questions)
main()
"""
    )
    async with _wire(
        config,
        tmp_path,
        entrypoint=(sys.executable, "-c", adapter),
        elicitation={"form": {}},
        session={"cursors": {}, "notices": {}},
        _meta={PROFILE: {"version": 2}},
    ) as rpc:
        result, _ = await _request(rpc, "session/new", 2, cwd=str(tmp_path), mcpServers=[])
        session = result["sessionId"]
        await rpc.send("session/prompt", id=3, sessionId=session, prompt=[{"type": "text", "text": "ask"}])
        prompt_reply = request = None
        while prompt_reply is None or request is None:
            frame = await rpc.receive()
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
            assert prompt_reply["result"]["_meta"][PROFILE]["finalOutput"] == "answer recorded"
        else:
            assert prompt_reply["result"]["_meta"][PROFILE]["finalOutput"] == "question pending"
            await _answer_form(rpc, request, {"answer": "Second"})
            async with asyncio.timeout(20):
                while True:
                    frame = await rpc.receive()
                    if frame.get("params", {}).get("update", {}).get("title") == "Background result available":
                        break
            status, _ = await _request(rpc, "_a13n/inspect", 4, sessionId=session, sections=["status", "executions"])
            assert status["executions"]["executions"][0]["status"] == "succeeded"
            next_turn, _ = await _request(
                rpc, "session/prompt", 5, sessionId=session, prompt=[{"type": "text", "text": "continue"}]
            )
            assert next_turn["stopReason"] == "end_turn"
            assert next_turn["_meta"][PROFILE]["finalOutput"] == "next turn accepted answer"


async def _answer_form(rpc, request, content):
    result = {"jsonrpc": "2.0", "id": request["id"], "result": {"action": "accept", "content": content}}
    await rpc.send_bytes(json.dumps(result).encode() + b"\n")


@pytest.mark.anyio
async def test_stdio_switch_agents_publish_peer_catalog_and_complete_goal(tmp_path, monkeypatch):
    from .acp_test_support import _FAKE

    config = await _seed(tmp_path, monkeypatch)
    fixture = Path(__file__).parent / "fixtures/inbound_acp_peer.py"
    _peer_resource(config.parent, sys.executable, [str(fixture), str(tmp_path / "peer-started")])
    async with _wire(config, tmp_path, entrypoint=(sys.executable, "-c", _FAKE)) as rpc:
        setup, _ = await _request(rpc, "session/new", 2, cwd=str(tmp_path), mcpServers=[])
        session = setup["sessionId"]
        assert _options(setup)["agent"] == "agent-codex"
        assert not (tmp_path / "peer-started").exists()
        changed, _ = await _request(
            rpc, "session/set_config_option", 3, sessionId=session, configId="agent", value="acp-peer"
        )
        assert _options(changed)["model"] == "default"
        settings = {"sessionId": session}
        result, frames = await _request(
            rpc, "session/prompt", 4, **settings, prompt=[{"type": "text", "text": "wire catalog"}]
        )
        assert result["stopReason"] == "end_turn"
        assert json.loads(_text(frames))["peer"] == "ready"
        async with asyncio.timeout(20):
            while not (
                any("Live selection" in json.dumps(u) for u in _updates(frames, "config_option_update"))
                and any("live-info" in json.dumps(u) for u in _updates(frames, "available_commands_update"))
            ):
                frames.append(await rpc.receive())
        _, frames = await _request(rpc, "session/set_mode", 5, **settings, modeId="goal")
        assert _updates(frames, "current_mode_update")[-1]["currentModeId"] == "goal"
        result, _ = await _request(
            rpc, "session/prompt", 6, **settings, prompt=[{"type": "text", "text": "verify wire goal"}]
        )
        assert result["stopReason"] == "end_turn"
        _, frames = await _request(
            rpc, "session/prompt", 7, **settings, prompt=[{"type": "text", "text": "/goal status"}]
        )
        assert "Goal verified" in _text(frames)
        await _request(rpc, "session/set_mode", 8, **settings, modeId="normal")
        changed, _ = await _request(
            rpc, "session/set_config_option", 9, **settings, configId="agent", value="agent-codex"
        )
        assert _options(changed)["agent"] == "agent-codex"
        result, frames = await _request(
            rpc, "session/prompt", 10, **settings, prompt=[{"type": "text", "text": "model check"}]
        )
        assert result["stopReason"] == "end_turn"
        assert "gpt-5.6-sol high" in _text(frames)


@pytest.mark.anyio
async def test_stdio_active_multimodal_steering_in_both_protocol_profiles(tmp_path, monkeypatch):
    from .acp_test_support import _FAKE

    config = await _seed(tmp_path, monkeypatch)
    skill = tmp_path / ".agents" / "skills" / "wire-workflow"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("---\nname: wire-workflow\ndescription: Wire test skill.\n---\nWorkflow steps.\n")
    adapter = (
        _FAKE.removesuffix("main()\n")
        + """
from pydantic_ai.messages import BinaryContent, UserPromptPart

async def steering(messages, info):
    user = [part.content for message in messages for part in message.parts if isinstance(part, UserPromptPart)]
    history = str(user)
    selected = history.count("<skill-selection")
    if "steer now" not in history:
        yield "waiting with skill" if selected == 1 else "waiting without skill"
        await asyncio.Event().wait()
    media = [part for prompt in user if not isinstance(prompt, str) for part in prompt if isinstance(part, BinaryContent)]
    yield "steered with image and skill" if selected == 2 and any(part.media_type == "image/png" for part in media) else "steering context missing"

codex.SubscriptionCodexModel = lambda *args, **kwargs: FunctionModel(stream_function=steering)
main()
"""
    )
    media = io.BytesIO()
    Image.new("RGB", (2, 2)).save(media, "PNG")
    image = {"type": "image", "mimeType": "image/png", "data": base64.b64encode(media.getvalue()).decode()}
    async with _wire(config, tmp_path, entrypoint=(sys.executable, "-c", adapter)) as rpc:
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


@pytest.mark.anyio
async def test_stdio_shell_and_child_finish_after_prompt_without_starting_a_ghost_run(tmp_path, monkeypatch):
    import yaml

    from .acp_test_support import _FAKE

    config = await _seed(tmp_path, monkeypatch)
    document = yaml.safe_load(config.read_text())
    document["subagents"] = {"include": ["explorer"]}
    config.write_text(yaml.safe_dump(document))
    adapter = (
        _FAKE.removesuffix("main()\n")
        + """
from pydantic_ai.messages import ToolReturnPart, UserPromptPart
from pydantic_ai.models.function import DeltaToolCall

async def background(messages, info):
    tools = {tool.name for tool in info.function_tools}
    if "delegate" not in tools:
        async with asyncio.timeout(20):
            while not Path("release-background").exists():
                await asyncio.sleep(0.05)
        yield "child work is done"
        return
    user = [str(part.content) for message in messages for part in message.parts if isinstance(part, UserPromptPart)]
    calls = {part.tool_call_id for message in messages for part in message.parts if isinstance(part, ToolReturnPart)}
    with Path("model-requests").open("a") as requests:
        requests.write("request\\n")
    if any("follow up" in item for item in user):
        history = "\\n".join(user)
        yield f"follow-up shell={history.count('Tool notification · shell_exec')} child={history.count('Subagent result · explorer')}"
        return
    if "shell-bg" not in calls and "child-bg" not in calls:
        command = "while [ ! -f release-background ]; do sleep 0.05; done; printf 'background command finished'"
        yield {
            0: DeltaToolCall(name="shell_exec", tool_call_id="shell-bg", json_args=json.dumps({"command": command, "execution_timeout_seconds": 25})),
            1: DeltaToolCall(name="delegate", tool_call_id="child-bg", json_args=json.dumps({"subagent_name": "explorer", "prompt": "run detached"})),
        }
        return
    yield "both started"

codex.SubscriptionCodexModel = lambda *args, **kwargs: FunctionModel(stream_function=background)
main()
"""
    )
    async with _wire(
        config, tmp_path, entrypoint=(sys.executable, "-c", adapter), session={"notices": {}}, subagents={}
    ) as rpc:
        setup, _ = await _request(rpc, "session/new", 2, cwd=str(tmp_path), mcpServers=[])
        session = setup["sessionId"]
        await rpc.send("session/prompt", id=3, sessionId=session, prompt=[{"type": "text", "text": "start background"}])
        while (frame := await rpc.receive()).get("id") != 3:
            if frame.get("method") == "session/request_permission":
                permit = next(
                    option["optionId"] for option in frame["params"]["options"] if option["kind"] == "allow_once"
                )
                answer = {
                    "jsonrpc": "2.0",
                    "id": frame["id"],
                    "result": {"outcome": {"outcome": "selected", "optionId": permit}},
                }
                await rpc.send_bytes(json.dumps(answer).encode() + b"\n")
        assert frame["result"]["_meta"][PROFILE]["finalOutput"] == "both started"
        assert (tmp_path / "model-requests").read_text().splitlines() == ["request", "request"]
        (tmp_path / "release-background").touch()
        notices = []
        async with asyncio.timeout(25):
            while len(notices) < 2:
                frame = await rpc.receive()
                update = frame.get("params", {}).get("update", {})
                if update.get("title") == "Background result available":
                    notices.append(update)
        assert (tmp_path / "model-requests").read_text().splitlines() == ["request", "request"]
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
