from __future__ import annotations

import json
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, replace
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
    HarnessRunResultEvent,
    RunBindings,
    SubagentDefinition,
)
from a13n_harness import AgentSpec as HarnessAgentSpec
from a13n_harness.capabilities import (
    InlineSubagentCollectionState,
    SubagentCapability,
    WorkingStateCapability,
)
from a13n_harness.capabilities.subagents import SUBAGENT_CAPABILITY_ID
from a13n_harness.content import request_input_content
from a13n_harness.environment.advanced import (
    EmptyEnvironmentRuntime,
)
from a13n_harness.pricing import (
    AbstractModelCostCapability,
)
from a13n_harness.tools import (
    InvocationPolicyCapability,
    InvocationPolicyDecision,
)
from pydantic import BaseModel, PlainSerializer
from pydantic_ai import Tool
from pydantic_ai.agent.spec import AgentSpec
from pydantic_ai.capabilities import Capability
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    RetryPromptPart,
    ToolReturnPart,
)
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, DeltaToolCalls, FunctionModel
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
