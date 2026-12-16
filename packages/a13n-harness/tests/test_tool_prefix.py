from hashlib import blake2s

import pytest
from a13n_harness import AgentSpec, DefinitionError, HarnessBuilder, RunBindings
from a13n_harness.mcp import ContextualMCP, MCPServer
from a13n_harness.tools import BoundedPrefixToolset, ToolPermissions, ToolPermissionsCapability, derive_tool_prefix
from a13n_harness.tools.identity import identify_tool, source_tool_id, tool_identity
from a13n_harness.tools.prefix import prefixed_tool_name
from a13n_harness.toolsets.codeact import CodeActPolicyToolset, CodeActToolPolicy, resolve_codeact_eligibility
from fastmcp import FastMCP
from pydantic_ai import RunContext
from pydantic_ai.mcp import MCPToolset
from pydantic_ai.models.function import DeltaToolCall, FunctionModel
from pydantic_ai.models.test import TestModel
from pydantic_ai.toolsets import FunctionToolset
from pydantic_ai.usage import RunUsage

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize(
    ("label", "expected"), [("365", "mcp_365"), ("files", "mcp_files"), ("OpenViking", "openviking")]
)
def test_derive_readable_prefix(label, expected):
    assert derive_tool_prefix(label, stable_key="mcp-" + label) == expected


def test_derive_prefix_fallback_and_shortening():
    digest = blake2s(b"id", digest_size=4).hexdigest()
    assert derive_tool_prefix("飞书知识库", stable_key="id", fallback_kind="9你好") == f"mcp_{digest}"
    assert derive_tool_prefix("a" * 30, stable_key="id") == "a" * 13 + "_" + blake2s(b"id", digest_size=3).hexdigest()


async def test_compacted_tool_preserves_owner_policy_and_dispatch():
    native = "catalog." + "tool" * 20
    source = FunctionToolset(id="catalog")

    @source.tool(name=native)
    def invoke(ctx: RunContext[None]) -> str:
        assert ctx.tool_name == native
        return "dispatched"

    # A policy for the exact native spelling remains valid after projection.
    policy = CodeActPolicyToolset(source, CodeActToolPolicy(tools={native: True}))
    wrapped = BoundedPrefixToolset(policy, "docs")
    ctx = RunContext(deps=None, model=TestModel(), usage=RunUsage())
    prepared = await wrapped.get_tools(ctx)
    name = prefixed_tool_name("docs", native)
    assert len(name) == 64 and "." not in name
    assert resolve_codeact_eligibility(name, prepared[name])
    assert await wrapped.call_tool(name, {}, ctx, prepared[name]) == "dispatched"


@pytest.mark.parametrize(
    ("prefix", "expected"), [(True, "openviking_lookup"), ("docs", "docs_lookup"), (False, "lookup")]
)
async def test_mcp_prefix_keeps_native_filter_and_permission(prefix, expected):
    server = FastMCP("fixture")

    @server.tool
    def lookup() -> str:
        pytest.fail("The permission rule uses the native name and denies this call")

    @server.tool
    def hidden() -> str:
        return "hidden"

    async def prepare(_ctx):
        async def factory():
            return MCPToolset(server, id="mcp-openviking")

        return factory

    async def stream(messages, info):
        assert {tool.name for tool in info.function_tools} == {expected}
        if len(messages) == 1:
            yield {0: DeltaToolCall(name=expected, json_args="{}", tool_call_id="call")}
        else:
            yield "done"

    cap = MCPServer(id="mcp-openviking", prepare=prepare, tools=("lookup",), tool_prefix=prefix)
    permission = ToolPermissionsCapability(ToolPermissions(rules={"mcp/mcp-openviking/lookup": "deny"}))
    result = (
        await HarnessBuilder()
        .build(
            AgentSpec(), output_type=str, model=FunctionModel(stream_function=stream), capabilities=[cap, permission]
        )
        .run("use lookup", bindings=RunBindings.embedded())
    )
    assert result.output_or_raise() == "done"


async def test_compacted_definition_retains_original_identity():
    name = "lookup." + "x" * 80
    ctx = RunContext(deps=None, model=TestModel(), usage=RunUsage())
    server = FastMCP("fixture")

    @server.tool(name=name)
    def lookup() -> str:
        return "found"

    async with (wrapped := BoundedPrefixToolset(MCPToolset(server, id="mcp-docs"), "docs")):
        [prepared] = (await wrapped.get_tools(ctx)).values()
        assert tool_identity(identify_tool(prepared).tool_def).tool_id == source_tool_id("mcp-docs", name, kind="mcp")


def test_contextual_mcp_rejects_invalid_prefix():
    with pytest.raises(DefinitionError, match="Invalid MCP tool prefix"):
        ContextualMCP("https://example.com/mcp", id="mcp-one", headers_factory=lambda _: {}, tool_prefix="Uppercase")
