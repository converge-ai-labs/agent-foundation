from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from copy import deepcopy

import pytest
from a13n_harness import AgentSpec, HarnessBuilder, HarnessState, RunBindings
from a13n_harness._context_history import _COMPACTION_PROMPT
from a13n_harness.capabilities import (
    WorkingStateCapability,
)
from a13n_harness.events import HarnessExtensionEvent
from pydantic_ai.messages import ModelRequest, ModelResponse, TextPart, UserPromptPart
from pydantic_ai.models.function import DeltaToolCall, FunctionModel
from pydantic_ai.usage import UsageLimits

pytestmark = pytest.mark.anyio


def _previous():
    return HarnessState.new(
        message_history=(
            ModelRequest(parts=[UserPromptPart("Remember the unresolved migration task.")]),
            ModelResponse(parts=[TextPart("We will inspect the migration next.")]),
        )
    )


@pytest.mark.parametrize("instruction", ["Preserve the migration plan and unresolved questions."])
async def test_compact_returns_resumable_state_without_continuing(instruction):
    calls = []

    async def stream(messages, info):
        calls.append(deepcopy(messages))
        yield "Condensed conversation summary: migration plan."

    agent = HarnessBuilder().build(AgentSpec(), output_type=str, model=FunctionModel(stream_function=stream))
    previous = _previous()
    frozen = previous.model_dump_json()
    result = await agent.compact(
        previous_state=previous, instruction=instruction, usage_limits=UsageLimits(request_limit=1)
    )
    assert result.status == "completed", result.failure
    assert result.output_or_raise() == "Condensed conversation summary: migration plan."
    assert result.state.thread_id == previous.thread_id
    assert len(calls) == 1
    assert calls[0][: len(previous.message_history)] == list(previous.message_history)
    tail = "\n".join(
        part.content
        for part in calls[0][-1].parts
        if isinstance(part, UserPromptPart) and isinstance(part.content, str)
    )
    assert "Do not call tools" in tail
    if instruction is None:
        assert _COMPACTION_PROMPT in tail
    else:
        assert instruction in tail
        assert _COMPACTION_PROMPT not in tail
    assert previous.model_dump_json() == frozen
    assert result.state.agent_context_state.entries["a13n.compaction"].data["restoration_pending"] is True
    assert _COMPACTION_PROMPT not in str(result.state.message_history)
    # Saving and loading is sufficient: no ordinary Run is needed to finish compact().
    saved = HarnessState.model_validate_json(result.state.model_dump_json())
    resumed = await agent.run("Continue", previous_state=saved)
    assert resumed.status == "completed"
    assert len(calls) == 2
    assert "migration plan" in str(calls[1])


@pytest.mark.parametrize("kind", ["tool"])
async def test_compact_failure_preserves_history_and_never_dispatches_tools(kind):
    calls = 0

    async def stream(messages, info):
        nonlocal calls
        calls += 1
        if kind == "tool":
            yield {0: DeltaToolCall(name="note_write", json_args='{"key":"bad","value":"bad"}', tool_call_id="bad")}
        elif kind == "empty":
            yield " "
        else:
            raise RuntimeError("provider failed")

    agent = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        capabilities=(WorkingStateCapability(),),
    )
    previous = _previous()
    result = await agent.compact(previous_state=previous)
    assert result.status == "failed"
    assert result.state.message_history == previous.message_history
    assert calls == 1
    assert result.failure.details == {"phase": "summary"}
    assert result.state.model_dump_json() == previous.model_dump_json()
    assert "a13n.working-state" not in result.state.agent_context_state.entries


@pytest.mark.parametrize("incomplete_at", ["segment"])
async def test_compact_rejects_nonempty_incomplete_response_before_checkpoint_or_summary_event(incomplete_at):
    from a13n_harness.capabilities.context import CompactionSummaryEvent
    from pydantic_ai.capabilities import AbstractCapability

    summaries = []
    observed = []
    calls = 0

    class Listener(AbstractCapability):
        async def on_event(self, ctx, *, event):
            if isinstance(event, CompactionSummaryEvent):
                summaries.append(event)

        async def after_model_request(self, ctx, *, request_context, response):
            if incomplete_at == "response":
                response.state = "incomplete"
            return response

    class IncompleteModel(FunctionModel):
        @asynccontextmanager
        async def request_stream(self, messages, model_settings, model_request_parameters, run_context=None):
            async with super().request_stream(
                messages, model_settings, model_request_parameters, run_context
            ) as response:
                if incomplete_at == "segment":
                    response.state = "incomplete"
                yield response

    async def stream(messages, info):
        nonlocal calls
        calls += 1
        yield "Partial summary"

    agent = HarnessBuilder().build(
        AgentSpec(), output_type=str, model=IncompleteModel(stream_function=stream), capabilities=(Listener(),)
    )
    previous = _previous()
    frozen = previous.model_dump_json()
    result = await agent.compact(
        previous_state=previous, bindings=RunBindings.embedded(producer_observer=observed.append)
    )
    assert result.status == "failed"
    assert result.failure.code == "compaction_summary_invalid"
    assert result.failure.details == {"phase": "summary"}
    assert result.output is None
    assert result.state.model_dump_json() == frozen
    assert previous.model_dump_json() == frozen
    assert calls == 1
    assert summaries == []
    events = [
        item.event.payload
        for item in observed
        if isinstance(item.event, HarnessExtensionEvent) and item.event.kind == "context"
    ]
    assert [event["type"] for event in events] == ["compaction_started", "compaction_failed"]
    assert events[1]["failed_phase"] == "summary"
    assert events[1]["operation_id"] == events[0]["operation_id"]


@pytest.mark.parametrize("cancel", [True])
async def test_compact_defers_restoration_and_ordinary_run_can_retry(cancel):
    from a13n_harness.capabilities.context import ContextRestoredEvent
    from pydantic_ai.capabilities import AbstractCapability

    contexts = []
    calls = []

    class Listener(AbstractCapability):
        async def on_event(self, ctx, *, event):
            if isinstance(event, ContextRestoredEvent):
                contexts.append(ctx)
                if len(contexts) == 1:
                    raise asyncio.CancelledError() if cancel else RuntimeError("listener failed")

    async def stream(messages, info):
        calls.append(deepcopy(messages))
        yield "summary"

    agent = HarnessBuilder().build(
        AgentSpec(), output_type=str, model=FunctionModel(stream_function=stream), capabilities=(Listener(),)
    )
    compacted = await agent.compact(previous_state=_previous())
    assert compacted.status == "completed", compacted.failure
    assert contexts == []
    state = HarnessState.model_validate_json(compacted.state.model_dump_json())
    marker = state.agent_context_state.entries["a13n.compaction"]
    assert marker.data["restoration_pending"] is True
    frozen = state.model_dump_json()
    retried = await agent.compact(previous_state=state)
    assert retried.status == "failed"
    assert retried.failure.code == "compaction_boundary_pending"
    assert len(calls) == 1
    assert len(contexts) == 0
    assert retried.state.message_history == state.message_history
    assert retried.state.agent_context_state.entries["a13n.compaction"] == marker
    assert state.model_dump_json() == frozen
    if cancel:
        with pytest.raises(asyncio.CancelledError):
            await agent.run("continue", previous_state=state)
    else:
        failed = await agent.run("continue", previous_state=state)
        assert failed.status == "failed"
    assert len(contexts) == 1
    assert len(calls) == 1
    assert state.model_dump_json() == frozen
    resumed = await agent.run("continue", previous_state=state)
    assert resumed.status == "completed", resumed.failure
    assert len(contexts) == 2
    assert resumed.state.agent_context_state.entries["a13n.compaction"].data["restoration_pending"] is False


async def test_compact_preserves_stored_state_and_plugin_lifecycle():
    from a13n_harness import RunBindings
    from a13n_harness.state import AgentContextStateSnapshot, CapabilityState
    from a13n_harness.storage import RunStorage

    from .test_plugins import RecordingPlugin
    from .test_state_store import MemoryStore

    store = MemoryStore()
    content = "History to preserve. " * 10000
    opaque = CapabilityState(version="future", data={"keep": "value"})
    previous = HarnessState.new(
        message_history=[ModelRequest(parts=[UserPromptPart(content)]), ModelResponse(parts=[TextPart("seen")])]
    ).model_copy(update={"agent_context_state": AgentContextStateSnapshot(entries={"unknown.owner": opaque})})
    previous = await RunStorage(store).export(previous)
    frozen = previous.model_dump_json()
    log = []

    async def stream(messages, info):
        assert messages[0].parts[0].content == content
        log.append("model")
        yield "summary"

    agent = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        plugins=(RecordingPlugin("record", log),),
    )
    result = await agent.compact(previous_state=previous, bindings=RunBindings.embedded(state_store=store))
    assert result.status == "completed", result.failure
    assert result.output_or_raise() == "summary|record"
    assert log == ["agent:record", "run:record", "enter:record", "model", "exit:record"]
    namespaces = await RunStorage(store).resolve_context(result.state.agent_context_state)
    assert namespaces.get("unknown.owner") == opaque
    assert previous.model_dump_json() == frozen


@pytest.mark.parametrize("phase", ["checkpoint"])
async def test_compact_post_summary_failure_returns_original_checkpoint(phase, monkeypatch):
    from a13n_harness.capabilities.context import CompactionSummaryEvent
    from a13n_harness.context import AgentContext
    from pydantic_ai.capabilities import AbstractCapability

    class Listener(AbstractCapability):
        async def on_event(self, ctx, *, event):
            if phase == "notification" and isinstance(event, CompactionSummaryEvent):
                raise RuntimeError("private listener failure")

    async def fail_export(self, messages):
        raise RuntimeError("private storage failure")

    if phase == "checkpoint":
        monkeypatch.setattr(AgentContext, "export_state", fail_export)

    async def stream(messages, info):
        yield "summary"

    agent = HarnessBuilder().build(
        AgentSpec(), output_type=str, model=FunctionModel(stream_function=stream), capabilities=(Listener(),)
    )
    previous = _previous()
    observed = []
    result = await agent.compact(
        previous_state=previous, bindings=RunBindings.embedded(producer_observer=observed.append)
    )
    assert result.status == "failed"
    assert result.failure.details == {"phase": phase}
    assert "private" not in result.failure.message
    assert result.state.model_dump_json() == previous.model_dump_json()
    events = [
        item.event.payload
        for item in observed
        if isinstance(item.event, HarnessExtensionEvent) and item.event.kind == "context"
    ]
    assert [event["type"] for event in events] == ["compaction_started", "compaction_failed"]
    assert events[1]["failed_phase"] == phase
