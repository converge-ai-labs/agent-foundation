from __future__ import annotations

import json
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Any

import pytest
from a13n_harness import AbstractHarnessPlugin, AgentSpec, HarnessBuilder, RunBindings
from a13n_harness.capabilities import (
    CodeActCapability,
    ProxyToolSearchConfig,
    ToolSearchCapability,
    ToolSearchGroup,
    ToolSearchPlan,
    ToolSearchSelection,
)
from a13n_harness.toolsets import CodeActPolicyToolset, CodeActToolPolicy
from pydantic_ai import Tool, ToolDefinition
from pydantic_ai.capabilities import AbstractCapability, Capability, ToolSearch
from pydantic_ai.messages import ModelMessage, ModelRequest, ToolReturnPart
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, DeltaToolCalls, FunctionModel
from pydantic_ai.profiles import ModelProfile
from pydantic_ai.toolsets import FunctionToolset
from pydantic_ai.usage import UsageLimits

pytestmark = pytest.mark.anyio


def _returns(messages: list[ModelMessage]) -> list[ToolReturnPart]:
    return [
        part
        for message in messages
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, ToolReturnPart)
    ]


def _group(
    *tools: Any,
    group: str = "crm",
    eligible: bool = True,
    instructions: str = "Use exact customer IDs.",
    config: ProxyToolSearchConfig | None = None,
) -> ToolSearchCapability:
    source = FunctionToolset(list(tools), instructions=instructions)
    return ToolSearchCapability(
        groups={
            group: ToolSearchGroup(
                CodeActPolicyToolset(source, CodeActToolPolicy(default=eligible)), f"{group} operations"
            )
        },
        config=config,
    )


async def _run(
    capabilities: tuple,
    calls: list[tuple[str, dict[str, Any]]],
    *,
    inspect: Callable[[int, AgentInfo], None] | None = None,
    bindings: RunBindings | None = None,
    usage_limits: UsageLimits | None = None,
    toolset_instructions: bool = True,
    tool_search: ToolSearchPlan | None = None,
    plugins: tuple[AbstractHarnessPlugin, ...] = (),
    profile: ModelProfile | None = None,
    batched: bool = False,
):
    requests = 0
    returns: list[ToolReturnPart] = []

    async def model(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str | DeltaToolCalls]:
        nonlocal requests, returns
        if inspect:
            inspect(requests, info)
        returns = _returns(messages)
        index = requests
        requests += 1
        if batched:
            if index > 0 or not calls:
                yield "done"
                return
            yield {
                i: DeltaToolCall(name=name, json_args=json.dumps(args), tool_call_id=f"call-{i}")
                for i, (name, args) in enumerate(calls)
            }
            return
        if index >= len(calls):
            yield "done"
            return
        name, args = calls[index]
        yield {0: DeltaToolCall(name=name, json_args=json.dumps(args), tool_call_id=f"call-{index}")}

    executable = HarnessBuilder().build(
        AgentSpec(usage_limits=usage_limits or UsageLimits(), toolset_instructions=toolset_instructions),
        output_type=str,
        model=FunctionModel(stream_function=model, profile=profile),
        capabilities=capabilities,
        tool_search=tool_search,
        plugins=plugins,
    )
    result = await executable.run("test", bindings=bindings or RunBindings.embedded())
    return result, returns


async def test_proxy_discovers_exact_schemas_and_dispatches_through_original_hooks() -> None:
    effects: list[int] = []
    validated: list[str] = []
    executed: list[str] = []

    def double(value: int) -> int:
        """Double a customer value."""
        effects.append(value)
        return value * 2

    @dataclass
    class Hooks(AbstractCapability):
        async def after_tool_validate(self, ctx, *, call, tool_def, args):
            validated.append(call.tool_name)
            return args

        async def before_tool_execute(self, ctx, *, call, tool_def, args):
            executed.append(call.tool_name)
            return args

    def inspect(_step: int, info: AgentInfo) -> None:
        definitions = {tool.name: tool for tool in info.function_tools}
        assert set(definitions) == {"discover_tools", "describe_tool", "call_tool", "list_tools", "list_tool_groups"}
        assert "enum" not in definitions["call_tool"].parameters_json_schema["properties"]["group"]
        assert "crm operations" not in definitions["discover_tools"].description
        assert "Double a customer" not in definitions["discover_tools"].description
        assert "<tool-name>tool_search</tool-name>" in info.instructions
        assert "Use exact customer IDs." not in info.instructions

    result, returns = await _run(
        (_group(double), Hooks()),
        [
            ("discover_tools", {"query": "double"}),
            ("call_tool", {"group": "crm", "tool": "double", "arguments": {"value": "21"}}),
        ],
        inspect=inspect,
    )
    assert result.output_or_raise() == "done"
    assert effects == [21]
    found = returns[0].content["tools"][0]
    assert found["parameters_json_schema"]["properties"]["value"]["type"] == "integer"
    assert found["instructions"] == ["Use exact customer IDs."]
    assert found["codeact_eligible"] is True
    assert returns[-1].content == 42
    assert validated == ["discover_tools", "call_tool", "crm__double"]
    assert executed == validated


@pytest.mark.parametrize("use_plan", [True])
async def test_codeact_can_search_and_call_proxy_without_expanding_business_catalog(use_plan: bool) -> None:
    calls: list[int] = []

    def double(value: int) -> int:
        calls.append(value)
        return value * 2

    def inspect(_step: int, info: AgentInfo) -> None:
        runner = next(tool for tool in info.function_tools if tool.name == "run_code")
        catalog = info.instructions or ""
        assert "`discover_tools`" in catalog
        assert "`call_tool`" in catalog
        assert "crm__double" not in catalog
        assert "`double`" not in catalog
        assert "`discover_tools`" not in runner.description

    source = """found = await discover_tools(query='double', group='crm')
match = found['tools'][0]
await call_tool(group=match['group'], tool=match['tool'], arguments={'value': 21})"""
    capability = Capability(toolsets=[CodeActPolicyToolset(FunctionToolset([double]), CodeActToolPolicy(default=True))])
    result, returns = await _run(
        (CodeActCapability(), capability if use_plan else _group(double)),
        [("run_code", {"code": source})],
        inspect=inspect,
        tool_search=ToolSearchPlan(groups={"crm": ToolSearchSelection("CRM operations", capabilities=(capability,))})
        if use_plan
        else None,
    )
    assert result.output_or_raise() == "done"
    assert returns[-1].content == 42
    assert calls == [21]


async def test_codeact_proxy_does_not_grant_target_eligibility() -> None:
    calls = []

    def forbidden() -> str:
        calls.append(True)
        return "forbidden"

    result, returns = await _run(
        (CodeActCapability(), _group(forbidden, eligible=False)),
        [("run_code", {"code": "await call_tool(group='crm', tool='forbidden', arguments={})"})],
    )
    assert result.output_or_raise() == "done"
    assert calls == []
    # Pre-dispatch errors can be retry prompts rather than ToolReturnParts.
    assert not any(part.content == "forbidden" for part in returns)


async def test_invalid_arguments_do_not_execute_target() -> None:
    calls = []

    def typed(value: int) -> int:
        calls.append(value)
        return value

    result, _ = await _run(
        (_group(typed),),
        [("call_tool", {"group": "crm", "tool": "typed", "arguments": {"value": "invalid"}})],
    )
    assert result.output_or_raise() == "done"
    assert calls == []


@pytest.mark.parametrize("codeact", [True])
async def test_proxy_preserves_managed_authorization_and_successful_call_accounting(codeact: bool) -> None:
    from a13n_harness.tools import HarnessTool, InvocationPolicyCapability, InvocationPolicyDecision

    from .test_managed_invocation import _metadata

    effects: list[int] = []
    policy_calls: list[tuple[str, dict]] = []
    usage: list[int] = []
    manager_ids: list[int] = []

    def write(value: int) -> int:
        effects.append(value)
        return value

    async def policy(invocation, metadata, *, context):
        policy_calls.append((metadata.tool_id, dict(invocation.normalized_arguments)))
        return InvocationPolicyDecision.deny("not allowed")

    @dataclass
    class InspectUsage(AbstractCapability):
        async def before_tool_execute(self, ctx, *, call, tool_def, args):
            manager_ids.append(id(ctx.tool_manager))
            return args

        async def before_model_request(self, ctx, request_context):
            usage.append(ctx.usage.tool_calls)
            return request_context

    capabilities = (_group(HarnessTool(write, harness_metadata=_metadata())), InspectUsage())
    call = ("call_tool", {"group": "crm", "tool": "write", "arguments": {"value": "7"}})
    if codeact:
        capabilities += (CodeActCapability(),)
        call = ("run_code", {"code": "await call_tool(group='crm', tool='write', arguments={'value': '7'})"})
    result, _ = await _run(
        capabilities,
        [call],
        bindings=RunBindings.embedded(capabilities=(InvocationPolicyCapability(evaluator=policy),)),
    )
    assert result.output_or_raise() == "done"
    assert effects == []
    assert policy_calls == [("math.add", {"value": 7})]
    assert usage == [0, 0]
    assert len(manager_ids) == 2 and len(set(manager_ids)) == 1


@pytest.mark.parametrize("codeact", [True])
async def test_proxy_usage_limit_admits_one_actual_target_not_a_second_router_call(codeact: bool) -> None:
    effects = []
    usage = []

    def work() -> str:
        effects.append(True)
        return "worked"

    @dataclass
    class Usage(AbstractCapability):
        async def before_model_request(self, ctx, request_context):
            usage.append(ctx.usage.tool_calls)
            return request_context

    capabilities = (_group(work), Usage())
    call = ("call_tool", {"group": "crm", "tool": "work", "arguments": {}})
    if codeact:
        capabilities += (CodeActCapability(),)
        call = ("run_code", {"code": "await call_tool(group='crm', tool='work', arguments={})"})
    result, _ = await _run(capabilities, [call], usage_limits=UsageLimits(tool_calls_limit=2))
    assert result.output_or_raise() == "done"
    assert effects == [True]
    assert usage == [0, 2]
    effects.clear()
    # The parent + target cannot fit; reject before the target has any effect.
    result, _ = await _run(capabilities, [call], usage_limits=UsageLimits(tool_calls_limit=1))
    assert effects == []


@pytest.mark.parametrize("resolution", ["approve", "unresolved"])
async def test_proxy_preserves_inline_approval_and_suspends_unresolved_target(resolution: str) -> None:
    from pydantic_ai.capabilities import HandleDeferredToolCalls
    from pydantic_ai.tools import DeferredToolResults, ToolDenied

    effects = []

    def change(value: int) -> int:
        effects.append(value)
        return value

    async def handler(ctx, requests):
        assert len(requests.approvals) == 1
        request = requests.approvals[0]
        assert request.tool_name == "crm__change"
        return DeferredToolResults(
            approvals={request.tool_call_id: True if resolution == "approve" else ToolDenied("No")}
        )

    caps = (_group(Tool(change, requires_approval=True)),)
    if resolution != "unresolved":
        caps += (HandleDeferredToolCalls(handler=handler),)
    result, returns = await _run(caps, [("call_tool", {"group": "crm", "tool": "change", "arguments": {"value": 3}})])
    if resolution == "unresolved":
        assert result.status == "suspended" and result.deferred is not None
        assert result.deferred.approvals[0].target_call.tool_name == "crm__change"
        assert effects == [] and returns == []
        return
    assert result.output_or_raise() == "done"
    assert effects == ([3] if resolution == "approve" else [])
    assert returns[-1].outcome == ("success" if resolution == "approve" else "failed")


def test_proxy_configuration_errors_explain_how_to_fix_the_source() -> None:
    from a13n_harness.tools.tool_search import validate_proxy_target
    from pydantic_ai.exceptions import UserError

    with pytest.raises(ValueError, match="start with a letter"):
        ProxyToolSearchConfig(search_name="bad name")
    with pytest.raises(ValueError, match=r"ToolSearchGroup\.description must be non-blank"):
        ToolSearchCapability(groups={"crm": ToolSearchGroup(FunctionToolset(), " ")})
    with pytest.raises(UserError, match="remove defer_loading=True"):
        validate_proxy_target(ToolDefinition(name="lookup", defer_loading=True))
    with pytest.raises(UserError, match="native=False, local=True"):
        validate_proxy_target(ToolDefinition(name="lookup", unless_native=True))
    validate_proxy_target(ToolDefinition(name="lookup", kind="external"))
    with pytest.raises(UserError, match="Leave control, output, and provider-native tools directly exposed"):
        validate_proxy_target(ToolDefinition(name="lookup", kind="output"))


@pytest.mark.parametrize("plugin_source", [True])
def test_grouping_does_not_authorize_reserved_source_capabilities(plugin_source: bool) -> None:
    from a13n_harness import DefinitionError
    from a13n_harness.capabilities import CodeActCapability
    from a13n_harness.tools.surface import ToolSurfaceCapability

    # A plugin cannot contribute definition-only CodeAct; neither source can
    # contribute mandatory surface infrastructure, even behind a group wrapper.
    source = CodeActCapability() if plugin_source else ToolSurfaceCapability()
    proxy = ToolSearchCapability(groups={"restricted": ToolSearchGroup(source, "Restricted source")})

    class Plugin(AbstractHarnessPlugin):
        @property
        def plugin_id(self) -> str:
            return "restricted-tools"

        def get_capabilities(self):
            return (proxy,)

    with pytest.raises(DefinitionError) as error:
        HarnessBuilder().build(
            AgentSpec(),
            output_type=str,
            model=FunctionModel(lambda messages, info: "done"),
            capabilities=() if plugin_source else (proxy,),
            plugins=(Plugin(),) if plugin_source else (),
        )
    assert error.value.code == "capability_scope_invalid"
    assert error.value.details["source"] == ("plugin" if plugin_source else "definition")


async def _text_stream() -> AsyncIterator[str]:
    yield "done"


async def test_build_plan_survives_model_recovery_without_replaying_completed_target() -> None:
    from a13n_harness import ModelRecoveryPolicy

    effects: list[str] = []
    requests = 0

    def write() -> str:
        effects.append("written")
        return "saved"

    source = Capability(toolsets=[FunctionToolset([write])])

    async def model(messages, info):
        nonlocal requests
        requests += 1
        assert {tool.name for tool in info.function_tools} == {
            "discover_tools",
            "describe_tool",
            "call_tool",
            "list_tools",
            "list_tool_groups",
        }
        if requests == 1:
            yield {
                0: DeltaToolCall(
                    name="call_tool",
                    json_args='{"group":"storage","tool":"write","arguments":{}}',
                    tool_call_id="call-write",
                )
            }
        elif requests == 2:
            yield "partial answer"
            raise ConnectionResetError("stream disconnected")
        else:
            assert any(part.content == "saved" for part in _returns(messages))
            yield "recovered"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=model),
        capabilities=(source,),
        tool_search=ToolSearchPlan(groups={"storage": ToolSearchSelection("Storage tools", capabilities=(source,))}),
        model_recovery=ModelRecoveryPolicy(
            enabled=True, max_attempts=2, backoff_initial_seconds=0, backoff_max_seconds=0
        ),
    )
    result = await executable.run("test", bindings=RunBindings.embedded())
    assert result.output_or_raise() == "recovered"
    assert effects == ["written"]
    assert requests == 3


@pytest.mark.parametrize(("codeact", "mode"), [(True, "ask")])
async def test_proxy_target_permission_gate_precedes_business_dispatch(codeact: bool, mode: str) -> None:
    from a13n_harness.tools import ToolPermissions, ToolPermissionsCapability

    effects = []

    def forbidden() -> str:
        effects.append(True)
        return "not allowed"

    capabilities = (
        _group(forbidden),
        ToolPermissionsCapability(ToolPermissions(default="allow", rules={"tool/native/forbidden": mode})),
    )
    call = ("call_tool", {"group": "crm", "tool": "forbidden", "arguments": {}})
    if codeact:
        capabilities += (CodeActCapability(),)
        call = ("run_code", {"code": "await call_tool(group='crm', tool='forbidden', arguments={})"})
    result, _ = await _run(capabilities, [call])
    assert result.status == ("suspended" if mode == "ask" and not codeact else "completed")
    assert not effects


@pytest.mark.parametrize("resolution", ["permission-deny"])
async def test_discovered_codeact_tool_preserves_permissions_and_inline_approval(resolution: str) -> None:
    from a13n_harness.tools import ToolPermissions, ToolPermissionsCapability
    from pydantic_ai.capabilities import HandleDeferredToolCalls
    from pydantic_ai.tools import DeferredToolResults, ToolDenied

    effects: list[int] = []
    approvals: list[str] = []

    def change(value: int) -> int:
        effects.append(value)
        return value

    async def handler(ctx, requests):
        assert len(requests.approvals) == 1
        request = requests.approvals[0]
        approvals.append(request.tool_name)
        return DeferredToolResults(
            approvals={request.tool_call_id: True if resolution == "approve" else ToolDenied("No")}
        )

    source = Capability(
        toolsets=[
            CodeActPolicyToolset(
                FunctionToolset([Tool(change, defer_loading=True, requires_approval=True)], id="secure"),
                CodeActToolPolicy(default=True),
            )
        ]
    )
    capabilities = (
        source,
        CodeActCapability(),
        ToolSearch(strategy="keywords"),
        HandleDeferredToolCalls(handler=handler),
    )
    if resolution == "permission-deny":
        capabilities += (
            ToolPermissionsCapability(ToolPermissions(default="allow", rules={"tool/secure/change": "deny"})),
        )
    result, returns = await _run(
        capabilities,
        [("search_tools", {"queries": ["change"]}), ("run_code", {"code": "await change(value='3')"})],
    )
    assert result.output_or_raise() == "done"
    assert effects == ([3] if resolution == "approve" else [])
    assert approvals == ([] if resolution == "permission-deny" else ["change"])
    assert returns[-1].outcome == ("success" if resolution == "approve" else "failed")


@pytest.mark.parametrize(
    "value",
    [
        {"mode": "native", "max_results": 5},
        {"mode": "native", "search_name": "search"},
        {"mode": "proxy", "strategy": "bm25"},
        {"mode": "native", "strategy": "keywords"},
        {"mode": "unknown"},
        {"mode": "proxy", "max_results": True},
    ],
)
def test_search_configuration_rejects_inapplicable_settings(value) -> None:
    from a13n_harness.tools.tool_search import ToolSearchConfig
    from pydantic import TypeAdapter, ValidationError

    with pytest.raises(ValidationError):
        TypeAdapter(ToolSearchConfig).validate_python(value)


def _connector_surface(*tools: Any, group: str = "github") -> ToolSearchCapability:
    return ToolSearchCapability(
        groups={
            group: ToolSearchGroup(
                CodeActPolicyToolset(
                    FunctionToolset(list(tools), id="connector-source"), CodeActToolPolicy(default=True)
                ),
                "GitHub operations",
            )
        },
        config=ProxyToolSearchConfig(
            search_name="search_connector_tools",
            describe_name="describe_connector_tool",
            call_name="call_connector_tool",
            list_name="list_connector_tools",
            groups_name="list_connector_groups",
        ),
        surface_id="test.connector-tools",
    )


@pytest.mark.parametrize("use_plan", [True])
async def test_disjoint_proxy_surfaces_keep_all_controls_and_guidance_scoped(use_plan: bool) -> None:
    effects = []

    def customer() -> str:
        effects.append("crm")
        return "customer"

    def pull_request() -> str:
        effects.append("github")
        return "pull request"

    capabilities = [_connector_surface(pull_request)]
    plan = None
    if use_plan:
        source = Capability(tools=[customer], id="crm-source")
        capabilities.append(source)
        plan = ToolSearchPlan(groups={"crm": ToolSearchSelection("Customer operations", capabilities=(source,))})
    else:
        capabilities.append(_group(customer))

    def inspect(_step: int, info: AgentInfo) -> None:
        assert {tool.name for tool in info.function_tools} == {
            "discover_tools",
            "describe_tool",
            "call_tool",
            "list_tools",
            "list_tool_groups",
            "search_connector_tools",
            "describe_connector_tool",
            "call_connector_tool",
            "list_connector_tools",
            "list_connector_groups",
        }
        assert "search_connector_tools" in info.instructions
        assert "discover_tools" in info.instructions

    result, returns = await _run(
        tuple(capabilities),
        [
            ("discover_tools", {"query": ""}),
            ("search_connector_tools", {"query": ""}),
            ("list_tool_groups", {}),
            ("list_connector_groups", {}),
            ("list_tools", {}),
            ("list_connector_tools", {}),
            ("describe_tool", {"group": "crm", "tool": "customer"}),
            ("describe_connector_tool", {"group": "github", "tool": "pull_request"}),
            ("call_tool", {"group": "crm", "tool": "customer", "arguments": {}}),
            ("call_connector_tool", {"group": "github", "tool": "pull_request", "arguments": {}}),
        ],
        inspect=inspect,
        tool_search=plan,
    )
    assert result.output_or_raise() == "done"
    assert [entry["group"] for entry in returns[0].content["tools"]] == ["crm"]
    assert [entry["group"] for entry in returns[1].content["tools"]] == ["github"]
    assert [entry["group"] for entry in returns[2].content["groups"]] == ["crm"]
    assert [entry["group"] for entry in returns[3].content["groups"]] == ["github"]
    assert [entry["group"] for entry in returns[4].content["tools"]] == ["crm"]
    assert [entry["group"] for entry in returns[5].content["tools"]] == ["github"]
    assert returns[6].content["tool"]["tool"] == "customer"
    assert returns[7].content["tool"]["tool"] == "pull_request"
    assert [part.content for part in returns[-2:]] == ["customer", "pull request"]
    assert effects == ["crm", "github"]


async def test_proxy_controls_cannot_target_another_surface_group() -> None:
    effects = []

    def customer() -> str:
        return "customer"

    def pull_request() -> str:
        effects.append("write")
        return "pull request"

    calls = [
        ("discover_tools", {"group": "github", "query": ""}),
        ("list_tools", {"group": "github"}),
        ("describe_tool", {"group": "github", "tool": "pull_request"}),
        ("call_tool", {"group": "github", "tool": "pull_request", "arguments": {}}),
    ]
    result, returns = await _run((_group(customer), _connector_surface(pull_request)), calls)
    assert result.output_or_raise() == "done"
    assert not effects
    assert len(returns) == len(calls)
    for (control, _), retry in zip(calls, returns, strict=True):
        assert retry.outcome == "retried"
        assert retry.tool_name == control
        assert "pull_request" not in str(retry.content)
        assert "GitHub operations" not in str(retry.content)


async def test_overlapping_surface_groups_fail_instead_of_sharing_members() -> None:
    def customer() -> str:
        return "customer"

    def pull_request() -> str:
        return "pull request"

    result, returns = await _run(
        (_group(customer), _connector_surface(pull_request, group="crm")), [("list_tool_groups", {})]
    )
    assert result.status == "failed"
    assert returns == []
