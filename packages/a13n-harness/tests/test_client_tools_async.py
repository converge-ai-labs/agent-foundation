"""Native and ACP dispatch of managed asynchronous client tools and questions."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator

import pytest
from a13n_harness import AgentSpec, DeferredToolResume, HarnessBuilder, RunBindings, ToolExecutionRuntime
from a13n_harness.capabilities import (
    AsyncUserInteractionCapability,
    ToolSearchPlan,
    ToolSearchSelection,
    UserInteractionCapability,
)
from a13n_harness.tools import (
    ClientToolDefinition,
    ClientToolsCapability,
    ClientToolsetDefinition,
    ClientToolsSpec,
    InvocationPolicyCapability,
    InvocationPolicyDecision,
    ToolPermissions,
    ToolPermissionsCapability,
)
from pydantic_ai import ToolApproved
from pydantic_ai.messages import ModelMessage, ModelRequest, ToolReturnPart
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, DeltaToolCalls, FunctionModel
from pydantic_ai.tools import DeferredToolResults

pytestmark = pytest.mark.anyio

_QUESTIONS = {
    "questions": [
        {
            "header": "Scope",
            "question": "  Which scope?  ",
            "options": [
                {"label": "Focused", "description": "The current component"},
                {"label": "Broad", "description": "The whole repository"},
            ],
        }
    ]
}
_SCHEMA = {"type": "object", "properties": {"ctx": {"type": "string"}}}


def _client_tools(*, mixed=False):
    tools = [
        ClientToolDefinition(
            name="lookup",
            description="Look up a record asynchronously.",
            parameters_json_schema=_SCHEMA,
            instruction="Use approved record labels.",
            # This author-controlled metadata must not change executable semantics.
            metadata={"a13n.tool-execution": "owned", "a13n.harness.recovery_retry_safe": True},
            mode="async",
        )
    ]
    if mixed:
        tools.append(
            ClientToolDefinition(name="blocking_lookup", description="Look it up.", parameters_json_schema=_SCHEMA)
        )
    return ClientToolsCapability(
        spec=ClientToolsSpec(default_toolsets=(ClientToolsetDefinition(toolset_id="records", tools=tuple(tools)),))
    )


def _build(capabilities, *, calls=(), tool_search=None, fixed_call_id=None):
    pending = iter(calls)
    surfaces = []
    returns = []

    async def model(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str | DeltaToolCalls]:
        surfaces.append({tool.name: tool for tool in info.function_tools})
        returns[:] = [
            part
            for message in messages
            if isinstance(message, ModelRequest)
            for part in message.parts
            if isinstance(part, ToolReturnPart)
        ]
        call = next(pending, None)
        if call is None:
            yield "continued"
        else:
            name, arguments = call
            yield {
                0: DeltaToolCall(
                    name=name, json_args=json.dumps(arguments), tool_call_id=fixed_call_id or f"call-{len(surfaces)}"
                )
            }

    executable = HarnessBuilder().build(
        AgentSpec(),
        capabilities=capabilities,
        tool_search=tool_search,
        model=FunctionModel(stream_function=model),
        output_type=str,
    )
    return executable, surfaces, returns


async def test_async_tools_are_omitted_without_runtime_and_do_not_remove_blocking_tools():
    executable, surfaces, _ = _build(
        (AsyncUserInteractionCapability(), UserInteractionCapability(), _client_tools(mixed=True))
    )
    result = await executable.run("go", bindings=RunBindings.embedded())
    assert result.output_or_raise() == "continued"
    assert {name: tool.kind for name, tool in surfaces[0].items()} == {
        "ask_user_question": "external",
        "blocking_lookup": "external",
    }


async def test_async_question_commits_normalized_request_and_continues_despite_external_deferral_disabled():
    runtime = ToolExecutionRuntime()
    executable, surfaces, returns = _build(
        (AsyncUserInteractionCapability(), UserInteractionCapability()),
        calls=(("ask_user_question_async", _QUESTIONS),),
    )
    result = await executable.run(
        "clarify", bindings=RunBindings.embedded(tool_execution=runtime, deferred_tools_supported=False)
    )
    assert result.output_or_raise() == "continued"
    assert set(surfaces[0]) == {"ask_user_question_async"}
    assert surfaces[0]["ask_user_question_async"].kind == "function"
    assert result.state is not None
    thread_id = result.state.thread_id
    receipt = returns[0].content
    assert isinstance(receipt, dict) and receipt["type"] == "tool_execution_receipt"
    saved = await runtime.result(thread_id, receipt["execution_id"])
    assert saved is not None and saved.external is not None
    assert saved.external.kind == "ask_user_question" and saved.external.awaiting_response
    question = saved.external.arguments["questions"][0]
    assert question["question"] == "Which scope?"
    assert question["multiSelect"] is False
    assert not runtime.active and not runtime._order


@pytest.mark.parametrize("mode", ["allow", "deny", "ask"])
async def test_async_client_obeys_native_permissions_before_admission_and_strict_managed_tools(mode):
    runtime = ToolExecutionRuntime(max_active=1)
    policy_calls = []

    async def evaluate(invocation, metadata, *, context):
        assert metadata.tool_id.startswith("a13n.client-tool.")
        policy_calls.append(invocation.normalized_arguments)
        return InvocationPolicyDecision.allow()

    permissions = ToolPermissionsCapability(ToolPermissions(rules={"tool/records/lookup": mode}))
    executable, _, returns = _build((_client_tools(), permissions), calls=(("lookup", {"ctx": "ordinary argument"}),))

    def bindings():
        return RunBindings.embedded(
            tool_execution=runtime,
            capabilities=(InvocationPolicyCapability(evaluator=evaluate, strict_managed_tools=True),),
        )

    first = await executable.run("go", bindings=bindings())
    assert first.state is not None
    thread_id = first.state.thread_id
    if mode == "ask":
        assert first.status == "suspended" and first.deferred is not None
        assert not await runtime.summarize(thread_id)
        assert policy_calls == []
        first = await executable.run(
            bindings=bindings(),
            previous_state=first.state,
            deferred_resume=DeferredToolResume(
                first.deferred, DeferredToolResults(approvals={"call-1": ToolApproved()})
            ),
        )
    assert first.output_or_raise() == "continued"
    rows = await runtime.summarize(thread_id)
    if mode == "deny":
        assert not rows and not policy_calls
        return
    assert len(rows) == len(policy_calls) == 1
    assert rows[0].execution_id == returns[0].content["execution_id"]
    assert not runtime.active and not runtime._order
    saved = await runtime.result(thread_id, rows[0].execution_id)
    assert saved is not None and saved.external is not None
    assert saved.external.arguments == {"ctx": "ordinary argument"}
    assert saved.external.tool_identity == "tool/records/lookup"


async def test_async_client_is_discoverable_and_dispatchable_through_tool_search():
    runtime = ToolExecutionRuntime()
    client = _client_tools()
    plan = ToolSearchPlan(groups={"client": ToolSearchSelection("Client tools", capabilities=(client,))})
    executable, surfaces, returns = _build(
        (client,),
        tool_search=plan,
        calls=(
            ("discover_tools", {"query": "lookup"}),
            ("call_tool", {"group": "client", "tool": "lookup", "arguments": {"ctx": "record"}}),
        ),
    )
    result = await executable.run("go", bindings=RunBindings.embedded(tool_execution=runtime))
    assert result.output_or_raise() == "continued" and result.state is not None
    assert "lookup" not in surfaces[0]
    assert returns[0].content["tools"][0]["parameters_json_schema"] == _SCHEMA
    rows = await runtime.summarize(result.state.thread_id)
    assert len(rows) == 1 and rows[0].execution_id == returns[1].content["execution_id"]
