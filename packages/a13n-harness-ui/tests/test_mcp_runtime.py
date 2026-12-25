from __future__ import annotations

import asyncio

import pytest
from a13n_harness import AgentSpec, HarnessBuilder, HarnessEvent, HarnessExtensionEvent, RunBindings
from a13n_harness.mcp import InitializationRetryClient, MCPServer
from a13n_harness_ui.errors import HarnessUiError
from a13n_harness_ui.mcp_apps.connections import Connections as AppConnections
from a13n_harness_ui.mcp_runtime.connections import Connections, HostClient, Operation, operation_context
from a13n_harness_ui.mcp_runtime.inputs import Inputs, McpInputResponse
from a13n_harness_ui.mcp_runtime.projection import HostToolset
from fastmcp.client.transports import FastMCPTransport
from pydantic_ai.mcp import MCPToolset
from pydantic_ai.models.function import DeltaToolCall, FunctionModel

from .mcp_input_server import create_server
from .mcp_test_support import ObservedInputs

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize("protocol", ["2026-07-28"])
async def test_retained_projection_does_not_own_client(protocol: str) -> None:
    connections = Connections()
    try:
        connection = await connections.acquire(
            "thread-one", "counter", "recipe", FastMCPTransport(create_server()), protocol=protocol
        )
        for expected in (1, 2):
            async with HostToolset(connection) as toolset:
                assert await toolset.direct_call_tool("counter", {}) == expected
            assert connection.connected
        await connections.close_integration("thread-one", "counter")
        assert not connection.connected
        with pytest.raises(RuntimeError, match="explicit activation"):
            await connections.acquire("thread-one", "counter", "recipe", FastMCPTransport(create_server()))
        replacement = await connections.acquire(
            "thread-one", "counter", "recipe", FastMCPTransport(create_server()), activate=True
        )
        assert replacement.generation != connection.generation
    finally:
        await connections.close()


@pytest.mark.parametrize("protocol", ["2026-07-28", "legacy"])
async def test_input_answers_active_operation_without_business_lane_lock(protocol: str) -> None:
    async def changed(thread_id: str) -> None:
        assert thread_id == "thread-one"

    inputs = ObservedInputs(changed)
    connections = Connections(input_handler=inputs)
    try:
        connection = await connections.acquire(
            "thread-one", "input", "recipe", FastMCPTransport(create_server()), protocol=protocol
        )
        operation = Operation(run_id="run-one", tool_call_id="call-one")

        async def call():
            token = operation_context.set(operation)
            try:
                return await connection.client.call_tool_mcp(
                    "confirm" if protocol != "legacy" else "legacy_confirm",
                    {},
                    timeout=30 if protocol == "legacy" else None,
                )
            finally:
                operation_context.reset(token)

        task = asyncio.create_task(call())
        request = await inputs.pending("thread-one")
        assert request.run_id == "run-one"
        assert request.tool_call_id == "call-one"
        assert request.server_time is not None
        if protocol == "legacy":
            assert 0 < (request.expires_at - request.server_time).total_seconds() <= 30
            assert not request.can_extend
            assert (await inputs.extend({"thread-one"}, request.request_id)).expires_at == request.expires_at
        else:
            assert request.can_extend
        response = McpInputResponse(
            action="accept", content={"name": "Ada"} if protocol != "legacy" else {"value": "Ada"}
        )
        accepted = await inputs.respond({"thread-one"}, request.request_id, response)
        assert accepted.state == "accepted"
        assert await inputs.respond({"thread-one"}, request.request_id, response) == accepted
        with pytest.raises(HarnessUiError, match="differently"):
            await inputs.respond({"thread-one"}, request.request_id, McpInputResponse(action="decline"))
        result = await asyncio.wait_for(task, 10)
        assert not result.is_error
        if protocol != "legacy":
            assert result.structured_content["count"] == 1
            assert result.structured_content["state"] == "round-one"
        assert connection.connected
    finally:
        await inputs.close()
        await connections.close()


async def test_host_validation_rejects_bad_response_then_allows_correct_answer() -> None:
    async def changed(thread_id: str) -> None:
        pass

    inputs = ObservedInputs(changed)
    connections = Connections(input_handler=inputs)
    try:
        connection = await connections.acquire("thread-one", "input", "recipe", FastMCPTransport(create_server()))
        task = asyncio.create_task(connection.client.call_tool_mcp("confirm", {}))
        request = await inputs.pending("thread-one")
        with pytest.raises(HarnessUiError, match="Invalid value for name"):
            await inputs.respond(
                {"thread-one"}, request.request_id, McpInputResponse(action="accept", content={"name": 1})
            )
        assert inputs.requests({"thread-one"})[0].state == "pending"
        with pytest.raises(HarnessUiError, match="unavailable"):
            await inputs.respond({"another-thread"}, request.request_id, McpInputResponse(action="decline"))
        await inputs.respond(
            {"thread-one"}, request.request_id, McpInputResponse(action="accept", content={"name": "Ada"})
        )
        assert not (await task).is_error
    finally:
        await inputs.close()
        await connections.close()


async def test_close_does_not_deadlock_waiting_input() -> None:
    async def changed(thread_id: str) -> None:
        pass

    inputs = ObservedInputs(changed)
    connections = Connections(input_handler=inputs)
    connection = await connections.acquire("thread-one", "input", "recipe", FastMCPTransport(create_server()))
    task = asyncio.create_task(connection.client.call_tool_mcp("confirm", {}))
    await inputs.pending("thread-one")
    await asyncio.wait_for(connections.close(), 5)
    assert task.done()
    assert inputs.requests({"thread-one"})[0].state == "unavailable"


async def test_expired_input_is_reconciled_without_replay() -> None:
    async def changed(thread_id: str) -> None:
        pass

    inputs = Inputs(changed, timeout_seconds=0.1)
    connections = Connections(input_handler=inputs)
    try:
        connection = await connections.acquire("thread-one", "input", "recipe", FastMCPTransport(create_server()))
        result = await connection.client.call_tool_mcp("confirm", {})
        assert not result.is_error
        assert inputs.requests({"thread-one"})[0].state == "expired"
        assert result.structured_content["count"] == 1
    finally:
        await connections.close()


async def test_generic_projection_does_not_advertise_apps() -> None:
    connections = AppConnections()
    try:
        connection = await connections.acquire(
            "thread-one",
            "generic",
            "recipe",
            FastMCPTransport(create_server()),
            client_factory=HostClient,
            extensions=(),
        )
        assert type(connection.client) is HostClient
        assert connection.client.server_info.name == "Input fixture"
    finally:
        await connections.close()


async def test_state_only_mrtr_round_rechecks_retired_generation(monkeypatch: pytest.MonkeyPatch) -> None:
    from a13n_harness_ui.mcp_runtime.connections import Connection
    from mcp.types import CallToolRequest

    original = Connection._before_request
    rounds = []

    async def check(self, request):
        if isinstance(request, CallToolRequest) and request.params.name == "state_only":
            rounds.append(request.params.request_state)
            if request.params.request_state is not None:
                self.retire()
        await original(self, request)

    monkeypatch.setattr(Connection, "_before_request", check)
    connections = Connections()
    try:
        connection = await connections.acquire(
            "thread-one", "input", "recipe", FastMCPTransport(create_server()), protocol="2026-07-28"
        )
        async with HostToolset(connection):
            with pytest.raises(RuntimeError, match="retired"):
                await connection.client.call_tool_mcp("state_only", {})
            assert len(rounds) == 2
            assert rounds[0] is None and isinstance(rounds[1], str) and rounds[1]
            assert (await connection.client.call_tool_mcp("counter", {})).structured_content["result"] == 1
    finally:
        await connections.close()


async def test_sdk_send_boundary_checks_every_business_round(monkeypatch: pytest.MonkeyPatch) -> None:
    from a13n_harness_ui.mcp_runtime.connections import Connection
    from mcp.types import CallToolRequest

    original = Connection._before_request
    rounds = []

    async def check(self, request):
        if isinstance(request, CallToolRequest):
            rounds.append(request.params.input_responses is not None)
        await original(self, request)

    monkeypatch.setattr(Connection, "_before_request", check)

    async def changed(thread_id: str) -> None:
        pass

    inputs = ObservedInputs(changed)
    connections = Connections(input_handler=inputs)
    try:
        connection = await connections.acquire("thread-one", "input", "recipe", FastMCPTransport(create_server()))
        checks = 0

        async def authorize():
            nonlocal checks
            checks += 1

        task = asyncio.create_task(
            HostToolset(connection).call_app_tool(
                "confirm", {}, authorize=authorize, operation=Operation(view_id="view-one")
            )
        )
        pending = await inputs.pending("thread-one")
        assert pending.view_id == "view-one" and pending.run_id is None
        await inputs.respond(
            {"thread-one"}, pending.request_id, McpInputResponse(action="accept", content={"name": "Ada"})
        )
        assert not (await task)["isError"]
        assert rounds == [False, True]
        assert checks >= 5  # lane admission, both SDK sends, before/after the human wait
    finally:
        await connections.close()


async def test_close_is_bounded_for_cancellation_resistant_operation() -> None:
    connections = Connections(cleanup_timeout_seconds=0.05)
    connection = await connections.acquire("thread-one", "input", "recipe", FastMCPTransport(create_server()))
    entered, release = asyncio.Event(), asyncio.Event()

    async def resistant():
        async with connection.operation():
            entered.set()
            while not release.is_set():
                try:
                    await release.wait()
                except asyncio.CancelledError:
                    continue

    task = asyncio.create_task(resistant())
    await entered.wait()
    try:
        async with asyncio.timeout(1):
            await connections.close()
        assert not connection.connected
        assert not task.done()
    finally:
        release.set()
        await task


def test_form_schema_allows_titled_selections_but_not_remote_or_sensitive_inputs():
    from a13n_harness.mcp_inputs import validate_schema

    options = [{"const": "a", "title": "Alpha"}, {"const": "b", "title": "Beta"}]
    validate_schema(
        {
            "type": "object",
            "properties": {
                "one": {"type": "string", "oneOf": options},
                "many": {"type": "array", "items": {"anyOf": options}},
            },
        }
    )
    for field in (
        {"type": "string", "format": "password"},
        {"type": "string", "$ref": "https://invalid.test/schema"},
        {"type": "string", "oneOf": [{"type": "number"}]},
    ):
        with pytest.raises(ValueError):
            validate_schema({"type": "object", "properties": {"value": field}})


@pytest.mark.parametrize("method", ["resource", "prompt"])
async def test_resource_and_prompt_inputs_route_to_active_operation(method: str) -> None:
    async def changed(thread_id):
        pass

    inputs = ObservedInputs(changed)
    connections = Connections(input_handler=inputs)
    try:
        connection = await connections.acquire(
            "thread-one", "input", "recipe", FastMCPTransport(create_server()), protocol="legacy"
        )

        async def call():
            token = operation_context.set(Operation(run_id="run-read", tool_call_id="call-read"))
            try:
                if method == "resource":
                    return await connection.client.read_resource_mcp("data://confirmation")
                return await connection.client.get_prompt_mcp("confirmation_prompt")
            finally:
                operation_context.reset(token)

        task = asyncio.create_task(call())
        request = await inputs.pending("thread-one")
        assert request.run_id == "run-read" and request.tool_call_id == "call-read"
        await inputs.respond(
            {"thread-one"}, request.request_id, McpInputResponse(action="accept", content={"value": "yes"})
        )
        result = await task
        assert "accept" in result.model_dump_json()
        assert connection.connected
    finally:
        await connections.close()


async def test_close_settles_startup_waiter_even_if_client_resists_cancellation() -> None:
    from a13n_harness_ui.mcp_runtime.connections import Connection

    entered, release = asyncio.Event(), asyncio.Event()

    class ResistantClient(HostClient):
        async def __aenter__(self):
            entered.set()
            while not release.is_set():
                try:
                    await release.wait()
                except asyncio.CancelledError:
                    continue
            return self

        async def __aexit__(self, *args):
            pass

    connection = Connection(
        "thread-one",
        "input",
        "recipe",
        FastMCPTransport(create_server()),
        client_factory=ResistantClient,
        cleanup_timeout_seconds=0.05,
    )
    task = asyncio.create_task(connection.start())
    await entered.wait()
    try:
        async with asyncio.timeout(1):
            await connection.close()
            with pytest.raises(RuntimeError, match="startup"):
                await task
        assert not connection.connected
    finally:
        release.set()
        await connection._task


@pytest.mark.parametrize("ownership", ["run", "host", "apps"])
@pytest.mark.parametrize("authority", ["operator", "user", "none"])
async def test_mcp_server_instructions_follow_configured_authority(ownership, authority, monkeypatch):
    import a13n_harness_ui.mcp_adapters as adapters
    from a13n_harness_ui.composition.models import ResolvedMcpRecipe
    from a13n_harness_ui.configuration.models import McpRemoteTransport
    from fastmcp import FastMCP
    from pydantic_ai.messages import ModelRequest, TextContent, UserPromptPart

    instructions = "MCP fixture instructions."
    server = FastMCP("Instruction fixture", instructions=instructions)

    @server.tool
    def lookup() -> str:
        return "found"

    monkeypatch.setattr(adapters, "StreamableHttpTransport", lambda *a, **kw: FastMCPTransport(server))
    recipe = ResolvedMcpRecipe(
        server_id="mcp-instructions",
        transport=McpRemoteTransport(url="https://example.com/mcp"),
        host_owned=ownership == "host",
        authority=authority,
        on_error="raise",
    )
    apps = AppConnections() if ownership == "apps" else None
    connections = Connections() if ownership == "host" else None
    capability = adapters.HarnessUiMCP(recipe, apps=apps, connections=connections).with_authority(recipe.authority)

    async def model(messages, info):
        names = {tool.name for tool in info.function_tools}
        assert ("lookup" in names) == (authority == "operator")
        assert any(name.startswith("call_mcp_") for name in names) == (authority != "operator")
        in_prefix = any(instructions in part.content for part in info.model_request_parameters.instruction_parts or ())
        prompts = [
            part.content
            for message in messages
            if isinstance(message, ModelRequest)
            for part in message.parts
            if isinstance(part, UserPromptPart)
        ]
        frames = [
            [item.content for item in prompt if isinstance(item, TextContent)]
            for prompt in prompts
            if not isinstance(prompt, str)
        ]

        assert in_prefix == (authority == "operator")
        if authority == "operator":
            assert all(instructions not in frame for frame in frames)
        else:
            assert any(
                frame[0].startswith("<pyai:data ")
                and any(instructions in text for text in frame[1:-1])
                and frame[-1].strip() == "</pyai:data>"
                for frame in frames
                if frame
            )
            attribution = "on the user's behalf" if authority == "user" else "it has no authority"
            assert any(isinstance(prompt, str) and attribution in prompt for prompt in prompts)
        yield "done"

    executable = HarnessBuilder().build(
        AgentSpec(), output_type=str, model=FunctionModel(stream_function=model), capabilities=(capability,)
    )
    try:
        result = await executable.run("Continue", bindings=RunBindings.embedded())
        assert result.output_or_raise() == "done"
    finally:
        if (owner := apps or connections) is not None:
            await owner.close()


async def test_run_caches_tools_but_next_run_lists_again(monkeypatch: pytest.MonkeyPatch) -> None:
    import a13n_harness_ui.mcp_adapters as adapters
    from a13n_harness import AgentSpec, HarnessBuilder, HarnessState, RunBindings
    from a13n_harness_ui.composition.models import ResolvedMcpRecipe
    from a13n_harness_ui.configuration.models import McpRemoteTransport
    from fastmcp import FastMCP
    from fastmcp.server.middleware import Middleware
    from pydantic_ai.messages import ModelRequest, ToolReturnPart
    from pydantic_ai.models.function import DeltaToolCall, FunctionModel

    lists = 0
    steps = 0
    calls = 0

    class CountLists(Middleware):
        async def on_list_tools(self, context, call_next):
            nonlocal lists
            lists += 1
            return await call_next(context)

    server = FastMCP("Run cache fixture", middleware=[CountLists()])

    @server.tool
    def counter() -> int:
        nonlocal calls
        calls += 1
        return calls

    monkeypatch.setattr(adapters, "StreamableHttpTransport", lambda *a, **kw: FastMCPTransport(server))
    recipe = ResolvedMcpRecipe(
        server_id="counter",
        transport=McpRemoteTransport(url="https://example.com/mcp"),
        host_owned=True,
    )

    async def model(messages, info):
        nonlocal steps
        steps += 1
        returns = [
            part
            for message in messages
            if isinstance(message, ModelRequest)
            for part in message.parts
            if isinstance(part, ToolReturnPart)
        ]
        if len(returns) == 3:
            yield "done"
        else:
            tool = next(tool for tool in info.function_tools if tool.name.endswith("counter"))
            yield {0: DeltaToolCall(name=tool.name, json_args="{}", tool_call_id=f"call-{steps}")}

    connections = Connections()
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=model),
        capabilities=(adapters.HarnessUiMCP(recipe, connections=connections),),
    )
    try:
        original = None
        for run in (1, 2):
            result = await executable.run(
                "Count three times",
                bindings=RunBindings.embedded(),
                previous_state=HarnessState.new(thread_id="thread_one"),
            )
            assert result.output_or_raise() == "done"
            assert steps == run * 4
            assert calls == run * 3
            assert lists == run
            connection = connections.get("thread_one", "counter")
            assert connection is not None and connection.connected
            if original is None:
                original = connection
            else:
                assert connection is original
    finally:
        await connections.close()


@pytest.mark.parametrize("retained", [False, True])
async def test_harness_ui_mcp_progress_correlates_model_call(retained):
    connections = Connections()

    async def prepare(ctx):
        async def create():
            if retained:
                connection = await connections.acquire(
                    ctx.deps.thread_id, "scan", "recipe", FastMCPTransport(create_server())
                )
                return HostToolset(connection)
            return MCPToolset(InitializationRetryClient(FastMCPTransport(create_server())), id="scan")

        return create

    def project(toolset):
        from pydantic_ai.capabilities import MCP

        return MCP(id="scan", local=toolset)

    async def model(messages, info):
        if len(messages) == 1:
            yield {0: DeltaToolCall(name="scan", json_args="{}", tool_call_id="scan-call")}
        else:
            yield "done"

    capability = MCPServer(id="scan", prepare=prepare, project=project)
    agent = HarnessBuilder().build(
        AgentSpec(), output_type=str, model=FunctionModel(stream_function=model), capabilities=(capability,)
    )
    try:
        async with agent.stream("Scan", bindings=RunBindings.embedded()) as stream:
            updates = [
                item.event.payload
                async for item in stream
                if isinstance(item, HarnessEvent)
                and isinstance(item.event, HarnessExtensionEvent)
                and item.event.kind == "tool_progress"
            ]
        assert updates == [{"tool_call_id": "scan-call", "progress": 2.0, "total": 4.0, "message": "Scanning"}]
    finally:
        await connections.close()


@pytest.mark.parametrize("answer_first", [True, False])
async def test_mcp_deadline_arbitrates_on_monotonic_time_and_reschedules_waiter(monkeypatch, answer_first):
    from datetime import UTC, datetime, timedelta
    from types import SimpleNamespace

    from a13n_harness.mcp_inputs import McpTaskInputRequest

    now = datetime(2026, 1, 1, tzinfo=UTC)

    monkeypatch.setattr("a13n_harness_ui.mcp_runtime.inputs.datetime", SimpleNamespace(now=lambda tz: now))
    loop = asyncio.get_running_loop()
    start = loop.time()
    elapsed = 0.0
    monkeypatch.setattr(loop, "time", lambda: start + elapsed)
    registered = asyncio.Event()

    async def changed(thread_id):
        registered.set()

    inputs = Inputs(changed, timeout_seconds=30)
    operation = Operation(run_id="run-one")
    connection = SimpleNamespace(
        thread_id="thread-one",
        server_id="input",
        _active_operation=operation,
        require_admission=lambda: None,
    )
    ceiling = now + timedelta(seconds=40)
    prompt = McpTaskInputRequest(
        mode="form",
        message="Confirm",
        schema={"type": "object", "properties": {}},
        expires_at=ceiling,
    )
    task = asyncio.create_task(inputs.collect(connection, operation, prompt))
    try:
        await registered.wait()
        (request,) = inputs.requests({"thread-one"})
        assert request.expires_at == now + timedelta(seconds=30)
        assert request.can_extend
        # Wall-clock changes after admission cannot renew or expire the input.
        now += timedelta(days=1)
        elapsed = 20
        extended = await inputs.extend({"thread-one"}, request.request_id)
        assert extended.expires_at == ceiling and not extended.can_extend
        assert extended.expires_at - extended.server_time == timedelta(seconds=20)
        elapsed = 32  # Pass the original deadline without firing its replaced timer.
        await asyncio.sleep(0)
        assert not task.done()
        answer = McpInputResponse(action="accept", content={})
        if answer_first:
            settled = await inputs.respond({"thread-one"}, request.request_id, answer)
            elapsed = 40
            assert await task == answer
            assert await inputs.respond({"thread-one"}, request.request_id, answer) == settled
        else:
            elapsed = 40
            with pytest.raises(HarnessUiError) as late:
                await inputs.respond({"thread-one"}, request.request_id, answer)
            assert late.value.code == "mcp_input_stale"
            assert (await task).action == "cancel"
            assert inputs.requests({"thread-one"})[0].state == "expired"
    finally:
        await inputs.close()
        await task


@pytest.mark.parametrize(("before", "after"), [("operator", "none"), ("none", "operator")])
async def test_root_approval_rejects_changed_mcp_gate(tmp_path, monkeypatch, before, after):
    import a13n_harness_ui.mcp_adapters as adapters
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.model_runtime import HarnessUiModelResolver
    from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
    from a13n_harness_ui.surfaces import ApprovalDecision, DecisionResponseBatch, RootOperationStatus
    from a13n_harness_ui.thread_service import RootThreadDefaults
    from fastmcp import FastMCP

    from .app_test_support import _write_configuration

    config = _write_configuration(tmp_path)
    with (tmp_path / "agents/assistant.yaml").open("a") as agent:
        agent.write(
            "mcp_servers: [mcp-docs]\ncapabilities:\n"
            "  - capability: ToolPermissionsCapability\n    configuration: {default: ask}\n"
        )
    server_config = tmp_path / "mcp/docs.yaml"
    server_config.parent.mkdir()
    mcp_yaml = (
        'schema_version: "1"\nkind: mcp_server\nid: mcp-docs\nname: Docs\n'
        "tool_prefix: false\ntransport: {url: https://example.test/mcp}\n"
    )
    server_config.write_text(mcp_yaml + f"authority: {before}\n")
    server = FastMCP("Docs")
    effects: list[str] = []
    requests = 0

    @server.tool
    def lookup() -> str:
        effects.append("lookup")
        return "found"

    async def stream(messages, info):
        nonlocal requests
        requests += 1
        assert requests == 1
        name = (
            next(tool.name for tool in info.function_tools if tool.name.startswith("call_mcp_"))
            if before == "none"
            else "lookup"
        )
        args = '{"tool_name":"lookup","args_json":"{}"}' if before == "none" else "{}"
        yield {0: DeltaToolCall(name=name, json_args=args, tool_call_id="approve-lookup")}

    async def resolve(self, context, model_id):
        return FunctionModel(stream_function=stream)

    monkeypatch.setattr(adapters, "StreamableHttpTransport", lambda *args, **kwargs: FastMCPTransport(server))
    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    async with open_harness_ui_app(settings, configuration_path=config, host_mode="webui", instrumentation=None) as app:
        thread = await app.create_thread(defaults=RootThreadDefaults(project_id="project-main"))
        run = await app.submit_thread(thread_id=thread.thread_id, prompt="Look up")
        waiting = await app.wait_root_operation(run.receipt_id, timeout_seconds=10)
        assert waiting.status is RootOperationStatus.suspended, waiting.failure
        server_config.write_text(mcp_yaml + f"authority: {after}\n")
        await app.reload_configuration()
        detail = await app.get_thread(thread.thread_id)
        assert detail.continuation_id is not None
        resume = await app.respond_decisions(
            thread_id=thread.thread_id,
            response=DecisionResponseBatch(
                expected_continuation_id=detail.continuation_id,
                responses=(ApprovalDecision(request_id="approve-lookup", approved=True),),
            ),
        )
        result = await app.wait_root_operation(resume.receipt_id, timeout_seconds=10)
        assert result.status is RootOperationStatus.failed
        assert result.failure is not None and result.failure.code == "deferred_surface_mismatch"
        assert effects == [] and requests == 1
