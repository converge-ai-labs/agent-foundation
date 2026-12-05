from __future__ import annotations

from copy import deepcopy

import pytest
from a13n_harness import AgentSpec, HarnessBuilder, HarnessState, RunBindings
from a13n_harness.capabilities import (
    CodeActCapability,
    CompactionCapability,
    CompactionPolicy,
    HandoffCapability,
    ToolSearchCapability,
    ToolSearchGroup,
)
from a13n_harness.capabilities.context import _COMPACTION_PROMPT
from a13n_harness.content import request_input_content
from a13n_harness.tools import discovery
from a13n_harness.toolsets.codeact import CodeActPolicyToolset, CodeActToolPolicy
from pydantic_ai import FunctionToolset, Tool
from pydantic_ai.capabilities import AbstractCapability, Capability, ToolSearch
from pydantic_ai.messages import (
    ModelMessagesTypeAdapter,
    ModelResponse,
    NativeToolSearchCallPart,
    NativeToolSearchReturnPart,
    TextContent,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    ToolSearchReturnPart,
    UserPromptPart,
)
from pydantic_ai.models.function import DeltaToolCall, FunctionModel
from pydantic_ai.tools import DeferredToolResults
from pydantic_ai.usage import RequestUsage

pytestmark = pytest.mark.anyio


def _scripted_model(function):
    async def stream(messages, info):
        response = function(messages, info)
        for index, part in enumerate(response.parts):
            if isinstance(part, TextPart):
                yield part.content
            elif isinstance(part, NativeToolSearchCallPart | NativeToolSearchReturnPart):
                yield {index: part}
            elif isinstance(part, ToolCallPart):
                yield {
                    index: DeltaToolCall(
                        name=part.tool_name, json_args=part.args_as_json_str(), tool_call_id=part.tool_call_id
                    )
                }

    return FunctionModel(stream_function=stream)


def _source(effects, *, proxy=False):
    def double(value: int) -> int:
        effects.append(value)
        return value * 2

    def triple(value: int) -> int:
        return value * 3

    tools = CodeActPolicyToolset(
        FunctionToolset([Tool(double, defer_loading=not proxy), Tool(triple, defer_loading=not proxy)], id="math"),
        CodeActToolPolicy(default=True),
    )
    if proxy:
        return ToolSearchCapability(groups={"math": ToolSearchGroup(tools, "Arithmetic")})
    return Capability(toolsets=[tools])


def _call(name, args, index):
    return ModelResponse(parts=[ToolCallPart(name, args, tool_call_id=f"step-{index}")])


@pytest.mark.parametrize("names", [{"lookup"}])
async def test_pruning_notice_is_model_context_not_authored_input(names):
    messages = discovery._discovery_messages(names, {}, "retained-test")
    restored = ModelMessagesTypeAdapter.validate_json(ModelMessagesTypeAdapter.dump_json(messages))
    items = request_input_content(restored[0])
    assert len(items) == 1
    assert isinstance(items[0].value, TextContent)
    assert items[0].value.content == discovery._NOTICE
    assert items[0].metadata.display is False
    assert items[0].metadata.source_id == discovery._DISCOVERY_ID


@pytest.mark.parametrize("replacement", ["summarize"])
async def test_native_discovery_retains_lru_and_immediate_codeact_directory(monkeypatch, replacement):
    monkeypatch.setattr(discovery, "_MAX_TOOLS", 1)
    effects = []
    snapshots = []
    calls = [
        ("search_tools", {"queries": ["double"]}),
        ("search_tools", {"queries": ["triple"]}),
        ("run_code", {"code": "await double(value=20)"}),
    ]
    if replacement == "summarize":
        calls.append(("summarize", {"content": "Continue arithmetic"}))
    calls.append(("run_code", {"code": "await double(value=21)"}))
    index = 0
    replaced = False

    def model(messages, info):
        nonlocal index, replaced
        if any(_COMPACTION_PROMPT == part.content for part in messages[-1].parts if isinstance(part, UserPromptPart)):
            return ModelResponse(parts=[TextPart("Continue arithmetic")])
        snapshots.append(deepcopy(messages))
        if index == len(calls):
            return ModelResponse(parts=[TextPart("done")])
        if index == len(calls) - 1:
            replaced = True
            assert sum(isinstance(part, ToolSearchReturnPart) for msg in messages for part in msg.parts) == 1
            assert info.instructions.count("`double`") == 1
            assert "`triple`" not in info.instructions
            for tool in info.function_tools:
                if tool.name in {"run_code", "run_program"}:
                    assert "`double`" not in tool.description
            assert not any(
                isinstance(part, ToolReturnPart) and part.tool_name == "run_code"
                for msg in messages
                for part in msg.parts
            )
        name, args = calls[index]
        response = _call(name, args, index)
        index += 1
        return response

    class TriggerCompaction(AbstractCapability):
        async def after_model_request(self, ctx, *, request_context, response):
            if replacement == "compact" and any(
                isinstance(part, ToolCallPart) and part.tool_call_id == "step-2" for part in response.parts
            ):
                response.usage = RequestUsage(input_tokens=3000, output_tokens=10)
            return response

    executable = HarnessBuilder().build(
        AgentSpec(),
        model=_scripted_model(model),
        output_type=str,
        capabilities=(
            _source(effects),
            ToolSearch(strategy="keywords"),
            CodeActCapability(),
            HandoffCapability(),
            CompactionCapability(CompactionPolicy(trigger_tokens=2000)),
            TriggerCompaction(),
        ),
    )
    result = await executable.run("Work on arithmetic", bindings=RunBindings.embedded())
    assert result.output_or_raise() == "done"
    assert replaced
    assert effects == [20, 21]
    assert result.state is not None
    restored = HarnessState.model_validate_json(result.state.model_dump_json())
    assert ModelMessagesTypeAdapter.dump_json(list(restored.message_history)) == ModelMessagesTypeAdapter.dump_json(
        list(result.state.message_history)
    )


@pytest.mark.parametrize("nested", [True])
async def test_proxy_discovery_survives_summary_and_state_roundtrip(nested):
    effects = []
    index = 0
    observed = []
    search = ("discover_tools", {"query": "double"})
    if nested:
        search = ("run_code", {"code": "await discover_tools(query='double')"})
    calls = [
        search,
        ("run_code", {"code": "await call_tool(group='math', tool='double', arguments={'value': 20})"}),
        ("summarize", {"content": "Continue arithmetic"}),
    ]

    def model(messages, info):
        nonlocal index
        observed.append(deepcopy(messages))
        if index == len(calls):
            return ModelResponse(parts=[TextPart("saved")])
        name, args = calls[index]
        index += 1
        return _call(name, args, index)

    capabilities = (_source(effects, proxy=True), CodeActCapability(), HandoffCapability())
    executable = HarnessBuilder().build(
        AgentSpec(), model=_scripted_model(model), output_type=str, capabilities=capabilities
    )
    result = await executable.run("Find arithmetic tools", bindings=RunBindings.embedded())
    assert result.output_or_raise() == "saved"
    text = ModelMessagesTypeAdapter.dump_json(observed[-1]).decode()
    assert "parameters_json_schema" in text and "double" in text
    assert "retained-tool-discovery" in text
    assert "no search was executed" in text
    assert "Search again" in text
    assert not any(
        isinstance(part, ToolCallPart) and part.tool_name == "run_code" for msg in observed[-1] for part in msg.parts
    )
    state = HarnessState.model_validate_json(result.state.model_dump_json())
    resumed = 0

    def resume(messages, info):
        nonlocal resumed
        resumed += 1
        if resumed == 1:
            return _call("summarize", {"content": "Continue once more"}, 10)
        if resumed == 2:
            assert "parameters_json_schema" in ModelMessagesTypeAdapter.dump_json(messages).decode()
            return _call(
                "run_code", {"code": "await call_tool(group='math', tool='double', arguments={'value': 21})"}, 11
            )
        return ModelResponse(parts=[TextPart("done")])

    executable = HarnessBuilder().build(
        AgentSpec(), model=_scripted_model(resume), output_type=str, capabilities=capabilities
    )
    result = await executable.run("Continue", previous_state=state, bindings=RunBindings.embedded())
    assert result.output_or_raise() == "done"
    assert effects == [20, 21]


async def _run_calls(capabilities, calls, *, previous_state=None):
    snapshots = []
    index = 0

    def model(messages, info):
        nonlocal index
        snapshots.append((deepcopy(messages), deepcopy(info)))
        if index == len(calls):
            return ModelResponse(parts=[TextPart("done")])
        name, args = calls[index]
        index += 1
        return _call(name, args, index)

    executable = HarnessBuilder().build(
        AgentSpec(),
        model=_scripted_model(model),
        output_type=str,
        capabilities=capabilities,
    )
    result = await executable.run("Continue", previous_state=previous_state, bindings=RunBindings.embedded())
    assert result.output_or_raise() == "done"
    return result, snapshots


@pytest.mark.parametrize("change", ["schema"])
async def test_proxy_revalidation_drops_stale_evidence(change):
    def lookup(value: int) -> int:
        return value

    def grouped(*, source_id="source", description="Lookup an integer", instructions="Original guidance"):
        return ToolSearchCapability(
            groups={
                "db": ToolSearchGroup(
                    FunctionToolset([Tool(lookup, description=description)], id=source_id, instructions=instructions),
                    "Database",
                )
            }
        )

    first, _ = await _run_calls(
        (grouped(), HandoffCapability()),
        [
            ("discover_tools", {"query": "lookup"}),
            ("call_tool", {"group": "db", "tool": "lookup", "arguments": {"value": 1}}),
        ],
    )
    state = HarnessState.model_validate_json(first.state.model_dump_json())
    updated = {
        "removed": Capability(),
        "identity": grouped(source_id="different-source"),
        "schema": grouped(description="Changed contract"),
        "instructions": grouped(instructions="New guidance"),
    }[change]
    _, snapshots = await _run_calls(
        (updated, HandoffCapability()), [("summarize", {"content": "Continue"})], previous_state=state
    )
    results = [part for message in snapshots[-1][0] for part in message.parts if isinstance(part, ToolReturnPart)]
    if change in {"removed", "identity"}:
        assert not results
    else:
        entry = results[0].content["tools"][0]
        if change == "schema":
            assert entry["description"] == "Changed contract"
        else:
            assert entry["instructions"] == ["New guidance"]


@pytest.mark.parametrize("approved", [False])
async def test_approval_only_retains_tools_that_execute(approved):
    effects = []

    def lookup() -> int:
        effects.append("executed")
        return 42

    class ResolveApproval(AbstractCapability):
        async def handle_deferred_tool_calls(self, ctx, *, requests):
            return DeferredToolResults(approvals={call.tool_call_id: approved for call in requests.approvals})

    result, snapshots = await _run_calls(
        (
            Capability(tools=[Tool(lookup, defer_loading=True, requires_approval=True)]),
            ToolSearch(strategy="keywords"),
            HandoffCapability(),
            ResolveApproval(),
        ),
        [
            ("search_tools", {"queries": ["lookup"]}),
            ("lookup", {}),
            ("summarize", {"content": "Continue"}),
        ],
    )
    assert effects == (["executed"] if approved else [])
    assert snapshots[-1][1].model_request_parameters.revealed_tool_names == ({"lookup"} if approved else set())
    if not approved:
        assert result.state.agent_context_state.get(discovery._DISCOVERY_ID) is None
