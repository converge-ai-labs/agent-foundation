from __future__ import annotations

import asyncio
import json
import threading
import warnings
from collections.abc import AsyncIterator, Awaitable, Coroutine
from dataclasses import dataclass
from decimal import Decimal
from typing import Annotated, Any

import pytest
from a13n_harness import (
    AgentDefinition,
    ContextRecoveryPolicy,
    DefinitionError,
    HarnessBuilder,
    HarnessEvent,
    HarnessExtensionEvent,
    HarnessRunResult,
    HarnessRunResultEvent,
    HarnessState,
    PluginError,
    RunBindings,
    RunError,
    StateError,
    SubagentDefinition,
)
from a13n_harness import AgentSpec as HarnessAgentSpec
from a13n_harness import DeferredToolRequests as HarnessDeferredToolRequests
from a13n_harness._run_stream import _report_model_failure
from a13n_harness.context import AgentContext
from a13n_harness.environment.models import EnvironmentState
from a13n_harness.events import _RunEventEmitter
from pydantic import BaseModel, ConfigDict, Field, JsonValue, RootModel, ValidationError
from pydantic_ai.agent import AgentRunEvents
from pydantic_ai.agent.spec import AgentSpec
from pydantic_ai.capabilities import Capability
from pydantic_ai.exceptions import (
    ModelAPIError,
    ModelAuthenticationError,
    ModelConnectionError,
    ModelContextWindowExceededError,
    ModelFeatureUnsupportedError,
    ModelHTTPError,
    ModelInvalidResponseError,
    ModelNotFoundError,
    ModelQuotaExceededError,
    ModelRequestRejectedError,
    ModelRequestTimeout,
    ModelRetry,
    ModelSchemaTooComplexError,
    OutputRetriesExceeded,
    ToolRetriesExceeded,
    ToolRetryError,
    UnexpectedModelBehavior,
)
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    PartStartEvent,
    TextPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, DeltaToolCalls, FunctionModel
from pydantic_ai.output import NativeOutput, PromptedOutput, TextOutput, ToolOutput
from pydantic_ai.tools import DeferredToolRequests, Tool
from pydantic_ai.usage import RunUsage, UsageLimits
from typing_extensions import TypedDict

pytestmark = pytest.mark.anyio


async def _consume_stream(stream: Any) -> list[Any]:
    return [item async for item in stream]


def _turn_model(calls: list[tuple[ModelMessage, ...]]) -> FunctionModel:
    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        del info
        calls.append(tuple(messages))
        turn = sum(isinstance(message, ModelResponse) for message in messages) + 1
        yield f"turn-{turn}"

    return FunctionModel(stream_function=stream)


def _structured_output_model(
    payload: dict[str, Any],
    *,
    schemas: list[dict[str, Any]] | None = None,
) -> FunctionModel:
    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[DeltaToolCalls]:
        del messages
        output_tool = info.output_tools[0]
        if schemas is not None:
            schemas.append(output_tool.parameters_json_schema)
        yield {
            0: DeltaToolCall(
                name=output_tool.name,
                json_args=json.dumps(payload),
                tool_call_id="output-1",
            )
        }

    return FunctionModel(stream_function=stream)


class _ModelOutput(BaseModel):
    value: int


@dataclass
class _DataclassOutput:
    value: int


class _TypedDictOutput(TypedDict):
    value: int


class _NestedModelOutput(BaseModel):
    value: DeferredToolRequests


@dataclass
class _NestedDataclassOutput:
    value: DeferredToolRequests


class _NestedTypedDictOutput(TypedDict):
    value: DeferredToolRequests


@dataclass
class _GenericDataclassOutput[NestedT]:
    value: NestedT


class _RuntimeModelOutput(BaseModel):
    value: Any


@dataclass
class _RuntimeDataclassOutput:
    value: Any


class _RuntimeRootOutput(RootModel[Any]):
    pass


class _RuntimeExtraOutput(BaseModel):
    model_config = ConfigDict(extra="allow")

    value: int


def _leaking_list_output(value: str) -> list[Any]:
    del value
    return [DeferredToolRequests()]


def _leaking_model_output(value: str) -> _RuntimeModelOutput:
    del value
    return _RuntimeModelOutput(value=DeferredToolRequests())


def _leaking_dataclass_output(value: str) -> _RuntimeDataclassOutput:
    del value
    return _RuntimeDataclassOutput(value=DeferredToolRequests())


def _leaking_root_output(value: str) -> _RuntimeRootOutput:
    del value
    return _RuntimeRootOutput(DeferredToolRequests())


def _leaking_extra_output(value: str) -> _RuntimeExtraOutput:
    del value
    return _RuntimeExtraOutput(value=1, hidden=DeferredToolRequests())


def _build(model: FunctionModel):
    return HarnessBuilder().build(
        AgentSpec(name="test-agent"),
        output_type=str,
        model=model,
    )


async def test_omitted_limits_allow_more_than_fifty_requests_for_plain_native_spec() -> None:
    def step() -> None:
        return None

    async def stream(
        messages: list[ModelMessage],
        info: AgentInfo,
    ) -> AsyncIterator[str | DeltaToolCalls]:
        del info
        response_count = sum(isinstance(message, ModelResponse) for message in messages)
        if response_count < 51:
            yield {
                0: DeltaToolCall(
                    name="step",
                    json_args="{}",
                    tool_call_id=f"step-{response_count}",
                )
            }
            return
        yield "done"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        capabilities=(Capability(tools=[Tool(step)]),),
    )

    result = await executable.run("start")

    assert result.output_or_raise() == "done"
    assert result.usage.requests == 52


async def test_agent_spec_limits_apply_unless_one_run_supplies_an_exact_override() -> None:
    executable = HarnessBuilder().build(
        HarnessAgentSpec(usage_limits=UsageLimits(request_limit=0)),
        output_type=str,
        model=_turn_model([]),
    )

    detached_limits = executable.definition_usage_limits()
    assert detached_limits.request_limit == 0
    detached_limits.request_limit = 99

    limited = await executable.run("blocked")
    overridden = await executable.run(
        "allowed",
        usage_limits=UsageLimits(request_limit=2),
    )

    assert limited.status == "failed"
    assert overridden.output_or_raise() == "turn-1"
    assert executable.definition_usage_limits().request_limit == 0


async def test_stream_is_lazy_and_delivers_one_terminal_result_after_events() -> None:
    calls: list[tuple[ModelMessage, ...]] = []
    executable = _build(_turn_model(calls))

    async with executable.stream("hello", bindings=RunBindings.embedded()) as stream:
        assert calls == []
        assert stream.context.environment.snapshot.mounts == ()
        assert len(stream.context.subagents) == 0

        items = [item async for item in stream]

        assert calls
        assert isinstance(items[-1], HarnessRunResultEvent)
        assert all(isinstance(item, HarnessEvent) for item in items[:-1])
        assert all(item.thread_id == stream.thread_id for item in items)
        assert all(item.run_id == stream.run_id for item in items)
        assert items[-1].result.thread_id == stream.thread_id
        assert items[-1].result.run_id == stream.run_id
        assert [item.sequence for item in items] == list(range(len(items)))
        assert stream.result is items[-1].result

    result = items[-1].result
    assert result.status == "completed"
    assert result.output_or_raise() == "turn-1"
    assert result.state is not None
    assert result.state.message_history == result.all_messages()
    assert len(result.new_messages()) == 2
    assert result.usage.requests == 1


async def test_previous_environment_states_are_host_owned_and_current_states_are_exported() -> None:
    calls: list[tuple[ModelMessage, ...]] = []
    executable = _build(_turn_model(calls))
    previous = HarnessState.new(
        environment_states={
            "workspace": EnvironmentState(
                provider_key="test_provider",
                state_version="state-1",
                state={"target": "previous"},
            )
        }
    )

    async def input_factory(preparation) -> str:
        assert preparation.environment.snapshot.mounts == ()
        assert preparation.environment.snapshot.default_mount is None
        assert preparation.environment.dump_states() == {}
        return "current"

    result = await executable.run(
        input_factory=input_factory,
        bindings=RunBindings.embedded(),
        previous_state=previous,
    )

    assert result.output_or_raise() == "turn-1"
    assert result.state is not None
    assert result.state.environment_states == {}


async def test_enter_and_exit_without_iteration_does_not_start_the_agent() -> None:
    calls: list[tuple[ModelMessage, ...]] = []
    executable = _build(_turn_model(calls))

    async with executable.stream("hello", bindings=RunBindings.embedded()):
        pass

    assert calls == []


async def test_run_consumes_the_canonical_stream_and_state_resumes_a_rebuilt_agent() -> None:
    first_calls: list[tuple[ModelMessage, ...]] = []
    first_executable = _build(_turn_model(first_calls))
    first = await first_executable.run("first", bindings=RunBindings.embedded())
    assert first.output == "turn-1"
    assert first.state is not None
    first_thread_id = first.state.thread_id

    encoded_state = first.state.model_dump_json()
    restored_state = HarnessState.model_validate_json(encoded_state)

    second_calls: list[tuple[ModelMessage, ...]] = []
    rebuilt_executable = _build(_turn_model(second_calls))
    second = await rebuilt_executable.run(
        "second",
        bindings=RunBindings.embedded(),
        previous_state=restored_state,
    )

    assert second.output == "turn-2"
    assert second.all_messages()[: len(first.all_messages())] == first.all_messages()
    assert len(second.new_messages()) == 2
    assert second.state is not None
    assert second.state.message_history == second.all_messages()
    assert first.thread_id == first_thread_id
    assert second.thread_id == first_thread_id
    assert second.state.thread_id == first_thread_id
    assert first.run_id.startswith("run-")
    assert second.run_id.startswith("run-")
    assert second.run_id != first.run_id
    assert first_executable.definition is not rebuilt_executable.definition


@pytest.mark.parametrize("annotation", ["awaitable", "coroutine", "annotated_awaitable"])
async def test_output_functions_may_annotate_their_awaitable_result(annotation: str) -> None:
    output_thread_ids: list[int] = []

    async def transform(value: str) -> str:
        return f"{value}|parsed"

    def awaitable_output(value: str) -> Awaitable[str]:
        output_thread_ids.append(threading.get_ident())
        return transform(value)

    def coroutine_output(value: str) -> Coroutine[Any, Any, str]:
        output_thread_ids.append(threading.get_ident())
        return transform(value)

    def annotated_awaitable_output(value: str) -> Annotated[Awaitable[str], "async-result"]:
        output_thread_ids.append(threading.get_ident())
        return transform(value)

    output_functions = {
        "awaitable": awaitable_output,
        "coroutine": coroutine_output,
        "annotated_awaitable": annotated_awaitable_output,
    }
    output_function = output_functions[annotation]
    with warnings.catch_warnings():
        warnings.filterwarnings("error", message="Could not generate return schema.*")
        executable = HarnessBuilder().build(
            AgentSpec(name="test-agent"),
            output_type=TextOutput(output_function),
            model=_turn_model([]),
        )
        result = await executable.run("hello", bindings=RunBindings.embedded())

    assert isinstance(executable.definition.output_type, TextOutput)
    assert executable.definition.output_type.output_function is output_function
    assert output_thread_ids and all(thread_id != threading.get_ident() for thread_id in output_thread_ids)
    assert result.output_or_raise() == "turn-1|parsed"


async def test_sync_annotated_output_constraints_are_preserved() -> None:
    def constrained_output(value: str) -> Annotated[str, Field(min_length=3)]:
        del value
        return "x"

    executable = HarnessBuilder().build(
        AgentSpec(name="test-agent"),
        output_type=TextOutput(constrained_output),
        model=_turn_model([]),
    )

    with pytest.raises(PluginError) as exc_info:
        await executable.run("hello", bindings=RunBindings.embedded())

    assert exc_info.value.code == "plugin_result_invalid"


@pytest.mark.parametrize(
    "output_function",
    [
        _leaking_list_output,
        _leaking_model_output,
        _leaking_dataclass_output,
        _leaking_root_output,
        _leaking_extra_output,
    ],
)
async def test_nested_deferred_runtime_value_cannot_complete_as_business_output(output_function: Any) -> None:
    executable = HarnessBuilder().build(
        AgentSpec(name="test-agent"),
        output_type=TextOutput(output_function),
        model=_turn_model([]),
    )

    with pytest.raises(PluginError) as exc_info:
        await executable.run("hello", bindings=RunBindings.embedded())

    assert exc_info.value.code == "plugin_result_invalid"


@pytest.mark.parametrize("output_type", [[], ()])
async def test_empty_output_sequence_uses_the_definition_error_boundary(output_type: Any) -> None:
    with pytest.raises(DefinitionError) as exc_info:
        HarnessBuilder().build(
            AgentSpec(),
            output_type=output_type,
            model=_turn_model([]),
        )

    assert exc_info.value.code == "agent_build_failed"
    assert str(exc_info.value) == "Agent construction failed."
    assert isinstance(exc_info.value.__cause__, ValueError)


type _DeferredAlias = DeferredToolRequests


async def _deferred_after_await() -> DeferredToolRequests:
    return DeferredToolRequests()


def _annotated_awaitable_deferred_from_text(
    value: str,
) -> Annotated[Awaitable[DeferredToolRequests], "async-result"]:
    del value
    return _deferred_after_await()


async def test_deferred_requests_cannot_be_declared_as_business_output() -> None:
    for output_spec in (
        DeferredToolRequests,
        HarnessDeferredToolRequests,
        list[HarnessDeferredToolRequests],
        _DeferredAlias,
        Annotated[DeferredToolRequests, "reserved"],
        (str, DeferredToolRequests),
        str | DeferredToolRequests,
        list[DeferredToolRequests],
        _NestedModelOutput,
        _NestedDataclassOutput,
        _NestedTypedDictOutput,
        _GenericDataclassOutput[DeferredToolRequests],
        NativeOutput(DeferredToolRequests),
        PromptedOutput(DeferredToolRequests),
        ToolOutput(DeferredToolRequests),
        TextOutput(_annotated_awaitable_deferred_from_text),
    ):
        with pytest.raises(DefinitionError) as exc_info:
            AgentDefinition(
                agent=AgentSpec(),
                output_type=output_spec,
                model=_turn_model([]),
            )
        assert exc_info.value.code == "output_contract_reserved", output_spec


async def test_agent_spec_output_schema_cannot_override_business_output() -> None:
    with pytest.raises(DefinitionError) as exc_info:
        AgentDefinition(
            agent=AgentSpec(
                output_schema={
                    "type": "object",
                    "properties": {"value": {"type": "string"}},
                    "required": ["value"],
                },
            ),
            output_type=str,
            model=_turn_model([]),
        )
    assert exc_info.value.code == "output_contract_conflict"


async def test_missing_build_time_output_contract_is_rejected() -> None:
    with pytest.raises(DefinitionError) as exc_info:
        AgentDefinition(
            agent=AgentSpec(),
            output_type=None,
            model=_turn_model([]),
        )
    assert exc_info.value.code == "output_contract_missing"


@pytest.mark.parametrize(
    ("output_type", "expected"),
    [
        (_ModelOutput, _ModelOutput(value=7)),
        (_DataclassOutput, _DataclassOutput(value=7)),
        (_TypedDictOutput, {"value": 7}),
    ],
)
async def test_code_first_structured_output_types_are_fixed_at_build(
    output_type: Any,
    expected: Any,
) -> None:
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=output_type,
        model=_structured_output_model({"value": 7}),
    )

    result = await executable.run("build once", bindings=RunBindings.embedded())

    assert result.output_or_raise() == expected


async def test_agent_spec_object_schema_becomes_native_structured_dict_output() -> None:
    schema = {
        "type": "object",
        "title": "DeclaredOutput",
        "properties": {"value": {"type": "integer"}},
        "required": ["value"],
        "additionalProperties": False,
    }
    observed_schemas: list[dict[str, Any]] = []
    executable = HarnessBuilder().build(
        AgentSpec(output_schema=schema),
        output_type=None,
        model=_structured_output_model({"value": 11}, schemas=observed_schemas),
    )

    expected_schema = json.loads(json.dumps(schema))
    schema["properties"]["value"]["type"] = "string"
    assert executable.definition.agent.output_schema == expected_schema
    executable.definition.agent.output_schema["properties"]["value"]["type"] = "boolean"

    result = await executable.run("schema", bindings=RunBindings.embedded())

    assert result.output_or_raise() == {"value": 11}
    assert observed_schemas == [expected_schema]


async def test_invalid_agent_spec_output_schema_fails_during_build() -> None:
    with pytest.raises(DefinitionError) as exc_info:
        HarnessBuilder().build(
            AgentSpec(output_schema={"type": "array", "items": {"type": "string"}}),
            output_type=None,
            model=_structured_output_model({"value": 1}),
        )

    assert exc_info.value.code == "agent_build_failed"
    assert exc_info.value.__cause__ is not None


async def test_declarative_schema_build_still_supports_native_deferred_suspension() -> None:
    def change(value: int) -> int:
        return value

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[DeltaToolCalls]:
        del messages, info
        yield {
            0: DeltaToolCall(
                name="change",
                json_args=json.dumps({"value": 1}),
                tool_call_id="approval-1",
            )
        }

    executable = HarnessBuilder().build(
        AgentSpec(
            output_schema={
                "type": "object",
                "properties": {"value": {"type": "integer"}},
                "required": ["value"],
            },
        ),
        output_type=None,
        model=FunctionModel(stream_function=stream),
        capabilities=(
            Capability(
                tools=[Tool(change, requires_approval=True)],
                id="test-tools",
            ),
        ),
    )

    result = await executable.run("suspend", bindings=RunBindings.embedded())

    assert result.status == "suspended"
    assert result.output is None
    assert result.deferred is not None
    assert len(result.deferred.approvals) == 1


async def test_builder_recursively_builds_reusable_authored_subagents() -> None:
    child_definition = AgentDefinition(
        agent=AgentSpec(name="child-agent"),
        output_type=str,
        model=_turn_model([]),
    )
    edge = SubagentDefinition(
        name="researcher",
        description="Research a bounded question.",
        agent=child_definition,
        usage_limits=UsageLimits(request_limit=3),
    )
    executable = HarnessBuilder().build(
        AgentSpec(name="parent-agent"),
        output_type=str,
        model=_turn_model([]),
        subagents=(edge,),
    )

    child = executable.subagents.require("researcher")
    assert child.definition is child_definition
    assert child.declaration is not edge
    assert child.declaration.agent is child_definition
    assert child.executable.definition is child_definition

    assert edge.usage_limits is not None
    edge.usage_limits.request_limit = 99
    assert child.declaration.usage_limits is not None
    assert child.declaration.usage_limits.request_limit == 3

    detached_declaration = child.declaration
    assert detached_declaration.usage_limits is not None
    detached_declaration.usage_limits.request_limit = None
    assert child.declaration.usage_limits is not None
    assert child.declaration.usage_limits.request_limit == 3

    async with executable.stream("parent", bindings=RunBindings.embedded()) as stream:
        assert stream.context.subagents is executable.subagents
        terminal = [item async for item in stream][-1]
        assert isinstance(terminal, HarnessRunResultEvent)

    first_child_result = await child.executable.run("child", bindings=RunBindings.embedded())
    second_child_result = await child.executable.run("child again", bindings=RunBindings.embedded())
    assert first_child_result.output_or_raise() == "turn-1"
    assert second_child_result.output_or_raise() == "turn-1"


async def test_duplicate_subagent_names_fail_before_build() -> None:
    child_definition = AgentDefinition(
        agent=AgentSpec(name="child-agent"),
        output_type=str,
        model=_turn_model([]),
    )
    duplicate = SubagentDefinition(
        name="child",
        description="A child.",
        agent=child_definition,
    )

    with pytest.raises(DefinitionError) as exc_info:
        HarnessBuilder().build(
            AgentSpec(name="parent-agent"),
            output_type=str,
            model=_turn_model([]),
            subagents=(duplicate, duplicate),
        )
    assert exc_info.value.code == "subagent_name_duplicate"


async def test_every_run_gets_a_fresh_context() -> None:
    executable = _build(_turn_model([]))
    contexts = []

    async with executable.stream("one", bindings=RunBindings.embedded()) as first_stream:
        contexts.append(first_stream.context)
        async for _ in first_stream:
            pass

    async with executable.stream("two", bindings=RunBindings.embedded()) as second_stream:
        contexts.append(second_stream.context)
        async for _ in second_stream:
            pass

    assert contexts[0] is not contexts[1]
    assert contexts[0].state is not contexts[1].state
    assert contexts[0].plugins is not contexts[1].plugins
    assert contexts[0].run_id != contexts[1].run_id
    assert contexts[0].thread_id != contexts[1].thread_id


async def test_context_restores_state_owned_thread_identity() -> None:
    executable = _build(_turn_model([]))
    previous = HarnessState.new()

    async with executable.stream(
        "continue",
        bindings=RunBindings.embedded(),
        previous_state=previous,
    ) as stream:
        assert stream.context.thread_id == previous.thread_id
        terminal = [item async for item in stream][-1]

    assert isinstance(terminal, HarnessRunResultEvent)
    assert terminal.result.state is not None
    assert terminal.result.state.thread_id == previous.thread_id


async def test_input_factory_runs_once_after_noop_environment_entry() -> None:
    calls: list[str] = []
    model_calls: list[tuple[ModelMessage, ...]] = []
    executable = _build(_turn_model(model_calls))

    async def input_factory(preparation):
        assert preparation.environment.snapshot.mounts == ()
        calls.append(preparation.run_id)
        return "from factory"

    async with executable.stream(input_factory=input_factory, bindings=RunBindings.embedded()) as stream:
        assert calls == [stream.run_id]
        assert model_calls == []
        async for _ in stream:
            pass

    assert len(calls) == 1
    assert len(model_calls) == 1


async def test_native_cancellation_becomes_a_cancelled_result() -> None:
    started = asyncio.Event()

    async def blocking_stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        del messages, info
        started.set()
        await asyncio.Event().wait()
        yield "unreachable"

    executable = _build(FunctionModel(stream_function=blocking_stream))

    async with executable.stream("cancel me", bindings=RunBindings.embedded()) as stream:
        next_item = asyncio.create_task(stream.__anext__())
        await started.wait()
        stream.cancel()
        terminal = await asyncio.wait_for(next_item, timeout=2)
        while isinstance(terminal, HarnessEvent):
            terminal = await asyncio.wait_for(stream.__anext__(), timeout=2)

        assert isinstance(terminal, HarnessRunResultEvent)
        assert terminal.result.status == "cancelled"
        assert terminal.result.output is None
        assert stream.result is terminal.result


async def test_prestart_cancellation_never_calls_the_model_or_counts_budget_baseline() -> None:
    calls: list[tuple[ModelMessage, ...]] = []
    executable = _build(_turn_model(calls))
    supplied_usage = RunUsage(requests=7, details={"cached": 2})

    async with executable.stream(
        "cancel before start",
        bindings=RunBindings.embedded(),
        usage=supplied_usage,
    ) as stream:
        stream.cancel()
        started = await stream.__anext__()
        assert isinstance(started, HarnessEvent)
        assert isinstance(started.event, HarnessExtensionEvent)
        assert started.event.payload["type"] == "run_started"
        terminal = await stream.__anext__()

    assert isinstance(terminal, HarnessRunResultEvent)
    assert terminal.result.status == "cancelled"
    assert terminal.result.state is not None
    assert terminal.result.state.message_history == ()
    assert await stream.export_state() == terminal.result.state
    assert terminal.result.usage.requests == 0
    assert terminal.result.usage.details == {}
    assert calls == []


def _interrupted_checkpoint() -> HarnessState:
    return HarnessState.new(
        message_history=(
            ModelRequest(parts=[UserPromptPart("first turn")]),
            ModelResponse(parts=[TextPart("imported partial")], state="interrupted"),
        )
    )


@pytest.mark.parametrize("cancel_before_entry", [False, True])
async def test_prestart_cancellation_preserves_imported_history_and_shutdown_checkpoint(
    cancel_before_entry: bool,
) -> None:
    calls: list[tuple[ModelMessage, ...]] = []
    executable = _build(_turn_model(calls))
    previous = _interrupted_checkpoint()
    original_state = previous.model_copy(deep=True)
    stream = executable.stream("cancelled turn", previous_state=previous)
    if cancel_before_entry:
        stream.cancel()
    async with stream:
        if not cancel_before_entry:
            stream.cancel()
        items = [item async for item in stream]

    terminal = items[-1]
    assert isinstance(terminal, HarnessRunResultEvent)
    result = terminal.result
    assert result.status == "cancelled"
    assert result.state is not None
    assert result.state.thread_id == original_state.thread_id
    assert result.all_messages() == original_state.message_history
    assert result.new_messages() == ()
    assert result.state.message_history == original_state.message_history
    assert await stream.export_state() == result.state
    assert previous == original_state
    assert calls == []

    resumed = await executable.run("next turn", previous_state=result.state)
    assert resumed.output_or_raise() == "turn-2"


async def test_external_cancellation_before_native_start_preserves_imported_history(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    waiting_for_native_start = asyncio.Event()

    async def wait_before_iteration(self: AgentRunEvents[Any]) -> Any:
        waiting_for_native_start.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(AgentRunEvents, "__anext__", wait_before_iteration)
    calls: list[tuple[ModelMessage, ...]] = []
    previous = _interrupted_checkpoint()
    stream = _build(_turn_model(calls)).stream("cancelled turn", previous_state=previous)

    async with stream:
        consumer = asyncio.create_task(_consume_stream(stream))
        await asyncio.wait_for(waiting_for_native_start.wait(), timeout=2)
        consumer.cancel()
        with pytest.raises(asyncio.CancelledError):
            await consumer

    assert stream.result is None
    assert (await stream.export_state()).message_history == previous.message_history
    assert calls == []


@pytest.mark.parametrize("external", [False, True])
async def test_cancellation_after_binding_but_before_model_preserves_imported_history(external: bool) -> None:
    from pydantic_ai import RunContext
    from pydantic_ai.capabilities import AbstractCapability

    bound = asyncio.Event()

    class WaitBeforeRun(AbstractCapability[AgentContext]):
        async def before_run(self, ctx: RunContext[AgentContext]) -> None:
            bound.set()
            await asyncio.Event().wait()

    calls: list[tuple[ModelMessage, ...]] = []
    executable = HarnessBuilder().build(
        AgentSpec(), output_type=str, model=_turn_model(calls), capabilities=(WaitBeforeRun(),)
    )
    previous = _interrupted_checkpoint()
    stream = executable.stream("cancelled turn", previous_state=previous)

    async with stream:
        consumer = asyncio.create_task(_consume_stream(stream))
        await asyncio.wait_for(bound.wait(), timeout=2)
        if external:
            consumer.cancel()
            with pytest.raises(asyncio.CancelledError):
                await consumer
        else:
            stream.cancel()
            await asyncio.wait_for(consumer, timeout=2)

    state = await stream.export_state()
    assert state.message_history == previous.message_history
    assert calls == []
    if external:
        assert stream.result is None
    else:
        assert stream.result is not None and stream.result.status == "cancelled"
        assert stream.result.state == state
        assert stream.result.new_messages() == ()


@pytest.mark.parametrize("external", [False, True])
async def test_poststart_cancellation_preserves_imported_and_new_partial_replies(external: bool) -> None:
    partial_observed = asyncio.Event()

    async def respond(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        yield "new partial"
        await asyncio.Event().wait()

    previous = _interrupted_checkpoint()
    stream = _build(FunctionModel(stream_function=respond)).stream("cancelled turn", previous_state=previous)

    async def consume() -> None:
        async for item in stream:
            if isinstance(item, HarnessEvent) and isinstance(item.event, PartStartEvent):
                partial_observed.set()

    async with stream:
        consumer = asyncio.create_task(consume())
        await asyncio.wait_for(partial_observed.wait(), timeout=2)
        if external:
            consumer.cancel()
            with pytest.raises(asyncio.CancelledError):
                await consumer
        else:
            stream.cancel()
            await asyncio.wait_for(consumer, timeout=2)

    state = await stream.export_state()
    assert state.message_history[:2] == previous.message_history
    tail = state.message_history[-1]
    assert isinstance(tail, ModelResponse)
    assert tail.state == "interrupted"
    assert tail.parts == [TextPart("new partial")]
    if external:
        assert stream.result is None
    else:
        assert stream.result is not None and stream.result.status == "cancelled"
        assert stream.result.state == state


async def test_started_stream_closes_the_model_when_the_caller_stops_early() -> None:
    closed = asyncio.Event()

    async def open_stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        del messages, info
        try:
            yield "partial"
            await asyncio.Event().wait()
        finally:
            closed.set()

    executable = _build(FunctionModel(stream_function=open_stream))

    async with executable.stream("start", bindings=RunBindings.embedded()) as stream:
        while True:
            item = await stream.__anext__()
            assert isinstance(item, HarnessEvent)
            if isinstance(item.event, PartStartEvent):
                break

    await asyncio.wait_for(closed.wait(), timeout=2)


async def test_concurrent_next_is_rejected_without_closing_the_active_stream() -> None:
    started = asyncio.Event()

    async def blocking_stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        del messages, info
        started.set()
        await asyncio.Event().wait()
        yield "unreachable"

    executable = _build(FunctionModel(stream_function=blocking_stream))

    async with executable.stream("hello", bindings=RunBindings.embedded()) as stream:
        for expected_type in ("run_started", "model_request_started"):
            lifecycle = await stream.__anext__()
            assert isinstance(lifecycle, HarnessEvent)
            assert isinstance(lifecycle.event, HarnessExtensionEvent)
            assert lifecycle.event.payload["type"] == expected_type

        from a13n_harness.events import InputTextEvent

        observed_input = await stream.__anext__()
        assert isinstance(observed_input, HarnessEvent) and isinstance(observed_input.event, InputTextEvent)
        assert observed_input.event.source == "user"
        for source_id in ("a13n.environment-mounts", "a13n.agent-context"):
            projected_context = await stream.__anext__()
            assert isinstance(projected_context, HarnessEvent) and isinstance(projected_context.event, InputTextEvent)
            assert projected_context.event.source == "context"
            assert projected_context.event.metadata.source_id == source_id
        next_entered = asyncio.Event()

        async def read_next():
            next_entered.set()
            return await stream.__anext__()

        active_next = asyncio.create_task(read_next())
        await next_entered.wait()
        await started.wait()
        with pytest.raises(RunError) as exc_info:
            await stream.__anext__()
        assert exc_info.value.code == "run_stream_concurrent_next"

        stream.cancel()
        terminal = await asyncio.wait_for(active_next, timeout=2)
        while isinstance(terminal, HarnessEvent):
            terminal = await asyncio.wait_for(stream.__anext__(), timeout=2)
        assert isinstance(terminal, HarnessRunResultEvent)
        assert terminal.result.status == "cancelled"


async def test_stream_steer_delivers_native_asap_input() -> None:
    started = asyncio.Event()
    release = asyncio.Event()
    calls: list[tuple[ModelMessage, ...]] = []

    async def steering_stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        del info
        calls.append(tuple(messages))
        if len(calls) == 1:
            started.set()
            await release.wait()
            yield "first response"
        else:
            yield "done"

    executable = _build(FunctionModel(stream_function=steering_stream))
    async with executable.stream("initial", bindings=RunBindings.embedded()) as stream:
        consumer = asyncio.create_task(_consume_stream(stream))
        await started.wait()
        usage_id = stream.context.usage_snapshot.usage_id
        enqueue_id = await stream.steer("additional user context")
        release.set()
        items = await asyncio.wait_for(consumer, timeout=2)

        assert enqueue_id
        assert len(calls) == 2
        assert "additional user context" in str(calls[1])
        terminal = items[-1]
        assert isinstance(terminal, HarnessRunResultEvent)
        assert terminal.result.output_or_raise() == "done"
        assert stream.context.usage_snapshot.usage_id == usage_id
        assert terminal.result.usage.requests == 2
        with pytest.raises(RunError) as terminal_error:
            await stream.steer("too late")
        assert terminal_error.value.code == "run_not_active"


@pytest.mark.parametrize(
    "source", ["async_subagent", "background_process", "envd_session", "parent_agent", "tool_execution"]
)
async def test_harness_lifecycle_notice_steers_active_run_and_emits_public_event(source) -> None:
    started = asyncio.Event()
    release = asyncio.Event()
    calls: list[tuple[ModelMessage, ...]] = []

    async def steering_stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        del info
        calls.append(tuple(messages))
        if len(calls) == 1:
            started.set()
            await release.wait()
            yield "first response"
        else:
            yield "collected"

    executable = _build(FunctionModel(stream_function=steering_stream))
    async with executable.stream("initial", bindings=RunBindings.embedded()) as stream:
        consumer = asyncio.create_task(_consume_stream(stream))
        await started.wait()
        enqueue_id = await stream.context._steering.notify(
            "Background subagent subagent-1 has finished. Call wait_subagent.",
            source=source,
            references=("subagent-1",),
        )
        release.set()
        items = await asyncio.wait_for(consumer, timeout=2)

    assert enqueue_id
    assert len(calls) == 2
    assert "wait_subagent" in str(calls[1])
    from a13n_harness.content import request_input_content
    from a13n_harness.events import InputTextEvent
    from pydantic_ai.messages import EnqueuedMessagesEvent, ModelRequest

    delivered = next(
        item for item in items if isinstance(item, HarnessEvent) and isinstance(item.event, EnqueuedMessagesEvent)
    )
    content = [
        content
        for message in delivered.event.messages
        if isinstance(message, ModelRequest)
        for content in request_input_content(message)
    ]
    assert content[0].metadata.display is False
    assert content[0].metadata.source_id == f"a13n.{source}"
    assert content[0].value == "Background subagent subagent-1 has finished. Call wait_subagent."
    observed = [
        item.event
        for item in items
        if isinstance(item, HarnessEvent) and isinstance(item.event, InputTextEvent) and item.event.source == source
    ]
    assert len(observed) == 1
    assert observed[0].content == content[0].value
    assert observed[0].input_id == enqueue_id
    notifications = [
        item.event
        for item in items
        if isinstance(item, HarnessEvent)
        and isinstance(item.event, HarnessExtensionEvent)
        and item.event.payload.get("type") == "steering_input_enqueued"
    ]
    assert len(notifications) == 1
    assert notifications[0].kind == "lifecycle"
    assert notifications[0].payload == {
        "type": "steering_input_enqueued",
        "enqueue_id": enqueue_id,
        "source": source,
        "references": ["subagent-1"],
        "handoff_requested": False,
    }


async def test_stream_steer_requires_an_active_native_run() -> None:
    executable = _build(_turn_model([]))
    stream = executable.stream("initial", bindings=RunBindings.embedded())

    with pytest.raises(RunError) as before_entry:
        await stream.steer("early")
    assert before_entry.value.code == "run_not_active"

    async with stream:
        with pytest.raises(RunError) as before_iteration:
            await stream.steer("still early")
        assert before_iteration.value.code == "run_not_active"


async def test_usage_limit_has_a_specific_safe_failure() -> None:
    executable = _build(_turn_model([]))

    result = await executable.run(
        "hello",
        bindings=RunBindings.embedded(),
        usage_limits=UsageLimits(
            request_limit=0,
            input_tokens_limit=8,
            output_tokens_limit=10,
            total_tokens_limit=12,
            per_request_input_tokens_limit=7,
            cost_limit=Decimal("0.250"),
            count_tokens_before_request=True,
        ),
    )

    assert result.status == "failed"
    assert result.failure is not None
    assert result.failure.code == "usage_limit_exceeded"
    assert result.failure.message == "Run usage limit exceeded."
    assert result.failure.retry_hint == "dependency_change"
    assert result.failure.details == {
        "configured_limits": {
            "request_limit": 0,
            "input_tokens_limit": 8,
            "output_tokens_limit": 10,
            "total_tokens_limit": 12,
            "per_request_input_tokens_limit": 7,
            "cost_limit": "0.250",
        }
    }


_PRIVATE_MODEL = "tenant-internal-model"
_PRIVATE_MESSAGE = "TESTSECRET-error-message"
_PRIVATE_BODY = "TESTSECRET-provider-body"
_GENERIC_FAILURE = "Agent execution failed."
_OUTPUT_LIMIT = "Output validation reached its retry limit. The Run stopped."
_TOOL_LIMIT = "reached its validation retry limit. The Run stopped."


def _assert_safe_failure(
    result: HarnessRunResult,
    caplog: pytest.LogCaptureFixture,
    message: str,
    retry_hint: str,
    details: dict[str, JsonValue],
) -> None:
    assert result.status == "failed"
    assert result.failure is not None and result.failure.code == "agent_run_failed"
    assert result.failure.message == message
    assert result.failure.retry_hint == retry_hint
    assert result.failure.details == details
    for secret in ("TESTSECRET-", _PRIVATE_MODEL):
        assert secret not in str(result.failure)
        assert secret not in caplog.text
    assert result.thread_id in caplog.text and result.run_id in caplog.text


def _with_cause(error: Exception, cause: Exception) -> Exception:
    error.__cause__ = cause
    return error


class _LegacyToolFailure(UnexpectedModelBehavior):
    pass


def _tool_retry(tool_name: str) -> ToolRetryError:
    return ToolRetryError(ToolReturnPart(tool_name, "TESTSECRET-tool-arguments", outcome="retried"))


_rejected_request = ModelHTTPError.for_category(
    ModelRequestRejectedError,
    status_code=400,
    model_name=_PRIVATE_MODEL,
    body={"error": {"message": _PRIVATE_MESSAGE, "body": _PRIVATE_BODY}},
    provider_error_code="unsupported/setting-v1",
    provider_error_type="provider:invalid_request",
    in_stream=True,
)
_rejected_fields = {
    "status_code": 400,
    "in_stream": True,
    "provider_error_code": "unsupported/setting-v1",
    "provider_error_type": "provider:invalid_request",
}


@pytest.mark.parametrize(
    ("error", "message", "retry_hint", "fields"),
    [
        (UnexpectedModelBehavior(_PRIVATE_MESSAGE, _PRIVATE_BODY), _GENERIC_FAILURE, "dependency_change", {}),
        (
            ModelHTTPError(429, _PRIVATE_MODEL, _PRIVATE_BODY),
            _GENERIC_FAILURE,
            "dependency_change",
            {"status_code": 429},
        ),
        (
            _rejected_request,
            "The model provider rejected the request. This can happen with unsupported settings or provider "
            "incompatibilities. You can continue the conversation in a new Run after adjusting model settings "
            "or switching models.",
            "none",
            _rejected_fields,
        ),
        (
            ModelAuthenticationError,
            "The model provider rejected authentication or authorization.",
            "dependency_change",
            {},
        ),
        (
            ModelNotFoundError,
            "The model provider could not find the configured model or endpoint.",
            "dependency_change",
            {},
        ),
        (ModelQuotaExceededError, "The model provider quota or billing limit was exceeded.", "dependency_change", {}),
        (ModelSchemaTooComplexError, "The model provider rejected the request schema as too complex.", "none", {}),
        (ModelContextWindowExceededError, "The request exceeded the model's context window.", "none", {}),
        (
            ModelFeatureUnsupportedError(_PRIVATE_MODEL, "native_schema", _PRIVATE_MESSAGE),
            "The selected model does not support a requested feature.",
            "dependency_change",
            {"feature": "native_schema"},
        ),
        (
            _with_cause(_LegacyToolFailure(_PRIVATE_MESSAGE), _tool_retry("check_count")),
            f"Tool 'check_count' {_TOOL_LIMIT}",
            "none",
            {"tool_name": "check_count"},
        ),
        (
            _with_cause(UnexpectedModelBehavior(_PRIVATE_MESSAGE), _tool_retry("TESTSECRET-invalid tool name")),
            f"A tool {_TOOL_LIMIT}",
            "none",
            {},
        ),
        (
            ToolRetriesExceeded(_PRIVATE_MESSAGE, "TESTSECRET-invalid tool name", 0, "validation_error"),
            f"A tool {_TOOL_LIMIT}",
            "none",
            {},
        ),
        (
            ToolRetriesExceeded(_PRIVATE_MESSAGE, "TESTSECRET-model-generated-name", 0, "unknown_tool"),
            f"A tool {_TOOL_LIMIT}",
            "none",
            {},
        ),
        (
            OutputRetriesExceeded(_PRIVATE_MESSAGE, "final_result", 0, "validation_error"),
            _OUTPUT_LIMIT,
            "none",
            {"tool_name": "final_result"},
        ),
        (
            _with_cause(ModelInvalidResponseError(_PRIVATE_MODEL, _PRIVATE_MESSAGE), _tool_retry("not_a_tool_failure")),
            _GENERIC_FAILURE,
            "dependency_change",
            {},
        ),
        (
            _with_cause(ModelInvalidResponseError(_PRIVATE_MODEL, _PRIVATE_MESSAGE), ModelRetry(_PRIVATE_MESSAGE)),
            _GENERIC_FAILURE,
            "dependency_change",
            {},
        ),
        (
            _with_cause(
                UnexpectedModelBehavior(_PRIVATE_MESSAGE),
                ValidationError.from_exception_data(
                    "provider response",
                    [{"type": "int_parsing", "loc": ("value",), "input": _PRIVATE_BODY}],
                ),
            ),
            _GENERIC_FAILURE,
            "dependency_change",
            {},
        ),
    ],
)
async def test_terminal_pydantic_failure_attribution(error, message, retry_hint, fields, caplog) -> None:
    if isinstance(error, type):
        error = error(_PRIVATE_MODEL, _PRIVATE_MESSAGE)

    async def failing_stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        raise error
        yield "unreachable"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=failing_stream),
        context_recovery=ContextRecoveryPolicy(enabled=False),
    )
    result = await executable.run("fail", bindings=RunBindings.embedded())
    details: dict[str, JsonValue] = {"exception_type": type(error).__name__}
    if isinstance(error, ModelAPIError):
        details["in_stream"] = False
    _assert_safe_failure(result, caplog, message, retry_hint, {**details, **fields})
    assert "failing_stream" in caplog.text and type(error).__name__ in caplog.text
    assert "not_a_tool_failure" not in caplog.text
    if error.__cause__ is not None:
        assert f"\n{type(error.__cause__).__name__}\n" in caplog.text


def test_model_failure_allowlists_identifiers_and_transport_values(monkeypatch, caplog) -> None:
    def report(error):
        return _report_model_failure(error, thread_id="thread-test", run_id="run-test")

    api_error = ModelAPIError(_PRIVATE_MODEL, _PRIVATE_MESSAGE, body=_PRIVATE_BODY)
    for invalid in (
        "",
        "TESTSECRET-provider prose",
        "TESTSECRET-code\n",
        "x" * 65,
        {"secret": "TESTSECRET-diagnostic"},
    ):
        for field in ("provider_error_code", "provider_error_type"):
            monkeypatch.setattr(api_error, field, invalid)
        assert report(api_error) == {"exception_type": "ModelAPIError", "in_stream": False}
        if invalid:
            assert str(invalid) not in caplog.text

    for error, attr, field, value in (
        (ModelConnectionError(_PRIVATE_MODEL, _PRIVATE_MESSAGE, phase="read"), "phase", "transport_phase", "read"),
        (
            ModelRequestTimeout(_PRIVATE_MODEL, 2.0, setting="first_event_timeout"),
            "setting",
            "timeout_setting",
            "first_event_timeout",
        ),
    ):
        base = {"exception_type": type(error).__name__, "in_stream": False}
        assert report(error) == {**base, field: value}
        monkeypatch.setattr(error, attr, "TESTSECRET-invalid-enum")
        assert report(error) == base
    assert "TESTSECRET-" not in caplog.text and _PRIVATE_MODEL not in caplog.text


@pytest.mark.parametrize("cause_type", [ValidationError, ModelRetry, ToolRetryError])
async def test_native_validation_retry_limit(cause_type, caplog) -> None:
    prompted_output = cause_type is ToolRetryError

    def check_count(count: int) -> None:
        assert count == 1
        raise ModelRetry("TESTSECRET-retry-feedback")

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str | DeltaToolCalls]:
        if prompted_output:
            yield '{"value":"TESTSECRET-invalid-output"}'
        else:
            count = "TESTSECRET-invalid-tool-argument" if cause_type is ValidationError else 1
            yield {0: DeltaToolCall(name="check_count", json_args=json.dumps({"count": count}), tool_call_id="check-1")}

    executable = HarnessBuilder().build(
        AgentSpec(retries={"output": 0}),
        output_type=PromptedOutput(_ModelOutput) if prompted_output else str,
        model=FunctionModel(stream_function=stream),
        capabilities=() if prompted_output else (Capability(tools=[Tool(check_count, max_retries=0)]),),
    )
    result = await executable.run("start")
    if prompted_output:
        _assert_safe_failure(result, caplog, _OUTPUT_LIMIT, "none", {"exception_type": OutputRetriesExceeded.__name__})
    else:
        _assert_safe_failure(
            result,
            caplog,
            f"Tool 'check_count' {_TOOL_LIMIT}",
            "none",
            {"exception_type": ToolRetriesExceeded.__name__, "tool_name": "check_count"},
        )
    assert f"\n{cause_type.__name__}\n" in caplog.text


async def test_closed_stream_exports_its_validated_result_state() -> None:
    executable = _build(_turn_model([]))
    async with executable.stream("hello", bindings=RunBindings.embedded()) as stream:
        items = await _consume_stream(stream)
    terminal = items[-1]
    assert isinstance(terminal, HarnessRunResultEvent)
    assert await stream.export_state() == terminal.result.state


async def test_closed_stream_export_failure_does_not_mask_consumer_error(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fail_export(self, message_history):
        del self, message_history
        raise ValueError("invalid capability state")

    executable = _build(_turn_model([]))
    stream = executable.stream("hello", bindings=RunBindings.embedded())
    with pytest.raises(RuntimeError, match="consumer failed"):
        async with stream:
            monkeypatch.setattr(AgentContext, "export_state", fail_export)
            raise RuntimeError("consumer failed")
    with pytest.raises(StateError) as error:
        await stream.export_state()
    assert error.value.code == "run_state_unavailable"
    assert isinstance(error.value.__cause__, ValueError)


async def test_event_consumer_stop_wakes_a_blocked_environment_change_producer() -> None:
    emitter = _RunEventEmitter("thread-1", "run-1", capacity=1)
    event = HarnessExtensionEvent(kind="context", payload={"type": "environment_changed"})
    emitter.start_consuming()
    await emitter.emit(event)
    blocked = asyncio.create_task(emitter.emit(event))
    await asyncio.sleep(0)
    assert not blocked.done()

    emitter.stop_consuming()

    with pytest.raises(RunError) as stopped:
        await asyncio.wait_for(blocked, timeout=0.2)
    assert stopped.value.code == "event_consumer_stopped"
    emitter.close()


async def test_binding_failure_during_cancellation_preserves_empty_history_state() -> None:
    from pydantic_ai import RunContext
    from pydantic_ai.capabilities import AbstractCapability

    class SavedValue(BaseModel):
        value: int

    class FailingBinding(AbstractCapability[AgentContext]):
        async def for_run(self, ctx: RunContext[AgentContext]) -> AbstractCapability[AgentContext]:
            await ctx.deps.state.write("test.saved", SavedValue(value=7), version="1")
            stream.cancel()
            raise RuntimeError("binding failed during cancellation")

    calls: list[tuple[ModelMessage, ...]] = []
    executable = HarnessBuilder().build(
        AgentSpec(), output_type=str, model=_turn_model(calls), capabilities=(FailingBinding(),)
    )
    stream = executable.stream("start")
    async with stream:
        items = [item async for item in stream]
    terminal = items[-1]
    assert isinstance(terminal, HarnessRunResultEvent)
    assert terminal.result.status == "cancelled"
    assert terminal.result.state is not None
    assert terminal.result.state.message_history == ()
    assert terminal.result.state.agent_context_state.entries["test.saved"].data == {"value": 7}
    assert await stream.export_state() == terminal.result.state
    assert calls == []


async def test_stream_steer_records_host_input_id_in_exported_history() -> None:
    from a13n_harness.capabilities.steering import steering_input_ids

    started = asyncio.Event()
    release = asyncio.Event()
    calls: list[tuple[ModelMessage, ...]] = []

    async def steering_stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        del info
        calls.append(tuple(messages))
        if len(calls) == 1:
            started.set()
            await release.wait()
            yield "first response"
        else:
            yield "done"

    executable = _build(FunctionModel(stream_function=steering_stream))
    async with executable.stream("initial", bindings=RunBindings.embedded()) as stream:
        consumer = asyncio.create_task(_consume_stream(stream))
        await started.wait()
        assert steering_input_ids((await stream.export_state()).message_history) == ()
        await stream.steer("host context", input_id="inb_1")
        release.set()
        items = await asyncio.wait_for(consumer, timeout=2)

    terminal = items[-1]
    assert isinstance(terminal, HarnessRunResultEvent)
    assert terminal.result.state is not None
    assert steering_input_ids(terminal.result.state.message_history) == ("inb_1",)
    assert steering_input_ids(calls[1]) == ("inb_1",)


async def test_pending_steering_survives_cancel_and_restores_before_new_input() -> None:
    from a13n_harness.capabilities import CompactionCapability, CompactionPolicy
    from a13n_harness.capabilities.steering import steering_input_ids

    started = asyncio.Event()

    async def blocked(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        del messages, info
        yield "partial"
        started.set()
        await asyncio.Event().wait()

    executable = _build(FunctionModel(stream_function=blocked))
    async with executable.stream("initial") as stream:
        consumer = asyncio.create_task(_consume_stream(stream))
        await started.wait()
        await stream.steer("accepted before stop", input_id="input_one")
        stream.cancel()
        await asyncio.wait_for(consumer, 2)
    state = await stream.export_state()
    assert steering_input_ids(state.message_history) == ()
    pending = state.agent_context_state.entries["a13n.steering"].data["pending_requests"]
    assert len(pending) == 1

    calls: list[tuple[ModelMessage, ...]] = []
    resumed = HarnessBuilder().build(
        AgentSpec(name="test-agent"),
        output_type=str,
        model=_turn_model(calls),
        capabilities=(CompactionCapability(CompactionPolicy(trigger_tokens=1_000_000)),),
    )
    async with resumed.stream("new input", previous_state=state) as continuation:
        items = await _consume_stream(continuation)
    text = [
        part.content
        for message in calls[0]
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, UserPromptPart)
    ]
    assert text.index("accepted before stop") < text.index("new input")
    result = items[-1].result
    assert result.state.agent_context_state.entries["a13n.steering"].data["pending_requests"] == []
    assert steering_input_ids(result.state.message_history) == ("input_one",)
    retained = result.state.agent_context_state.entries["a13n.steering"].data["retained_requests"]
    assert [request["parts"][0]["content"] for request in retained] == ["accepted before stop", "new input"]
    # Exported snapshots remain detached from later incorporation.
    assert len(state.agent_context_state.entries["a13n.steering"].data["pending_requests"]) == 1


async def test_immediate_steering_without_runtime_rejects_before_acceptance_during_model_generation() -> None:
    from a13n_harness.capabilities.steering import steering_input_ids

    started, finish = asyncio.Event(), asyncio.Event()
    calls = 0

    async def responding(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        nonlocal calls
        calls += 1
        yield "partial"
        started.set()
        await finish.wait()
        yield " completed"

    executable = _build(FunctionModel(stream_function=responding))
    async with executable.stream("initial") as stream:
        consumer = asyncio.create_task(_consume_stream(stream))
        await started.wait()
        with pytest.raises(RunError) as caught:
            await stream.steer("rejected", input_id="rejected-input", immediate=True)
        assert caught.value.code == "tool_execution_unbound"
        assert not consumer.done()
        await stream.steer("accepted", input_id="accepted-input")
        finish.set()
        await asyncio.wait_for(consumer, 2)
        assert stream.result.status == "completed"
        assert steering_input_ids(stream.result.state.message_history) == ("accepted-input",)
        assert calls == 2  # Queued input runs only after the original response completes.


async def test_immediate_steering_reenters_logical_run_and_preserves_partial_output() -> None:
    from a13n_harness.capabilities.steering import steering_input_ids
    from a13n_harness.tool_execution import ToolExecutionRuntime

    started = asyncio.Event()
    calls: list[tuple[ModelMessage, ...]] = []

    async def responding(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        del info
        calls.append(tuple(messages))
        if len(calls) == 1:
            yield "partial response"
            started.set()
            await asyncio.Event().wait()
        else:
            yield "steered response"

    executable = _build(FunctionModel(stream_function=responding))
    runtime = ToolExecutionRuntime()
    async with executable.stream("initial", bindings=RunBindings.embedded(tool_execution=runtime)) as stream:
        consumer = asyncio.create_task(_consume_stream(stream))
        await started.wait()
        await stream.steer("change direction", input_id="input_one", immediate=True)
        await stream.steer("and preserve order", input_id="input_two", immediate=True)
        items = await asyncio.wait_for(consumer, 2)
    await runtime.close()
    terminals = [item for item in items if isinstance(item, HarnessRunResultEvent)]
    assert len(terminals) == 1
    assert terminals[0].result.status == "completed"
    assert terminals[0].result.run_id == stream.run_id
    assert len(calls) == 2
    assert steering_input_ids(terminals[0].result.state.message_history) == ("input_one", "input_two")
    text = [
        part.content
        for message in calls[1]
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, UserPromptPart)
    ]
    assert text.index("change direction") < text.index("and preserve order")
    assert any(
        isinstance(message, ModelResponse)
        and any(isinstance(part, TextPart) and part.content == "partial response" for part in message.parts)
        for message in calls[1]
    )


async def test_session_notice_binding_is_run_local_and_reaches_model_history() -> None:
    from a13n_harness.environment.session_recovery import _SESSION_REPLACEMENT_NOTIFIER

    callbacks = []
    calls = []
    turn = 0

    async def acquire() -> str:
        callback = _SESSION_REPLACEMENT_NOTIFIER.get()
        assert callback is not None
        if callbacks:
            # Retained callbacks belong to their originating Run, even on the same Thread.
            await callbacks[0]("session-old-run")
        callbacks.append(callback)
        await asyncio.create_task(callback(f"session-{len(callbacks)}"))
        return "primary-result"

    async def model(messages, info):
        nonlocal turn
        del info
        calls.append(tuple(messages))
        turn += 1
        if turn == 1:
            yield {0: DeltaToolCall(name="acquire", json_args="{}", tool_call_id="acquire-one")}
        else:
            yield "done"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=model),
        capabilities=(Capability(tools=[Tool(acquire)]),),
    )
    state = HarnessState.new()
    for index in range(2):
        turn = 0
        calls.clear()
        async with executable.stream("acquire", previous_state=state, bindings=RunBindings.embedded()) as stream:
            items = await _consume_stream(stream)
        terminal = items[-1]
        assert isinstance(terminal, HarnessRunResultEvent)
        assert terminal.result.output_or_raise() == "done"
        state = terminal.result.state
        assert "primary-result" in str(calls[-1])
        # Native queuing may merge the prompt into a tool-result request without request metadata.
        assert str(calls[-1]).count("The Envd Session was replaced.") == index + 1
        from pydantic_ai.messages import EnqueuedMessagesEvent

        notices = [
            message
            for item in items
            if isinstance(item, HarnessEvent) and isinstance(item.event, EnqueuedMessagesEvent)
            for message in item.event.messages
            if isinstance(message, ModelRequest)
            and (message.metadata or {}).get("a13n.steering-source") == "envd_session"
        ]
        references = [(message.metadata or {}).get("a13n.notification-references") for message in notices]
        assert references == [[f"session-{index + 1}"]]
        assert ["session-old-run"] not in references
        assert _SESSION_REPLACEMENT_NOTIFIER.get() is None
