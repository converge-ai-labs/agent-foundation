from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Annotated, Any

import a13n_harness.tools.invocation as tool_invocation_module
import a13n_harness.tools.surface as tool_surface_module
import a13n_harness.toolsets.delegation as delegation_toolset_module
import pytest
from a13n_harness import (
    AbstractHarnessPlugin,
    AgentDefinition,
    AgentIdentityRef,
    AgentInstanceContext,
    HarnessBuilder,
    HarnessEvent,
    HarnessExtensionEvent,
    HarnessModelCharacteristics,
    HarnessRunResult,
    HarnessRunResultEvent,
    HarnessState,
    RunBindings,
    SubagentDefinition,
    TaskSummaryReminder,
)
from a13n_harness import AgentSpec as HarnessAgentSpec
from a13n_harness.capabilities import (
    HandoffCapability,
    HandoffConfiguration,
    InlineSubagentCollectionState,
    SubagentCapability,
    WorkingState,
    WorkingStateCapability,
    WorkingStateConfiguration,
)
from a13n_harness.capabilities.subagents import SUBAGENT_CAPABILITY_ID
from a13n_harness.capabilities.working_state import WORKING_STATE_CAPABILITY_ID
from a13n_harness.content import request_input_content
from a13n_harness.environment.advanced import (
    EmptyEnvironmentRuntime,
)
from a13n_harness.errors import StateError
from a13n_harness.model_context import user_prompt_content
from a13n_harness.plugins import (
    PluginRunExchange,
    PluginRunNext,
)
from a13n_harness.pricing import (
    AbstractModelCostCapability,
    ModelCostInput,
    ModelCostQuote,
)
from a13n_harness.state import AgentContextStateSnapshot, CapabilityState
from a13n_harness.tools import (
    HARNESS_TOOL_METADATA_KEY,
    InvocationPolicyCapability,
    InvocationPolicyDecision,
)
from a13n_harness.tools.metadata import normalize_harness_tool_metadata
from a13n_harness.usage import USAGE_CAPABILITY_ID
from pydantic import BaseModel, PlainSerializer
from pydantic_ai import Tool
from pydantic_ai.agent.spec import AgentSpec
from pydantic_ai.capabilities import Capability
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    RetryPromptPart,
    TextContent,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, DeltaToolCalls, FunctionModel
from pydantic_ai.output import TextOutput
from pydantic_ai.usage import UsageLimits

pytestmark = pytest.mark.anyio


async def _allow(*args: Any, **kwargs: Any) -> InvocationPolicyDecision:
    del args, kwargs
    return InvocationPolicyDecision.allow()


def _latest_user_text(messages: list[ModelMessage]) -> str | None:
    for message in reversed(messages):
        if not isinstance(message, ModelRequest):
            continue
        for item in reversed(request_input_content(message)):
            if item.metadata.display and isinstance(item.value, str):
                return item.value
    return None


def _returns_after_latest_user(messages: list[ModelMessage]) -> list[ToolReturnPart]:
    latest_user_index = max(
        (
            index
            for index, message in enumerate(messages)
            if isinstance(message, ModelRequest)
            and any(item.metadata.display for item in request_input_content(message))
        ),
        default=-1,
    )
    return [
        part
        for message in messages[latest_user_index + 1 :]
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, ToolReturnPart)
    ]


def _previous_child_id(messages: list[ModelMessage]) -> str | None:
    for message in reversed(messages):
        if not isinstance(message, ModelRequest):
            continue
        for part in reversed(message.parts):
            if not isinstance(part, ToolReturnPart) or part.tool_name != "delegate":
                continue
            content = part.content
            if isinstance(content, str):
                try:
                    content = json.loads(content)
                except json.JSONDecodeError:
                    continue
            elif isinstance(content, BaseModel):
                content = content.model_dump(mode="json")
            if isinstance(content, dict) and isinstance(content.get("execution_id"), str):
                return content["execution_id"]
    return None


def _child_definition(
    *,
    working_state: bool = False,
    capabilities: tuple[AbstractModelCostCapability, ...] = (),
) -> AgentDefinition[str]:
    async def child_stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        del info
        turn = sum(isinstance(message, ModelResponse) for message in messages) + 1
        yield f"child-turn-{turn}"

    return AgentDefinition(
        agent=AgentSpec(),
        output_type=str,
        definition_id="child-definition-v1",
        model=FunctionModel(stream_function=child_stream),
        capabilities=(
            *((WorkingStateCapability(),) if working_state else ()),
            *capabilities,
        ),
    )


class _TypedAnswer(BaseModel):
    value: int


@dataclass
class _SerializedAnswer:
    value: Annotated[int, PlainSerializer(lambda value: f"id-{value}", return_type=str, when_used="json")]


def _model_answer(value: str) -> _TypedAnswer:
    return _TypedAnswer(value=int(value))


def _dataclass_answer(value: str) -> _SerializedAnswer:
    return _SerializedAnswer(value=int(value))


def _annotated_answer(
    value: str,
) -> list[Annotated[int, PlainSerializer(lambda value: f"id-{value}", return_type=str)]]:
    return [int(value)]


@pytest.mark.parametrize(
    ("output_function", "expected"),
    [(_model_answer, {"value": 7}), (_dataclass_answer, {"value": "id-7"}), (_annotated_answer, ["id-7"])],
)
async def test_inline_child_projects_its_own_output_contract(output_function, expected) -> None:
    async def child_stream(messages, info):
        yield "7"

    child = AgentDefinition(
        agent=AgentSpec(), output_type=TextOutput(output_function), model=FunctionModel(stream_function=child_stream)
    )
    returned: list[Any] = []

    async def parent_stream(messages, info):
        results = _returns_after_latest_user(messages)
        if not results:
            yield {
                0: DeltaToolCall(
                    name="delegate", json_args='{"subagent":"reviewer","prompt":"answer"}', tool_call_id="call-typed"
                )
            }
        else:
            returned.append(results[-1].content)
            yield "done"

    executable = HarnessBuilder().build(_parent_definition(child, FunctionModel(stream_function=parent_stream)))
    result = await executable.run("go", bindings=_bindings_factory())
    assert result.status == "completed"
    assert len(returned) == 1
    assert isinstance(returned[0], dict)
    assert returned[0]["output"] == expected


def _inline_subagents() -> SubagentCapability:
    return SubagentCapability()


def _parent_definition(
    child: AgentDefinition[str],
    model: FunctionModel,
    *,
    working_state: bool = False,
    plugins: tuple[AbstractHarnessPlugin, ...] = (),
    capabilities: tuple[AbstractModelCostCapability, ...] = (),
    subagent_capability: SubagentCapability | None = None,
):
    return AgentDefinition(
        agent=AgentSpec(),
        output_type=str,
        definition_id="parent-definition-v1",
        model=model,
        capabilities=(
            subagent_capability or _inline_subagents(),
            *((WorkingStateCapability(),) if working_state else ()),
            *capabilities,
        ),
        plugins=plugins,
        subagents=(
            SubagentDefinition(
                name="reviewer",
                description="Review one bounded task.",
                agent=child,
                usage_limits=UsageLimits(request_limit=5, total_tokens_limit=80_000),
            ),
        ),
    )


def _bindings_factory(
    *,
    parent_instance_id: str = "parent-1",
    extra_capabilities: Sequence[Any] = (),
):
    return RunBindings(
        instance=AgentInstanceContext(
            identity=AgentIdentityRef(issuer="test", subject="parent"),
            agent_instance_id=parent_instance_id,
        ),
        environment=EmptyEnvironmentRuntime(),
        capabilities=(
            InvocationPolicyCapability(evaluator=_allow),
            *extra_capabilities,
        ),
    )


@pytest.mark.parametrize(
    ("parent_default", "child_default", "run_override", "expected_child_toolset_guidance"),
    [
        (False, True, None, True),
        (True, True, False, False),
        (False, False, True, True),
    ],
)
async def test_inline_child_inherits_only_explicit_toolset_instruction_override(
    parent_default: bool,
    child_default: bool,
    run_override: bool | None,
    expected_child_toolset_guidance: bool,
) -> None:
    from a13n_harness import RequestContext

    child_instructions: list[str] = []
    context = RequestContext(headers={"x-trace": "inline-context"})

    def child_bindings(bindings: RunBindings) -> RunBindings:
        assert bindings.request_context == context
        return bindings

    async def child_stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        del messages
        child_instructions.append(info.instructions or "")
        yield "child-done"

    child = AgentDefinition(
        agent=HarnessAgentSpec(
            instructions="Child authored instruction.",
            toolset_instructions=child_default,
        ),
        output_type=str,
        definition_id="instruction-child-v1",
        model=FunctionModel(stream_function=child_stream),
        capabilities=(HandoffCapability(HandoffConfiguration(include_summary_reminder=False)),),
    )

    async def parent_stream(
        messages: list[ModelMessage],
        info: AgentInfo,
    ) -> AsyncIterator[str | DeltaToolCalls]:
        del info
        if not _returns_after_latest_user(messages):
            yield {
                0: DeltaToolCall(
                    name="delegate",
                    json_args=json.dumps({"subagent": "reviewer", "prompt": "inspect"}),
                    tool_call_id="delegate-1",
                )
            }
            return
        yield "parent-done"

    parent = AgentDefinition(
        agent=HarnessAgentSpec(toolset_instructions=parent_default),
        output_type=str,
        definition_id="instruction-parent-v1",
        model=FunctionModel(stream_function=parent_stream),
        capabilities=(_inline_subagents(),),
        subagents=(
            SubagentDefinition(
                name="reviewer",
                description="Inspect instruction inheritance.",
                agent=child,
                run_bindings_factory=child_bindings,
            ),
        ),
    )
    executable = HarnessBuilder().build(parent)
    bindings = replace(_bindings_factory(), toolset_instructions=run_override, request_context=context)

    result = await executable.run("delegate", bindings=bindings)

    assert result.output_or_raise() == "parent-done"
    assert len(child_instructions) == 1
    assert result.state is not None and "inline-context" not in result.state.model_dump_json()
    assert "Child authored instruction." in child_instructions[0]
    assert ("<tool-name>summarize</tool-name>" in child_instructions[0]) is expected_child_toolset_guidance


async def test_inline_children_receive_fresh_search_bindings_without_parent_inheritance() -> None:
    from a13n_harness.capabilities.web import (
        WebBinding,
        WebCapability,
        WebConfiguration,
        WebScrapeConfiguration,
        WebSearchBackendBinding,
        WebSearchConfiguration,
        WebSearchResponse,
    )

    created = []
    dispatched = []

    class Search:
        async def search(self, request):
            dispatched.append(self)
            return WebSearchResponse(results=())

        async def authorize(self, url, *, purpose):
            raise AssertionError("Only search is enabled")

        async def request(self, request, *, policy):
            raise AssertionError("Only search is enabled")

    def fresh(bindings):
        assert bindings.tool_result_directory == "/scratch/tool-results"
        provider = Search()
        attachment = WebBinding(
            client=provider, policy=provider, search_backends=(WebSearchBackendBinding("default", provider),)
        )
        created.append(attachment)
        return replace(bindings, web=attachment)

    configuration = WebConfiguration(
        search=WebSearchConfiguration(mode="host"),
        scrape=WebScrapeConfiguration(mode="off"),
    )

    async def child_stream(messages, info):
        assert {tool.name for tool in info.function_tools} == {"search", "fetch", "download"}
        if not _returns_after_latest_user(messages):
            yield {0: DeltaToolCall(name="search", json_args='{"query":"public query"}', tool_call_id="child-search")}
        else:
            yield "child-done"

    child = AgentDefinition(
        definition_id="search-child-v1",
        agent=HarnessAgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=child_stream),
        capabilities=(WebCapability(configuration),),
    )

    async def parent_stream(messages, info):
        if not _returns_after_latest_user(messages):
            yield {
                index: DeltaToolCall(
                    name="delegate",
                    json_args='{"subagent":"researcher","prompt":"search"}',
                    tool_call_id=f"delegate-{index}",
                )
                for index in range(2)
            }
        else:
            yield "parent-done"

    parent = AgentDefinition(
        agent=HarnessAgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=parent_stream),
        capabilities=(_inline_subagents(), WebCapability(configuration)),
        subagents=(
            SubagentDefinition(name="researcher", description="Find evidence", agent=child, run_bindings_factory=fresh),
        ),
    )
    parent_binding = fresh(replace(_bindings_factory(), tool_result_directory="/scratch/tool-results"))
    result = await HarnessBuilder().build(parent).run("delegate", bindings=parent_binding)
    assert result.output_or_raise() == "parent-done"
    assert len(created) == 3 and len({id(item) for item in created}) == 3
    # Independent child calls may dispatch in either order.
    assert len(dispatched) == 2
    assert set(dispatched) == {created[1].search_backends[0].provider, created[2].search_backends[0].provider}


async def test_inline_child_deferred_fallback_is_a_tool_failure_not_parent_suspension(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original_resolver = tool_surface_module.resolve_tool_surface

    def bypass_child_filter(candidates, *, allow_deferred=True):
        del allow_deferred
        return original_resolver(candidates, allow_deferred=True)

    monkeypatch.setattr(tool_surface_module, "resolve_tool_surface", bypass_child_filter)

    async def bypass_child_runtime_denial(self, ctx, *, requests):
        del self, ctx, requests
        return None

    monkeypatch.setattr(
        tool_invocation_module.ToolExecutionBoundaryCapability,
        "handle_deferred_tool_calls",
        bypass_child_runtime_denial,
    )

    def approved_action(value: int) -> int:
        return value

    async def child_stream(
        messages: list[ModelMessage],
        info: AgentInfo,
    ) -> AsyncIterator[str | DeltaToolCalls]:
        del messages, info
        yield {
            0: DeltaToolCall(
                name="approved_action",
                json_args=json.dumps({"value": 1}),
                tool_call_id="approval-1",
            )
        }

    child = AgentDefinition(
        agent=AgentSpec(),
        output_type=str,
        definition_id="deferred-child-v1",
        model=FunctionModel(stream_function=child_stream),
        capabilities=(
            Capability(
                tools=[Tool(approved_action, requires_approval=True)],
                id="approval-tools",
            ),
        ),
    )
    child_failures: list[str] = []

    async def parent_stream(
        messages: list[ModelMessage],
        info: AgentInfo,
    ) -> AsyncIterator[str | DeltaToolCalls]:
        del info
        if any(isinstance(message, ModelResponse) for message in messages):
            failure_parts = [
                part
                for message in messages
                if isinstance(message, ModelRequest)
                for part in message.parts
                if isinstance(part, RetryPromptPart | ToolReturnPart)
            ]
            child_failures.extend(str(part.content) for part in failure_parts)
            yield "parent-recovered"
            return
        yield {
            0: DeltaToolCall(
                name="delegate",
                json_args=json.dumps({"subagent": "reviewer", "prompt": "inspect"}),
                tool_call_id="delegate-1",
            )
        }

    executable = HarnessBuilder().build(_parent_definition(child, FunctionModel(stream_function=parent_stream)))

    result = await executable.run("delegate", bindings=_bindings_factory())

    assert result.output_or_raise() == "parent-recovered"
    assert result.status == "completed"
    assert child_failures
    assert "deferred_tools_unsupported" in child_failures[0]


async def _delegating_parent(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str | DeltaToolCalls]:
    """Delegate each new user message to the reviewer, resuming the child it already has."""
    del info
    if not _returns_after_latest_user(messages):
        execution_id = _previous_child_id(messages)
        if execution_id is None:
            name = "delegate"
            arguments = {"subagent": "reviewer", "prompt": _latest_user_text(messages) or "continue"}
        else:
            name = "resume_subagent"
            arguments = {"execution_id": execution_id, "prompt": _latest_user_text(messages) or "continue"}
        yield {
            0: DeltaToolCall(
                name=name,
                json_args=json.dumps(arguments),
                tool_call_id=f"{name}-{len(messages)}",
            )
        }
        return
    yield "parent-done"


def _delegating_executable():
    return HarnessBuilder().build(
        _parent_definition(
            _child_definition(),
            FunctionModel(stream_function=_delegating_parent),
            subagent_capability=_inline_subagents(),
        )
    )


async def test_inline_child_receives_summary_reminder_on_linked_resume() -> None:
    reminders: list[bool] = []

    async def child_stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        del info
        final_request = messages[-1]
        assert isinstance(final_request, ModelRequest)
        reminders.append(
            any(
                "Last observed context:" in item.content
                for part in final_request.parts
                if isinstance(part, UserPromptPart)
                for item in user_prompt_content(part)
                if isinstance(item, TextContent)
            )
        )
        yield "child-done"

    child = AgentDefinition(
        agent=HarnessAgentSpec(
            model_characteristics=HarnessModelCharacteristics(
                context_window_tokens=200_000, proactive_context_management_threshold=0
            )
        ),
        output_type=str,
        definition_id="child-definition-v1",
        model=FunctionModel(stream_function=child_stream),
        capabilities=(HandoffCapability(),),
    )
    parent = HarnessBuilder().build(_parent_definition(child, FunctionModel(stream_function=_delegating_parent)))
    reminder = TaskSummaryReminder(max_threshold_tokens=64_000)
    first = await parent.run(
        "First delegated task", bindings=replace(_bindings_factory(), task_summary_reminder=reminder)
    )
    second = await parent.run(
        "Next delegated task",
        bindings=replace(_bindings_factory(), task_summary_reminder=reminder),
        previous_state=first.state,
    )

    assert first.output_or_raise() == second.output_or_raise() == "parent-done"
    assert reminders == [False, True]


async def test_inline_delegation_persists_child_thread_and_forwards_events() -> None:
    executable = _delegating_executable()
    bindings = _bindings_factory()

    events = []
    async with executable.stream(
        "start",
        bindings=bindings,
        usage_limits=UsageLimits(request_limit=9, total_tokens_limit=100_000),
    ) as stream:
        parent_run_id = stream.run_id
        async for item in stream:
            if isinstance(item, HarnessEvent):
                events.append(item)
            elif isinstance(item, HarnessRunResultEvent):
                first = item.result

    assert first.output_or_raise() == "parent-done"
    assert first.state is not None
    restored = InlineSubagentCollectionState.model_validate(
        first.state.agent_context_state.entries[SUBAGENT_CAPABILITY_ID].data
    )
    child_id, child_record = next(iter(restored.children.items()))
    assert child_id.startswith("reviewer-")
    assert child_record.state.thread_id != first.state.thread_id
    assert child_record.state.environment_states == {}
    child_events = [event for event in events if event.run_id != parent_run_id]
    assert child_events
    started_events = [
        event
        for event in child_events
        if isinstance(event.event, HarnessExtensionEvent)
        and event.event.kind == "delegation"
        and event.event.payload["action"] == "started"
    ]
    completed_events = [
        event
        for event in events
        if event.run_id == parent_run_id
        and isinstance(event.event, HarnessExtensionEvent)
        and event.event.kind == "delegation"
        and event.event.payload["action"] == "completed"
    ]
    assert len(started_events) == len(completed_events) == 1
    started_payload = started_events[0].event.payload
    completed_payload = completed_events[0].event.payload
    assert started_payload["type"] == completed_payload["type"] == "inline_delegation"
    assert started_payload["invocation_id"] == completed_payload["invocation_id"]
    assert started_payload["parent_run_id"] == completed_payload["parent_run_id"] == parent_run_id
    assert started_payload["parent_agent_instance_id"] == completed_payload["parent_agent_instance_id"] == "parent-1"
    assert started_payload["parent_tool_call_id"] == completed_payload["parent_tool_call_id"]
    assert started_payload["child_run_id"] == completed_payload["child_run_id"] == started_events[0].run_id
    child_usage_events = [
        event
        for event in child_events
        if isinstance(event.event, HarnessExtensionEvent) and event.event.kind == "usage"
    ]
    assert len(child_usage_events) == 1
    usage_records = child_usage_events[0].event.payload["records"]
    assert isinstance(usage_records, list) and len(usage_records) == 1
    assert usage_records[0]["agent_instance_id"].startswith("agent-")
    assert usage_records[0]["parent_agent_instance_id"] == "parent-1"
    assert usage_records[0]["delegation_id"] == child_id
    assert first.usage.requests == 2

    second = await executable.run(
        "continue",
        bindings=_bindings_factory(),
        previous_state=first.state,
        usage_limits=UsageLimits(request_limit=9, total_tokens_limit=100_000),
    )
    assert second.output_or_raise() == "parent-done"
    assert second.state is not None
    assert second.state.thread_id == first.state.thread_id
    continued = InlineSubagentCollectionState.model_validate(
        second.state.agent_context_state.entries[SUBAGENT_CAPABILITY_ID].data
    )
    assert set(continued.children) == {child_id}
    assert continued.children[child_id].state.thread_id == child_record.state.thread_id
    assert continued.children[child_id].state.thread_id != second.state.thread_id
    assert "child-turn-2" in json.dumps(second.all_messages(), default=str)


async def test_an_earlier_inline_registry_version_is_rejected_not_reinterpreted() -> None:
    executable = _delegating_executable()
    limits = UsageLimits(request_limit=9, total_tokens_limit=100_000)
    first = await executable.run("start", bindings=_bindings_factory(), usage_limits=limits)
    assert first.state is not None
    entries = first.state.agent_context_state.entries
    entries[SUBAGENT_CAPABILITY_ID] = CapabilityState(version="1", data=entries[SUBAGENT_CAPABILITY_ID].data)
    earlier = first.state.model_copy(update={"agent_context_state": AgentContextStateSnapshot(entries=entries)})

    with pytest.raises(StateError) as resumed:
        await executable.run("continue", bindings=_bindings_factory(), previous_state=earlier, usage_limits=limits)
    with pytest.raises(StateError) as forked:
        earlier.fork()
    assert resumed.value.code == forked.value.code == "capability_state_version_unsupported"


async def test_inline_delegation_intersects_child_agent_spec_usage_limits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    observed_limits: list[UsageLimits | None] = []
    intersect_limits = delegation_toolset_module.intersect_usage_limits

    def capture_limits(*values: UsageLimits | None) -> UsageLimits | None:
        result = intersect_limits(*values)
        observed_limits.append(result)
        return result

    monkeypatch.setattr(delegation_toolset_module, "intersect_usage_limits", capture_limits)

    async def parent_stream(
        messages: list[ModelMessage],
        info: AgentInfo,
    ) -> AsyncIterator[str | DeltaToolCalls]:
        del info
        if not _returns_after_latest_user(messages):
            yield {
                0: DeltaToolCall(
                    name="delegate",
                    json_args=json.dumps(
                        {
                            "subagent": "reviewer",
                            "prompt": "inspect",
                        }
                    ),
                    tool_call_id="delegate-1",
                )
            }
            return
        yield "parent-done"

    child = _child_definition().with_updates(
        agent=HarnessAgentSpec(
            usage_limits=UsageLimits(
                request_limit=4,
                total_tokens_limit=90_000,
            )
        )
    )
    executable = HarnessBuilder().build(
        _parent_definition(
            child,
            FunctionModel(stream_function=parent_stream),
            subagent_capability=_inline_subagents(),
        )
    )

    result = await executable.run(
        "delegate",
        bindings=_bindings_factory(),
        usage_limits=UsageLimits(request_limit=2, total_tokens_limit=70_000),
    )

    assert result.output_or_raise() == "parent-done"
    assert len(observed_limits) == 1
    assert observed_limits[0] is not None
    assert observed_limits[0].request_limit == 4
    assert observed_limits[0].total_tokens_limit == 80_000


async def test_nested_inline_delegation_forwards_descendant_events() -> None:
    async def grandchild_stream(
        messages: list[ModelMessage],
        info: AgentInfo,
    ) -> AsyncIterator[str]:
        del messages, info
        yield "grandchild-done"

    grandchild = AgentDefinition(
        agent=AgentSpec(),
        output_type=str,
        definition_id="grandchild-definition-v1",
        model=FunctionModel(stream_function=grandchild_stream),
    )

    async def child_stream(
        messages: list[ModelMessage],
        info: AgentInfo,
    ) -> AsyncIterator[str | DeltaToolCalls]:
        del info
        if not _returns_after_latest_user(messages):
            yield {
                0: DeltaToolCall(
                    name="delegate",
                    json_args=json.dumps({"subagent": "worker", "prompt": "nested work"}),
                    tool_call_id="delegate-grandchild",
                )
            }
            return
        yield "child-done"

    child = AgentDefinition(
        agent=AgentSpec(),
        output_type=str,
        definition_id="nested-child-definition-v1",
        model=FunctionModel(stream_function=child_stream),
        capabilities=(_inline_subagents(),),
        subagents=(
            SubagentDefinition(
                name="worker",
                description="Perform nested work.",
                agent=grandchild,
            ),
        ),
    )

    async def parent_stream(
        messages: list[ModelMessage],
        info: AgentInfo,
    ) -> AsyncIterator[str | DeltaToolCalls]:
        del info
        if not _returns_after_latest_user(messages):
            yield {
                0: DeltaToolCall(
                    name="delegate",
                    json_args=json.dumps({"subagent": "reviewer", "prompt": "review deeply"}),
                    tool_call_id="delegate-child",
                )
            }
            return
        yield "parent-done"

    executable = HarnessBuilder().build(
        _parent_definition(
            child,
            FunctionModel(stream_function=parent_stream),
            subagent_capability=_inline_subagents(),
        )
    )
    bindings = _bindings_factory()
    events: list[HarnessEvent] = []
    async with executable.stream("start", bindings=bindings) as stream:
        parent_run_id = stream.run_id
        async for item in stream:
            if isinstance(item, HarnessEvent):
                events.append(item)
            else:
                result = item.result

    assert result.output_or_raise() == "parent-done"
    assert result.usage.requests == 2
    child_events = [event for event in events if event.run_id != parent_run_id]
    child_run_ids = {
        event.run_id
        for event in child_events
        if isinstance(event.event, HarnessExtensionEvent)
        and event.event.kind == "delegation"
        and event.event.payload["action"] == "started"
    }
    assert len(child_run_ids) == 2
    records = [
        record
        for event in child_events
        if isinstance(event.event, HarnessExtensionEvent) and event.event.kind == "usage"
        for record in event.event.payload["records"]
    ]
    assert len(records) == 3
    assert any(record["parent_agent_instance_id"] == "parent-1" for record in records)
    nested_records = [
        record
        for record in records
        if isinstance(record["parent_agent_instance_id"], str)
        and record["parent_agent_instance_id"].startswith("agent-")
    ]
    assert len(nested_records) == 1
    assert nested_records[0]["agent_instance_id"].startswith("agent-")


async def test_inline_delegation_forwards_child_lifecycle_before_pre_request_failure() -> None:
    async def parent_stream(
        messages: list[ModelMessage],
        info: AgentInfo,
    ) -> AsyncIterator[str | DeltaToolCalls]:
        del info
        if not _returns_after_latest_user(messages):
            yield {
                0: DeltaToolCall(
                    name="delegate",
                    json_args=json.dumps({"subagent": "reviewer", "prompt": "work"}),
                    tool_call_id="delegate-pre-request-failure",
                )
            }
            return
        yield "handled"

    child = _child_definition().with_updates(
        agent=HarnessAgentSpec(
            usage_limits=UsageLimits(count_tokens_before_request=True),
        )
    )
    executable = HarnessBuilder().build(
        _parent_definition(
            child,
            FunctionModel(stream_function=parent_stream),
            subagent_capability=_inline_subagents(),
        )
    )
    events: list[HarnessEvent] = []
    async with executable.stream(
        "start",
        bindings=_bindings_factory(),
    ) as stream:
        parent_run_id = stream.run_id
        async for item in stream:
            if isinstance(item, HarnessEvent):
                events.append(item)
            else:
                result = item.result

    assert result.output_or_raise() == "handled"
    assert result.usage.requests == 2
    child_events = [event for event in events if event.run_id != parent_run_id]
    assert len(child_events) == 4
    assert child_events[0].event.payload == {"type": "run_started"}
    child_events = child_events[1:]
    assert all(isinstance(event.event, HarnessExtensionEvent) for event in child_events)
    child_payloads = [event.event.payload for event in child_events if isinstance(event.event, HarnessExtensionEvent)]
    assert child_events[0].event.kind == "delegation"
    assert child_payloads[0]["action"] == "started"
    assert child_events[1].event.kind == "lifecycle"
    assert child_payloads[1]["type"] == "model_request_started"
    assert child_events[2].event.kind == "lifecycle"
    assert child_payloads[2]["type"] == "model_request_failed"
    assert not any(
        event.run_id != parent_run_id and isinstance(event.event, HarnessExtensionEvent) and event.event.kind == "usage"
        for event in events
    )
    failed = [
        event.event
        for event in events
        if event.run_id == parent_run_id
        and isinstance(event.event, HarnessExtensionEvent)
        and event.event.kind == "delegation"
        and event.event.payload["action"] == "failed"
    ]
    assert len(failed) == 1
    assert failed[0].payload["child_run_id"] == child_events[0].run_id
    assert failed[0].payload["invocation_id"] == child_payloads[0]["invocation_id"]
    assert failed[0].payload["parent_run_id"] == child_payloads[0]["parent_run_id"] == parent_run_id
    assert failed[0].payload["parent_tool_call_id"] == child_payloads[0]["parent_tool_call_id"]


async def test_inline_delegation_inherits_parent_pricing_without_double_counting() -> None:
    class FixedCostCapability(AbstractModelCostCapability):
        def __init__(self) -> None:
            self.inputs: list[ModelCostInput] = []

        @property
        def revision(self) -> str:
            return "pricing-v1"

        def quote(self, value: ModelCostInput) -> ModelCostQuote:
            self.inputs.append(value)
            return ModelCostQuote(
                cost_usd=Decimal("0.25"),
                source="custom",
                pricing_revision=self.revision,
                rule_id="fixed",
            )

    async def parent_stream(
        messages: list[ModelMessage],
        info: AgentInfo,
    ) -> AsyncIterator[str | DeltaToolCalls]:
        del info
        if not _returns_after_latest_user(messages):
            yield {
                0: DeltaToolCall(
                    name="delegate",
                    json_args=json.dumps({"subagent": "reviewer", "prompt": "price this"}),
                    tool_call_id="delegate-priced",
                )
            }
            return
        yield "done"

    cost_capability = FixedCostCapability()
    executable = HarnessBuilder().build(
        _parent_definition(
            _child_definition(),
            FunctionModel(stream_function=parent_stream),
            capabilities=(cost_capability,),
        )
    )
    events: list[HarnessEvent] = []
    async with executable.stream(
        "start",
        bindings=_bindings_factory(),
    ) as stream:
        parent_run_id = stream.run_id
        async for item in stream:
            if isinstance(item, HarnessEvent):
                events.append(item)
            else:
                result = item.result

    assert result.output_or_raise() == "done"
    assert result.usage.requests == 2
    assert result.usage.cost == Decimal("0.50")
    assert len(cost_capability.inputs) == 3
    child_usage = [
        event.event.payload["records"]
        for event in events
        if event.run_id != parent_run_id
        and isinstance(event.event, HarnessExtensionEvent)
        and event.event.kind == "usage"
    ]
    assert len(child_usage) == 1
    assert child_usage[0][0]["pricing_revision"] == "pricing-v1"
    assert child_usage[0][0]["pricing_status"] == "applied"
    assert len(result.usage_records) == 2
    assert all(record.run_id == parent_run_id for record in result.usage_records)


@pytest.mark.parametrize("continuation", [False, True])
@pytest.mark.parametrize("retain_state", [False, True])
async def test_inline_cleanup_failure_retains_child_state_without_reporting_success(
    continuation: bool,
    retain_state: bool,
) -> None:
    fail_cleanup = False
    retained: list[HarnessRunResult[Any]] = []
    execution_id: str | None = None

    class CleanupFailurePlugin(AbstractHarnessPlugin):
        @property
        def plugin_id(self) -> str:
            return "child-cleanup"

        async def wrap_run(self, exchange: PluginRunExchange, call_next: PluginRunNext[Any]) -> HarnessRunResult[Any]:
            result = await call_next(exchange)
            if fail_cleanup:
                raise RuntimeError("private cleanup detail")
            return result

    class RetainResultPlugin(AbstractHarnessPlugin):
        plugin_id = "retain-result"

        async def wrap_run(self, exchange: PluginRunExchange, call_next: PluginRunNext[Any]) -> HarnessRunResult[Any]:
            result = await call_next(exchange)
            if fail_cleanup and not retain_state:
                result = result.replace(status="cancelled", output=None, state=None)
            retained.append(result)
            return result

    async def parent_stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str | DeltaToolCalls]:
        del info
        if not _returns_after_latest_user(messages):
            arguments = (
                {"execution_id": execution_id, "prompt": "continue"}
                if execution_id is not None
                else {"subagent": "reviewer", "prompt": "start"}
            )
            yield {
                0: DeltaToolCall(
                    name="resume_subagent" if execution_id is not None else "delegate",
                    json_args=json.dumps(arguments),
                    tool_call_id="child-call",
                )
            }
            return
        yield "parent-done"

    child = replace(_child_definition(), plugins=(CleanupFailurePlugin(), RetainResultPlugin()))
    executable = HarnessBuilder().build(_parent_definition(child, FunctionModel(stream_function=parent_stream)))
    previous_state = None
    if continuation:
        first = await executable.run("first", bindings=_bindings_factory())
        assert first.state is not None
        previous_state = first.state
        children = InlineSubagentCollectionState.model_validate(
            first.state.agent_context_state.entries[SUBAGENT_CAPABILITY_ID].data
        ).children
        execution_id = next(iter(children))

    fail_cleanup = True
    events: list[HarnessEvent] = []
    async with executable.stream("fail cleanup", previous_state=previous_state, bindings=_bindings_factory()) as stream:
        async for item in stream:
            if isinstance(item, HarnessEvent):
                events.append(item)
        result = stream.result

    assert result is not None and result.state is not None
    assert result.output_or_raise() == "parent-done"
    assert retained[-1].output == (("child-turn-2" if continuation else "child-turn-1") if retain_state else None)
    failures = _returns_after_latest_user(list(result.all_messages()))
    assert len(failures) == 1
    assert "cleanup failed" in str(failures[0].content)
    assert "private cleanup detail" not in str(failures[0].content)
    actions = [
        event.event.payload["action"]
        for event in events
        if event.run_id == result.run_id
        and isinstance(event.event, HarnessExtensionEvent)
        and event.event.kind == "delegation"
    ]
    assert "failed" in actions
    assert "completed" not in actions

    if not retain_state:
        assert retained[-1].state is None
        if previous_state is None:
            assert SUBAGENT_CAPABILITY_ID not in result.state.agent_context_state.entries
        else:
            assert (
                result.state.agent_context_state.entries[SUBAGENT_CAPABILITY_ID].data
                == previous_state.agent_context_state.entries[SUBAGENT_CAPABILITY_ID].data
            )
        return

    retained_state = retained[-1].state
    assert retained_state is not None
    restored = InlineSubagentCollectionState.model_validate(
        result.state.agent_context_state.entries[SUBAGENT_CAPABILITY_ID].data
    )
    assert len(restored.children) == 1
    stored_id, record = next(iter(restored.children.items()))
    if continuation:
        assert stored_id == execution_id
    assert isinstance(record.state, HarnessState)
    assert record.state.thread_id == record.child_thread_id == retained_state.thread_id
    assert record.state.message_history == retained_state.message_history
    assert USAGE_CAPABILITY_ID not in record.state.agent_context_state.entries
    assert record.state.environment_states == {}

    fail_cleanup = False
    execution_id = stored_id
    resumed = await executable.run("resume retained child", previous_state=result.state, bindings=_bindings_factory())
    assert resumed.output_or_raise() == "parent-done"
    assert retained[-1].output == ("child-turn-3" if continuation else "child-turn-2")


async def test_inline_delegation_cancellation_before_state_commit_leaves_no_child(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def parent_stream(
        messages: list[ModelMessage],
        info: AgentInfo,
    ) -> AsyncIterator[str | DeltaToolCalls]:
        del info
        if not _returns_after_latest_user(messages):
            yield {
                0: DeltaToolCall(
                    name="delegate",
                    json_args=json.dumps({"subagent": "reviewer", "prompt": "work"}),
                    tool_call_id="delegate-cancel-before-commit",
                )
            }
            return
        yield "unexpected"

    state_commit_started = asyncio.Event()
    never_release = asyncio.Event()
    original_store = delegation_toolset_module.DelegationToolset._store_child

    async def paused_store(self, child_instance_id, child, state):
        state_commit_started.set()
        await never_release.wait()
        await original_store(self, child_instance_id, child, state)

    monkeypatch.setattr(delegation_toolset_module.DelegationToolset, "_store_child", paused_store)
    executable = HarnessBuilder().build(
        _parent_definition(
            _child_definition(),
            FunctionModel(stream_function=parent_stream),
        )
    )
    stream = executable.stream("start", bindings=_bindings_factory())

    async with stream:

        async def consume() -> None:
            async for _ in stream:
                pass

        consumer = asyncio.create_task(consume())
        await asyncio.wait_for(state_commit_started.wait(), timeout=2)
        consumer.cancel()
        with pytest.raises(asyncio.CancelledError):
            await consumer

    state = await stream.context.state.read(
        SUBAGENT_CAPABILITY_ID,
        InlineSubagentCollectionState,
        version="1",
    )
    assert state is None


async def test_inline_delegation_borrows_exact_parent_embedded_task_state() -> None:
    async def child_stream(
        messages: list[ModelMessage],
        info: AgentInfo,
    ) -> AsyncIterator[str | DeltaToolCalls]:
        del info
        returns = [
            part
            for message in messages
            if isinstance(message, ModelRequest)
            for part in message.parts
            if isinstance(part, ToolReturnPart)
        ]
        if not returns:
            yield {
                0: DeltaToolCall(
                    name="task_update",
                    json_args=json.dumps({"task_id": "task-1", "status": "completed"}),
                    tool_call_id="child-complete-task",
                )
            }
            return
        yield "task-completed"

    child = _child_definition(working_state=True)
    child = AgentDefinition(
        agent=child.agent,
        output_type=str,
        definition_id=child.definition_id,
        model=FunctionModel(stream_function=child_stream),
        capabilities=child.capabilities,
    )

    async def parent_stream(
        messages: list[ModelMessage],
        info: AgentInfo,
    ) -> AsyncIterator[str | DeltaToolCalls]:
        del info
        returns = [
            part
            for message in messages
            if isinstance(message, ModelRequest)
            for part in message.parts
            if isinstance(part, ToolReturnPart)
        ]
        if not returns:
            yield {
                0: DeltaToolCall(
                    name="task_create",
                    json_args=json.dumps({"subject": "Shared", "description": "Complete in child"}),
                    tool_call_id="create-shared-task",
                )
            }
        elif not any(part.tool_name == "delegate" for part in returns):
            yield {
                0: DeltaToolCall(
                    name="delegate",
                    json_args=json.dumps({"subagent": "reviewer", "prompt": "complete task-1"}),
                    tool_call_id="delegate-shared-task",
                )
            }
        else:
            yield "parent-done"

    executable = HarnessBuilder().build(
        _parent_definition(child, FunctionModel(stream_function=parent_stream), working_state=True)
    )
    result = await executable.run("coordinate", bindings=_bindings_factory())

    assert result.output_or_raise() == "parent-done"
    assert result.state is not None
    working = WorkingState.model_validate(result.state.agent_context_state.entries[WORKING_STATE_CAPABILITY_ID].data)
    assert working.tasks is not None
    task = working.tasks.tasks["task-1"]
    assert task.status == "completed"
    assert task.owner is not None and task.owner.startswith("agent-")


async def test_inline_provider_task_state_requires_host_owned_execution() -> None:
    child_calls = 0

    async def child_stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        nonlocal child_calls
        del messages, info
        child_calls += 1
        yield "unexpected"

    child = AgentDefinition(
        agent=AgentSpec(),
        output_type=str,
        definition_id="provider-task-child-v1",
        model=FunctionModel(stream_function=child_stream),
        capabilities=(WorkingStateCapability(WorkingStateConfiguration(task_mode="provider")),),
    )

    async def parent_stream(
        messages: list[ModelMessage],
        info: AgentInfo,
    ) -> AsyncIterator[str | DeltaToolCalls]:
        del info
        rejected = any(
            isinstance(part, RetryPromptPart | ToolReturnPart)
            for message in messages
            if isinstance(message, ModelRequest)
            for part in message.parts
        )
        if not rejected:
            yield {
                0: DeltaToolCall(
                    name="delegate",
                    json_args=json.dumps({"subagent": "reviewer", "prompt": "inspect"}),
                    tool_call_id="delegate-provider-task",
                )
            }
            return
        yield "handled"

    result = (
        await HarnessBuilder()
        .build(_parent_definition(child, FunctionModel(stream_function=parent_stream)))
        .run("start", bindings=_bindings_factory())
    )

    assert result.output_or_raise() == "handled"
    assert child_calls == 0
    assert result.state is not None
    assert SUBAGENT_CAPABILITY_ID not in result.state.agent_context_state.entries


async def test_inline_delegation_allows_concurrent_children_selected_by_the_toolset() -> None:
    child_calls = 0

    async def child_stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        nonlocal child_calls
        del messages, info
        child_calls += 1
        await asyncio.sleep(0)
        yield "child-done"

    child = AgentDefinition(
        agent=AgentSpec(),
        output_type=str,
        definition_id="capacity-child-v1",
        model=FunctionModel(stream_function=child_stream),
    )

    async def parent_stream(
        messages: list[ModelMessage],
        info: AgentInfo,
    ) -> AsyncIterator[str | DeltaToolCalls]:
        del info
        if not _returns_after_latest_user(messages):
            yield {
                0: DeltaToolCall(
                    name="delegate",
                    json_args=json.dumps({"subagent": "reviewer", "prompt": "first"}),
                    tool_call_id="delegate-capacity-1",
                ),
                1: DeltaToolCall(
                    name="delegate",
                    json_args=json.dumps({"subagent": "reviewer", "prompt": "second"}),
                    tool_call_id="delegate-capacity-2",
                ),
            }
            return
        yield "handled"

    executable = HarnessBuilder().build(
        AgentDefinition(
            agent=AgentSpec(),
            output_type=str,
            definition_id="capacity-parent-v1",
            model=FunctionModel(stream_function=parent_stream),
            capabilities=(_inline_subagents(),),
            subagents=(SubagentDefinition(name="reviewer", description="Review.", agent=child),),
        )
    )
    result = await executable.run("start", bindings=_bindings_factory())

    assert result.output_or_raise() == "handled"
    assert child_calls == 2
    assert result.state is not None
    restored = InlineSubagentCollectionState.model_validate(
        result.state.agent_context_state.entries[SUBAGENT_CAPABILITY_ID].data
    )
    assert len(restored.children) == 2


async def test_inline_delegation_uses_standard_result_policy() -> None:
    async def child_stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        del messages, info
        yield "unused"

    child = AgentDefinition(
        agent=AgentSpec(),
        output_type=str,
        definition_id="output-policy-child-v1",
        model=FunctionModel(stream_function=child_stream),
    )

    async def parent_stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        del messages
        delegate = next(tool for tool in info.function_tools if tool.name == "delegate")
        assert delegate.metadata is not None
        metadata = normalize_harness_tool_metadata(delegate.metadata[HARNESS_TOOL_METADATA_KEY])
        assert metadata.output_policy.max_inline_bytes == 256 * 1024
        assert metadata.output_policy.max_output_bytes == 4 * 1024 * 1024
        yield "done"

    executable = HarnessBuilder().build(
        AgentDefinition(
            agent=AgentSpec(),
            output_type=str,
            definition_id="output-policy-parent-v1",
            model=FunctionModel(stream_function=parent_stream),
            capabilities=(_inline_subagents(),),
            subagents=(SubagentDefinition(name="reviewer", description="Review.", agent=child),),
        )
    )

    result = await executable.run("start", bindings=_bindings_factory())
    assert result.output_or_raise() == "done"


@pytest.mark.parametrize(
    "change", ["result_type", "instance", "environment", "configuration", "policy", "shared_tasks", "deferred"]
)
async def test_inline_child_binding_factory_preserves_owned_boundaries(change: str) -> None:
    from a13n_harness.capabilities import EmbeddedTaskStateCell, TaskStateBinding

    child_calls = []
    returns = []

    async def child_model(messages, info):
        child_calls.append(True)
        yield "unexpected"

    async def parent_model(messages, info):
        received = _returns_after_latest_user(messages)
        if not received:
            yield {
                0: DeltaToolCall(
                    name="delegate", json_args='{"subagent":"reviewer","prompt":"work"}', tool_call_id="delegate-1"
                )
            }
        else:
            returns.extend(received)
            yield "handled"

    def factory(baseline):
        assert baseline.web is None
        assert baseline.skill_selection is None and baseline.client_toolsets is None
        assert baseline.task_state is None
        assert baseline.deferred_tools_supported is False
        if change == "deferred":
            return replace(baseline, deferred_tools_supported=True)
        if change == "result_type":
            return ()
        if change == "instance":
            return replace(baseline, instance=_bindings_factory().instance)
        if change == "environment":
            return replace(baseline, environment=EmptyEnvironmentRuntime())
        if change == "configuration":
            from a13n_harness import RunConfiguration

            return replace(baseline, configuration=RunConfiguration(allowed_hosts=[]))
        if change == "policy":
            return replace(baseline, capabilities=())
        return replace(baseline, task_state=TaskStateBinding(source="embedded_borrowed", cell=EmbeddedTaskStateCell()))

    child = _child_definition(working_state=True).with_updates(model=FunctionModel(stream_function=child_model))
    parent = _parent_definition(child, FunctionModel(stream_function=parent_model), working_state=True)
    parent = parent.with_updates(subagents=(replace(parent.subagents[0], run_bindings_factory=factory),))
    result = await HarnessBuilder().build(parent).run("start", bindings=_bindings_factory())

    assert result.output_or_raise() == "handled"
    assert not child_calls
    assert len(returns) == 1 and returns[0].outcome == "failed"
    assert returns[0].content == "Inline delegation failed before a complete child result."


@pytest.mark.parametrize(
    ("kind", "select_parent_model"),
    [("none", False), ("handoff", False), ("compaction", False), ("compaction", True)],
)
async def test_summary_delegation_reads_the_context_summary_not_replayed_input(
    kind: str, select_parent_model: bool
) -> None:
    from dataclasses import replace

    from a13n_harness import DelegationContextPolicy
    from a13n_harness.capabilities import CompactionCapability, CompactionPolicy
    from a13n_harness.capabilities.context import _COMPACTION_PROMPT
    from a13n_harness.model_context import user_prompt_content
    from pydantic_ai.capabilities import AbstractCapability, CapabilityOrdering
    from pydantic_ai.messages import TextPart
    from pydantic_ai.usage import RequestUsage

    child_inputs: list[dict[str, Any]] = []
    summary = "Accepted decision: preserve the original timeline."

    async def child_stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        text = _latest_user_text(messages)
        assert text is not None
        child_inputs.append(json.loads(text))
        yield "reviewed"

    calls = 0

    async def parent_stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str | DeltaToolCalls]:
        nonlocal calls
        if any(
            _COMPACTION_PROMPT in str(item.content)
            for message in messages
            if isinstance(message, ModelRequest)
            for part in message.parts
            if isinstance(part, UserPromptPart)
            for item in user_prompt_content(part)
        ):
            yield summary
            return
        calls += 1
        if kind == "handoff" and calls == 1:
            yield {0: DeltaToolCall(name="summarize", json_args=json.dumps({"content": summary}), tool_call_id="s")}
        elif calls == (2 if kind == "handoff" else 1):
            yield {
                0: DeltaToolCall(
                    name="delegate",
                    json_args=json.dumps({"subagent": "reviewer", "prompt": "Inspect the prior decision"}),
                    tool_call_id="d",
                )
            }
        else:
            yield "done"

    selected_model = FunctionModel(stream_function=parent_stream)

    async def unselected_stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        pytest.fail("Both compaction and parent execution must use the effective Model")
        yield "unreachable"

    class SelectParentModel(AbstractCapability):
        outer_run_id: str | None = None

        def get_ordering(self) -> CapabilityOrdering:
            return CapabilityOrdering(wraps=(CompactionCapability,))

        async def before_model_request(self, ctx, request_context):
            if self.outer_run_id is None:
                self.outer_run_id = ctx.run_id
            return (
                replace(request_context, model=selected_model) if ctx.run_id == self.outer_run_id else request_context
            )

    child = AgentDefinition(agent=AgentSpec(), output_type=str, model=FunctionModel(stream_function=child_stream))
    parent = AgentDefinition(
        agent=AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=unselected_stream) if select_parent_model else selected_model,
        capabilities=(
            HandoffCapability(),
            SubagentCapability(),
            *((SelectParentModel(),) if select_parent_model else ()),
            *((CompactionCapability(CompactionPolicy(trigger_tokens=100)),) if kind == "compaction" else ()),
        ),
        subagents=(
            SubagentDefinition(
                name="reviewer",
                description="Review the decision",
                agent=child,
                context=DelegationContextPolicy(history="summary"),
            ),
        ),
    )
    previous = HarnessState.new(
        message_history=[
            ModelRequest(parts=[UserPromptPart("Earlier input")]),
            ModelResponse(parts=[TextPart("Earlier answer")], usage=RequestUsage(input_tokens=1000)),
        ]
    )
    result = (
        await HarnessBuilder()
        .build(parent)
        .run("Original user request", bindings=RunBindings.embedded(), previous_state=previous)
    )
    assert result.output_or_raise() == "done"
    assert len(child_inputs) == 1
    payload = child_inputs[0]
    assert payload["delegated_task"] == "Inspect the prior decision"
    if kind == "none":
        assert "parent_history_summary" not in payload
    else:
        assert summary in payload["parent_history_summary"]
        assert "Original user request" not in payload["parent_history_summary"]


async def test_inline_child_bindings_inherit_the_exact_run_configuration():
    from a13n_harness import RunConfiguration

    observed = []
    configuration = RunConfiguration(allowed_hosts={"allowed.test"}, extensions={"example.filter": {"image": "keep"}})

    def capture(bindings):
        observed.append(bindings.configuration)
        return bindings

    async def parent_stream(messages, info):
        if not _returns_after_latest_user(messages):
            yield {
                0: DeltaToolCall(
                    name="delegate",
                    json_args=json.dumps({"subagent": "reviewer", "prompt": "inspect"}),
                    tool_call_id="delegate-config",
                )
            }
        else:
            yield "parent-done"

    parent = _parent_definition(_child_definition(), FunctionModel(stream_function=parent_stream))
    parent = replace(parent, subagents=(replace(parent.subagents[0], run_bindings_factory=capture),))
    result = (
        await HarnessBuilder()
        .build(parent)
        .run("delegate", bindings=replace(_bindings_factory(), configuration=configuration))
    )
    assert result.output_or_raise() == "parent-done"
    assert observed == [configuration]
