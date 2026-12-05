import json
from collections.abc import AsyncIterator
from typing import Any, cast

import pytest
from a13n_harness import (
    AgentIdentityRef,
    AgentInstanceContext,
    AgentSpec,
    DefinitionError,
    HarnessBuilder,
    RunBindings,
)
from a13n_harness.context import AgentContext
from a13n_harness.mcp import (
    ContextualMCP,
    MCPContextHeaderBinding,
    MCPContextHeaders,
    MCPContextHeadersConfig,
)
from a13n_harness.tools.metadata import HARNESS_TOOL_METADATA_KEY
from a13n_harness.toolsets import FINAL_TOOL_OUTPUT_HARD_CHARS, tool_output_bytes, tool_output_text
from mcp.server import MCPServer
from pydantic_ai import RunContext
from pydantic_ai.capabilities import MCP, AbstractCapability
from pydantic_ai.mcp import MCPToolset
from pydantic_ai.messages import ModelMessage, ModelRequest, ToolReturnPart
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, DeltaToolCalls, FunctionModel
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
@pytest.mark.parametrize("kind", ["json"])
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
    assert content["output_file_path"] is None
    assert content["output_chars"] > FINAL_TOOL_OUTPUT_HARD_CHARS
    assert content["output_bytes"] > 256 * 1024
    assert len(tool_output_text(content)) <= FINAL_TOOL_OUTPUT_HARD_CHARS
    assert len(tool_output_bytes(content)) <= 256 * 1024


class _MCPContextDeps:
    def __init__(self, run_id: str = "run-1") -> None:
        from a13n_harness import RunConfiguration

        self.configuration = RunConfiguration()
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


def _run_context(deps: _MCPContextDeps) -> RunContext[AgentContext]:
    return RunContext(
        deps=cast(AgentContext, deps),
        model=FunctionModel(lambda messages, info: "unused"),
        usage=RunUsage(),
    )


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


# Names that stop short of the "identity." and "context.metadata." prefixes; other unknown names share one rejection.


@pytest.mark.anyio
@pytest.mark.parametrize("authority", ["operator"])
async def test_contextual_mcp_builds_and_reuses_one_fresh_upstream_capability_per_logical_run(authority) -> None:
    calls: list[str] = []

    async def headers_factory(context: AgentContext) -> dict[str, str]:
        calls.append(context.run_id)
        return {"X-Run": context.run_id}

    capability = ContextualMCP(
        "https://mcp.example.com/mcp",
        id="context-server",
        headers_factory=headers_factory,
        native=True,
        local=False,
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
    native = first.get_native_tools()[0]
    assert native.headers == {"X-Static": "static", "X-Run": "run-1"}
    assert native.allowed_tools == ["search"]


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
async def test_mcp_server_defers_prepared_tools_until_loaded() -> None:
    from a13n_harness.mcp import MCPServer as HarnessMCPServer
    from fastmcp import Client, FastMCP

    server = FastMCP("Lookup")

    @server.tool
    def lookup() -> str:
        return "found"

    async def factory() -> MCPToolset[AgentContext]:
        return MCPToolset(Client(server), id="lookup-server")

    async def prepare(ctx):
        return factory

    async def model(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str | DeltaToolCalls]:
        returns = _tool_returns(messages)
        visible = {tool.name for tool in info.function_tools}
        if not returns:
            assert visible == {"load_capability"}
            yield {0: DeltaToolCall(name="load_capability", json_args='{"id":"lookup-server"}', tool_call_id="load-1")}
        elif len(returns) == 1:
            assert "lookup" in visible
            yield {0: DeltaToolCall(name="lookup", json_args="{}", tool_call_id="lookup-1")}
        else:
            assert returns[-1].content == "found"
            yield "done"

    capability = HarnessMCPServer(id="lookup-server", prepare=prepare, defer_loading=True)
    assert capability.defer_loading
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=model),
        capabilities=(capability,),
    )
    result = await executable.run("Load the lookup tool")
    assert result.output_or_raise() == "done"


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
