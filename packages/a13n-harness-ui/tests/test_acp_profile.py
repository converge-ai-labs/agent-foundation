"""Profile v2 behavior through the production Python ACP SDK transport."""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from decimal import Decimal

import httpx2
import pytest
from a13n_harness_ui.app import HarnessUiApp
from pydantic_ai.messages import ToolReturnPart, UserPromptPart
from pydantic_ai.models.function import DeltaThinkingPart, DeltaToolCall, FunctionModel

from .acp_test_support import PROFILE, _in_process_agent
from .test_interactive import _seed

pytestmark = pytest.mark.usefixtures("migrated_databases")
COMMANDS = ("status", "context", "usage", "tools", "work", "subagents", "executions", "config")
SECTIONS = ("status", "context", "usage", "inventory", "work", "subagents", "executions", "config")


def _text(text):
    return [{"type": "text", "text": text}]


def _updates(frames, kind):
    return [
        frame["params"]["update"]
        for frame in frames
        if frame.get("method") == "session/update" and frame["params"]["update"]["sessionUpdate"] == kind
    ]


async def _init(rpc, **flags):
    await rpc.send(
        "initialize",
        id=1,
        protocolVersion=1,
        clientCapabilities={
            "_meta": {PROFILE: {"version": 2, **flags}},
        },
    )
    reply, frames = await rpc.response(1)
    assert not frames
    assert reply["result"]["protocolVersion"] == 1
    return reply["result"]["_meta"][PROFILE]


async def _check_setup(rpc, session_id, *, commands):
    if commands:
        update = await rpc.receive()
        assert update["params"]["sessionId"] == session_id
        names = [cmd["name"] for cmd in _updates([update], "available_commands_update")[0]["availableCommands"]]
        assert names[: len(COMMANDS) + 5] == [*COMMANDS, "ps", "clear", "goal", "btw", "compact"]
        assert "harness-ui-configuration" in names
    update = await rpc.receive()
    assert update["params"]["sessionId"] == session_id
    info = _updates([update], "session_info_update")[0]
    assert info["updatedAt"]
    return info


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("unattended", "flags", "commands"), [(False, {}, True), (True, {}, False), (True, {"slashCommands": True}, True)]
)
async def test_sdk_session_setup_follows_new_and_resume_responses(tmp_path, monkeypatch, unattended, flags, commands):
    path = await _seed(tmp_path, monkeypatch)
    async with _in_process_agent(path, tmp_path, monkeypatch, unattended=unattended, initialize=False) as rpc:
        profile = await _init(rpc, **flags)
        assert profile["version"] == 2 and profile["unattended"] is unattended
        assert {"inspect", "events", "slash_commands", "subagents"} <= set(profile["features"])
        await rpc.send("session/new", id=2, cwd=str(tmp_path), mcpServers=[])
        reply, frames = await rpc.response(2)
        assert not frames, "no session update can precede the response containing its ID"
        session_id = reply["result"]["sessionId"]
        await _check_setup(rpc, session_id, commands=commands)
        await rpc.send("session/resume", id=3, sessionId=session_id, cwd=str(tmp_path), mcpServers=[])
        reply, frames = await rpc.response(3)
        assert "result" in reply and not frames
        await _check_setup(rpc, session_id, commands=commands)


@pytest.mark.anyio
async def test_load_replays_visible_history_and_plan_keeps_saved_tasks(tmp_path, monkeypatch):
    path = await _seed(tmp_path, monkeypatch)
    calls = 0
    task_id = None

    async def stream(messages, info):
        nonlocal calls
        calls += 1
        if calls == 1:
            create = {
                index: DeltaToolCall(
                    name="task_create",
                    json_args=json.dumps({"subject": name, "description": "Track the task"}),
                    tool_call_id="create-" + name,
                )
                for index, name in enumerate(("A", "B"))
            }
            create[2] = DeltaToolCall(name="task_create", json_args="{}", tool_call_id="invalid")
            yield create
        elif calls == 3:
            yield {
                0: DeltaToolCall(name="task_update", json_args=json.dumps({"task_id": task_id, "status": "completed"}))
            }
        else:
            yield "done"

    def model_factory(*args, **kwargs):
        return FunctionModel(stream_function=stream)

    cwd = str(tmp_path.resolve())
    async with _in_process_agent(path, tmp_path, monkeypatch, model_factory=model_factory) as rpc:
        await rpc.send("session/new", id=2, cwd=cwd, mcpServers=[])
        session_id = (await rpc.response(2))[0]["result"]["sessionId"]
        await rpc.send("session/prompt", id=3, sessionId=session_id, prompt=_text("create tasks"))
        reply, frames = await rpc.response(3)
        assert reply["result"]["stopReason"] == "end_turn"
        first_plan = _updates(frames, "plan")[-1]["entries"]
        task_id = next(item["_meta"][PROFILE]["taskId"] for item in first_plan if item["content"] == "A")

    async with _in_process_agent(path, tmp_path, monkeypatch, model_factory=model_factory) as rpc:
        await rpc.send("session/load", id=2, sessionId=session_id, cwd=cwd, mcpServers=[])
        reply, frames = await rpc.response(2)
        assert reply["result"]["configOptions"]
        updates = [frame["params"]["update"] for frame in frames if frame["method"] == "session/update"]
        assert all(frame["params"]["sessionId"] == session_id for frame in frames)
        assert updates[0]["sessionUpdate"] == "user_message_chunk" and updates[0]["content"]["text"] == "create tasks"
        assert updates[-1]["sessionUpdate"] == "agent_message_chunk" and updates[-1]["content"]["text"] == "done"
        assert {u["toolCallId"] for u in updates if u["sessionUpdate"] == "tool_call"} == {
            "create-A",
            "create-B",
            "invalid",
        }
        assert {u["toolCallId"]: u["status"] for u in updates if u["sessionUpdate"] == "tool_call_update"} == {
            "create-A": "completed",
            "create-B": "completed",
            "invalid": "failed",
        }
        await _check_setup(rpc, session_id, commands=True)
        (restored,) = _updates([await rpc.receive()], "plan")
        assert {item["content"]: item["status"] for item in restored["entries"]} == {"A": "pending", "B": "pending"}
        await rpc.send("session/prompt", id=3, sessionId=session_id, prompt=_text("finish task A"))
        reply, frames = await rpc.response(3)
        assert reply["result"]["stopReason"] == "end_turn"
        (plan,) = _updates(frames, "plan")
        assert {item["content"]: item["status"] for item in plan["entries"]} == {"A": "completed", "B": "pending"}


@pytest.mark.anyio
async def test_all_slash_commands_are_ephemeral_and_inspection_can_read_during_model(tmp_path, monkeypatch):
    path = await _seed(tmp_path, monkeypatch)
    started, release = asyncio.Event(), asyncio.Event()
    prompts = []

    async def stream(messages, info):
        prompts.extend(p.content for m in messages for p in m.parts if isinstance(p, UserPromptPart))
        started.set()
        await release.wait()
        yield "model reply"

    async with _in_process_agent(
        path, tmp_path, monkeypatch, model_factory=lambda *a, **k: FunctionModel(stream_function=stream)
    ) as rpc:
        await rpc.send("session/new", id=2, cwd=str(tmp_path), mcpServers=[])
        session_id = (await rpc.response(2))[0]["result"]["sessionId"]
        await _check_setup(rpc, session_id, commands=True)
        await rpc.send("_a13n/inspect", id=3, sessionId=session_id, sections=list(SECTIONS), transcript={"limit": 1})
        snapshots = (await rpc.response(3))[0]["result"]
        assert set(snapshots) == {*SECTIONS, "transcript"}
        assert snapshots["status"]["activeRun"] is None
        args = ("", "", " root", "", "", "", " 2", "")
        for request_id, (name, section, arg) in enumerate(zip(COMMANDS, SECTIONS, args, strict=True), start=4):
            await rpc.send("session/prompt", id=request_id, sessionId=session_id, prompt=_text(f"/{name}{arg}"))
            reply, frames = await rpc.response(request_id)
            assert reply["result"]["stopReason"] == "end_turn", reply
            meta = reply["result"]["_meta"][PROFILE]
            assert meta["ephemeral"] is True and meta["command"] == name
            assert meta["data"] == snapshots[section] or name in {"usage", "executions"}
            chunks = _updates(frames, "agent_message_chunk")
            assert chunks and all(chunk["messageId"] for chunk in chunks)
            assert all("messageId" not in chunk.get("_meta", {}).get(PROFILE, {}) for chunk in chunks)
            assert "".join(chunk["content"]["text"] for chunk in chunks).strip()
        assert not prompts
        await rpc.send("_a13n/inspect", id=12, sessionId=session_id, sections=["status"], transcript={"limit": 1})
        final = (await rpc.response(12))[0]["result"]
        assert final["status"] == snapshots["status"] and final["transcript"] == snapshots["transcript"]
        await rpc.send("session/prompt", id=13, sessionId=session_id, prompt=_text("/unknown untouched"))
        async with asyncio.timeout(10):
            await started.wait()
        await rpc.send("_a13n/inspect", id=14, sessionId=session_id, sections=["status", "context"], transcript={})
        active = (await rpc.response(14))[0]["result"]
        assert active["status"]["activeRun"]["status"] == "running"
        await rpc.send("session/prompt", id=15, sessionId=session_id, prompt=_text("/status"))
        assert "error" in (await rpc.response(15))[0]
        release.set()
        reply, frames = await rpc.response(13)
        assert reply["result"]["stopReason"] == "end_turn"
        assert sum(str(prompt).count("/unknown untouched") for prompt in prompts) == 1, prompts
        assert not any(
            isinstance(prompt, str) and prompt.startswith(tuple(f"/{name}" for name in COMMANDS)) for prompt in prompts
        )
        assert _updates(frames, "agent_message_chunk")[-1]["messageId"]
        await rpc.send("_a13n/inspect", id=16, sessionId=session_id, transcript={"limit": 1})
        page = (await rpc.response(16))[0]["result"]["transcript"]
        assert (
            page["entries"]
            and page["continuationId"] == reply["result"]["_meta"][PROFILE]["finalMessage"]["continuationId"]
        )
        await rpc.send("_a13n/inspect", id=17, sessionId=session_id, childOutput={"executionId": "foreign-child"})
        assert "error" in (await rpc.response(17))[0]


@pytest.mark.anyio
async def test_compaction_completion_clears_context_measured_while_compacting():
    from types import SimpleNamespace
    from typing import cast
    from unittest.mock import AsyncMock

    from a13n_harness.events import UsageReportPayload
    from a13n_harness_ui.acp_server import AcpAgent, _Turn
    from a13n_harness_ui.surfaces import ContextUsageView, PeerSessionCost
    from acp import Client

    from .test_thread_usage import _model

    session_id = "thread-test"
    record = _model(1)
    context = ContextUsageView(
        thread_id=session_id, record_id=record.record_id, latest_request_tokens=120, context_window=1000
    )
    agent = AcpAgent(cast(HarnessUiApp, SimpleNamespace(context_usage=AsyncMock(return_value=context))))
    updates = AsyncMock()
    agent.on_connect(cast(Client, SimpleNamespace(session_update=updates)))
    agent.client_supports_compaction = True
    turn = _Turn(turn_id="turn-test", run_id=record.run_id)

    async def compact(event_type):
        await agent._custom_update(
            session_id,
            turn,
            {
                "type": "CUSTOM",
                "name": "a13n.harness.context",
                "value": {"event": {"payload": {"type": event_type, "operation_id": "compaction-test"}}},
            },
        )

    await compact("compaction_started")
    turn.usage.observe(
        UsageReportPayload(
            report_id="report-test",
            reason="model_request",
            chunk_index=0,
            chunk_count=1,
            records=[record.model_dump(mode="json")],
        ),
        turn.run_id,
    )
    assert await agent._turn_context(session_id, turn) == context
    usage = {"combined": {"modelCostUsd": None, "costPartial": False}}
    await agent._publish_usage(session_id, turn, context, usage, None)
    assert turn.reported_usage == (120, 1000, None, None)
    turn.peer_cost = PeerSessionCost(amount=0.52, currency="USD")
    await agent._publish_usage(session_id, turn, context, usage, None)
    assert updates.await_args.args[1].cost.amount == 0.52

    await agent._custom_update(
        session_id,
        turn,
        {
            "type": "CUSTOM",
            "name": "a13n.context.compaction_summary",
            "value": {"event": {"operation_id": "compaction-test", "summary": "Keep this summary."}},
        },
    )
    await compact("compaction_completed")
    terminal = updates.await_args.args[1]
    assert terminal.status == "completed" and terminal.summary[0].text == "Keep this summary."
    count = updates.await_count
    await compact("compaction_failed")
    await compact("compaction_started")
    assert updates.await_count == count
    assert turn.compactions["compaction-test"] is terminal
    assert (await agent._turn_context(session_id, turn)).latest_request_tokens is None
    assert turn.reported_usage is None
    assert turn.usage.aggregate()[1]["modelRequests"] == 1


@pytest.mark.anyio
@pytest.mark.parametrize("suffix", ["", "x" * (17 * 1024)], ids=["inline-diff", "oversized-diff"])
async def test_sdk_projects_tool_pending_running_native_diff_and_arguments(tmp_path, monkeypatch, suffix):
    path = await _seed(tmp_path, monkeypatch)
    target = tmp_path / "sample.txt"
    target.write_text("start\n" + suffix, encoding="utf-8", newline="\n")

    async def stream(messages, info):
        if any(
            isinstance(part, ToolReturnPart) and part.tool_call_id == "edit-call"
            for msg in messages
            for part in msg.parts
        ):
            yield "edited"
            return
        names = {tool.name for tool in info.function_tools}
        assert "edit" in names, names
        yield {
            0: DeltaToolCall(
                name="edit",
                json_args=json.dumps(
                    {
                        "file_path": "sample.txt",
                        "old_string": "start",
                        "new_string": "edited",
                    }
                ),
                tool_call_id="edit-call",
            )
        }

    async with _in_process_agent(
        path, tmp_path, monkeypatch, model_factory=lambda *a, **k: FunctionModel(stream_function=stream)
    ) as rpc:
        await rpc.send("session/new", id=2, cwd=str(tmp_path), mcpServers=[])
        session_id = (await rpc.response(2))[0]["result"]["sessionId"]
        await rpc.send("session/prompt", id=3, sessionId=session_id, prompt=_text("edit sample"))
        reply, frames = await rpc.response(3)
        assert reply.get("result", {}).get("stopReason") == "end_turn", reply
        (call,) = _updates(frames, "tool_call")
        assert call["name"] == "edit" and call["kind"] == "edit" and call["status"] == "pending"
        changes = [u for u in _updates(frames, "tool_call_update") if u["toolCallId"] == call["toolCallId"]]
        assert next(u for u in changes if u["status"] == "in_progress")["rawInput"]["file_path"] == "sample.txt"
        completed = next(u for u in changes if u["status"] == "completed")
        assert target.read_text(encoding="utf-8") == "edited\n" + suffix
        assert completed["rawOutput"] and completed.get("locations"), changes
        assert completed["locations"][0]["path"] == str(target)
        diffs = [item for item in completed.get("content", []) if item["type"] == "diff"]
        meta = completed["_meta"][PROFILE]
        if suffix:
            assert not diffs and meta["truncated"] is True
            assert all("savedOutputTarget" not in u.get("_meta", {}).get(PROFILE, {}) for u in changes)
        else:
            assert diffs == [{"type": "diff", "path": str(target), "oldText": "start\n", "newText": "edited\n"}]
        assert meta["outcome"] == "success"


@pytest.mark.anyio
@pytest.mark.parametrize("notices", [True, False])
async def test_sdk_model_recovery_notice_is_separately_negotiated(tmp_path, monkeypatch, notices):
    path = await _seed(tmp_path, monkeypatch)
    calls = 0

    async def stream(messages, info):
        nonlocal calls
        calls += 1
        if calls == 1:
            yield "partial"
            raise httpx2.ReadError("provider private detail")
        yield "recovered"

    async with _in_process_agent(
        path,
        tmp_path,
        monkeypatch,
        initialize=False,
        model_factory=lambda *a, **k: FunctionModel(stream_function=stream),
    ) as rpc:
        await rpc.send(
            "initialize", id=1, protocolVersion=1, clientCapabilities={"session": {"notices": {}}} if notices else {}
        )
        assert "result" in (await rpc.response(1))[0]
        await rpc.send("session/new", id=2, cwd=str(tmp_path), mcpServers=[])
        session_id = (await rpc.response(2))[0]["result"]["sessionId"]
        await rpc.send("session/prompt", id=3, sessionId=session_id, prompt=_text("retry"))
        reply, frames = await rpc.response(3)
        assert reply.get("result", {}).get("stopReason") == "end_turn", reply
        assert calls == 2
        updates = _updates(frames, "notice")
        if notices:
            (update,) = updates
            assert update["severity"] == "warning" and update["title"] == "Model request retry scheduled"
            assert update["_meta"][PROFILE]["event"] == "model_retry_scheduled"
            assert "provider private detail" not in json.dumps(update)
        else:
            assert not updates
        assert all(f.get("method") != "_a13n/event" for f in frames)


@pytest.mark.anyio
async def test_sdk_root_display_reset_fails_closed(tmp_path, monkeypatch):
    from a13n_harness_ui import acp_server

    path = await _seed(tmp_path, monkeypatch)
    monkeypatch.setattr(acp_server, "CodexRequestModel", FunctionModel)

    async def stream(messages, info):
        # A single display observation above its byte budget resets the suffix.
        yield {0: DeltaThinkingPart(content="x" * (256 * 1024))}
        yield "not an authoritative final answer for this connection"

    async with _in_process_agent(
        path, tmp_path, monkeypatch, model_factory=lambda *a, **k: FunctionModel(stream_function=stream)
    ) as rpc:
        await rpc.send("session/new", id=2, cwd=str(tmp_path), mcpServers=[])
        session_id = (await rpc.response(2))[0]["result"]["sessionId"]
        await rpc.send("session/prompt", id=3, sessionId=session_id, prompt=_text("think"))
        reply, _ = await rpc.response(3)
        assert reply.get("error", {}).get("data", {}).get("code") == "live_display_reset", reply


@pytest.mark.anyio
@pytest.mark.parametrize("subagents", [True, False])
async def test_sdk_async_child_stays_separate_after_parent_prompt(tmp_path, monkeypatch, subagents):
    import yaml

    path = await _seed(tmp_path, monkeypatch)
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    document["subagents"] = {"include": ["explorer"]}
    path.write_text(yaml.safe_dump(document), encoding="utf-8")
    (tmp_path / "child.txt").write_text(
        ("read by child " + "x" * 85 + "\n") * 100 + "tail only in retained output\n", encoding="utf-8"
    )
    released = asyncio.Event()

    async def stream(messages, info):
        parts = [part for msg in messages for part in msg.parts if isinstance(part, ToolReturnPart)]
        names = {tool.name for tool in info.function_tools}
        if "delegate" not in names:
            await released.wait()
            if not any(part.tool_call_id == "child-read" for part in parts):
                yield {0: DeltaToolCall(name="view", json_args='{"file_path":"child.txt"}', tool_call_id="child-read")}
                return
            yield "separate child answer"
            return
        if not any(part.tool_call_id == "delegate-1" for part in parts):
            yield {
                0: DeltaToolCall(
                    name="delegate",
                    json_args='{"subagent_name":"explorer","prompt":"child task"}',
                    tool_call_id="delegate-1",
                )
            }
            return
        yield "parent answer"

    async with _in_process_agent(
        path,
        tmp_path,
        monkeypatch,
        initialize=False,
        model_factory=lambda *a, **k: FunctionModel(stream_function=stream),
    ) as rpc:
        await rpc.send("initialize", id=1, protocolVersion=1, clientCapabilities={"subagents": {}} if subagents else {})
        assert "result" in (await rpc.response(1))[0]
        await rpc.send("session/new", id=2, cwd=str(tmp_path), mcpServers=[])
        session_id = (await rpc.response(2))[0]["result"]["sessionId"]
        await rpc.send("session/prompt", id=3, sessionId=session_id, prompt=_text("delegate"))
        reply, frames = await rpc.response(3)
        assert reply.get("result", {}).get("stopReason") == "end_turn", reply
        assert [u["content"]["text"] for u in _updates(frames, "agent_message_chunk")] == ["parent answer"]
        updates = _updates(frames, "subagent_update")
        link = next(
            u for u in _updates(frames, "tool_call_update") if u.get("_meta", {}).get(PROFILE, {}).get("childSessionId")
        )
        correlation = link["_meta"][PROFILE]
        child_id = correlation["childSessionId"]
        execution_id = correlation["subagentExecutionId"]
        released.set()
        if subagents:
            assert [(u["sessionId"], u["state"]["state"]) for u in updates] == [(child_id, "running")]
            assert {"type": "session", "sessionId": child_id} in link["content"]
            child_frames = []
            async with asyncio.timeout(10):
                while True:
                    frame = await rpc.receive()
                    params = frame.get("params", {})
                    if params.get("sessionId") == child_id:
                        child_frames.append(frame)
                    terminal = _updates([frame], "subagent_update")
                    if terminal and terminal[0]["state"]["state"] == "idle":
                        assert params["sessionId"] == session_id
                        assert terminal[0]["sessionId"] == child_id
                        assert terminal[0]["state"]["stopReason"] == "end_turn"
                        break
            assert _updates(child_frames, "tool_call")[0]["name"] == "view"
            assert any(
                u.get("rawInput", {}).get("file_path") == "child.txt"
                for u in _updates(child_frames, "tool_call_update")
            )
            assert [u["content"]["text"] for u in _updates(child_frames, "agent_message_chunk")] == [
                "separate child answer"
            ]
            target = next(
                u["_meta"][PROFILE]["savedOutputTarget"]
                for u in _updates(child_frames, "tool_call_update")
                if "savedOutputTarget" in u.get("_meta", {}).get(PROFILE, {})
            )
            assert target["location"] == {
                "kind": "child_tool_result",
                "execution_id": execution_id,
                "tool_call_id": "child-read",
            }
            await rpc.send("_a13n/inspect", id=100, sessionId=session_id, savedOutput={"target": target})
            saved = (await rpc.response(100))[0]["result"]["savedOutput"]
            assert "tail only in retained output" in saved["text"]
            await rpc.send("session/new", id=101, cwd=str(tmp_path), mcpServers=[])
            unrelated = (await rpc.response(101))[0]["result"]["sessionId"]
            await rpc.send("_a13n/inspect", id=102, sessionId=unrelated, savedOutput={"target": target})
            assert (await rpc.response(102))[0]["error"]["data"]["code"] == "saved_output_target_invalid"
        else:
            assert not updates and not any(u["type"] == "session" for u in link.get("content", []))
        await rpc.send("_a13n/inspect", id=4, sessionId=child_id, sections=["status"])
        assert "error" in (await rpc.response(4))[0]
        # Saved outputs remain in the admitted parent scope for both clients.
        async with asyncio.timeout(10):
            for request_id in range(5, 100):
                await rpc.send(
                    "_a13n/inspect", id=request_id, sessionId=session_id, childOutput={"executionId": execution_id}
                )
                response, frames = await rpc.response(request_id)
                result = response.get("result")
                if result and "separate child answer" in json.dumps(result["childOutput"]):
                    assert all(f.get("params", {}).get("sessionId") != child_id for f in frames)
                    break
                await asyncio.sleep(0.02)
            else:
                pytest.fail(f"missing saved child output: {response}")


@pytest.mark.anyio
async def test_truncated_tool_result_hydrates_redacted_pages_in_its_session(tmp_path, monkeypatch):
    import sys
    from contextlib import asynccontextmanager

    from a13n_harness_ui.saved_output_models import SavedOutputTarget
    from fastmcp import FastMCP
    from fastmcp.client.transports import FastMCPTransport, StdioTransport
    from pydantic import ValidationError

    path = await _seed(tmp_path, monkeypatch)
    script = tmp_path / "mcp-marker.py"
    script.touch()
    mcp = FastMCP("fixture")

    @mcp.tool
    async def large_result() -> str:
        return json.dumps({"url": "https://user:password@example.test/path?token=secret", "body": "x" * 10000})

    original = StdioTransport.connect_session

    @asynccontextmanager
    async def connect(self, **kwargs):
        transport = FastMCPTransport(mcp) if self.args == [str(script)] else None
        async with transport.connect_session(**kwargs) if transport else original(self, **kwargs) as session:
            yield session

    monkeypatch.setattr(StdioTransport, "connect_session", connect)

    async def stream(messages, info):
        if any(
            isinstance(part, ToolReturnPart) and part.tool_call_id == "large-call"
            for msg in messages
            for part in msg.parts
        ):
            yield "read"
            return
        assert "fixture_large_result" in {tool.name for tool in info.function_tools}
        yield {0: DeltaToolCall(name="fixture_large_result", json_args="{}", tool_call_id="large-call")}

    async with _in_process_agent(
        path, tmp_path, monkeypatch, model_factory=lambda *a, **k: FunctionModel(stream_function=stream)
    ) as rpc:
        server = {"name": "fixture", "command": sys.executable, "args": [str(script)], "env": []}
        await rpc.send("session/new", id=2, cwd=str(tmp_path), mcpServers=[server])
        session_id = (await rpc.response(2))[0]["result"]["sessionId"]
        await rpc.send("session/prompt", id=3, sessionId=session_id, prompt=_text("read data"))
        reply, frames = await rpc.response(3)
        assert reply.get("result", {}).get("stopReason") == "end_turn", reply
        updates = _updates(frames, "tool_call_update")
        assert all(len(json.dumps(u).encode()) < 32 * 1024 for u in updates)
        assert "password" not in json.dumps(updates) and "token=secret" not in json.dumps(updates)
        metas = [u["_meta"][PROFILE] for u in updates if "savedOutputTarget" in u.get("_meta", {}).get(PROFILE, {})]
        assert metas, [(u.get("status"), u.get("_meta")) for u in updates]
        meta = metas[0]
        assert meta["truncated"] is True
        target = meta["savedOutputTarget"]
        with pytest.raises(ValidationError):
            SavedOutputTarget.model_validate(target)
        await rpc.send("_a13n/inspect", id=4, sessionId=session_id, savedOutput={"target": target, "limit": 75})
        first = (await rpc.response(4))[0]["result"]["savedOutput"]
        assert "https://example.test/path" in first["text"] and first["next_offset"] == 75
        await rpc.send("_a13n/inspect", id=5, sessionId=session_id, savedOutput={"target": target, "offset": 75})
        second = (await rpc.response(5))[0]["result"]["savedOutput"]
        assert "x" * 4096 in second["text"] and second["offset"] == 75
        await rpc.send("session/new", id=6, cwd=str(tmp_path), mcpServers=[])
        foreign = (await rpc.response(6))[0]["result"]["sessionId"]
        await rpc.send("_a13n/inspect", id=7, sessionId=foreign, savedOutput={"target": target})
        assert "error" in (await rpc.response(7))[0]


@pytest.mark.anyio
@pytest.mark.parametrize("unpriced", [0, 1])
async def test_outbound_app_consumes_own_v2_usage_over_the_acp_loopback(tmp_path, monkeypatch, unpriced):
    from contextlib import asynccontextmanager

    from a13n_harness.acp import LocalStdioTransport
    from a13n_harness.acp.transport import StreamChannel
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings

    from .acp_execution_support import _ui_peer_config

    server_dir = tmp_path / "peer"
    server_dir.mkdir()
    path = await _seed(server_dir, monkeypatch)
    original = HarnessUiApp.thread_usage

    async def thread_usage(self, *, thread_id):
        view = await original(self, thread_id=thread_id)
        if view.combined.model_requests != 0 and self is not host:
            fields = {"model_requests": 2, "unknown_model_costs": unpriced, "model_cost_usd": Decimal("0.125")}
            return replace(view, root=replace(view.root, **fields), combined=replace(view.combined, **fields))
        return view

    @asynccontextmanager
    async def open_peer(self):
        async with _in_process_agent(path, server_dir, monkeypatch, initialize=False) as rpc:
            assert rpc.writer is not None
            yield StreamChannel(rpc.reader, rpc.writer)

    monkeypatch.setattr(HarnessUiApp, "thread_usage", thread_usage)
    monkeypatch.setattr(LocalStdioTransport, "open", open_peer)
    config = _ui_peer_config(tmp_path)
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "host-data"), pricing_auto_update=False)
    async with open_harness_ui_app(settings, configuration_path=config, instrumentation=None) as host:
        thread = await host.create_thread()
        receipt = await host.submit_thread(thread_id=thread.thread_id, prompt="hello")
        result = await host.wait_root_operation(receipt.receipt_id)
        assert result.status == "completed", result
        usage = await host.context_usage(thread.thread_id)
        if unpriced:
            assert usage.peer_reported_session_cost is None
        else:
            assert usage.peer_reported_session_cost is not None
            assert usage.peer_reported_session_cost.model_dump() == {"amount": 0.125, "currency": "USD"}
        assert usage.peer_usage_coverage is not None
        assert usage.peer_usage_coverage.cost_partial is bool(unpriced)
        assert usage.peer_usage_coverage.unknown_model_costs == unpriced
        assert usage.peer_usage_coverage.context_breakdown is not None
        totals = (await host.thread_usage(thread_id=thread.thread_id)).combined
        assert totals.model_requests == 1 and totals.model_cost_usd == 0


@pytest.mark.anyio
async def test_audited_thought_stream_and_saved_summary_exclude_private_provider_fields():
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from a13n_harness_ui.acp_server import _TurnCapability
    from a13n_harness_ui.display_history import AcpThoughtSummary
    from pydantic_ai.messages import PartDeltaEvent, PartEndEvent, PartStartEvent, ThinkingPart, ThinkingPartDelta
    from pydantic_ai.models.google import GoogleModel

    queue = asyncio.Queue()
    audit = _TurnCapability(queue, snapshot=lambda _: None)
    emit = AsyncMock()
    context = SimpleNamespace(
        model=object.__new__(GoogleModel),
        run_id="wire-run",
        run_step=1,
        deps=SimpleNamespace(events=SimpleNamespace(emit=emit)),
    )
    for event in (
        PartStartEvent(index=0, part=ThinkingPart(content="Safe ", id="native-id")),
        PartDeltaEvent(index=0, delta=ThinkingPartDelta(content_delta="summary")),
        PartEndEvent(
            index=0,
            part=ThinkingPart(
                content="Safe summary",
                id="native-id",
                signature="encrypted",
                provider_details={"raw_content": "private"},
            ),
        ),
    ):
        await audit.on_event(context, event=event)
    chunks = [queue.get_nowait(), queue.get_nowait()]
    assert [chunk.content.text for chunk in chunks] == ["Safe ", "summary"]
    assert chunks[0].message_id == chunks[1].message_id and "native-id" in chunks[0].message_id
    assert queue.empty()
    emit.assert_awaited_once_with(AcpThoughtSummary(message_id=chunks[0].message_id, text="Safe summary"))
