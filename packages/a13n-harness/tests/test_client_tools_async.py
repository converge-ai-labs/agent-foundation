"""Native and ACP dispatch of managed asynchronous client tools and questions."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator

import pytest
from a13n_harness import AgentSpec, DeferredToolResume, HarnessBuilder, RunBindings, ToolExecutionRuntime
from a13n_harness.acp import AcpHostToolBridge
from a13n_harness.capabilities import (
    AsyncUserInteractionCapability,
    ToolReviewAssessment,
    ToolReviewResult,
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
from acp import schema
from pydantic_ai import ToolApproved
from pydantic_ai.capabilities import AbstractCapability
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


def test_blocking_client_mode_keeps_canonical_default_serialization():
    blocking = ClientToolDefinition(name="lookup", description="Look it up.", parameters_json_schema=_SCHEMA)
    explicit = ClientToolDefinition(
        name="lookup", description="Look it up.", parameters_json_schema=_SCHEMA, mode="blocking"
    )
    assert explicit.model_dump() == blocking.model_dump()
    assert "mode" not in blocking.model_dump(mode="json")
    async_tool = _client_tools().spec.default_toolsets[0].tools[0]
    assert async_tool.model_dump(mode="json")["mode"] == "async"
    assert ClientToolDefinition.model_validate_json(async_tool.model_dump_json()) == async_tool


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


@pytest.mark.parametrize(
    ("arguments", "error"),
    [
        ({"questions": []}, "Invalid external tool arguments"),
        ({"questions": [_QUESTIONS["questions"][0]] * 2}, "question texts must be unique"),
        (
            {
                "questions": [
                    {
                        **_QUESTIONS["questions"][0],
                        "options": [{"label": f"Option {index}", "description": "é" * 4096} for index in range(4)],
                        "question": f"Question {question}",
                    }
                    for question in range(3)
                ]
            },
            "arguments_too_large",
        ),
    ],
)
async def test_invalid_async_question_returns_failure_without_an_execution(arguments, error):
    runtime = ToolExecutionRuntime()
    executable, _, returns = _build(
        (AsyncUserInteractionCapability(),), calls=(("ask_user_question_async", arguments),)
    )
    result = await executable.run("go", bindings=RunBindings.embedded(tool_execution=runtime))
    assert result.output_or_raise() == "continued"
    assert result.state is not None and not await runtime.summarize(result.state.thread_id)
    assert returns[0].outcome == "failed" and error in str(returns[0].content)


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


@pytest.mark.parametrize("second_argument", ["first", "second"])
async def test_async_client_treats_reused_call_id_in_distinct_native_responses_as_separate_calls(second_argument):
    runtime = ToolExecutionRuntime()
    executable, _, returns = _build(
        (_client_tools(),),
        calls=(("lookup", {"ctx": "first"}), ("lookup", {"ctx": second_argument})),
        fixed_call_id="local-call-0",
    )
    result = await executable.run("go", bindings=RunBindings.embedded(tool_execution=runtime))
    assert result.output_or_raise() == "continued" and result.state is not None
    first, second = returns
    assert first.tool_call_id == second.tool_call_id == "local-call-0"
    assert first.content["execution_id"] != second.content["execution_id"]
    rows = await runtime.summarize(result.state.thread_id)
    assert {row.execution_id for row in rows} == {first.content["execution_id"], second.content["execution_id"]}
    assert {row.tool_call_id for row in rows} == {"local-call-0"}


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


@pytest.mark.parametrize("mode", ["allow", "deny", "ask", "review"])
async def test_acp_bridge_exposes_managed_async_tools_and_deduplicates_only_explicit_anchors(mode):
    runtime = ToolExecutionRuntime()
    client, questions = _client_tools(), AsyncUserInteractionCapability()
    reviewed = []

    class Reviewer:
        async def review(self, request, *, context):
            reviewed.append(request.tool_call_id)
            return ToolReviewResult(assessment=ToolReviewAssessment(risk="low", reason="Test review"))

    permission = ToolPermissionsCapability(ToolPermissions(rules={"tool/records/lookup": mode}), reviewer=Reviewer())
    bridge = AcpHostToolBridge((client, questions, permission))
    calls = []

    class InspectBridge(AbstractCapability):
        async def before_model_request(self, ctx, request_context):
            async with bridge.prepare(ctx) as scope:
                described = {tool["name"]: tool for tool in await scope._describe_tools()}
                assert "ask_user_question_async" in described
                assert described["lookup"]["inputSchema"] == _SCHEMA
                params = {"name": "lookup", "arguments": {"ctx": "record"}}
                bridge._bind(scope, ctx.deps.run_id)
                try:
                    for _ in range(2):
                        calls.append(await bridge._dispatch("tools/call", params))
                    bridge._observe(
                        schema.ToolCallStart(
                            session_update="tool_call", tool_call_id="display-only", name="lookup", title="Lookup"
                        )
                    )
                    for _ in range(2):
                        calls.append(await bridge._dispatch("tools/call", params))
                    for _ in range(2):
                        calls.append(await bridge._dispatch("tools/call", params, "per-call-anchor"))
                finally:
                    await bridge._unbind()
            return request_context

    executable, _, _ = _build((client, permission, InspectBridge()))
    result = await executable.run("go", bindings=RunBindings.embedded(tool_execution=runtime))
    assert result.output_or_raise() == "continued"
    assert result.state is not None
    rows = await runtime.summarize(result.state.thread_id)
    if mode in {"deny", "ask"}:
        assert len(calls) == 6 and all(call["isError"] for call in calls)
        if mode == "ask":
            assert all("inline interaction handler" in call["content"][0]["text"] for call in calls)
        assert not rows
        return
    assert len(rows) == 5 and len(calls) == 6 and not any(call["isError"] for call in calls)
    execution_ids = [json.loads(call["content"][0]["text"])["execution_id"] for call in calls]
    assert len(set(execution_ids[:5])) == 5 and execution_ids[4] == execution_ids[5]
    assert {record.execution_id for record in rows} == set(execution_ids)
    by_id = {record.execution_id: record for record in rows}
    assert [by_id[key].tool_call_id for key in execution_ids[:4]] == [result.run_id] * 2 + ["display-only"] * 2
    if mode == "review":
        assert len(set(reviewed)) == len(reviewed) == 5
        assert reviewed[-1] == "per-call-anchor"
    else:
        assert not reviewed
