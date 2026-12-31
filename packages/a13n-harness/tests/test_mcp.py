import json
from collections.abc import AsyncIterator
from dataclasses import replace
from typing import Any, cast

import pytest
from a13n_harness import (
    AgentIdentityRef,
    AgentInstanceContext,
    AgentSpec,
    DefinitionError,
    HarnessBuilder,
    RunBindings,
    RunError,
    mcp,
)
from a13n_harness.context import AgentContext
from a13n_harness.mcp import (
    ContextualMCP,
    InitializationRetryClient,
    MCPContextHeaderBinding,
    MCPContextHeaders,
    MCPContextHeadersConfig,
    tool_progress,
)
from a13n_harness.tools.metadata import HARNESS_TOOL_METADATA_KEY
from a13n_harness.toolsets import FINAL_TOOL_OUTPUT_HARD_CHARS, tool_output_bytes, tool_output_text
from fastmcp import Context, FastMCP
from mcp.server import MCPServer
from pydantic_ai import Agent as PydanticAgent
from pydantic_ai import RunContext
from pydantic_ai.capabilities import MCP, AbstractCapability
from pydantic_ai.exceptions import UserError
from pydantic_ai.mcp import MCPToolset
from pydantic_ai.messages import ModelMessage, ModelRequest, ModelResponse, TextPart, ToolReturnPart
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, DeltaToolCalls, FunctionModel
from pydantic_ai.native_tools import MCPServerTool
from pydantic_ai.toolsets import WrapperToolset
from pydantic_ai.usage import RunUsage


def _tool_returns(messages: list[ModelMessage]) -> list[ToolReturnPart]:
    return [
        part
        for message in messages
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, ToolReturnPart)
    ]


def _mcp_model(kind: str) -> FunctionModel:
    async def stream(
        messages: list[ModelMessage],
        info: AgentInfo,
    ) -> AsyncIterator[str | DeltaToolCalls]:
        tool = next(tool for tool in info.function_tools if tool.name == "oversized")
        assert tool.kind == "function"
        assert HARNESS_TOOL_METADATA_KEY not in (tool.metadata or {})

        if not _tool_returns(messages):
            yield {
                0: DeltaToolCall(
                    name="oversized",
                    json_args=json.dumps({"kind": kind}),
                    tool_call_id="mcp-call-1",
                )
            }
        else:
            yield "done"

    return FunctionModel(stream_function=stream)


def test_native_mcp_capability_reconstructs_from_agent_spec_and_builds() -> None:
    spec = AgentSpec.from_dict(
        {
            "capabilities": [
                {
                    "MCP": {
                        "url": "https://mcp.example.com/mcp",
                        "id": "example",
                        "native": True,
                        "local": False,
                        "allowed_tools": ["search"],
                        "headers": {},
                        "defer_loading": False,
                    }
                }
            ]
        }
    )

    assert len(spec.capabilities) == 1
    assert spec.capabilities[0].name == "MCP"
    assert spec.capabilities[0].arguments["local"] is False
    schema = AgentSpec.model_json_schema_with_capabilities()
    capability_variants = schema["properties"]["capabilities"]["items"]["anyOf"]
    assert {"$ref": "#/$defs/spec_MCP"} in capability_variants
    assert not any("MCPToolset" in key for key in schema["$defs"])

    executable = HarnessBuilder().build(
        spec,
        output_type=str,
        model=FunctionModel(lambda messages, info: "unused"),
    )
    assert executable.definition.agent.capabilities == spec.capabilities
    leaves: list[Any] = []
    executable._agent.root_capability.apply(leaves.append)
    capability = next(item for item in leaves if isinstance(item, MCP))
    assert capability.id == "example"
    assert capability.url == "https://mcp.example.com/mcp"


@pytest.mark.anyio
@pytest.mark.parametrize("kind", ["text", "json"])
async def test_local_mcp_oversized_results_use_unmanaged_truncation(kind: str) -> None:
    server = MCPServer("oversized-results")

    @server.tool()
    def oversized(kind: str) -> Any:
        if kind == "text":
            return "x" * 300_000
        return {"kind": "json", "content": "y" * 300_000}

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=_mcp_model(kind),
        capabilities=(MCP(local=server, id="oversized-results"),),
    )

    result = await executable.run("Call the MCP tool", bindings=RunBindings.embedded())

    assert result.status == "completed"
    returns = _tool_returns(list(result.all_messages()))
    assert len(returns) == 1
    content = returns[0].content
    assert isinstance(content, dict)
    assert content["truncated"] is True
    assert content["output_file"] is None
    assert content["output_chars"] > FINAL_TOOL_OUTPUT_HARD_CHARS
    assert content["output_bytes"] > 256 * 1024
    assert len(tool_output_text(content)) <= FINAL_TOOL_OUTPUT_HARD_CHARS
    assert len(tool_output_bytes(content)) <= 256 * 1024


class _MCPContextDeps:
    def __init__(self, run_id: str = "run-1") -> None:
        from a13n_harness import RunConfiguration

        self.configuration = RunConfiguration()
        self._cleanups = {}
        self.run_id = run_id
        self.thread_id = "thread-1"
        self.instance = AgentInstanceContext(
            identity=AgentIdentityRef(
                issuer="test",
                subject="workload",
                user_id="user-1",
                tenant_id="tenant-1",
            ),
            agent_instance_id="instance-1",
            parent_agent_instance_id="parent-1",
            delegation_id="delegation-1",
            actor="actor-1",
        )
        self.metadata = {
            "text": "direct",
            "number": 7,
            "enabled": True,
            "object": {"z": [True, False], "a": 1},
            "items": ["one", 2],
            "absent": None,
        }
        self._capabilities: dict[str, AbstractCapability[AgentContext]] = {}

    def _run_capability(self, capability_id: str) -> AbstractCapability[AgentContext] | None:
        return self._capabilities.get(capability_id)

    def _record_run_capability(
        self,
        capability_id: str,
        capability: AbstractCapability[AgentContext],
    ) -> None:
        self._capabilities[capability_id] = capability

    def _register_run_cleanup(self, key, close):
        self._cleanups[key] = close


def _run_context(deps: _MCPContextDeps) -> RunContext[AgentContext]:
    return RunContext(
        deps=cast(AgentContext, deps),
        model=FunctionModel(lambda messages, info: "unused"),
        usage=RunUsage(),
    )


@pytest.mark.anyio
async def test_mcp_progress_masks_missing_tool_call_id_and_restores_outer_scope() -> None:
    unidentified = _run_context(_MCPContextDeps())
    identified = replace(unidentified, tool_call_id="outer-call")

    async with tool_progress(identified):
        outer = mcp._active_progress.get()
        assert outer is not None
        with pytest.raises(ValueError, match="scope exit"):
            async with tool_progress(unidentified):
                assert mcp._active_progress.get() is None
                raise ValueError("scope exit")
        assert mcp._active_progress.get() is outer
    assert mcp._active_progress.get() is None


@pytest.mark.anyio
@pytest.mark.parametrize("explicit", [False, True])
async def test_mcp_progress_delegates_each_notification_once(explicit, monkeypatch) -> None:
    server = FastMCP("progress")

    @server.tool()
    async def scan(ctx: Context) -> str:
        await ctx.report_progress(1, 4, "Indexing")
        return "scanned"

    notifications = []
    reports = []

    async def default_handler(progress, total, message):
        notifications.append(("default", progress, total, message))

    async def explicit_handler(progress, total, message):
        notifications.append(("explicit", progress, total, message))

    async def report(self, progress, total, message):
        reports.append((self.tool_call_id, progress, total, message))

    monkeypatch.setattr(mcp._ToolProgress, "report", report)
    client = InitializationRetryClient(server, progress_handler=default_handler)
    ctx = replace(_run_context(_MCPContextDeps()), tool_call_id="scan-call")
    async with client, tool_progress(ctx):
        await client.call_tool_mcp("scan", {}, progress_handler=explicit_handler if explicit else None)

    assert reports == [("scan-call", 1.0, 4.0, "Indexing")]
    assert notifications == [("explicit" if explicit else "default", 1.0, 4.0, "Indexing")]


def test_mcp_context_headers_resolve_exact_sources_and_canonical_json() -> None:
    resolver = MCPContextHeaders(
        MCPContextHeadersConfig(
            headers={
                "X-Issuer": MCPContextHeaderBinding("identity.issuer"),
                "X-User": MCPContextHeaderBinding("identity.user_id"),
                "X-Instance": MCPContextHeaderBinding("instance.agent_instance_id"),
                "X-Run": MCPContextHeaderBinding("context.run_id"),
                "X-Text": MCPContextHeaderBinding("context.metadata.text"),
                "X-Number": MCPContextHeaderBinding("context.metadata.number"),
                "X-Enabled": MCPContextHeaderBinding("context.metadata.enabled"),
                "X-Object": MCPContextHeaderBinding("context.metadata.object"),
                "X-Items": MCPContextHeaderBinding("context.metadata.items"),
                "X-Optional": MCPContextHeaderBinding("context.metadata.absent", required=False),
            }
        )
    )

    headers = resolver(cast(AgentContext, _MCPContextDeps()))

    assert headers == {
        "X-Issuer": "test",
        "X-User": "user-1",
        "X-Instance": "instance-1",
        "X-Run": "run-1",
        "X-Text": "direct",
        "X-Number": "7",
        "X-Enabled": "true",
        "X-Object": '{"a":1,"z":[true,false]}',
        "X-Items": '["one",2]',
    }


def test_mcp_context_headers_report_required_missing_values() -> None:
    resolver = MCPContextHeaders(
        MCPContextHeadersConfig(
            headers={"X-Missing": MCPContextHeaderBinding("identity.agent_id")},
        )
    )

    with pytest.raises(RunError) as error:
        resolver(cast(AgentContext, _MCPContextDeps()))

    assert error.value.code == "mcp_context_header_missing"
    assert error.value.details == {
        "header": "X-Missing",
        "source": "identity.agent_id",
    }


# Names that stop short of the "identity." and "context.metadata." prefixes; other unknown names share one rejection.
@pytest.mark.parametrize("source", ["identity", "context.metadata"])
def test_mcp_context_header_bindings_reject_unsupported_sources(source: str) -> None:
    with pytest.raises(DefinitionError) as error:
        MCPContextHeaderBinding(source)

    assert error.value.code == "mcp_context_header_invalid"


def test_mcp_context_header_config_rejects_case_insensitive_duplicates() -> None:
    with pytest.raises(DefinitionError) as error:
        MCPContextHeadersConfig(
            headers={
                "X-Tenant": MCPContextHeaderBinding("identity.tenant_id"),
                "x-tenant": MCPContextHeaderBinding("identity.user_id"),
            }
        )

    assert error.value.code == "mcp_context_header_conflict"


@pytest.mark.anyio
@pytest.mark.parametrize(("authority", "local"), [("operator", False), ("none", True), ("none", False)])
async def test_contextual_mcp_builds_and_reuses_one_fresh_upstream_capability_per_logical_run(authority, local) -> None:
    calls: list[str] = []

    async def headers_factory(context: AgentContext) -> dict[str, str]:
        calls.append(context.run_id)
        return {"X-Run": context.run_id}

    capability = ContextualMCP(
        "https://mcp.example.com/mcp",
        id="context-server",
        headers_factory=headers_factory,
        native=True,
        local=local,
        headers={"X-Static": "static"},
        allowed_tools=["search"],
    )
    if authority != "operator":
        capability = capability.with_authority(authority)
    first_deps = _MCPContextDeps("run-1")

    assert capability.get_native_tools() == []
    assert capability.get_toolset() is None
    first = await capability.for_run(_run_context(first_deps))
    recovered = await capability.for_run(_run_context(first_deps))
    second = await capability.for_run(_run_context(_MCPContextDeps("run-2")))

    assert first is recovered
    assert first is not second
    assert calls == ["run-1", "run-2"]
    assert set(first_deps._capabilities) == {"a13n.mcp.context.context-server"}
    assert isinstance(first, MCP)
    assert first._effective_authority == authority
    assert first.headers == {"X-Static": "static", "X-Run": "run-1"}
    if authority == "operator":
        (native,) = first.get_native_tools()
        assert isinstance(native, MCPServerTool)
        assert native.headers == first.headers
        assert native.allowed_tools == ["search"]
    else:
        assert first.get_native_tools() == []
        if local:
            assert first.get_toolset() is not None
        else:
            with pytest.raises(UserError, match="can't use native MCP alone"):
                first.get_toolset()


@pytest.mark.parametrize(
    "arguments",
    [
        {"url": "mcp.example.com/mcp", "native": True, "local": False},
        {"url": "https://mcp.example.com/mcp", "native": False, "local": False},
    ],
)
def test_contextual_mcp_rejects_invalid_static_recipes(arguments: dict[str, object]) -> None:
    with pytest.raises(DefinitionError) as error:
        ContextualMCP(
            id="context-server",
            headers_factory=lambda context: {"X-Run": context.run_id},
            **arguments,  # type: ignore[arg-type]
        )

    assert error.value.code == "mcp_definition_invalid"


def test_contextual_mcp_rejects_ids_containing_colons() -> None:
    with pytest.raises(DefinitionError) as error:
        ContextualMCP(
            "https://mcp.example.com/mcp",
            id="context:server",
            headers_factory=lambda context: {"X-Run": context.run_id},
        )

    assert error.value.code == "mcp_definition_invalid"


@pytest.mark.anyio
async def test_contextual_mcp_replacement_is_reextracted_by_pydantic_ai() -> None:
    def model(messages, info):
        del messages
        native = info.model_request_parameters.native_tools[0]
        assert native.headers == {"X-Run": "run-1"}
        return ModelResponse(parts=[TextPart(content="done")])

    capability = ContextualMCP(
        "https://mcp.example.com/mcp",
        id="context-server",
        headers_factory=lambda context: {"X-Run": context.run_id},
        native=True,
        local=False,
    )
    agent = PydanticAgent(
        FunctionModel(model),
        deps_type=AgentContext,
        capabilities=(capability,),
    )

    result = await agent.run("test", deps=cast(AgentContext, _MCPContextDeps()))

    assert result.output == "done"


@pytest.mark.anyio
async def test_contextual_mcp_sends_fresh_headers_on_openai_responses() -> None:
    import httpx2
    from pydantic_ai.models.openai import OpenAIResponsesModel
    from pydantic_ai.providers.openai import OpenAIProvider

    from .test_responses_transport import events

    sent_headers = []

    def respond(request: httpx2.Request) -> httpx2.Response:
        (server,) = [tool for tool in json.loads(request.content)["tools"] if tool["type"] == "mcp"]
        sent_headers.append(server["headers"])
        return httpx2.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content="".join(f"data: {json.dumps(event)}\n\n" for event in events()),
        )

    capability = ContextualMCP(
        "https://mcp.example.com/mcp",
        id="context-server",
        headers_factory=lambda context: {"X-Run": context.run_id},
        headers={"X-Static": "static"},
        native=True,
        local=False,
    )
    run_ids = []
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(respond)) as client:
        model = OpenAIResponsesModel("gpt-6.2-sol", provider=OpenAIProvider(api_key="test", http_client=client))
        executable = HarnessBuilder().build(AgentSpec(), model=model, output_type=str, capabilities=(capability,))
        for _ in range(2):
            result = await executable.run("test", bindings=RunBindings.embedded())
            assert result.output_or_raise() == "OK"
            run_ids.append(result.run_id)

    assert len(set(run_ids)) == 2
    assert sent_headers == [{"X-Static": "static", "X-Run": run_id} for run_id in run_ids]


@pytest.mark.anyio
@pytest.mark.parametrize("routed", [False, True])
async def test_contextual_mcp_rejects_unsupported_native_headers_on_anthropic(routed) -> None:
    import httpx2
    from pydantic_ai.models.anthropic import AnthropicModel
    from pydantic_ai.models.test import TestModel
    from pydantic_ai.providers.anthropic import AnthropicProvider

    capability = ContextualMCP(
        "https://mcp.example.com/mcp",
        id="context-server",
        headers_factory=lambda _: {"X-Run": "scoped-value"},
        native=True,
        local=False,
    )

    def unexpected_request(_request):
        pytest.fail("Unsupported MCP headers must be rejected before provider dispatch")

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(unexpected_request)) as client:
        model = AnthropicModel("claude-sonnet-4-6", provider=AnthropicProvider(api_key="test", http_client=client))

        class RouteToAnthropic(AbstractCapability[AgentContext]):
            async def before_model_request(self, ctx, request_context):
                return replace(request_context, model=model)

        agent = PydanticAgent(
            TestModel() if routed else model,
            deps_type=AgentContext,
            capabilities=(capability, RouteToAnthropic()) if routed else (capability,),
        )
        with pytest.raises(RunError, match="native MCP adapter does not support custom headers") as error:
            await agent.run("test", deps=_run_context(_MCPContextDeps()).deps)
    assert error.value.code == "mcp_configuration_unsupported"
    assert "scoped-value" not in str(error.value)


@pytest.mark.anyio
async def test_contextual_mcp_keeps_local_fallback_on_anthropic() -> None:
    from pydantic_ai.models import ModelRequestContext, ModelRequestParameters
    from pydantic_ai.models.anthropic import AnthropicModel
    from pydantic_ai.providers.anthropic import AnthropicProvider
    from pydantic_ai.tools import ToolDefinition

    capability = ContextualMCP(
        "https://mcp.example.com/mcp",
        id="context-server",
        headers_factory=lambda _: {"X-Run": "scoped-value"},
        native=True,
        local=True,
    )
    model = AnthropicModel("claude-sonnet-4-6", provider=AnthropicProvider(api_key="test"))
    ctx = replace(_run_context(_MCPContextDeps()), model=model)
    active = await capability.for_run(ctx)
    (native,) = active.get_native_tools()
    assert isinstance(native, MCPServerTool)
    local_tool = ToolDefinition(name="lookup", unless_native=native.unique_id)
    request = ModelRequestContext(
        model=model,
        messages=[],
        model_settings=None,
        model_request_parameters=ModelRequestParameters(native_tools=[native], function_tools=[local_tool]),
    )

    prepared = await active.prepare_model_request(ctx, request)
    _, wire = model.prepare_request(None, prepared.model_request_parameters)

    assert not wire.native_tools
    assert [tool.name for tool in wire.function_tools] == ["lookup"]
    assert isinstance(active, MCP)
    assert isinstance(active.local, MCPToolset)
    async with active.local.client.transport.httpx_client_factory() as client:
        assert client.headers["X-Run"] == "scoped-value"


@pytest.mark.anyio
async def test_contextual_mcp_constructs_local_transport_after_header_resolution() -> None:
    capability = ContextualMCP(
        "https://mcp.example.com/mcp",
        id="context-server",
        headers_factory=lambda context: {"X-Run": context.run_id},
        native=False,
        local=True,
    )

    active = await capability.for_run(_run_context(_MCPContextDeps()))

    assert isinstance(active, MCP)
    assert active.headers == {"X-Run": "run-1"}
    assert active.local is not None
    assert active.get_toolset() is not None


@pytest.mark.anyio
@pytest.mark.parametrize("kind", ["omitted", "list", "handler"])
async def test_contextual_mcp_passes_roots_to_local_client(kind: str) -> None:
    async def roots_handler(_):
        return ["file:///project"]

    roots = {"omitted": None, "list": ["file:///project"], "handler": roots_handler}[kind]
    capability = ContextualMCP(
        "https://mcp.example.com/mcp",
        id="context-server",
        headers_factory=lambda _: {},
        roots=roots,
    )
    active = await capability.for_run(_run_context(_MCPContextDeps()))
    assert isinstance(active, MCP)
    assert isinstance(active.local, MCPToolset)
    callback = active.local.client._session_kwargs["list_roots_callback"]
    if kind == "omitted":
        assert callback is None
    else:
        assert callback is not None
        assert [str(root.uri) for root in (await callback(None)).roots] == ["file:///project"]


@pytest.mark.anyio
async def test_contextual_mcp_rejects_static_and_resolved_header_conflicts() -> None:
    capability = ContextualMCP(
        "https://mcp.example.com/mcp",
        id="context-server",
        headers_factory=lambda context: {"x-tenant": context.instance.identity.require_claim("tenant_id")},
        native=True,
        local=False,
        headers={"X-Tenant": "static"},
    )

    with pytest.raises(DefinitionError) as error:
        await capability.for_run(_run_context(_MCPContextDeps()))

    assert error.value.code == "mcp_context_header_conflict"


@pytest.mark.anyio
async def test_native_mcp_toolset_lifecycle_is_isolated_on_concurrent_cancellation() -> None:
    import asyncio

    from pydantic_ai.toolsets import DynamicToolset, FunctionToolset

    entered: list[str] = []
    closed: list[str] = []
    active = asyncio.Event()

    class OwnedTools(FunctionToolset[AgentContext]):
        def __init__(self, run_id: str):
            super().__init__(id="owned")
            self.run_id = run_id

        async def __aenter__(self):
            entered.append(self.run_id)
            return await super().__aenter__()

        async def __aexit__(self, *args):
            closed.append(self.run_id)
            return await super().__aexit__(*args)

    def factory(ctx: RunContext[AgentContext]) -> OwnedTools:
        return OwnedTools(ctx.deps.run_id)

    async def model(messages, info):
        if len(entered) == 2:
            active.set()
        await asyncio.Event().wait()
        yield "unreachable"

    executable = HarnessBuilder().build(
        AgentSpec(),
        model=FunctionModel(stream_function=model),
        output_type=str,
        capabilities=(MCP(id="owned", local=DynamicToolset(factory, per_run_step=False)),),
    )
    tasks = [asyncio.create_task(executable.run("test", bindings=RunBindings.embedded())) for _ in range(2)]
    try:
        async with asyncio.timeout(5):
            await active.wait()
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
    assert len(entered) == 2
    assert len(set(entered)) == 2
    assert sorted(closed) == sorted(entered)


@pytest.mark.anyio
async def test_local_mcp_invocation_retains_client_after_foreground_run_close():
    import asyncio

    from a13n_harness.capabilities.tool_execution import ToolExecutionCapability
    from a13n_harness.tool_execution import ToolExecutionConfig, ToolExecutionRuntime

    server = MCPServer("retained-call")
    entered, finish = asyncio.Event(), asyncio.Event()
    calls = 0
    receipt = None

    @server.tool()
    async def lookup() -> str:
        nonlocal calls
        calls += 1
        entered.set()
        await finish.wait()
        return "retained MCP value"

    async def model(messages, info):
        nonlocal receipt
        returns = _tool_returns(messages)
        if not returns:
            yield {0: DeltaToolCall(name="lookup", json_args="{}", tool_call_id="retained-mcp")}
        else:
            receipt = returns[-1].content
            yield "conversation continues"

    runtime = ToolExecutionRuntime()
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=model),
        capabilities=(
            MCP(local=server, id="retained-call"),
            ToolExecutionCapability(ToolExecutionConfig(mode="auto", foreground_wait_seconds=0)),
        ),
    )
    result = await executable.run("start", bindings=RunBindings.embedded(tool_execution=runtime))
    assert result.status == "completed"
    await entered.wait()
    assert receipt["execution_id"].startswith("exec-")
    finish.set()
    completed = await runtime.wait(result.thread_id, receipt["execution_id"])
    assert completed.record.status == "succeeded", completed.record
    assert "retained MCP value" in str(completed.result)
    assert calls == 1
    assert await runtime.close() == ()


@pytest.mark.parametrize("prefix", [True, False, "docs"])
def test_custom_mcp_projection_cannot_be_combined_with_tool_prefix(prefix) -> None:
    async def prepare(_ctx):
        pytest.fail("Definition validation must not start the server")

    def project(_toolset):
        pytest.fail("Definition validation must not project tools")

    with pytest.raises(DefinitionError, match="Cannot combine a custom MCP projection with tool_prefix") as error:
        mcp.MCPServer(id="docs", prepare=prepare, project=project, tool_prefix=prefix)
    assert error.value.code == "mcp_definition_invalid"


@pytest.mark.anyio
@pytest.mark.parametrize(
    "projection", ["default", "legacy", "nested-legacy", "custom-dispatch", "overridden-legacy", "already-scoped"]
)
async def test_mcp_server_defers_prepared_tools_until_loaded(projection, monkeypatch) -> None:
    from a13n_harness.mcp import MCPServer as HarnessMCPServer
    from fastmcp import Client

    server = FastMCP("Lookup")
    model_tool_name = "index_find" if projection == "nested-legacy" else "lookup"
    scopes = []
    initialize = mcp._ToolProgress.__init__

    def track_scope(self, deps, tool_call_id):
        scopes.append(tool_call_id)
        initialize(self, deps, tool_call_id)

    monkeypatch.setattr(mcp._ToolProgress, "__init__", track_scope)

    @server.tool
    def lookup() -> str:
        return "found"

    class OverriddenLegacy(mcp.ProgressMCPToolset):
        async def call_tool(self, name, tool_args, ctx, tool):
            return await self.direct_call_tool(name, tool_args)

    async def factory() -> MCPToolset[AgentContext]:
        if projection == "overridden-legacy":
            toolset_type = OverriddenLegacy
        elif projection in {"default", "already-scoped"}:
            toolset_type = MCPToolset
        else:
            toolset_type = mcp.ProgressMCPToolset
        return toolset_type(Client(server), id="lookup-server")

    async def prepare(ctx):
        return factory

    def project(toolset):
        class CustomDispatch(WrapperToolset[AgentContext]):
            async def call_tool(self, name, tool_args, ctx, tool):
                return await toolset.direct_call_tool(name, tool_args)

        if projection == "nested-legacy":
            local = (
                toolset.filtered(lambda _ctx, _tool: True)
                .renamed({"find": "lookup"})
                .prefixed("index")
                .approval_required(lambda _ctx, _tool, _args: False)
            )
        elif projection == "custom-dispatch":
            local = CustomDispatch(toolset)
        else:
            local = mcp._ProgressToolset(toolset)
        return MCP(id="lookup-server", local=local, defer_loading=True)  # ty: ignore[invalid-argument-type]

    async def model(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str | DeltaToolCalls]:
        returns = _tool_returns(messages)
        visible = {tool.name for tool in info.function_tools}
        if not returns:
            assert visible == {"load_capability"}
            yield {0: DeltaToolCall(name="load_capability", json_args='{"id":"lookup-server"}', tool_call_id="load-1")}
        elif len(returns) == 1:
            assert model_tool_name in visible
            yield {0: DeltaToolCall(name=model_tool_name, json_args="{}", tool_call_id="lookup-1")}
        else:
            assert returns[-1].content == "found"
            yield "done"

    capability = HarnessMCPServer(
        id="lookup-server",
        prepare=prepare,
        defer_loading=True,
        project=project if projection in {"nested-legacy", "custom-dispatch", "already-scoped"} else None,
    )
    assert capability.defer_loading
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=model),
        capabilities=(capability,),
    )
    result = await executable.run("Load the lookup tool")
    assert result.output_or_raise() == "done"
    assert scopes == ["lookup-1"]


@pytest.mark.anyio
async def test_native_mcp_app_metadata_survives_parallel_calls_and_state_roundtrip() -> None:
    from a13n_harness import HarnessState
    from fastmcp import FastMCP
    from fastmcp.tools import ToolResult
    from mcp.types import TextContent

    server = FastMCP("Native Apps")

    @server.tool(meta={"ui": {"resourceUri": "ui://native/app.html"}})
    def show(value: int) -> ToolResult:
        return ToolResult(
            content=[TextContent(type="text", text="shown")],
            structured_content={"value": value},
            meta={"private": value},
        )

    @server.tool(meta={"ui": {"visibility": ["app"]}})
    def app_only() -> str:
        return "browser only"

    async def model(messages, info):
        assert "app_only" not in {tool.name for tool in info.function_tools}
        if _tool_returns(messages):
            yield "done"
        else:
            yield {
                index: DeltaToolCall(name="show", json_args=json.dumps({"value": index}), tool_call_id=f"app-{index}")
                for index in (0, 1)
            }

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=model),
        capabilities=(MCP(local=server, id="native-apps"),),
    )
    result = await executable.run("Show both", bindings=RunBindings.embedded())
    assert result.output_or_raise() == "done"
    returns = _tool_returns(list(result.all_messages()))
    assert {part.tool_call_id for part in returns} == {"app-0", "app-1"}
    for part in returns:
        value = int(part.tool_call_id[-1])
        assert part.content == {"value": value}
        app = part.metadata["mcp_app"]
        assert app["toolset_id"] == "native-apps"
        assert app["tool_input"] == {"value": value}
        assert app["result"]["_meta"]["private"] == value
        assert app["result"]["isError"] is False
    # The embedded Harness preserves the public payload for its own Host.
    state = HarnessState.model_validate_json(result.state.model_dump_json())
    assert state == result.state


@pytest.mark.anyio
async def test_started_mcp_session_does_not_keep_launching_run_context_alive():
    import gc
    from weakref import ref

    from fastmcp import Client, FastMCP
    from pydantic_ai._run_context import get_current_run_context, set_current_run_context
    from pydantic_ai.mcp import MCPToolset

    deps = _MCPContextDeps()
    deps._mcp_startups = {}
    client = Client(FastMCP("retention"))

    async def prepare(ctx):
        assert ctx.deps is deps

        async def factory():
            return MCPToolset(client, id="retention")

        return factory

    run_ctx = _run_context(deps)
    weak_run = ref(run_ctx)
    server = mcp.MCPServer(id="retention", prepare=prepare)
    try:
        with set_current_run_context(run_ctx):
            await server.for_run(run_ctx)
            assert get_current_run_context() is run_ctx
        assert client.is_connected()
        del run_ctx
        gc.collect()
        assert weak_run() is None
        assert client.is_connected()
    finally:
        for cleanup in deps._cleanups.values():
            await cleanup()
