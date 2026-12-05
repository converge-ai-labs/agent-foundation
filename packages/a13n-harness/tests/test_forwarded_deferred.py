from __future__ import annotations

import json
from dataclasses import replace

import pytest
from a13n_harness import DeferredToolRequests, DeferredToolResume, DefinitionError, HarnessBuilder, RunError
from a13n_harness.capabilities import ProxyToolSearchConfig, ToolSearchCapability, ToolSearchGroup
from pydantic import TypeAdapter
from pydantic_ai import Tool, ToolApproved
from pydantic_ai.agent.spec import AgentSpec
from pydantic_ai.capabilities import Capability, HandleDeferredToolCalls
from pydantic_ai.messages import ModelRequest, ToolReturnPart
from pydantic_ai.models.function import DeltaToolCall, FunctionModel
from pydantic_ai.toolsets import FunctionToolset

pytestmark = pytest.mark.anyio


def _build(source, *, proxy=True, handler=None, calls=None, extra=(), plan=False, model_override=None):
    calls = calls or [
        ("invoke", {"group": "tools", "tool": "change", "arguments": {"value": 3}})
        if proxy
        else ("change", {"value": 3})
    ]

    async def model(messages, info):
        returns = [
            part
            for message in messages
            if isinstance(message, ModelRequest)
            for part in message.parts
            if isinstance(part, ToolReturnPart)
        ]
        if len(returns) == len(calls):
            yield "done"
        else:
            yield {
                i: DeltaToolCall(name=name, json_args=json.dumps(args), tool_call_id=f"model-{i}")
                for i, (name, args) in enumerate(calls)
            }

    capabilities = [
        ToolSearchCapability(
            groups={"tools": ToolSearchGroup(source, "Test operations")},
            config=ProxyToolSearchConfig(call_name="invoke"),
        )
        if proxy
        else Capability(toolsets=[source])
    ]
    if handler is not None:
        capabilities.append(HandleDeferredToolCalls(handler))
    if plan:
        from a13n_harness.capabilities import ToolSearchPlan, ToolSearchSelection

        capabilities = [source]
        search = ToolSearchPlan(
            groups={"tools": ToolSearchSelection("Test operations", capabilities=(source,))},
            config=ProxyToolSearchConfig(call_name="invoke"),
        )
    else:
        search = None
    return HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=model_override or model),
        capabilities=[*capabilities, *extra],
        tool_search=search,
    )


def _roundtrip(requests):
    adapter = TypeAdapter(DeferredToolRequests)
    return adapter.validate_json(adapter.dump_json(requests))


@pytest.mark.parametrize(
    ("proxy", "decision"),
    [
        (True, ToolApproved(override_args={"value": "7"})),
    ],
)
async def test_approval_roundtrip_resumes_the_target_once(proxy, decision):
    effects = []

    def change(value: int) -> int:
        effects.append(value)
        return value * 2

    def build():
        return _build(FunctionToolset([Tool(change, requires_approval=True)], id="operations"), proxy=proxy)

    first = await build().run("go")
    assert first.status == "suspended"
    assert first.state is not None and first.deferred is not None
    assert effects == []
    requests = _roundtrip(first.deferred)
    item = requests.approvals[0]
    assert item.model_call.tool_call_id == "model-0"
    assert item.forwarded is proxy
    assert item.target_call.tool_name == ("tools__change" if proxy else "change")
    assert item.target_identity == "tool/operations/change"
    resumed = await build().run(
        previous_state=first.state,
        deferred_resume=DeferredToolResume(
            requests, requests.build_results(approvals={item.target_call.tool_call_id: decision})
        ),
    )
    assert resumed.output_or_raise() == "done"
    assert effects == ([] if decision is False else [7 if isinstance(decision, ToolApproved) else 3])
    returns = [
        part
        for message in resumed.all_messages()
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, ToolReturnPart)
    ]
    assert len(returns) == 1
    assert returns[0].tool_call_id == "model-0"
    assert returns[0].tool_name == ("invoke" if proxy else "change")
    assert returns[0].outcome == ("denied" if decision is False else "success")
    assert resumed.usage.tool_calls == (0 if decision is False else 2 if proxy else 1)


@pytest.mark.parametrize("change", ["identity"])
async def test_resume_rejects_changed_target_before_effect(change):
    effects = []

    def change_tool(value: int):
        effects.append(value)
        return value

    tool = Tool(change_tool, name="change", requires_approval=True)
    first = await _build(FunctionToolset([tool], id="operations")).run("go")
    assert first.deferred is not None
    requests = first.deferred
    if change == "association":
        item = requests.approvals[0]
        requests.approvals[0] = replace(item, target_call=replace(item.target_call, args={"value": 9}))
    source = FunctionToolset(
        [] if change == "missing" else [tool], id="other" if change == "identity" else "operations"
    )
    with pytest.raises(DefinitionError) as error:
        await _build(source).run(
            previous_state=first.state,
            deferred_resume=DeferredToolResume(requests, requests.build_results(approve_all=True)),
        )
    assert error.value.code == "deferred_surface_mismatch"
    assert effects == []


async def test_wrong_reply_id_and_consumed_reply_are_rejected():
    def change(value: int):
        return value

    executable = _build(FunctionToolset([Tool(change, requires_approval=True)]))
    first = await executable.run("go")
    assert first.deferred is not None
    requests = first.deferred
    with pytest.raises(ValueError):
        requests.build_results(approvals={"model-0": True})
    resume = DeferredToolResume(requests, requests.build_results(approve_all=True))
    second = await executable.run(previous_state=first.state, deferred_resume=resume)
    assert second.status == "completed"
    with pytest.raises(RunError):
        executable.stream(previous_state=second.state, deferred_resume=resume)


@pytest.mark.parametrize(
    "declaration, policy, rules, suspended",
    [
        ("allow", "inherit", {"*": "allow", "tool/editor/*": "deny"}, False),
        ("deny", "inherit", {"*": "deny", "tool/editor/*": "deny", "tool/editor/selection": "allow"}, True),
    ],
)
async def test_grouped_client_permission_uses_target_identity(declaration, policy, rules, suspended):
    from a13n_harness.tools import ToolPermissions, ToolPermissionsCapability
    from a13n_harness.tools.client import (
        ClientToolDefinition,
        ClientToolsCapability,
        ClientToolsetDefinition,
        ClientToolsSpec,
    )

    source = ClientToolsCapability(
        spec=ClientToolsSpec(
            default_toolsets=(
                ClientToolsetDefinition(
                    toolset_id="editor",
                    tools=(
                        ClientToolDefinition(
                            name="selection",
                            description="Read selection",
                            parameters_json_schema={"type": "object"},
                            permission=declaration,
                        ),
                    ),
                ),
            )
        )
    )
    result = await _build(
        source,
        plan=True,
        calls=[("invoke", {"group": "tools", "tool": "selection", "arguments": {}})],
        # Allow the envelope independently so target-denial cases reach the client declaration.
        extra=(
            ToolPermissionsCapability(
                ToolPermissions(default=policy, rules={"tool/tool-search-controls/invoke": "allow", **rules})
            ),
        ),
    ).run("go")
    if suspended:
        assert result.status == "suspended" and result.deferred is not None
        (item,) = result.deferred.calls
        assert item.target_identity == "tool/editor/selection"
        assert item.target_call.tool_name == "tools__selection"
        assert not result.deferred.approvals
    else:
        assert result.output_or_raise() == "done" and result.deferred is None
        returns = [
            part
            for message in result.all_messages()
            if isinstance(message, ModelRequest)
            for part in message.parts
            if isinstance(part, ToolReturnPart)
        ]
        (denial,) = returns
        assert (denial.tool_call_id, denial.outcome) == ("model-0", "failed")
        diagnostic = json.loads(denial.content)
        assert diagnostic["ok"] is False
        assert (diagnostic["error"]["source"], diagnostic["error"]["code"]) == ("system", "tool_denied")


async def test_consumed_approval_cannot_authorize_a_later_call_reusing_the_same_id():
    effects = []

    def change(value: int):
        effects.append(value)
        return value

    async def model(messages, info):
        returns = [
            part
            for message in messages
            if isinstance(message, ModelRequest)
            for part in message.parts
            if isinstance(part, ToolReturnPart)
        ]
        if len(returns) < 2:
            yield {
                0: DeltaToolCall(
                    name="invoke",
                    json_args=json.dumps({"group": "tools", "tool": "change", "arguments": {"value": 3}}),
                    tool_call_id="reused",
                )
            }
        else:
            yield "done"

    source = FunctionToolset([Tool(change, requires_approval=True)], id="operations")
    first = await _build(source, model_override=model).run("go")
    assert first.deferred is not None
    second = await _build(source, model_override=model).run(
        previous_state=first.state,
        deferred_resume=DeferredToolResume(first.deferred, first.deferred.build_results(approve_all=True)),
    )
    assert second.status == "suspended" and second.deferred is not None
    assert effects == [3]
    assert second.deferred.approvals[0].target_call.tool_call_id != first.deferred.approvals[0].target_call.tool_call_id
