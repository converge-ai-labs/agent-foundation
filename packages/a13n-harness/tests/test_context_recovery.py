from __future__ import annotations

from collections.abc import AsyncIterator
from copy import deepcopy

import pytest
from a13n_harness import AgentSpec as HarnessAgentSpec
from a13n_harness import ContextRecoveryPolicy, HarnessBuilder, HarnessModelCharacteristics, HarnessState, RunBindings
from a13n_harness._context_recovery import WARNING, mark_input, reconstruct
from a13n_harness.capabilities.context import CompactionCapability
from a13n_harness.content import content_items, input_request, merge_request_history
from pydantic_ai.agent.spec import AgentSpec
from pydantic_ai.exceptions import ModelContextWindowExceededError
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    SystemPromptPart,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models.function import AgentInfo, FunctionModel


def test_reconstruction_preserves_order_roles_and_merged_provenance() -> None:
    messages = [
        ModelRequest(parts=[SystemPromptPart("standing system")], instructions="standing instructions"),
        input_request(mark_input(content_items("old task"), kind="task", run_id="old")),
        ModelResponse(parts=[TextPart("choose option two")]),
        input_request(mark_input(content_items("do option two"), kind="task", run_id="new")),
        input_request(mark_input(content_items("do not publish"), kind="steer", run_id="new")),
        ModelResponse(parts=[ToolCallPart("shell", {"command": "test"}, tool_call_id="call-1")]),
        ModelRequest(
            parts=[ToolReturnPart("shell", {"execution_id": "exec-1", "path": "/result.txt"}, tool_call_id="call-1")]
        ),
    ]
    rebuilt = reconstruct(merge_request_history(messages))
    prompt = rebuilt.prompt
    assert prompt.index("old task") < prompt.index("Immediately preceding assistant reference")
    assert (
        prompt.index("Immediately preceding assistant reference")
        < prompt.index("do option two")
        < prompt.index("do not publish")
    )
    assert "exec-1" in prompt and "/result.txt" in prompt
    assert WARNING in prompt
    request = rebuilt.messages[0]
    assert isinstance(request, ModelRequest)
    assert isinstance(request.parts[0], SystemPromptPart)
    assert request.parts[0].content == "standing system"
    assert not any(isinstance(part, ToolCallPart | ToolReturnPart) for part in request.parts)


@pytest.mark.anyio
async def test_persisted_history_recovers_after_switching_to_a_smaller_context_model() -> None:
    from a13n_harness._context_recovery import CONTEXT_RECOVERY_STATE_ID
    from pydantic_ai.capabilities import Capability
    from pydantic_ai.models.function import DeltaToolCall

    executions = 0

    async def work() -> dict[str, str]:
        nonlocal executions
        executions += 1
        return {"execution_id": "exec-large", "path": "/result.txt", "evidence": "x" * 50_000}

    large_calls = 0

    async def large_stream(messages, info):
        nonlocal large_calls
        large_calls += 1
        if large_calls == 1:
            yield {0: DeltaToolCall(name="work", json_args="{}", tool_call_id="work-once")}
        else:
            yield "Use the second option."

    large = await (
        HarnessBuilder()
        .build(
            HarnessAgentSpec(model_characteristics=HarnessModelCharacteristics(context_window_tokens=128_000)),
            output_type=str,
            model=FunctionModel(stream_function=large_stream),
            capabilities=[Capability(id="work", tools=[work])],
        )
        .run("Compare the options", bindings=RunBindings.embedded(context_recovery_scope_id="model-switch"))
    )
    assert large.output_or_raise() == "Use the second option."
    persisted = HarnessState.model_validate_json(large.state.model_dump_json())

    small_calls: list[list[ModelMessage]] = []

    async def small_stream(messages, info):
        small_calls.append(deepcopy(messages))
        if len(small_calls) <= 2:
            raise ModelContextWindowExceededError("small-model", "request exceeds 8000 tokens")
        yield "Resumed with the second option"

    recovered = await (
        HarnessBuilder()
        .build(
            HarnessAgentSpec(model_characteristics=HarnessModelCharacteristics(context_window_tokens=8_000)),
            output_type=str,
            model=FunctionModel(stream_function=small_stream),
            capabilities=[CompactionCapability(), Capability(id="work", tools=[work])],
            context_recovery=ContextRecoveryPolicy(max_history_chars=4096, preserve_history=False),
        )
        .run(
            "Use the second option",
            previous_state=persisted,
            bindings=RunBindings.embedded(context_recovery_scope_id="model-switch"),
        )
    )

    assert recovered.output_or_raise() == "Resumed with the second option"
    assert len(small_calls) == 3  # The primary and summary requests overflow before deterministic recovery.
    assert executions == 1
    resumed = str(small_calls[-1])
    assert "Compare the options" in resumed and "Use the second option" in resumed
    assert "exec-large" in resumed and "/result.txt" in resumed
    assert "x" * 50_000 not in resumed
    marker = recovered.state.agent_context_state.get(CONTEXT_RECOVERY_STATE_ID)
    assert marker is not None and marker.data["outcome"] == "resumed"
    assert marker.data["after_chars"] <= 4096


@pytest.mark.anyio
@pytest.mark.parametrize("proactive", [True])
async def test_primary_then_summary_overflow_resumes_without_transient_retry(proactive: bool) -> None:
    calls: list[list[ModelMessage]] = []

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        calls.append(deepcopy(messages))
        if len(calls) <= 2:
            raise ModelContextWindowExceededError("test", "too large")
        yield "resumed"

    async def summary(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        calls.append(deepcopy(messages))
        raise ModelContextWindowExceededError("test", "too large")

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(function=summary, stream_function=stream),
        capabilities=[CompactionCapability()] if proactive else [],
    )
    result = await executable.run("finish the task", bindings=RunBindings.embedded())
    assert result.output_or_raise() == "resumed"
    assert len(calls) == 3
    assert "Latest task-start input" in str(calls[-1])
    assert "finish the task" in str(calls[-1])
    assert result.usage.requests == 3


@pytest.mark.anyio
async def test_second_overflow_is_terminal_and_allowance_survives_host_takeover() -> None:
    from a13n_harness._context_recovery import CONTEXT_RECOVERY_STATE_ID

    calls = 0

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        nonlocal calls
        calls += 1
        raise ModelContextWindowExceededError("test", "private provider text")
        yield "unreachable"

    async def summary(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        nonlocal calls
        calls += 1
        raise ModelContextWindowExceededError("test", "private provider text")

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(function=summary, stream_function=stream),
        capabilities=[CompactionCapability()],
    )
    bindings = RunBindings.embedded(context_recovery_scope_id="host-logical-run")
    first = await executable.run("huge task", bindings=bindings)
    assert first.failure is not None and first.failure.code == "context_recovery_exhausted"
    assert calls == 3
    assert first.state.agent_context_state.get(CONTEXT_RECOVERY_STATE_ID) is not None
    second = await executable.run(None, previous_state=first.state, bindings=bindings)
    assert second.failure is not None and second.failure.code == "context_recovery_exhausted"
    assert calls == 4  # The consumed allowance prevents another summary or reconstruction.


@pytest.mark.anyio
async def test_completed_tools_are_not_replayed_and_detachment_survives_next_run() -> None:
    from contextlib import asynccontextmanager

    from a13n_harness._context_recovery import CONTEXT_RECOVERY_STATE_ID
    from pydantic_ai.capabilities import Capability
    from pydantic_ai.models.function import DeltaToolCall

    calls = []
    executions = []

    async def work():
        executions.append("work")
        return "completed side effect"

    class RecordingModel(FunctionModel):
        @asynccontextmanager
        async def request_stream(self, messages, model_settings, model_request_parameters, run_context=None):
            calls.append((deepcopy(messages), deepcopy(model_settings), model_request_parameters))
            async with super().request_stream(
                messages, model_settings, model_request_parameters, run_context
            ) as response:
                yield response

    async def stream(messages, info):
        if len(calls) == 1:
            yield {0: DeltaToolCall(name="work", json_args="{}", tool_call_id="work-once")}
        elif len(calls) in (2, 3):
            raise ModelContextWindowExceededError("test", "too large")
        elif len(calls) == 4:
            assert "completed side effect" in str(messages)
            yield {0: DeltaToolCall(name="work", json_args="{}", tool_call_id="new-work")}
        else:
            yield "done"

    model = RecordingModel(stream_function=stream)
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=model,
        capabilities=[CompactionCapability(), Capability(id="work", tools=[work])],
    )
    first = await executable.run("task")
    assert first.output_or_raise() == "done"
    assert executions == ["work", "work"]
    assert first.state.agent_context_state.get(CONTEXT_RECOVERY_STATE_ID).data["outcome"] == "resumed"
    second = (
        await HarnessBuilder().build(AgentSpec(), output_type=str, model=model).run("next", previous_state=first.state)
    )
    assert second.output_or_raise() == "done"
    assert len(calls) == 6
    for messages, settings, parameters in calls[3:]:
        assert settings["openai_previous_response_id"] is None
        assert settings["openai_conversation_id"] is None
        assert settings["google_cached_content"] is None
        assert settings["xai_previous_response_id"] is None
        from pydantic_ai.models.openai import OpenAIResponsesModel
        from pydantic_ai.providers.openai import OpenAIProvider

        native = OpenAIResponsesModel(
            "gpt-4.1",
            provider=OpenAIProvider(api_key="test-only"),
            settings={"openai_conversation_id": "conv_old", "openai_previous_response_id": "resp_old"},
        )
        prepared_settings, _ = native.prepare_request(settings, parameters)
        assert prepared_settings["openai_conversation_id"] is None
        assert prepared_settings["openai_previous_response_id"] is None
        previous_id, conversation_id, sent = await native._resolve_server_side_state(
            prepared_settings, messages, chained_instructions=()
        )
        assert previous_id is None and conversation_id is None and sent == messages


@pytest.mark.anyio
async def test_default_recovery_first_uses_successful_normal_compaction() -> None:
    from a13n_harness._context_recovery import CONTEXT_RECOVERY_STATE_ID

    calls = []

    async def stream(messages, info):
        calls.append(deepcopy(messages))
        if len(calls) == 1:
            raise ModelContextWindowExceededError("test", "too large")
        if len(calls) == 2:
            yield "Semantic summary of unfinished work"
        else:
            yield "done"

    result = (
        await HarnessBuilder()
        .build(AgentSpec(), output_type=str, model=FunctionModel(stream_function=stream))
        .run("task")
    )
    assert result.output_or_raise() == "done"
    assert len(calls) == 3
    assert "Semantic summary of unfinished work" in str(calls[-1])
    assert "task" in _user_texts(calls[-1])
    assert result.state.agent_context_state.get(CONTEXT_RECOVERY_STATE_ID) is None


def _user_texts(messages: list[ModelMessage]) -> list[str]:
    return [
        part.content
        for message in messages
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, UserPromptPart) and isinstance(part.content, str)
    ]


@pytest.mark.anyio
@pytest.mark.parametrize(("proactive", "summary_overflows"), [(False, True)])
async def test_primary_progress_allows_compaction_for_a_later_overflow(proactive, summary_overflows) -> None:
    from a13n_harness._context_recovery import CONTEXT_RECOVERY_STATE_ID
    from pydantic_ai.capabilities import Capability
    from pydantic_ai.models.function import DeltaToolCall

    calls = 0
    executions = 0

    async def work() -> str:
        nonlocal executions
        executions += 1
        return "completed work"

    async def stream(messages, info):
        nonlocal calls
        calls += 1
        if calls in (1, 4) or (calls == 5 and summary_overflows):
            raise ModelContextWindowExceededError("test", "too large")
        if calls in (2, 5):
            yield "Semantic summary of unfinished work"
        elif calls == 3:
            yield {0: DeltaToolCall(name="work", json_args="{}", tool_call_id="work-once")}
        else:
            yield "done"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        capabilities=[Capability(id="work", tools=[work]), *([CompactionCapability()] if proactive else [])],
        context_recovery=ContextRecoveryPolicy(preserve_history=False),
    )
    result = await executable.run("task")
    assert result.output_or_raise() == "done"
    assert calls == 6
    assert executions == 1
    marker = result.state.agent_context_state.get(CONTEXT_RECOVERY_STATE_ID)
    assert (marker is not None) is summary_overflows
    if marker is not None:
        assert marker.data["outcome"] == "resumed"


@pytest.mark.anyio
@pytest.mark.parametrize("ending", ["resumed"])
async def test_reconstruction_records_terminal_outcome_after_transient_retries(ending) -> None:
    from a13n_harness import HarnessEvent, HarnessExtensionEvent, ModelRecoveryPolicy
    from a13n_harness._context_recovery import CONTEXT_RECOVERY_STATE_ID
    from pydantic_ai.exceptions import ModelHTTPError
    from pydantic_ai.usage import UsageLimits

    calls = 0

    async def stream(messages, info):
        nonlocal calls
        calls += 1
        if calls <= 2 or ending == "overflow":
            raise ModelContextWindowExceededError("test", "too large")
        if ending == "value-error":
            raise ValueError("terminal failure")
        if ending == "http-error":
            raise ModelHTTPError(400, "test", "terminal failure")
        if ending in {"retry-exhausted", "usage-limit"} or (ending == "resumed" and calls == 3):
            raise ModelHTTPError(503, "test", "temporary failure")
        yield "done"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        context_recovery=ContextRecoveryPolicy(preserve_history=False),
        model_recovery=ModelRecoveryPolicy(
            enabled=True, max_attempts=2, backoff_initial_seconds=0, backoff_max_seconds=0
        ),
    )
    bindings = RunBindings.embedded(context_recovery_scope_id="host-run")
    async with executable.stream(
        "task", bindings=bindings, usage_limits=UsageLimits(request_limit=3 if ending == "usage-limit" else 10)
    ) as run:
        events = [event async for event in run]
        result = run.result
    assert result is not None
    expected = "resumed" if ending == "resumed" else "overflow" if ending == "overflow" else "failed"
    assert result.status == ("completed" if ending == "resumed" else "failed")
    marker = result.state.agent_context_state.get(CONTEXT_RECOVERY_STATE_ID)
    assert marker is not None
    assert marker.data["pending"] is False
    assert marker.data["outcome"] == expected
    outcomes = [
        event.event.payload["outcome"]
        for event in events
        if isinstance(event, HarnessEvent)
        and isinstance(event.event, HarnessExtensionEvent)
        and event.event.kind == "recovery"
        and isinstance(event.event.payload, dict)
        and "outcome" in event.event.payload
    ]
    assert outcomes == ["prepared", expected]
    assert calls == (4 if ending in {"retry-exhausted", "resumed"} else 3)

    # A terminal failure must not refund the logical Host Run's reconstruction allowance.
    calls = 0
    second = await executable.run("continue", previous_state=result.state, bindings=bindings)
    assert second.failure is not None and second.failure.code == "context_recovery_exhausted"
    # Only a reconstruction that resumed leaves normal compaction available to a later Run in its scope.
    assert calls == (2 if ending == "resumed" else 1)
