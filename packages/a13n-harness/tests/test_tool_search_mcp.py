from __future__ import annotations

import asyncio
import json
import socket
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace

import pytest
import uvicorn
from a13n_harness import (
    AgentSpec,
    DeferredToolResume,
    HarnessBuilder,
    HarnessEvent,
    HarnessExtensionEvent,
    ModelRecoveryPolicy,
    RunBindings,
    RunConfiguration,
    RunError,
)
from a13n_harness.capabilities import CodeActCapability, ToolSearchCapability, ToolSearchGroup
from a13n_harness.mcp import ContextualMCP, InitializationRetryClient, MCPServer
from a13n_harness.tools import ToolPermissions, ToolPermissionsCapability
from a13n_harness.toolsets import CodeActPolicyToolset, CodeActToolPolicy
from fastmcp import Context, FastMCP
from fastmcp.server.dependencies import get_http_headers
from fastmcp.server.middleware import Middleware
from pydantic_ai import ToolApproved
from pydantic_ai.capabilities import MCP, AbstractCapability, HandleDeferredToolCalls, WrapperCapability
from pydantic_ai.exceptions import ApprovalRequired, UserError
from pydantic_ai.mcp import MCPToolset
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    TextContent,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, DeltaToolCalls, FunctionModel
from pydantic_ai.tools import DeferredToolResults
from pydantic_ai.toolsets import FunctionToolset
from pydantic_ai.usage import UsageLimits

pytestmark = pytest.mark.anyio


@asynccontextmanager
async def _http_mcp(server: FastMCP, *, json_response: bool = True):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]
        app = server.http_app(path="/mcp", stateless_http=True, json_response=json_response)
        started = asyncio.Event()

        class ReadyServer(uvicorn.Server):
            async def startup(self, sockets=None):
                await super().startup(sockets=sockets)
                started.set()

        http = ReadyServer(uvicorn.Config(app, log_level="error", access_log=False))
        async with asyncio.TaskGroup() as tasks:
            task = tasks.create_task(http.serve(sockets=[listener]))
            try:
                await asyncio.wait_for(started.wait(), 10)
                yield f"http://127.0.0.1:{port}/mcp"
            finally:
                http.should_exit = True
                await asyncio.wait_for(task, 10)


@pytest.mark.parametrize("codeact", [False, True])
async def test_contextual_mcp_proxy_real_http_isolates_concurrent_runs_and_reuses_recovery_headers(
    codeact: bool,
) -> None:
    server = FastMCP("proxy-context")
    invocations: list[dict[str, str]] = []
    discoveries: list[tuple[str, str]] = []
    headers_calls: list[tuple[str, str]] = []
    attempts: dict[str, int] = {}
    results: dict[str, list] = {}

    class TenantDiscovery(Middleware):
        async def on_list_tools(self, context, call_next):
            headers = get_http_headers()
            assert headers["x-static"] == "static"
            run, tenant = headers["x-run"], headers["x-tenant"]
            assert (run, tenant) in headers_calls
            discoveries.append((run, tenant))
            tools = await call_next(context)
            return [tool for tool in tools if tool.name in {"identity", f"{tenant}_identity"}]

    server.add_middleware(TenantDiscovery())

    @server.tool()
    def alpha_identity() -> str:
        """Return the alpha tenant identity."""
        return "alpha"

    @server.tool()
    def beta_identity() -> str:
        """Return the beta tenant identity."""
        return "beta"

    @server.tool()
    def identity() -> dict[str, str]:
        """Return the authenticated run and tenant headers."""
        headers = get_http_headers()
        assert headers["x-static"] == "static"
        value = {"run": headers["x-run"], "tenant": headers["x-tenant"]}
        invocations.append(value)
        return value

    def headers_factory(context):
        tenant = context.metadata["tenant"]
        headers_calls.append((context.run_id, tenant))
        return {"X-Run": context.run_id, "X-Tenant": tenant}

    async def model(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str | DeltaToolCalls]:
        tenant = next(
            text
            for message in messages
            if isinstance(message, ModelRequest)
            for part in message.parts
            if isinstance(part, UserPromptPart)
            for text in ([part.content] if isinstance(part.content, str) else part.content)
            if isinstance(text, str) and text in {"alpha", "beta"}
        )
        # Inspect the live projection, while the server genuinely discovers and executes MCP tools.
        expected = {"discover_tools", "describe_tool", "call_tool", "list_tools", "list_tool_groups"}
        if codeact:
            expected |= {"run_code", "run_program", "store", "load", "forget"}
        assert {tool.name for tool in info.function_tools} == expected
        attempt = attempts.get(tenant, 0)
        attempts[tenant] = attempt + 1
        if attempt == 0:
            yield "partial"
            raise ConnectionResetError("recoverable model disconnect")
        if attempt == 1:
            yield {
                0: DeltaToolCall(
                    name="discover_tools",
                    json_args='{"query":"","group":"context","detail":"full"}',
                    tool_call_id="discover",
                )
            }
        elif attempt == 2:
            yield {
                0: DeltaToolCall(
                    name="run_code" if codeact else "call_tool",
                    json_args=(
                        json.dumps({"code": "await call_tool(group='context', tool='identity', arguments={})"})
                        if codeact
                        else '{"group":"context","tool":"identity","arguments":{}}'
                    ),
                    tool_call_id="invoke",
                )
            }
        else:
            results[tenant] = [
                part.content
                for message in messages
                if isinstance(message, ModelRequest)
                for part in message.parts
                if isinstance(part, ToolReturnPart)
            ]
            yield "done"

    @dataclass
    class MCPCodeActPolicy(WrapperCapability):
        def get_toolset(self):
            source = self.wrapped.get_toolset()
            if source is None:
                return None
            return CodeActPolicyToolset(source, CodeActToolPolicy(tools={"identity": True}))

    async with _http_mcp(server) as url:
        capability = ContextualMCP(
            url,
            id="context-mcp",
            headers_factory=headers_factory,
            headers={"X-Static": "static"},
            native=False,
            local=True,
        )
        source = MCPCodeActPolicy(capability) if codeact else capability
        capabilities = (ToolSearchCapability(groups={"context": ToolSearchGroup(source, "Current identity")}),)
        if codeact:
            capabilities += (CodeActCapability(),)
        executable = HarnessBuilder().build(
            AgentSpec(),
            output_type=str,
            model=FunctionModel(stream_function=model),
            capabilities=capabilities,
            model_recovery=ModelRecoveryPolicy(
                enabled=True, max_attempts=2, backoff_initial_seconds=0, backoff_max_seconds=0
            ),
        )
        completed = await asyncio.gather(
            *(
                executable.run(
                    tenant,
                    bindings=RunBindings.embedded(
                        metadata={"tenant": tenant},
                        configuration=RunConfiguration(private_network_access="allow_local"),
                    ),
                )
                for tenant in ("alpha", "beta")
            )
        )
    assert all(result.output_or_raise() == "done" for result in completed)
    assert len(headers_calls) == 2
    assert len({run for run, _tenant in headers_calls}) == 2
    assert sorted((item["run"], item["tenant"]) for item in invocations) == sorted(headers_calls)
    assert set(discoveries) == set(headers_calls)
    assert set(results) == {"alpha", "beta"}
    for tenant, returned in results.items():
        tools = {tool["tool"]: tool for tool in returned[0]["tools"]}
        assert set(tools) == {"identity", f"{tenant}_identity"}
        assert tools["identity"]["parameters_json_schema"]["type"] == "object"
        assert tools["identity"]["codeact_eligible"] is codeact


async def test_contextual_mcp_native_path_is_rejected_by_proxy() -> None:
    from .test_tool_search import _run

    contextual = ContextualMCP(
        "https://example.invalid/mcp", id="native", headers_factory=lambda ctx: {}, native=True, local=False
    )
    with pytest.raises(ValueError, match="provider-native"):
        await _run((ToolSearchCapability(groups={"native": ToolSearchGroup(contextual, "Native MCP")}),), [])


@pytest.mark.parametrize("authority", ["user", "none"])
async def test_proxy_rejects_grouped_mcp_below_operator_authority(authority):
    from .test_tool_search import _run

    server = FastMCP("grouped")

    @server.tool
    def lookup() -> str:
        return "found"

    from a13n_harness import DefinitionError

    with pytest.raises(DefinitionError, match="below-operator definition authority") as error:
        await _run(
            (
                ToolSearchCapability(
                    groups={"mcp": ToolSearchGroup(MCP(id="grouped", local=server).with_authority(authority), "MCP")}
                ),
            ),
            [],
            inspect=lambda *_: pytest.fail("the incompatible group must be rejected before the model request"),
        )
    assert error.value.code == "tool_search_invalid"


@pytest.mark.parametrize(
    ("limit", "permission", "inline"),
    [
        (1, "allow", None),
        (2, "allow", None),
        (2, "deny", None),
        (2, "ask", None),
        (2, "ask", "approve"),
        (2, "ask", "override"),
    ],
)
async def test_low_authority_mcp_gate_preserves_tool_permissions_and_budget(limit, permission, inline) -> None:
    server = FastMCP("gated")
    calls: list[str] = []

    @server.tool
    def lookup() -> str:
        calls.append("lookup")
        return "found"

    async def model(messages, info):
        returns = [part for message in messages for part in message.parts if isinstance(part, ToolReturnPart)]
        if returns:
            expected = "denied" if permission == "deny" else "found"
            assert expected in str(returns[-1].content).lower()
            yield "done"
        else:
            (gate,) = (tool for tool in info.function_tools if tool.name.startswith("call_mcp_"))
            yield {0: DeltaToolCall(name=gate.name, json_args='{"tool_name":"lookup","args_json":"{}"}')}

    async def decide(ctx, requests):
        (approval,) = requests.approvals
        assert approval.tool_name == "lookup"
        assert requests.validated_args == {approval.tool_call_id: {}}
        return DeferredToolResults(
            approvals={approval.tool_call_id: ToolApproved(override_args={}) if inline == "override" else True}
        )

    executable = HarnessBuilder().build(
        AgentSpec(usage_limits=UsageLimits(tool_calls_limit=limit)),
        output_type=str,
        model=FunctionModel(stream_function=model),
        capabilities=(
            MCP(id="gated", local=server).with_authority("none"),
            ToolPermissionsCapability(ToolPermissions(default=permission)),
            *((HandleDeferredToolCalls(handler=decide),) if inline is not None else ()),
        ),
    )
    if inline == "override":
        with pytest.raises(UserError, match="without argument overrides"):
            await executable.run("look up")
        assert calls == []
        return
    result = await executable.run("look up")
    if limit == 1:
        assert result.failure is not None and result.failure.code == "usage_limit_exceeded"
        assert calls == []
        return
    if permission == "ask" and inline is None:
        assert result.status == "suspended" and result.deferred is not None
        requests = result.deferred
        (approval,) = requests.approvals
        assert approval.target_call.tool_name == "lookup"
        assert approval.model_call.tool_name.startswith("call_mcp_")
        assert approval.model_call.tool_call_id == approval.target_call.tool_call_id
        with pytest.raises(RunError, match="without argument overrides"):
            await executable.run(
                previous_state=result.state,
                deferred_resume=DeferredToolResume(
                    requests,
                    requests.build_results(
                        approvals={approval.target_call.tool_call_id: ToolApproved(override_args={})}
                    ),
                ),
            )
        changed = replace(approval, target_call=replace(approval.target_call, args={"other": True}))
        with pytest.raises(RunError, match="association is invalid"):
            await executable.run(
                previous_state=result.state,
                deferred_resume=DeferredToolResume(
                    replace(requests, approvals=[changed]), requests.build_results(approve_all=True)
                ),
            )
        assert calls == []
        result = await executable.run(
            previous_state=result.state,
            deferred_resume=DeferredToolResume(requests, requests.build_results(approve_all=True)),
        )
    assert result.output_or_raise() == "done"
    if permission == "deny":
        assert calls == []
    else:
        assert result.usage.tool_calls == 2
        assert calls == ["lookup"]


@pytest.mark.parametrize(("before", "after"), [("operator", "none"), ("none", "operator")])
@pytest.mark.parametrize("deferred", [False, True], ids=["approval", "external"])
async def test_resume_rejects_changed_mcp_gate(before, after, deferred):
    from a13n_harness import DefinitionError
    from pydantic_ai import CallDeferred

    def lookup() -> str:
        if deferred:
            raise CallDeferred()
        pytest.fail("the changed surface must not dispatch the approved tool")

    async def model(messages, info):
        name = (
            next(tool.name for tool in info.function_tools if tool.name.startswith("call_mcp_"))
            if before == "none"
            else "lookup"
        )
        args = '{"tool_name":"lookup","args_json":"{}"}' if before == "none" else "{}"
        yield {0: DeltaToolCall(name=name, json_args=args)}

    def build(authority):
        return HarnessBuilder().build(
            AgentSpec(),
            output_type=str,
            model=FunctionModel(stream_function=model),
            capabilities=(
                MCP(id="gated", local=FunctionToolset([lookup])).with_authority(authority),
                ToolPermissionsCapability(ToolPermissions(default="allow" if deferred else "ask")),
            ),
        )

    first = await build(before).run("look up")
    assert first.status == "suspended" and first.deferred is not None
    requests = first.deferred
    results = (
        requests.build_results(calls={requests.calls[0].target_call.tool_call_id: "found"})
        if deferred
        else requests.build_results(approve_all=True)
    )
    with pytest.raises(DefinitionError, match="model-visible name changed") as error:
        await build(after).run(previous_state=first.state, deferred_resume=DeferredToolResume(requests, results))
    assert error.value.code == "deferred_surface_mismatch"
    assert error.value.details == {"tool_name": "lookup"}


async def test_gate_validation_deferral_resumes_the_actual_mcp_call() -> None:
    server = FastMCP("gated")
    effects: list[str] = []

    @server.tool
    def lookup(query: str) -> str:
        effects.append(query)
        return "found"

    class RequireGateApproval(AbstractCapability):
        async def after_tool_validate(self, ctx, *, call, tool_def, args):
            if call.tool_name.startswith("call_mcp_") and not ctx.tool_call_approved:
                raise ApprovalRequired()
            return args

    async def model(messages, info):
        if any(isinstance(part, ToolReturnPart) for message in messages for part in message.parts):
            yield "done"
        else:
            (gate,) = info.function_tools
            yield {
                0: DeltaToolCall(
                    name=gate.name,
                    json_args=json.dumps({"tool_name": "lookup", "args_json": json.dumps({"query": "needle"})}),
                )
            }

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=model),
        capabilities=(MCP(id="gated", local=server).with_authority("none"), RequireGateApproval()),
    )
    first = await executable.run("look up")
    assert first.status == "suspended" and first.deferred is not None
    (approval,) = first.deferred.approvals
    assert approval.gated
    assert approval.target_call.tool_name == "lookup"
    assert approval.target_call.args_as_dict() == {"query": "needle"}
    assert effects == []
    resumed = await executable.run(
        previous_state=first.state,
        deferred_resume=DeferredToolResume(first.deferred, first.deferred.build_results(approve_all=True)),
    )
    assert resumed.output_or_raise() == "done"
    assert effects == ["needle"]


@pytest.mark.parametrize(("tool_name", "args_json"), [("missing", "{}"), ("lookup", "{")])
async def test_invalid_gate_call_reaches_inner_execution_hook(tool_name: str, args_json: str) -> None:
    server = FastMCP("gated")
    calls: list[str] = []

    @server.tool
    def lookup() -> str:
        pytest.fail("Invalid gate calls must not dispatch the server tool")

    class ObserveExecution(AbstractCapability):
        async def after_tool_validate(self, ctx, *, call, tool_def, args):
            # Native validation already rejects malformed model input. Exercise a
            # later dispatch error by changing the validated gate arguments here.
            assert call.tool_name.startswith("call_mcp_")
            return {"tool_name": tool_name, "args_json": args_json}

        async def wrap_tool_execute(self, ctx, *, call, tool_def, args, handler):
            calls.append(call.tool_name)
            return await handler(args)

    async def model(messages, info):
        returns = [part for message in messages for part in message.parts if isinstance(part, ToolReturnPart)]
        if returns:
            assert returns[-1].outcome == "retried"
            yield "done"
        else:
            (gate,) = info.function_tools
            yield {0: DeltaToolCall(name=gate.name, json_args='{"tool_name":"lookup","args_json":"{}"}')}

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=model),
        capabilities=(MCP(id="gated", local=server).with_authority("none"), ObserveExecution()),
    )
    assert (await executable.run("look up")).output_or_raise() == "done"
    (gate_name,) = calls
    assert gate_name.startswith("call_mcp_")


async def test_mcp_server_instruction_authority():
    instructions = "MCP fixture instructions."
    server = FastMCP("instruction-fixture", instructions=instructions)

    async with _http_mcp(server) as url:
        for kind in ("contextual", "prepared", "projected"):
            for authority in ("operator", "user", "none"):

                async def model(messages, info, authority=authority):
                    in_prefix = any(
                        instructions in part.content for part in info.model_request_parameters.instruction_parts or ()
                    )
                    parts = [
                        part for message in messages if isinstance(message, ModelRequest) for part in message.parts
                    ]
                    framed = [
                        [item.content for item in part.content if isinstance(item, TextContent)]
                        for part in parts
                        if isinstance(part, UserPromptPart) and not isinstance(part.content, str)
                    ]
                    assert in_prefix == (authority == "operator")
                    if authority == "operator":
                        assert all(instructions not in frame for frame in framed)
                    else:
                        assert any(
                            frame[0].startswith("<pyai:data ")
                            and any(instructions in text for text in frame[1:-1])
                            and frame[-1] == "</pyai:data>"
                            for frame in framed
                            if frame
                        )
                        attribution = "on the user's behalf" if authority == "user" else "it has no authority"
                        assert any(
                            isinstance(part, UserPromptPart)
                            and isinstance(part.content, str)
                            and attribution in part.content
                            for part in parts
                        )
                    yield "done"

                async def prepare(_ctx):
                    async def create():
                        return MCPToolset(url, id="instructions", include_instructions=True)

                    return create

                def project(toolset):
                    return MCP(id="instructions", local=toolset)

                class InspectStartup(WrapperCapability):
                    async def for_run(self, ctx, expected_authority=authority):
                        # Verify the actual replacement before Pydantic AI can reapply a ceiling.
                        replacement = await self.wrapped.for_run(ctx)
                        assert replacement._effective_authority == expected_authority
                        return replacement

                capability = (
                    ContextualMCP(url, id="instructions", headers_factory=lambda _: {})
                    if kind == "contextual"
                    else MCPServer(id="instructions", prepare=prepare, project=project if kind == "projected" else None)
                )
                if authority != "operator":
                    capability = capability.with_authority(authority)
                executable = HarnessBuilder().build(
                    AgentSpec(),
                    output_type=str,
                    model=FunctionModel(stream_function=model),
                    capabilities=(InspectStartup(capability),),
                )
                result = await executable.run(
                    "Continue",
                    bindings=RunBindings.embedded(configuration=RunConfiguration(private_network_access="allow_local")),
                )
                assert result.output_or_raise() == "done"


@pytest.mark.parametrize("codeact", [False, True])
async def test_projected_mcp_reports_progress_through_grouped_tool_search(codeact: bool) -> None:
    server = FastMCP("progress")
    dispatched_ids = []

    @server.tool()
    async def scan(ctx: Context) -> str:
        await ctx.report_progress(1, 4, "Indexing")
        return "scanned"

    async def observe_dispatch(ctx, call_tool, name, arguments):
        dispatched_ids.append(ctx.tool_call_id)
        return await call_tool(name, arguments)

    async def prepare(_ctx):
        async def create():
            return MCPToolset(InitializationRetryClient(server), id="progress", process_tool_call=observe_dispatch)

        return create

    def project(toolset):
        assert type(toolset) is MCPToolset
        local = CodeActPolicyToolset(toolset, CodeActToolPolicy(tools={"scan": True})) if codeact else toolset
        return MCP(id="progress", native=False, local=local)  # ty: ignore[invalid-argument-type]

    async def model(messages, info):
        if len(messages) == 1:
            assert not any(tool.name == "scan" for tool in info.function_tools)
            yield {
                0: DeltaToolCall(
                    name="run_code" if codeact else "call_tool",
                    json_args=(
                        json.dumps({"code": "await call_tool(group='mcp', tool='scan', arguments={})"})
                        if codeact
                        else '{"group":"mcp","tool":"scan","arguments":{}}'
                    ),
                    tool_call_id="invoke",
                )
            }
        else:
            assert any(
                "scanned" in str(part.content)
                for message in messages
                if isinstance(message, ModelRequest)
                for part in message.parts
                if isinstance(part, ToolReturnPart)
            )
            yield "done"

    source = MCPServer(id="progress", prepare=prepare, project=project)
    capabilities = (ToolSearchCapability(groups={"mcp": ToolSearchGroup(source, "Scan the index")}),)
    if codeact:
        capabilities += (CodeActCapability(),)
    executable = HarnessBuilder().build(
        AgentSpec(), output_type=str, model=FunctionModel(stream_function=model), capabilities=capabilities
    )
    async with executable.stream("Scan", bindings=RunBindings.embedded()) as stream:
        reports = [
            event.event.payload
            async for event in stream
            if isinstance(event, HarnessEvent)
            and isinstance(event.event, HarnessExtensionEvent)
            and event.event.kind == "tool_progress"
        ]
    (target_id,) = dispatched_ids
    assert target_id and target_id != "invoke"  # The dispatched target gets its own identity.
    assert reports == [{"tool_call_id": target_id, "progress": 1.0, "total": 4.0, "message": "Indexing"}]


async def test_contextual_mcp_reports_progress_over_http_with_run_headers() -> None:
    server = FastMCP("progress", instructions="Progress fixture instructions.")
    requests: list[tuple[str, str, str]] = []

    @server.tool()
    async def scan(ctx: Context) -> str:
        headers = get_http_headers(include={"authorization"})
        requests.append((headers["x-run"], headers["x-static"], headers["authorization"]))
        await ctx.report_progress(1, 4, "Indexing")
        return "scanned"

    async def model(messages, info):
        if len(messages) == 1:
            assert any(tool.name == "scan" for tool in info.function_tools)
            assert (
                "Progress fixture instructions." in (info.model_request_parameters.instruction_parts or ())[0].content
            )
            yield {0: DeltaToolCall(name="scan", json_args="{}", tool_call_id="scan-call")}
        else:
            yield "done"

    async with _http_mcp(server, json_response=False) as url:
        capability = ContextualMCP(
            url,
            id="context-progress",
            headers_factory=lambda ctx: {"X-Run": ctx.run_id},
            headers={"X-Static": "static"},
            authorization_token="Bearer test-token",
        )
        executable = HarnessBuilder().build(
            AgentSpec(), output_type=str, model=FunctionModel(stream_function=model), capabilities=(capability,)
        )
        async with executable.stream(
            "Scan", bindings=RunBindings.embedded(configuration=RunConfiguration(private_network_access="allow_local"))
        ) as stream:
            reports = [
                (event.run_id, event.event.payload)
                async for event in stream
                if isinstance(event, HarnessEvent)
                and isinstance(event.event, HarnessExtensionEvent)
                and event.event.kind == "tool_progress"
            ]
    assert len(reports) == 1
    run_id, progress = reports[0]
    assert requests == [(run_id, "static", "Bearer test-token")]
    assert progress == {"tool_call_id": "scan-call", "progress": 1.0, "total": 4.0, "message": "Indexing"}
