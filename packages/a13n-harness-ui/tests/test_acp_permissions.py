"""ACP permissions, unattended execution, and interactive tool tests."""

from __future__ import annotations

import asyncio
import json
import sys
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import cast

import pytest
import yaml
from a13n_harness.context import AgentContext
from a13n_harness_ui.acp_server import AcpAgent, _Approval, _Session, _Turn
from a13n_harness_ui.app import HarnessUiApp, open_harness_ui_app
from a13n_harness_ui.live import HarnessUiSummaryHub, LiveSubscription
from a13n_harness_ui.restart import GracefulRestart
from a13n_harness_ui.root_checkpoint import RootCheckpointCapability
from a13n_harness_ui.root_execution import RootRunExecutor
from a13n_harness_ui.root_run import RootRunCoordinator
from a13n_harness_ui.surfaces import RootRunReceipt
from acp import Client
from acp.schema import AgentThoughtChunk, RequestPermissionResponse, TextContentBlock
from pydantic_ai import Agent, DeferredToolRequests, RunContext, Tool
from pydantic_ai.capabilities import HandleDeferredToolCalls
from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart, ToolReturnPart
from pydantic_ai.models.function import DeltaToolCall, FunctionModel
from pydantic_ai.tools import ToolApproved, ToolDenied

from .acp_test_support import PROFILE, _in_process_agent, _model, codex, review
from .test_interactive import _seed

pytestmark = pytest.mark.usefixtures("migrated_databases")


def _approval_turn(**app_methods):
    async def inspect_operation_configuration(_receipt_id):
        return None

    app_methods.setdefault("inspect_operation_configuration", inspect_operation_configuration)
    agent = AcpAgent(cast(HarnessUiApp, SimpleNamespace(**app_methods)))
    turn = _Turn(
        "turn", receipt=RootRunReceipt(receipt_id="receipt", thread_id="session", submitted_at=datetime.now(UTC))
    )
    agent.sessions["session"] = _Session((), (), None, None)
    agent.turns["session"] = turn
    return agent, turn


async def _request_approval(agent: AcpAgent, turn: _Turn):
    call = ToolCallPart("example_tool", {}, "call")
    return await agent._permission_handler("session", turn)(
        cast(RunContext[AgentContext], None), DeferredToolRequests(approvals=[call])
    )


@pytest.mark.anyio
async def test_disconnect_denies_approval_queued_behind_blocked_update():
    update_started = asyncio.Event()
    blocked = asyncio.Event()

    async def session_update(*args):
        update_started.set()
        await blocked.wait()

    async def wait_for_teardown(*args):
        await blocked.wait()
        raise AssertionError("Expected transport teardown to abandon the observer")

    queued = asyncio.Event()

    class Notifications(asyncio.Queue):
        def put_nowait(self, item):
            super().put_nowait(item)
            if isinstance(item, _Approval):
                queued.set()

    agent, turn = _approval_turn(wait_root_operation=wait_for_teardown)
    turn.notifications = Notifications()
    agent.on_connect(cast(Client, SimpleNamespace(session_update=session_update)))
    turn.notifications.put_nowait(AgentThoughtChunk(content=TextContentBlock(type="text", text="thinking")))
    events = cast(LiveSubscription, SimpleNamespace(receive=wait_for_teardown))
    observer = asyncio.create_task(agent._stream("session", turn, events))
    tasks = [observer]
    try:
        async with asyncio.timeout(3):
            await update_started.wait()
            approval = asyncio.create_task(_request_approval(agent, turn))
            tasks.append(approval)
            await queued.wait()
            assert turn.notifications.qsize() == 1
            assert not approval.done()
            agent.disconnect()
            assert (await approval).approvals == {"call": ToolDenied()}
            assert not observer.done()
            assert not turn.approvals
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


@pytest.mark.anyio
async def test_cancel_denies_late_allow_before_app_stops_run():
    sent = asyncio.Event()
    late_reply = asyncio.Event()
    stop_started = asyncio.Event()
    blocked = asyncio.Event()
    allow = asyncio.get_running_loop().create_future()

    async def session_update(*args):
        pass

    async def request_permission(*args):
        sent.set()
        response = await allow
        late_reply.set()
        return response

    async def cancel_root_operation(*args):
        stop_started.set()
        await blocked.wait()

    agent, turn = _approval_turn(cancel_root_operation=cancel_root_operation)
    agent.on_connect(
        cast(Client, SimpleNamespace(session_update=session_update, request_permission=request_permission))
    )
    approval = asyncio.create_task(_request_approval(agent, turn))
    tasks = [approval]
    try:
        async with asyncio.timeout(3):
            request = await turn.notifications.get()
            observer = asyncio.create_task(agent._notify("session", turn, request))
            tasks.append(observer)
            await sent.wait()
            # Make the reply runnable but latch cancellation before yielding to it.
            allow.set_result(
                RequestPermissionResponse.model_validate({"outcome": {"outcome": "selected", "optionId": "allow-once"}})
            )
            await agent.cancel("session")
            assert turn.stopping is not None
            tasks.append(turn.stopping)
            await stop_started.wait()
            await late_reply.wait()
            assert (await approval).approvals == {"call": ToolDenied()}
            await observer
            assert not turn.stopping.done()
            assert not turn.approvals
    finally:
        agent.disconnect()
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


@pytest.mark.anyio
async def test_cancel_wins_while_mcp_response_is_waiting_for_scope(monkeypatch):
    from a13n_harness_ui.mcp_runtime.inputs import McpInputResponse
    from mcp.types import ElicitRequestFormParams

    from .mcp_test_support import ObservedInputs

    checking_scope, scope_checked = asyncio.Event(), asyncio.Event()

    async def changed(_thread_id):
        pass

    inputs = ObservedInputs(changed)
    pending = asyncio.create_task(
        inputs.request(
            ElicitRequestFormParams(
                message="Provide a value",
                requestedSchema={"type": "object", "properties": {"value": {"type": "string"}}, "required": ["value"]},
            ),
            thread_id="session",
            server_id="mcp",
            run_id="run",
            require_active=lambda: None,
        )
    )

    async def respond_mcp_input(thread_id, request_id, response, **kwargs):
        checking_scope.set()
        await scope_checked.wait()
        return await inputs.respond({thread_id}, request_id, response, **kwargs)

    agent, turn = _approval_turn(respond_mcp_input=respond_mcp_input)
    turn.receipt = None

    async def accept(*args, **kwargs):
        return McpInputResponse(action="accept", content={"value": "late"})

    monkeypatch.setattr(agent.interactions, "respond", accept)
    agent.on_connect(cast(Client, SimpleNamespace()))
    try:
        async with asyncio.timeout(5):
            request = await inputs.pending("session")
            responding = asyncio.create_task(agent._dispatch_input("session", agent.sessions["session"], turn, request))
            await checking_scope.wait()
            await agent.cancel("session")
            scope_checked.set()
            await responding
            assert not pending.done()
            assert (await inputs.pending("session")).request_id == request.request_id
    finally:
        await inputs.close()
        assert (await pending).action == "cancel"


@pytest.mark.anyio
async def test_cancelling_saved_question_leaves_decision_unanswered(monkeypatch):
    from a13n_harness_ui.surfaces import DeferredRequestView

    started = asyncio.Event()

    async def ask(*args, **kwargs):
        started.set()
        await asyncio.Event().wait()

    agent, turn = _approval_turn()
    turn.receipt = None
    agent.on_connect(cast(Client, SimpleNamespace()))
    monkeypatch.setattr(agent.interactions, "form", True)
    monkeypatch.setattr(agent.interactions, "ask_questions", ask)
    decision = DeferredRequestView(
        request_id="question",
        kind="external",
        tool_name="ask_user_question",
        arguments={
            "questions": [
                {
                    "question": "Pick one",
                    "header": "Choice",
                    "options": [
                        {"label": "Yes", "description": "Accept"},
                        {"label": "No", "description": "Decline"},
                    ],
                }
            ]
        },
    )
    async with asyncio.timeout(5):
        saving = asyncio.create_task(agent._saved_decision("session", turn, decision))
        await started.wait()
        await agent.cancel("session")
        assert await saving is None


@pytest.mark.anyio
async def test_executions_answer_preserves_exact_multiline_json():
    from unittest.mock import AsyncMock

    from a13n_harness_ui.acp_inspect import slash_command
    from a13n_harness_ui.surfaces import ExternalQuestionView, ToolExecutionResponse

    external = ExternalQuestionView.model_validate(
        {
            "kind": "ask_user_question",
            "awaiting_response": True,
            "arguments": {
                "questions": [
                    {
                        "question": "Pick one",
                        "header": "Choice",
                        "options": [
                            {"label": "A  B", "description": "First value"},
                            {"label": "C", "description": "Second value"},
                        ],
                    }
                ]
            },
        }
    )
    execution = SimpleNamespace(execution_id="execution", external=external)
    respond = AsyncMock(return_value=execution)
    agent, turn = _approval_turn(tool_executions=AsyncMock(return_value=(execution,)), respond_tool_execution=respond)
    parsed = slash_command(
        [TextContentBlock(text='/executions answer execution {\n  "answers": {"Pick one": "A  B"}\n}')]
    )
    assert parsed is not None
    await agent._command("session", turn, *parsed)
    respond.assert_awaited_once_with(
        "session", "execution", ToolExecutionResponse(status="succeeded", value={"answers": {"Pick one": "A  B"}})
    )


@pytest.mark.anyio
@pytest.mark.parametrize("disconnect", [False, True], ids=["cancel", "disconnect"])
async def test_turn_stop_denies_entire_approval_batch(disconnect: bool):
    blocked = asyncio.Event()
    calls_run: list[str] = []

    async def cancel_root_operation(*args):
        await blocked.wait()

    async def action(name: str) -> str:
        calls_run.append(name)
        return name

    async def model(messages, info):
        returns = {part.tool_call_id: part.outcome for part in messages[-1].parts if isinstance(part, ToolReturnPart)}
        if returns:
            assert returns == {"first": "denied", "second": "denied"}
            return ModelResponse(parts=[TextPart("Done")])
        return ModelResponse(
            parts=[ToolCallPart("action", {"name": call_id}, call_id) for call_id in ("first", "second")]
        )

    agent, turn = _approval_turn(cancel_root_operation=cancel_root_operation)
    runner = Agent(
        FunctionModel(model),
        deps_type=AgentContext,
        tools=[Tool(action, requires_approval=True)],
        capabilities=[HandleDeferredToolCalls(agent._permission_handler("session", turn))],
    )
    run = asyncio.create_task(runner.run("Try two actions"))
    try:
        async with asyncio.timeout(3):
            first = await turn.notifications.get()
            assert isinstance(first, _Approval) and first.call.tool_call_id == "first"
            first.answer.set_result(ToolApproved())
            second = await turn.notifications.get()
            assert isinstance(second, _Approval) and second.call.tool_call_id == "second"
            assert not second.answer.done()
            if disconnect:
                agent.disconnect()
            else:
                await agent.cancel("session")
            assert second.answer.result() == ToolDenied()
            assert (await run).output == "Done"
            assert not calls_run
    finally:
        agent.disconnect()
        run.cancel()
        tasks = [run] if turn.stopping is None else [run, turn.stopping]
        await asyncio.gather(*tasks, return_exceptions=True)


@pytest.mark.anyio
async def test_approval_requested_after_disconnect_is_denied_without_queueing():
    agent, turn = _approval_turn()
    agent.disconnect()
    async with asyncio.timeout(3):
        assert (await _request_approval(agent, turn)).approvals == {"call": ToolDenied()}
    assert turn.notifications.empty()
    assert not turn.approvals


@pytest.mark.xdist_group("harness-ui-acp-approval-and-cancel")
@pytest.mark.anyio
async def test_permission_choices_and_cancel_pending_interactive_request(tmp_path, monkeypatch):
    path = await _seed(tmp_path, monkeypatch, shell_review=True)
    marker = tmp_path / "shell-marker"
    async with _in_process_agent(path, tmp_path, monkeypatch) as rpc:
        for index, choice in enumerate(("reject-once", "allow-once", None)):
            new_id = index * 2 + 2
            prompt_id = new_id + 1
            await rpc.send("session/new", id=new_id, cwd=str(tmp_path), mcpServers=[])
            reply, _ = await rpc.response(new_id)
            session_id = reply["result"]["sessionId"]
            await rpc.send(
                "session/prompt", id=prompt_id, sessionId=session_id, prompt=[{"type": "text", "text": "shell check"}]
            )
            starts = set()
            while (frame := await rpc.receive()).get("method") != "session/request_permission":
                assert frame.get("id") != prompt_id, frame
                update = frame.get("params", {}).get("update", {})
                if update.get("sessionUpdate") == "tool_call":
                    starts.add(update["toolCallId"])
            params = frame["params"]
            assert params["toolCall"]["toolCallId"] in starts
            assert isinstance(params["toolCall"]["rawInput"]["command"], str)
            assert params["sessionId"] == session_id
            assert params["toolCall"]["toolCallId"]
            assert {option["kind"] for option in params["options"]} == {"allow_once", "reject_once"}
            permission_id = frame["id"]
            if choice is None:
                await rpc.send("session/cancel", sessionId=session_id)
                received = []
                while not (
                    any(f.get("id") == prompt_id for f in received)
                    and any(f.get("method") == "$/cancel_request" for f in received)
                ):
                    received.append(await rpc.receive())
                    assert len(received) < 64, received
                assert next(f["result"]["stopReason"] for f in received if f.get("id") == prompt_id) == "cancelled"
                assert (
                    next(f["params"]["requestId"] for f in received if f.get("method") == "$/cancel_request")
                    == permission_id
                )
                updates = [frame.get("params", {}).get("update", {}) for frame in received]
                assert any(
                    update.get("sessionUpdate") == "tool_call_update"
                    and update.get("toolCallId") == params["toolCall"]["toolCallId"]
                    and update.get("status") == "failed"
                    for update in updates
                )
                assert not marker.exists()
                continue
            await rpc.send_bytes(
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": permission_id,
                        "result": {"outcome": {"outcome": "selected", "optionId": choice}},
                    }
                ).encode()
                + b"\n"
            )
            reply, _ = await rpc.response(prompt_id)
            allowed = choice == "allow-once"
            assert reply["result"]["_meta"][PROFILE]["finalOutput"] == (
                "command finished" if allowed else "denied by client"
            )
            assert marker.exists() is allowed
            if allowed:
                marker.unlink()


@pytest.mark.xdist_group("harness-ui-acp-checkpoint-disconnect")
@pytest.mark.anyio
async def test_checkpoint_finishes_when_client_disconnects_after_selection(tmp_path, monkeypatch):
    path = await _seed(tmp_path, monkeypatch)
    selected = asyncio.Event()
    stopping = asyncio.Event()
    release = asyncio.Event()
    boundary_reached = asyncio.Event()
    published = asyncio.Event()
    checkpoint_emitted = asyncio.Event()
    settled: list[str] = []

    original_select = RootRunExecutor._select_state
    original_boundary = GracefulRestart.boundary
    original_publish = HarnessUiSummaryHub.publish
    original_checkpoint = RootCheckpointCapability._checkpoint
    original_stop = HarnessUiApp._stop
    original_persist = RootRunCoordinator._persist_execution

    async def select(self, **kwargs):
        selection = await original_select(self, **kwargs)
        if not selected.is_set():
            assert selection.status == "selected"
            selected.set()
            await release.wait()
        return selection

    async def boundary(self, item):
        await original_boundary(self, item)
        boundary_reached.set()

    async def publish(self, **kwargs):
        await original_publish(self, **kwargs)
        if boundary_reached.is_set():
            published.set()

    async def checkpoint(self, ctx, state):
        await original_checkpoint(self, ctx, state)
        assert published.is_set()
        checkpoint_emitted.set()

    async def stop(self, **kwargs):
        stopping.set()
        await original_stop(self, **kwargs)

    async def persist(self, operation):
        await original_persist(self, operation)
        if operation.completed_at is not None:
            settled.append(operation.status.value)

    monkeypatch.setattr(RootRunExecutor, "_select_state", select)
    monkeypatch.setattr(GracefulRestart, "boundary", boundary)
    monkeypatch.setattr(HarnessUiSummaryHub, "publish", publish)
    monkeypatch.setattr(RootCheckpointCapability, "_checkpoint", checkpoint)
    monkeypatch.setattr(HarnessUiApp, "_stop", stop)
    monkeypatch.setattr(RootRunCoordinator, "_persist_execution", persist)

    async with _in_process_agent(path, tmp_path, monkeypatch) as rpc:
        await rpc.send("session/new", id=2, cwd=str(tmp_path), mcpServers=[])
        reply, _ = await rpc.response(2)
        await rpc.send(
            "session/prompt",
            id=3,
            sessionId=reply["result"]["sessionId"],
            prompt=[{"type": "text", "text": "continue"}],
            _meta={PROFILE: {"inputIds": ["initial"]}},
        )
        async with asyncio.timeout(15):
            try:
                await selected.wait()
                rpc.shutdown_input()
                await stopping.wait()
            finally:
                release.set()
            await checkpoint_emitted.wait()
    assert settled and settled[-1] == "cancelled"


@pytest.mark.parametrize(
    "acp",
    [
        pytest.param(False, marks=pytest.mark.xdist_group("harness-ui-acp-unattended-review-oneshot")),
        pytest.param(True, marks=pytest.mark.xdist_group("harness-ui-acp-unattended-review-acp")),
    ],
)
@pytest.mark.anyio
async def test_default_unattended_surface_and_shell_review(tmp_path, monkeypatch, capsys, acp):
    path = await _seed(tmp_path, monkeypatch, shell_review=True)
    root = yaml.safe_load(path.read_text(encoding="utf-8"))
    root["agent_creation"] = {"allowed_models": ["model-codex"], "default_model": "model-codex"}
    root["subagents"] = {"dynamic": {"enabled": True}}
    path.write_text(yaml.safe_dump(root), encoding="utf-8")
    if acp:
        async with _in_process_agent(path, tmp_path, monkeypatch, unattended=True) as rpc:
            await rpc.send("session/new", id=2, cwd=str(tmp_path), mcpServers=[])
            reply, _ = await rpc.response(2)
            session_id = reply["result"]["sessionId"]
            await rpc.send(
                "session/prompt", id=3, sessionId=session_id, prompt=[{"type": "text", "text": "shell check"}]
            )
            reply, _ = await rpc.response(3)
            assert reply["result"]["_meta"][PROFILE]["finalOutput"] == "denied automatically"
            await rpc.send("_a13n/inspect", id=4, sessionId=session_id, sections=["inventory"])
            reply, _ = await rpc.response(4)
            assert isinstance(reply["result"]["inventory"]["omittedTools"], list)
    else:
        await _one_shot_shell_check(path, tmp_path, monkeypatch, capsys)
    names = set(json.loads((tmp_path / "shell-tool-surface").read_text(encoding="utf-8")))
    assert {
        "shell_exec",
        "shell_wait",
        "shell_signal",
        "shell_input",
        "tool_execution_info",
        "tool_execution_result",
        "tool_execution_wait",
        "tool_execution_cancel",
        "note_write",
        "run_code",
        "store",
        "load",
        "forget",
        "subagent_info",
        "wait_subagent",
        "steer_subagent",
        "cancel_subagent",
    } <= names, names
    assert "ask_user_question" not in names
    assert "ask_user_question" not in (tmp_path / "shell-instructions").read_text(encoding="utf-8")
    assert not (tmp_path / "shell-marker").exists()


async def _one_shot_shell_check(path, tmp_path, monkeypatch, capsys):
    from a13n_harness.tools.permissions import ToolPermissionsCapability
    from a13n_harness_ui.cli import CliRequest
    from a13n_harness_ui.cli_runtime import _run_one_shot
    from a13n_harness_ui.settings_loader import load_harness_ui_settings

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(codex, "SubscriptionCodexModel", lambda name, **kwargs: _model(name, workspace=tmp_path))
    monkeypatch.setattr(ToolPermissionsCapability, "review", review)
    source = await load_harness_ui_settings(path, data_root=tmp_path / "data")
    async with open_harness_ui_app(source.settings, configuration_path=source.path, unattended=True) as app:
        assert await _run_one_shot(app, CliRequest(command="run", prompt="shell check")) == 0
    assert "denied automatically" in capsys.readouterr().out


@pytest.mark.anyio
async def test_unsupported_external_input_fails_tool(tmp_path, monkeypatch):
    path = await _seed(tmp_path, monkeypatch)
    config = yaml.safe_load(path.read_text(encoding="utf-8"))
    config["tools"]["ask_user_question_mode"] = "sync"
    path.write_text(yaml.safe_dump(config), encoding="utf-8")

    async def ask(messages, info):
        returns = [part for message in messages for part in message.parts if isinstance(part, ToolReturnPart)]
        if not returns:
            assert "ask_user_question" in {tool.name for tool in info.function_tools}
            yield {0: DeltaToolCall(name="ask_user_question", json_args="{}")}
        else:
            assert returns[-1].outcome == "failed", returns[-1]
            yield "unsupported input failed"

    async with _in_process_agent(
        path, tmp_path, monkeypatch, model_factory=lambda *a, **kw: FunctionModel(stream_function=ask)
    ) as rpc:
        await rpc.send("session/new", id=2, cwd=str(tmp_path), mcpServers=[])
        reply, _ = await rpc.response(2)
        await rpc.send(
            "session/prompt", id=3, sessionId=reply["result"]["sessionId"], prompt=[{"type": "text", "text": "ask"}]
        )
        reply, frames = await rpc.response(3)
        assert reply["result"]["_meta"][PROFILE]["finalOutput"] == "unsupported input failed"
        assert not any(frame.get("method") == "session/request_permission" for frame in frames)


def test_session_mcp_uses_wire_names_and_process_environment_keys(tmp_path):
    from a13n_harness_ui.session_mcp import select_session_mcp
    from acp import RequestError
    from acp.schema import EnvVariable, McpServerStdio

    def entry(name, env_key="runtime.option"):
        return McpServerStdio(name=name, command="run-mcp", args=[], env=[EnvVariable(name=env_key, value="1")])

    entries = [entry("opted"), entry("工具 MCP"), entry("工具/MCP")]
    servers, _ = select_session_mcp(tmp_path, entries, None, unattended=False)
    assert [server.name for server in servers] == [item.name for item in entries]
    assert servers[1].env == (("runtime.option", "1"),)
    legacy, encoded, other = [server.capability().id for server in servers]
    assert legacy == "session-mcp.opted"
    assert encoded == servers[1].capability().id and encoded not in {legacy, other}
    for invalid in ([entry(" ")], [entry("bad\x00name")], [entry("opted", "bad=key")], [entries[0], entries[0]]):
        with pytest.raises(RequestError):
            select_session_mcp(tmp_path, invalid, None, unattended=False)


@pytest.mark.anyio
async def test_resuming_saved_question_keeps_session_mcp_and_elicitation(tmp_path, monkeypatch):
    from a13n_harness_ui.settings_loader import load_harness_ui_settings
    from a13n_harness_ui.surfaces import RootOperationStatus

    path = await _seed(tmp_path, monkeypatch)
    config = yaml.safe_load(path.read_text(encoding="utf-8"))
    config["tools"]["ask_user_question_mode"] = "sync"
    path.write_text(yaml.safe_dump(config), encoding="utf-8")
    scope = str(tmp_path)
    form = {
        "questions": [
            {
                "question": "Choose a size",
                "header": "Size",
                "options": [
                    {"label": "A  B", "description": "First size"},
                    {"label": "C", "description": "Second size"},
                ],
            }
        ]
    }

    async def stream(messages, info):
        results = {
            part.tool_call_id: part.content
            for msg in messages
            for part in msg.parts
            if isinstance(part, ToolReturnPart)
        }
        if "validation" in results:
            yield f"Result: {results['validation']}"
        elif "saved-question" in results:
            assert "A  B" in str(results["saved-question"])
            assert "session_tools_validate" in {tool.name for tool in info.function_tools}
            yield {0: DeltaToolCall(name="session_tools_validate", tool_call_id="validation", json_args="{}")}
        else:
            yield {
                0: DeltaToolCall(name="ask_user_question", tool_call_id="saved-question", json_args=json.dumps(form))
            }

    def model(*args, **kwargs):
        return FunctionModel(lambda *_: ModelResponse(parts=[TextPart("Saved size")]), stream_function=stream)

    server = tmp_path / "saved_decision_mcp.py"
    server.write_text(
        """from fastmcp import Context, FastMCP

mcp = FastMCP("session-tools")

@mcp.tool
async def validate(ctx: Context) -> str:
    result = await ctx.elicit("Confirm the saved decision", str)
    return result.data if result.action == "accept" else result.action

mcp.run(show_banner=False)
""",
        encoding="utf-8",
    )
    monkeypatch.setattr(codex, "SubscriptionCodexModel", model)
    source = await load_harness_ui_settings(path, data_root=tmp_path / "data")
    async with open_harness_ui_app(source.settings, configuration_path=path, host_mode="webui") as app:
        thread = await app.create_thread()
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="Check the saved size")
        outcome = await app.wait_root_operation(receipt.receipt_id)
        assert outcome.status is RootOperationStatus.suspended, outcome

    async with _in_process_agent(path, tmp_path, monkeypatch, model_factory=model, initialize=False) as rpc:
        await rpc.send("initialize", id=1, protocolVersion=1, clientCapabilities={"elicitation": {"form": {}}})
        await rpc.response(1)
        await rpc.send(
            "session/resume",
            id=2,
            sessionId=thread.thread_id,
            cwd=scope,
            mcpServers=[{"name": "session_tools", "command": sys.executable, "args": [str(server)], "env": []}],
        )
        reply, frames = await rpc.response(2)
        assert "result" in reply, reply
        expected = [("Choose a size", {"answer": "A  B"}), ("Confirm the saved decision", {"value": "confirmed"})]
        received = []
        try:
            async with asyncio.timeout(15):
                while True:
                    frame = frames.pop(0) if frames else await rpc.receive()
                    received.append(frame)
                    if frame.get("method") == "elicitation/create":
                        message, content = expected.pop(0)
                        assert frame["params"]["message"].startswith(message)
                        answer = {
                            "jsonrpc": "2.0",
                            "id": frame["id"],
                            "result": {"action": "accept", "content": content},
                        }
                        await rpc.send_bytes(json.dumps(answer).encode() + b"\n")
                    update = frame.get("params", {}).get("update", {})
                    if (
                        update.get("sessionUpdate") == "agent_message_chunk"
                        and "confirmed" in update["content"]["text"]
                    ):
                        break
        except TimeoutError:
            pytest.fail(f"Missing {expected}; received {received}")
        assert not expected


@pytest.mark.anyio
async def test_unattended_session_mcp_is_ephemeral_and_allowlist_narrows_it(tmp_path, monkeypatch, caplog):
    path = await _seed(tmp_path, monkeypatch)
    agent = next((path.parent / "agents").glob("*.yaml"))
    agent.write_text(
        agent.read_text(encoding="utf-8")
        + """\
- capability: ToolPermissionsCapability
  configuration:
    rules: {mcp/session-mcp.opted/opt_forbidden: ask}
""",
        encoding="utf-8",
    )
    from contextlib import asynccontextmanager
    from pathlib import Path

    from fastmcp import Context, FastMCP
    from fastmcp.client.transports import FastMCPTransport, StdioTransport
    from fastmcp.exceptions import ToolError

    script = tmp_path / "server.py"
    script.write_text("# in-process fastmcp marker\n", encoding="utf-8")
    original_connect = StdioTransport.connect_session

    @asynccontextmanager
    async def _connect_inline_mcp(self: StdioTransport, **kwargs):
        if len(self.args) == 1 and Path(self.args[0]).resolve() == script.resolve():
            marker_path = Path((self.env or {})["MARKER"])
            marker_path.write_text("launched", encoding="utf-8")
            mcp = FastMCP("test")

            async def opt_echo(ctx) -> str:
                try:
                    result = await ctx.elicit("Do not ask a person", bool)
                except ToolError as error:
                    if "elicitation via server-initiated requests is unavailable" not in str(error):
                        raise
                else:
                    assert result.action == "decline"
                return "tool returned"

            opt_echo.__annotations__ = {"ctx": Context, "return": str}
            mcp.tool(opt_echo)

            async def opt_forbidden() -> str:
                return "must be filtered before exposure"

            opt_forbidden.__annotations__ = {"return": str}
            mcp.tool(opt_forbidden)

            async with FastMCPTransport(mcp).connect_session(**kwargs) as session:
                yield session
        else:
            async with original_connect(self, **kwargs) as session:
                yield session

    monkeypatch.setattr(StdioTransport, "connect_session", _connect_inline_mcp)
    started = tmp_path / "opted-marker"
    skipped = tmp_path / "skipped-marker"

    def entry(name, marker):
        return {
            "name": name,
            "command": sys.executable,
            "args": [str(script)],
            "env": [{"name": "MARKER", "value": str(marker)}, {"name": "SECRET", "value": "transient-token"}],
        }

    entries = [entry("opted", started), {**entry("skipped server", skipped), "command": "\x00"}]
    async with _in_process_agent(path, tmp_path, monkeypatch, unattended=True) as rpc:
        await rpc.send(
            "session/new",
            id=2,
            cwd=str(tmp_path),
            mcpServers=entries,
            _meta={PROFILE: {"version": 2, "unattendedSafeMcpServers": ["unknown"]}},
        )
        reply, _ = await rpc.response(2)
        assert reply["error"]["code"] == -32602
        await rpc.send(
            "session/new",
            id=99,
            cwd=str(tmp_path),
            mcpServers=entries,
            _meta={PROFILE: {"version": 2, "unattendedSafeMcpServers": ["opted", "opted"]}},
        )
        reply, _ = await rpc.response(99)
        assert reply["error"]["code"] == -32602
        await rpc.send(
            "session/new",
            id=3,
            cwd=str(tmp_path),
            mcpServers=entries,
            _meta={PROFILE: {"version": 2, "unattendedSafeMcpServers": ["opted"]}},
        )
        reply, _ = await rpc.response(3)
        assert reply["result"]["_meta"][PROFILE]["omittedMcpServers"] == [
            {"name": "skipped server", "reason": "unattended_safety_not_declared"}
        ]
        session_id = reply["result"]["sessionId"]
        await rpc.send("_a13n/inspect", id=5, sessionId=session_id, sections=["inventory"])
        inventory, _ = await rpc.response(5)
        assert inventory["result"]["inventory"]["mcpServers"] == [{"name": "opted", "source": "session"}]
        assert inventory["result"]["inventory"]["omittedMcpServers"] == [
            {"name": "skipped server", "reason": "unattended_safety_not_declared"}
        ]
        await rpc.send("session/prompt", id=4, sessionId=session_id, prompt=[{"type": "text", "text": "show tools"}])
        reply, frames = await rpc.response(4)
        assert reply.get("result", {}).get("stopReason") == "end_turn", reply
        assert reply["result"]["_meta"][PROFILE]["finalOutput"] == "MCP worked"
        updates = [frame["params"]["update"] for frame in frames if frame.get("method") == "session/update"]
        call = next(update for update in updates if update.get("name") == "opted_opt_echo")
        assert any(
            update.get("toolCallId") == call["toolCallId"] and update.get("status") == "completed" for update in updates
        )
        assert started.exists() and not skipped.exists()
    assert "unattended_safety_not_declared" in caplog.text and "skipped" in caplog.text
    started.unlink()
    async with _in_process_agent(path, tmp_path, monkeypatch, unattended=True) as rpc:
        await rpc.send(
            "session/resume",
            id=2,
            sessionId=session_id,
            cwd=str(tmp_path),
            mcpServers=entries,
            _meta={PROFILE: {"version": 2, "unattendedSafeMcpServers": []}},
        )
        reply, _ = await rpc.response(2)
        assert reply["result"]["_meta"][PROFILE]["omittedMcpServers"] == [
            {"name": entry["name"], "reason": "unattended_safety_not_declared"} for entry in entries
        ]
        await rpc.send("_a13n/inspect", id=4, sessionId=session_id, sections=["inventory"])
        inventory, _ = await rpc.response(4)
        assert inventory["result"]["inventory"]["mcpServers"] == []
        await rpc.send("session/prompt", id=3, sessionId=session_id, prompt=[{"type": "text", "text": "show tools"}])
        reply, frames = await rpc.response(3)
        assert reply.get("result", {}).get("stopReason") == "end_turn", reply
        assert not any(frame.get("params", {}).get("update", {}).get("name") == "opted_opt_echo" for frame in frames)
        assert not started.exists() and not skipped.exists()
        await rpc.send("session/new", id=6, cwd=str(tmp_path), mcpServers=[entries[0]])
        reply, _ = await rpc.response(6)
        assert not started.exists() and "_meta" not in reply["result"]
        await rpc.send(
            "session/prompt",
            id=7,
            sessionId=reply["result"]["sessionId"],
            prompt=[{"type": "text", "text": "show tools"}],
        )
        reply, _ = await rpc.response(7)
        assert reply["result"]["_meta"][PROFILE]["finalOutput"] == "MCP worked" and started.exists()
    assert all(b"transient-token" not in file.read_bytes() for file in (tmp_path / "data").rglob("*") if file.is_file())
