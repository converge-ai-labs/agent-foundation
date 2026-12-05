from __future__ import annotations

import asyncio
from copy import deepcopy

import pytest
from a13n_harness import AgentSpec, HarnessBuilder, HarnessModelCharacteristics, HarnessState
from a13n_harness.capabilities import CompactionCapability, CompactionPolicy
from a13n_harness.capabilities.context import _COMPACTION_PROMPT
from a13n_harness.compaction import (
    CompactionInput,
    CompactionOperation,
    CompactionOperator,
    CompactionResult,
    _CompactionState,
    _prefix_digest,
    _prepare_compaction,
    apply_compaction,
    compaction_disposition,
    generate_compaction,
)
from a13n_harness.errors import DefinitionError
from a13n_harness.state import encode_messages
from pydantic_ai.capabilities import Capability
from pydantic_ai.messages import (
    ModelRequest,
    ModelResponse,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models import ModelRequestParameters
from pydantic_ai.models.function import DeltaToolCall, FunctionModel
from pydantic_ai.usage import RequestUsage, UsageLimits

pytestmark = pytest.mark.anyio


async def _pending_checkpoint(state, *, result, state_store=None):
    """Construct the checkpoint saved after replacement but before runtime restoration."""
    from a13n_harness.state import AgentContextState
    from a13n_harness.storage import RunStorage

    namespaces = AgentContextState(await RunStorage(state_store).resolve_context(state.agent_context_state))
    previous = await namespaces.read("a13n.compaction", _CompactionState, version="1")
    messages = await RunStorage(state_store).resolve_messages(state.message_history)
    messages, marker = _prepare_compaction(result, thread_id=state.thread_id, messages=messages, previous=previous)
    if marker is None:
        return state
    await namespaces.write("a13n.compaction", marker, version="1")
    return state.model_copy(
        deep=True,
        update={"message_history_json": encode_messages(messages), "agent_context_state": await namespaces.snapshot()},
    )


def _previous(tokens=9000):
    return HarnessState.new(
        message_history=(
            ModelRequest(parts=[UserPromptPart("old history")]),
            ModelResponse(parts=[TextPart("old answer")], usage=RequestUsage(input_tokens=tokens)),
        )
    )


def _input(previous=None):
    previous = previous or _previous()
    return CompactionInput.create(
        operation_id="compaction-test",
        thread_id=previous.thread_id,
        run_id="run-test",
        model_name="test",
        provider_name="function",
        messages=previous.message_history,
        parameters=ModelRequestParameters(),
        settings={"tool_choice": "auto"},
    )


def _user_values(messages):
    return [
        part.content
        for msg in messages
        if isinstance(msg, ModelRequest)
        for part in msg.parts
        if isinstance(part, UserPromptPart)
    ]


@pytest.mark.parametrize("mismatch", ["thread", "digest", "prefix", "pending"])
async def test_application_rejects_incompatible_result_without_mutation(mismatch):
    input = _input()
    result = CompactionResult.from_summary(input.basis, "summary")
    messages = input.request_messages[:-1]
    thread_id = input.basis.thread_id
    if mismatch == "thread":
        thread_id = "thread-other"
    elif mismatch == "digest":
        result = result.model_copy(update={"basis": result.basis.model_copy(update={"prefix_digest": "other"})})
    elif mismatch == "prefix":
        messages[0].parts = [UserPromptPart("cleared or handoff history")]
    else:
        messages.append(ModelResponse(parts=[ToolCallPart("read", {}, "pending")]))
    before = encode_messages(messages)
    with pytest.raises(DefinitionError):
        apply_compaction(result, thread_id=thread_id, messages=messages)
    assert encode_messages(messages) == before


@pytest.mark.parametrize("parts", [[TextPart("  ")], [ToolCallPart("dangerous", {}, "call")]])
async def test_generator_rejects_invalid_summary_without_dispatching_tools(parts):
    async def request(*args):
        return ModelResponse(parts=parts)

    with pytest.raises(DefinitionError, match="Compaction returned"):
        await generate_compaction(_input(), request)


class _Operator(CompactionOperator):
    """Test Host: work lives here, never on a parent Run or Capability."""

    def __init__(self):
        self.operation = None
        self.task = None
        self.release = asyncio.Event()
        self.started = asyncio.Event()
        self.waiting = asyncio.Event()
        self.submissions = 0
        self.notifications = []

    async def submit(self, input):
        if self.operation is not None:
            return self.operation
        self.submissions += 1
        self.operation = CompactionOperation(input=input, status="running")
        self.task = asyncio.create_task(self._execute(input))
        return self.operation

    async def _execute(self, input):
        async def request(actual):
            self.started.set()
            await self.release.wait()
            return ModelResponse(parts=[TextPart("background summary")])

        result = await generate_compaction(input, request)
        self.operation = CompactionOperation(input=input, status="ready", result=result)
        self.notifications.append(result.basis.operation_id)
        return self.operation

    async def inspect(self, thread_id):
        return self.operation

    async def wait(self, thread_id, operation_id):
        assert self.task is not None
        self.waiting.set()
        return await asyncio.shield(self.task)


class _CountingModel(FunctionModel):
    async def count_tokens(self, messages, model_settings, model_request_parameters):
        pytest.fail("compaction must not count tokens")


def _build(operator, stream, *, counting=True, extra=()):
    return HarnessBuilder().build(
        AgentSpec(
            model_characteristics=HarnessModelCharacteristics(context_window_tokens=10000),
        ),
        output_type=str,
        model=(_CountingModel if counting else FunctionModel)(stream_function=stream),
        capabilities=(
            CompactionCapability(CompactionPolicy(trigger_tokens=8000), background=True, operator=operator),
            *extra,
        ),
    )


async def test_background_survives_parent_close_and_applies_once_on_next_run():
    operator = _Operator()
    requests = []

    async def stream(messages, info):
        requests.append(deepcopy(messages))
        yield "foreground answer"

    executable = _build(operator, stream)
    first = await executable.run("first input", previous_state=_previous())
    assert first.output_or_raise() == "foreground answer"
    assert first.state is not None
    saved = first.state.model_dump_json()
    assert "old history" in _user_values(first.state.message_history)
    assert operator.task is not None and not operator.task.done()
    operator.release.set()
    await operator.task
    assert first.state.model_dump_json() == saved
    assert operator.notifications == [operator.operation.input.basis.operation_id]
    second = await executable.run("next input", previous_state=HarnessState.model_validate_json(saved))
    assert second.output_or_raise() == "foreground answer"
    assert second.state is not None
    assert "old history" not in _user_values(second.state.message_history)
    assert _user_values(second.state.message_history).count("first input") == 1
    assert _user_values(second.state.message_history).count("next input") == 1
    marker = second.state.agent_context_state.get("a13n.compaction")
    assert marker is not None and marker.data["operation_id"] == operator.operation.input.basis.operation_id
    third = await executable.run(
        "third input", previous_state=HarnessState.model_validate_json(second.state.model_dump_json())
    )
    assert third.output_or_raise() == "foreground answer"
    assert operator.submissions == 1
    summaries = [
        part.content
        for msg in third.state.message_history
        if isinstance(msg, ModelResponse)
        for part in msg.parts
        if isinstance(part, TextPart) and part.content == "background summary"
    ]
    assert summaries == ["background summary"]


async def test_ready_result_applies_between_tool_rounds_and_keeps_delta():
    operator = _Operator()
    requests = []
    tool_calls = 0

    async def finish_summary():
        nonlocal tool_calls
        tool_calls += 1
        operator.release.set()
        await operator.task
        return "fresh tool result"

    async def stream(messages, info):
        requests.append(deepcopy(messages))
        if len(requests) == 1:
            assert "old history" in _user_values(messages)
            yield {0: DeltaToolCall(name="finish_summary", json_args="{}", tool_call_id="finish")}
        else:
            assert "old history" not in _user_values(messages)
            assert any(
                isinstance(part, ToolReturnPart) and part.content == "fresh tool result"
                for msg in messages
                for part in msg.parts
            )
            yield "done"

    result = await _build(operator, stream, extra=(Capability(id="finish", tools=[finish_summary]),)).run(
        "current input",
        previous_state=_previous(),
    )
    assert result.output_or_raise() == "done"
    assert tool_calls == 1 and len(requests) == 2
    assert _user_values(requests[-1]).count("current input") == 1


async def test_state_restoration_resets_memory_before_first_projection():
    from a13n_harness.capabilities import FileMemoryCapability, FileMount, MemoryCursors

    from .memory_helpers import FakeFileStore
    from .test_memory_context import _blocks, _parse

    store = FakeFileStore({"README.md": "remember me", "other.md": "index entry"})
    cursors = MemoryCursors()
    requests = []

    async def stream(messages, info):
        requests.append(deepcopy(messages))
        yield "done"

    executable = HarnessBuilder().build(
        AgentSpec(),
        model=FunctionModel(stream_function=stream),
        output_type=str,
        capabilities=(
            FileMemoryCapability([FileMount("user", store, "write", always_load=("README.md",))], cursors=cursors),
        ),
    )
    first = await executable.run("hello")
    assert cursors.snapshot()
    input = _input(first.state)
    second = await executable.run(
        "continue", previous_state=first.state, compaction_result=CompactionResult.from_summary(input.basis, "summary")
    )
    assert second.output_or_raise() == "done"
    blocks = _blocks(requests[-1])
    assert len(blocks) == 1
    assert "remember me" in blocks[0] and "other.md" in blocks[0]
    assert _parse(blocks[0])[1] == _parse(_blocks(requests[0])[0])[1]


async def test_state_restoration_uses_current_discovery_and_codeact_tools():
    from a13n_harness.capabilities import CodeActCapability
    from pydantic_ai.capabilities import ToolSearch

    from .test_tool_discovery_retention import _run_calls, _source

    effects = []
    capabilities = (_source(effects), ToolSearch(strategy="keywords"), CodeActCapability())
    first, _ = await _run_calls(capabilities, [("search_tools", {"queries": ["double"]}), ("double", {"value": 20})])
    input = _input(first.state)
    compacted = await _pending_checkpoint(first.state, result=CompactionResult.from_summary(input.basis, "summary"))
    second, snapshots = await _run_calls(
        capabilities, [("run_code", {"code": "await double(value=21)"})], previous_state=compacted
    )
    assert second.output_or_raise()
    assert effects == [20, 21]
    assert "double" in snapshots[0][1].model_request_parameters.revealed_tool_names
    assert snapshots[0][1].instructions.count("`double`") == 1
    assert "`triple`" not in snapshots[0][1].instructions

    _, snapshots = await _run_calls((CodeActCapability(),), [], previous_state=compacted)
    assert not snapshots[0][1].model_request_parameters.revealed_tool_names
    assert "`double`" not in snapshots[0][1].instructions


async def test_result_application_rejects_a_cutoff_inside_a_complete_tool_pair():
    state = _previous()
    prefix = [*state.message_history, ModelResponse(parts=[ToolCallPart("read", {}, "call")])]
    messages = [*prefix, ModelRequest(parts=[ToolReturnPart("read", "value", "call")])]
    basis = _input(state).basis.model_copy(
        update={
            "prefix_length": len(prefix),
            "prefix_digest": _prefix_digest(prefix),
        }
    )
    result = CompactionResult.from_summary(basis, "summary")
    before = encode_messages(messages)
    with pytest.raises(DefinitionError) as error:
        apply_compaction(result, thread_id=state.thread_id, messages=messages)
    assert error.value.code == "compaction_boundary_pending"
    assert encode_messages(messages) == before


async def test_joint_resume_defers_exact_approval_then_applies_on_later_run():
    from a13n_harness import DeferredToolResume

    from .test_deferred_resume import _build

    previous = _previous()
    result = CompactionResult.from_summary(_input(previous).basis, "old summary")
    executed = []
    executable = _build(executed)
    suspended = await executable.run("go", previous_state=previous)
    assert suspended.status == "suspended"
    assert suspended.state is not None and suspended.deferred is not None
    resumed = await executable.run(
        previous_state=suspended.state,
        compaction_result=result,
        deferred_resume=DeferredToolResume(
            suspended.deferred,
            suspended.deferred.build_results(approve_all=True),
        ),
    )
    assert resumed.status == "completed"
    assert resumed.state is not None
    assert executed == [1]
    assert await compaction_disposition(resumed.state, basis=result.basis) is None
    assert "old history" in _user_values(resumed.state.message_history)

    later = await executable.run("continue", previous_state=resumed.state, compaction_result=result)
    assert later.status == "completed"
    assert later.state is not None
    assert await compaction_disposition(later.state, basis=result.basis) == "applied"
    assert executed == [1]


@pytest.mark.parametrize("counting", [True])
async def test_foreground_fallback_respects_remaining_request_budget(counting):

    previous = _previous()
    operator = _Operator()
    operator.operation = CompactionOperation(input=_input(previous), status="failed", error_code="interrupted")
    requests = []

    async def stream(messages, info):
        requests.append(messages)
        assert _COMPACTION_PROMPT not in _user_values(messages)
        yield "done"

    executable = _build(operator, stream, counting=counting)
    result = await executable.run("continue", previous_state=previous, usage_limits=UsageLimits(request_limit=1))
    assert result.output_or_raise() == "done"
    assert len(requests) == 1
    assert operator.submissions == 0
