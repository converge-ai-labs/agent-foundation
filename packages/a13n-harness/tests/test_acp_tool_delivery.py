"""Exercise retained results at the actual ACP transport write boundary."""

import asyncio
import json
from contextvars import ContextVar
from dataclasses import replace
from typing import Any, cast

import pytest
from a13n_harness import ToolExecutionConfig, ToolExecutionRuntime
from a13n_harness.acp import AcpEnvironmentClient, AcpHostToolBridge
from a13n_harness.acp.session import _SessionWire
from a13n_harness.capabilities.tool_execution import ToolExecutionCapability
from a13n_harness.context import AgentContext
from acp import Client, connect_to_agent, schema
from aiohttp import ClientPayloadError, ClientSession, ContentTypeError, web
from pydantic_ai import FunctionToolset, RunContext, ToolFailed
from pydantic_ai.models.test import TestModel
from pydantic_ai.usage import RunUsage

pytestmark = pytest.mark.anyio


@pytest.fixture
async def delivery_runtime(reviewer_context):
    runtime = ToolExecutionRuntime()
    context = replace(reviewer_context, tool_execution=runtime)
    try:
        yield runtime, RunContext(deps=context, model=TestModel(), usage=RunUsage())
    finally:
        assert await runtime.close() == ()


def _call(name, **arguments):
    return {"name": name, "arguments": arguments}


def _text(result):
    assert not result["isError"], result
    return result["content"][0]["text"]


@pytest.mark.parametrize("mode", ["auto", "inline"])
async def test_http_owned_execution_and_result_delivery(delivery_runtime, monkeypatch, mode):
    runtime, context = delivery_runtime
    thread_id = context.deps.thread_id
    started = asyncio.Event()
    finish = asyncio.Event()
    tools: FunctionToolset[AgentContext] = FunctionToolset()

    @tools.tool_plain(metadata={"a13n.tool-execution": "owned"})
    async def hold() -> str:
        started.set()
        await finish.wait()
        return "finished"

    @tools.tool_plain(metadata={"a13n.tool-execution": "owned"})
    async def fail() -> str:
        raise ToolFailed("rejected")

    bridge = AcpHostToolBridge(
        [ToolExecutionCapability(ToolExecutionConfig(mode=mode, foreground_wait_seconds=0.05))], toolsets=[tools]
    )
    async with asyncio.timeout(10), bridge._connection(), bridge.prepare(context) as scope, ClientSession() as session:
        bridge._bind(scope, "turn")
        try:
            async with bridge._loopback(http=True) as server:
                assert isinstance(server, schema.HttpMcpServer)

                async def invoke(name, **arguments):
                    async with session.post(
                        server.url,
                        headers={x.name: x.value for x in server.headers},
                        json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": _call(name, **arguments)},
                    ) as response:
                        return (await response.json())["result"]

                pending = asyncio.create_task(invoke("hold"))
                await started.wait()
                (record,) = await runtime.summarize(thread_id)
                execution_id = record.execution_id
                if mode == "inline":
                    assert not pending.done()
                    finish.set()
                    assert _text(await pending) == "finished"
                else:
                    receipt = json.loads(_text(await pending))
                    assert receipt["type"] == "tool_execution_receipt" and receipt["execution_id"] == execution_id
                    hidden = await scope.prompt_context_blocks()
                    assert not any(block.source_id == "tool_execution.summary" for block in hidden)
                    assert (
                        json.loads(_text(await invoke("tool_execution_result", execution_id=execution_id)))["status"]
                        == "running"
                    )
                    assert not (await runtime.info(thread_id, execution_id)).delivery_acknowledged
                    finish.set()
                    await runtime.wait(thread_id, execution_id, timeout_seconds=2)
                    assert not json.loads(_text(await invoke("tool_execution_info", execution_id=execution_id)))[
                        "delivery_acknowledged"
                    ]

                    original = web.Response.write_eof

                    async def disconnect(response, *args, **kwargs):
                        if response.body and b'"finished"' in response.body:
                            raise ConnectionResetError("peer left before EOF")
                        await original(response, *args, **kwargs)

                    with monkeypatch.context() as patch:
                        patch.setattr(web.Response, "write_eof", disconnect)
                        with pytest.raises((ClientPayloadError, ContentTypeError)):
                            await invoke("tool_execution_result", execution_id=execution_id)
                    assert not (await runtime.info(thread_id, execution_id)).delivery_acknowledged
                    assert _text(await invoke("tool_execution_wait", execution_id=execution_id)) == "finished"
                assert (await runtime.info(thread_id, execution_id)).delivery_acknowledged
                assert (await invoke("fail"))["isError"] is True
                (failed,) = [r for r in await runtime.summarize(thread_id) if r.tool_name == "fail"]
                assert not failed.delivery_acknowledged
        finally:
            await bridge._unbind()


async def test_mcp_over_acp_duplicate_peer_anchor_has_independent_write_commits(delivery_runtime):
    runtime, context = delivery_runtime
    incoming: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
    written: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
    dropped = asyncio.Event()
    release = asyncio.Event()
    prompt_context = ContextVar("test_prompt_context", default="prewarm")
    tools: FunctionToolset[AgentContext] = FunctionToolset()

    @tools.tool(metadata={"a13n.tool-execution": "owned"})
    async def scope_value(ctx: RunContext[AgentContext], write: str) -> str:
        assert ctx.tool_call_id == "same-anchor"
        initial = prompt_context.get()
        prompt_context.set(write)
        await release.wait()
        return initial

    class Channel:
        async def receive(self):
            return await incoming.get()

        async def send(self, message):
            if message["id"] == "drop":
                dropped.set()
                raise ConnectionResetError("peer left during write")
            written.put_nowait(message)

        async def close(self):
            incoming.put_nowait(None)

    bridge = AcpHostToolBridge([ToolExecutionCapability()], toolsets=[tools])
    client = AcpEnvironmentClient()
    client.session_id = "session"
    client._bridge = bridge
    wire = _SessionWire(Channel(), client)
    async with asyncio.timeout(10), bridge._connection(), bridge.prepare(context) as scope:
        connection = connect_to_agent(cast(Client, client), wire, use_unstable_protocol=True)
        server = bridge._acp_server()

        def request(rpc_id, name, **arguments):
            incoming.put_nowait(
                {
                    "jsonrpc": "2.0",
                    "id": rpc_id,
                    "method": "mcp/message",
                    "params": {
                        "serverId": server.server_id,
                        "requestId": f"inner-{rpc_id}",
                        "sessionId": "session",
                        "toolCallId": "same-anchor",
                        "method": "tools/call",
                        "params": _call(name, **arguments),
                    },
                }
            )

        try:
            prompt_context.set("run-1")
            bridge._bind(scope, "first")
            request("keep", "scope_value", write="keep")
            request("drop", "scope_value", write="drop")
            while len(runtime.active) != 2:
                await asyncio.sleep(0)
            release.set()
            response = await written.get()
            assert response["id"] == "keep", response
            assert _text(response["result"]["result"]) == "run-1"
            await dropped.wait()
            await bridge._unbind()
            records = await runtime.summarize(context.deps.thread_id)
            assert sorted(r.delivery_acknowledged for r in records) == [False, True]
            assert {r.tool_call_id for r in records} == {"same-anchor"}
            assert prompt_context.get() == "run-1"
            prompt_context.set("run-2")
            bridge._bind(scope, "second")
            request("next", "scope_value", write="next")
            assert _text((await written.get())["result"]["result"]) == "run-2"
            assert prompt_context.get() == "run-2"
        finally:
            await bridge._unbind()
            await connection.close()


async def test_owned_acp_completion_observer_starts_native_run_without_old_delivery_slot(reviewer_context):
    from a13n_harness import RunBindings
    from a13n_harness._tool_execution import _AcpToolDelivery

    from .test_tool_execution import tool_agent

    finish = asyncio.Event()
    native_runs = asyncio.Queue()

    async def native_lookup() -> str:
        return "native result"

    agent, returned = tool_agent(native_lookup, config=ToolExecutionConfig(mode="inline"))

    def on_completed(record):
        if record.tool_name == "hold":
            native_runs.put_nowait(
                asyncio.create_task(agent.run("start", bindings=RunBindings.embedded(tool_execution=runtime)))
            )

    runtime = ToolExecutionRuntime(on_completed=on_completed)
    context = RunContext(deps=replace(reviewer_context, tool_execution=runtime), model=TestModel(), usage=RunUsage())
    tools = FunctionToolset()

    @tools.tool_plain(metadata={"a13n.tool-execution": "owned"})
    async def hold() -> str:
        await finish.wait()
        return "ACP result"

    bridge = AcpHostToolBridge(
        [ToolExecutionCapability(ToolExecutionConfig(mode="auto", foreground_wait_seconds=0))], toolsets=[tools]
    )
    delivery = _AcpToolDelivery()
    try:
        async with asyncio.timeout(10), bridge._connection(), bridge.prepare(context) as scope:
            bridge._bind(scope, "first")
            response = await bridge._dispatch("tools/call", _call("hold"), delivery=delivery)
            assert json.loads(_text(response))["type"] == "tool_execution_receipt"
            await delivery.commit()
            await bridge._unbind()
            finish.set()
            native = await (await native_runs.get())
            assert native.output_or_raise() == "continuing conversation"
            assert returned[0].content == "native result"
            assert native.state is not None
            (record,) = await runtime.summarize(native.state.thread_id)
            assert record.delivery_acknowledged
            assert delivery.pending is None
    finally:
        finish.set()
        assert await runtime.close() == ()


async def test_live_tool_listing_is_drained_and_never_advertises_the_revoked_scope(delivery_runtime):
    from acp import RequestError

    _, context = delivery_runtime
    blocked, cancelled, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
    should_block = True

    async def prepare_tool(_ctx, definition):
        if should_block:
            blocked.set()
            try:
                await asyncio.Future()
            except asyncio.CancelledError:
                cancelled.set()
                await release.wait()
            return replace(definition, name="old_only")
        return definition

    tools = FunctionToolset()

    @tools.tool_plain(prepare=prepare_tool)
    async def current() -> None:
        pass

    bridge = AcpHostToolBridge([], toolsets=[tools])
    async with asyncio.timeout(10), bridge._connection(), bridge.prepare(context) as scope:
        bridge._bind(scope, "first")
        listing = asyncio.create_task(bridge._dispatch("tools/list", {}))
        await blocked.wait()
        unbinding = asyncio.create_task(bridge._unbind())
        await cancelled.wait()
        assert not unbinding.done()
        release.set()
        await unbinding
        with pytest.raises(RequestError, match="active Run"):
            await listing
        assert "old_only" not in bridge.advertised_tool_names
        should_block = False
        bridge._bind(scope, "second")
        try:
            assert [tool["name"] for tool in (await bridge._dispatch("tools/list", {}))["tools"]] == ["current"]
        finally:
            await bridge._unbind()
