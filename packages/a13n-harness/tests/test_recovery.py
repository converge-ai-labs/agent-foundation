from __future__ import annotations

from collections.abc import AsyncIterator
from copy import deepcopy

import httpx2
import pytest
from a13n_harness import (
    HarnessBuilder,
    HarnessState,
    ModelRecoveryPolicy,
    RunBindings,
)
from a13n_harness.recovery import (
    INTERRUPTED_TOOL_RESULT,
    InterruptedResponseTracker,
    normalize_interrupted_history,
)
from a13n_harness.tools import RECOVERY_RETRY_SAFE_METADATA_KEY
from pydantic_ai.agent.spec import AgentSpec
from pydantic_ai.capabilities import Capability, SetToolMetadata
from pydantic_ai.exceptions import CallDeferred, ModelConnectionError
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    NativeToolCallPart,
    NativeToolReturnPart,
    PartEndEvent,
    PartStartEvent,
    TextPart,
    ThinkingPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models.function import AgentInfo, DeltaThinkingPart, DeltaToolCall, FunctionModel
from pydantic_ai.tools import Tool
from pydantic_ai.usage import UsageLimits

pytestmark = pytest.mark.anyio


def _recovery_policy(*, max_attempts: int = 2) -> ModelRecoveryPolicy:
    return ModelRecoveryPolicy(
        enabled=True,
        max_attempts=max_attempts,
        backoff_initial_seconds=0,
        backoff_max_seconds=0,
    )


@pytest.mark.parametrize(
    "error",
    [
        ModelConnectionError("test", "opaque provider failure", phase="read", in_stream=True),
    ],
)
async def test_stream_failure_resumes_with_partial_history_and_shared_usage(error: Exception) -> None:
    calls: list[list[ModelMessage]] = []

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        del info
        calls.append(deepcopy(messages))
        if len(calls) == 1:
            yield "partial answer"
            raise error
        yield "resumed answer"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        model_recovery=_recovery_policy(),
    )

    result = await executable.run("start", bindings=RunBindings.embedded())

    assert result.output_or_raise() == "resumed answer"
    assert result.usage.requests == 2
    assert len(calls) == 2
    interrupted = next(message for message in calls[1] if isinstance(message, ModelResponse))
    assert interrupted.state == "interrupted"
    assert interrupted.parts == [TextPart(content="partial answer")]
    assert any(
        isinstance(message, ModelRequest)
        and any(getattr(part, "content", None) == _recovery_policy().continuation_prompt for part in message.parts)
        for message in calls[1]
    )
    response_run_ids = {
        message.run_id
        for message in result.all_messages()
        if isinstance(message, ModelResponse) and message.run_id is not None
    }
    assert len(response_run_ids) == 2


async def test_interrupted_partial_thinking_is_not_replayed() -> None:
    calls: list[list[ModelMessage]] = []

    async def stream(
        messages: list[ModelMessage],
        info: AgentInfo,
    ) -> AsyncIterator[dict[int, DeltaThinkingPart] | str]:
        del info
        calls.append(deepcopy(messages))
        if len(calls) == 1:
            yield {0: DeltaThinkingPart(content="unfinished private reasoning")}
            raise httpx2.ReadError("stream disconnected")
        yield "resumed answer"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        model_recovery=_recovery_policy(),
    )

    result = await executable.run("start", bindings=RunBindings.embedded())

    assert result.output_or_raise() == "resumed answer"
    assert len(calls) == 2
    assert not any(
        isinstance(part, ThinkingPart)
        for message in calls[1]
        if isinstance(message, ModelResponse)
        for part in message.parts
    )
    assert not any(
        isinstance(part, ThinkingPart)
        for message in result.all_messages()
        if isinstance(message, ModelResponse)
        for part in message.parts
    )


async def test_recovery_does_not_replay_an_unmatched_native_tool_call() -> None:
    calls: list[list[ModelMessage]] = []

    async def stream(
        messages: list[ModelMessage],
        info: AgentInfo,
    ) -> AsyncIterator[dict[int, NativeToolCallPart] | str]:
        del info
        calls.append(deepcopy(messages))
        if len(calls) == 1:
            yield {
                0: NativeToolCallPart(
                    tool_name="web_search",
                    args={"query": "unsafe continuation"},
                    tool_call_id="native-unmatched",
                )
            }
            raise httpx2.ReadError("stream disconnected")
        yield "resumed answer"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        model_recovery=_recovery_policy(),
    )

    result = await executable.run("start", bindings=RunBindings.embedded())

    assert result.output_or_raise() == "resumed answer"
    assert len(calls) == 2
    assert not any(
        isinstance(part, NativeToolCallPart)
        for message in calls[1]
        if isinstance(message, ModelResponse)
        for part in message.parts
    )


@pytest.mark.parametrize(
    ("initial", "maximum", "ceilings"),
    [(1, 30, [1, 2, 4, 8]), (2, 5, [2, 4, 5, 5]), (10, 3, [3, 3, 3, 3])],
)
def test_recovery_backoff_is_equal_jitter_and_capped(
    monkeypatch: pytest.MonkeyPatch,
    initial: float,
    maximum: float,
    ceilings: list[float],
) -> None:
    bounds: list[tuple[float, float]] = []

    def sample(minimum: float, maximum: float) -> float:
        bounds.append((minimum, maximum))
        return (minimum + maximum) / 2

    monkeypatch.setattr("a13n_harness.recovery.random.uniform", sample)
    policy = ModelRecoveryPolicy(
        enabled=True,
        backoff_initial_seconds=initial,
        backoff_max_seconds=maximum,
    )

    # The sampled value, not a bound, is the delay.
    assert [policy.delay(index) for index in (1, 2, 3, 4)] == [ceiling * 3 / 4 for ceiling in ceilings]
    assert bounds == [(ceiling / 2, ceiling) for ceiling in ceilings]


async def test_usage_limit_never_enters_model_recovery() -> None:
    calls = 0

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        nonlocal calls
        del messages, info
        calls += 1
        yield "unreachable"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        model_recovery=_recovery_policy(max_attempts=5),
    )

    result = await executable.run(
        "start",
        bindings=RunBindings.embedded(),
        usage_limits=UsageLimits(request_limit=0),
    )

    assert calls == 0
    assert result.status == "failed"
    assert result.failure is not None
    assert result.failure.code == "usage_limit_exceeded"


async def test_deferred_tool_request_stays_suspended_and_is_not_closed_or_retried() -> None:
    model_calls = 0

    def deferred_tool() -> str:
        raise CallDeferred()

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[dict[int, DeltaToolCall]]:
        nonlocal model_calls
        del messages, info
        model_calls += 1
        yield {
            0: DeltaToolCall(
                name="deferred_tool",
                json_args="{}",
                tool_call_id="deferred-1",
            )
        }

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        capabilities=(Capability(tools=[deferred_tool], id="test-tools"),),
        model_recovery=_recovery_policy(max_attempts=5),
    )

    result = await executable.run("start", bindings=RunBindings.embedded())

    assert result.status == "suspended"
    assert result.suspend_reason == "deferred"
    assert result.deferred is not None
    assert model_calls == 1
    assert not any(
        isinstance(part, ToolReturnPart)
        for message in result.all_messages()
        if isinstance(message, ModelRequest)
        for part in message.parts
    )


# "never" closes the call while normalizing history; the other modes close it at dispatch
# because shell_exec is not declared, so "always" repeats "declared".
@pytest.mark.parametrize("tool_recovery", ["declared"])
async def test_saved_interrupted_tool_history_is_repaired_before_rerun(tool_recovery: str) -> None:
    calls: list[list[ModelMessage]] = []
    history = (
        ModelResponse(
            parts=[
                ToolCallPart(
                    tool_name="shell_exec",
                    args={"command": "deploy"},
                    tool_call_id="call-1",
                )
            ],
            state="interrupted",
        ),
    )

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        del info
        calls.append(deepcopy(messages))
        yield "continued safely"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
    )

    result = await executable.run(
        "continue",
        bindings=RunBindings.embedded(),
        previous_state=HarnessState.new(message_history=history),
        tool_recovery=tool_recovery,
    )

    assert result.output_or_raise() == "continued safely"
    tool_result = next(
        part
        for message in calls[0]
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, ToolReturnPart) and part.tool_call_id == "call-1"
    )
    assert tool_result.outcome == "failed"
    assert tool_result.content == INTERRUPTED_TOOL_RESULT


def test_interrupted_tool_call_is_closed_with_an_honest_unknown_effect_result() -> None:
    history = (
        ModelResponse(
            parts=[
                ToolCallPart(
                    tool_name="shell_exec",
                    args={"command": "deploy"},
                    tool_call_id="call-1",
                )
            ],
            state="interrupted",
        ),
    )

    normalized, closed = normalize_interrupted_history(history)
    normalized_again, closed_again = normalize_interrupted_history(normalized)

    assert closed == 1
    assert closed_again == 0
    assert normalized_again == normalized
    result = normalized[-1]
    assert isinstance(result, ModelRequest)
    tool_result = result.parts[0]
    assert isinstance(tool_result, ToolReturnPart)
    assert tool_result.outcome == "failed"
    assert tool_result.content == INTERRUPTED_TOOL_RESULT
    assert "may have partially or fully completed" in str(tool_result.content)
    assert "Check the current state" in str(tool_result.content)


@pytest.mark.parametrize("tool_recovery", ["always"])
async def test_unmarked_restored_tool_calls_require_execution_opt_in(tool_recovery: str | None) -> None:
    executions: list[int] = []
    model_history: list[list[ModelMessage]] = []

    def change(value: int) -> int:
        executions.append(value)
        return value

    async def model_stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        del info
        model_history.append(deepcopy(messages))
        yield "continued"

    executable = HarnessBuilder(instrumentation=None).build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=model_stream),
        capabilities=[Capability(id="test-tools", tools=[change])],
    )
    state = HarnessState.new(
        message_history=(
            ModelRequest(parts=[UserPromptPart(content="Change both values")]),
            ModelResponse(
                parts=[
                    ToolCallPart(tool_name="change", args={"value": value}, tool_call_id=f"call-{value}")
                    for value in (1, 2)
                ]
            ),
        ),
    )
    payload = state.model_dump_json()
    restored = HarnessState.model_validate_json(payload)
    options = {} if tool_recovery is None else {"tool_recovery": tool_recovery}
    result = await executable.run(previous_state=restored, **options)

    assert result.output_or_raise() == "continued"
    assert len(model_history) == 1
    returns = {
        part.tool_call_id: part
        for message in model_history[0]
        for part in message.parts
        if isinstance(part, ToolReturnPart)
    }
    assert set(returns) == {"call-1", "call-2"}
    if tool_recovery == "always":
        assert sorted(executions) == [1, 2]
        assert [returns[f"call-{value}"].content for value in (1, 2)] == [1, 2]
    else:
        assert executions == []
        assert all(part.outcome == "failed" and part.content == INTERRUPTED_TOOL_RESULT for part in returns.values())
    assert restored.model_dump_json() == payload


@pytest.mark.parametrize("mode", ["never", "declared"])
async def test_declared_recovery_selects_marked_calls_and_allows_fresh_calls(mode) -> None:
    executions: list[str] = []
    histories: list[list[ModelMessage]] = []

    def lookup() -> str:
        executions.append("lookup")
        return "current value"

    def send() -> str:
        executions.append("send")
        return "sent"

    async def model_stream(messages, info) -> AsyncIterator[str | dict[int, DeltaToolCall]]:
        histories.append(deepcopy(messages))
        if len(histories) == 1:
            yield {0: DeltaToolCall(name="send", json_args="{}", tool_call_id="fresh-write")}
        else:
            yield "done"

    executable = HarnessBuilder(instrumentation=None).build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=model_stream),
        capabilities=[
            Capability(id="test.lookup", tools=[lookup]),
            Capability(id="test.send", tools=[send]),
            SetToolMetadata(
                tools=lambda ctx, tool: tool.capability_id == "test.lookup",
                **{RECOVERY_RETRY_SAFE_METADATA_KEY: True},
            ),
        ],
    )
    state = HarnessState.new(
        message_history=(
            ModelResponse(
                parts=[
                    ToolCallPart(tool_name="lookup", args={}, tool_call_id="old-read"),
                    ToolCallPart(tool_name="send", args={}, tool_call_id="old-write"),
                ]
            ),
        )
    )
    payload = state.model_dump_json()
    restored = HarnessState.model_validate_json(payload)
    result = await executable.run(previous_state=restored, tool_recovery=mode)
    assert result.output_or_raise() == "done"
    if mode == "never":
        assert executions == ["send"]
    elif mode == "always":
        assert sorted(executions) == ["lookup", "send", "send"]
    else:
        assert executions == ["lookup", "send"]
    returns = {p.tool_call_id: p for m in histories[0] for p in m.parts if isinstance(p, ToolReturnPart)}
    assert returns["old-read"].content == (INTERRUPTED_TOOL_RESULT if mode == "never" else "current value")
    assert returns["old-write"].content == ("sent" if mode == "always" else INTERRUPTED_TOOL_RESULT)
    if mode != "always":
        assert returns["old-write"].outcome == "failed"
    assert restored.model_dump_json() == payload


@pytest.mark.parametrize("marker", ["true", True])
async def test_declared_recovery_does_not_treat_retry_safety_as_approval(marker: object) -> None:
    executions: list[str] = []
    histories: list[list[ModelMessage]] = []

    def guarded() -> str:
        executions.append("executed")
        return "done"

    async def model_stream(messages, info) -> AsyncIterator[str]:
        histories.append(deepcopy(messages))
        yield "continued"

    executable = HarnessBuilder(instrumentation=None).build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=model_stream),
        capabilities=[
            Capability(
                id="test.guarded",
                tools=[
                    Tool(
                        guarded,
                        requires_approval=True,
                        metadata={RECOVERY_RETRY_SAFE_METADATA_KEY: marker},
                    )
                ],
            )
        ],
    )
    state = HarnessState.new(
        message_history=(
            ModelResponse(
                parts=[
                    ToolCallPart(tool_name="guarded", args={}, tool_call_id="old-call"),
                ]
            ),
        )
    )
    result = await executable.run(previous_state=state, tool_recovery="declared")
    assert executions == []
    if marker is True:
        assert result.status == "suspended"
        assert result.deferred is not None
        assert [call.target_call.tool_call_id for call in result.deferred.approvals] == ["old-call"]
        assert histories == []
    else:
        assert result.output_or_raise() == "continued"
        returns = [p for m in histories[0] for p in m.parts if isinstance(p, ToolReturnPart)]
        assert returns[0].content == INTERRUPTED_TOOL_RESULT


# Both stops normalize through the same response tracker, so each tool kind needs only one stop.


@pytest.mark.parametrize(("observed", "close_tool_calls"), [(False, False), (True, True)])
def test_native_filter_preserves_finalized_parts_and_closes_only_complete_ordinary_calls(
    observed: bool, close_tool_calls: bool
) -> None:
    response = ModelResponse(
        parts=[
            ThinkingPart(content="finished reasoning", signature="signed"),
            NativeToolCallPart(tool_name="web_search", args={}, tool_call_id="native-complete"),
            NativeToolReturnPart(tool_name="web_search", content="found", tool_call_id="native-complete"),
            ToolCallPart(tool_name="inspect", args={"path": "first"}, tool_call_id="ordinary-complete"),
            TextPart(content="Inspection completed. Next step pending."),
            NativeToolCallPart(tool_name="web_search", args={}, tool_call_id="native-unmatched"),
        ],
        state="interrupted",
        model_name="test-model",
        provider_name="test-provider",
        provider_response_id="response-1",
        metadata={"original": True},
    )
    tracker = None
    if observed:
        tracker = InterruptedResponseTracker()
        for index, part in enumerate(response.parts):
            tracker.observe(PartEndEvent(index=index, part=part), response_history_count=0)
        # Unfinished tool arguments must not erase finalized parts or receive a synthetic result.
        tracker.observe(
            PartStartEvent(
                index=len(response.parts),
                part=ToolCallPart(tool_name="inspect", args='{"path":', tool_call_id="unfinished"),
            ),
            response_history_count=0,
        )
    original = deepcopy(response)

    normalized, closed = normalize_interrupted_history(
        (response,), response_tracker=tracker, close_tool_calls=close_tool_calls
    )

    assert closed == int(close_tool_calls)
    retained = normalized[0]
    assert isinstance(retained, ModelResponse)
    expected = deepcopy(response)
    expected.parts = [response.parts[index] for index in (0, 3, 4)]
    assert retained == expected
    assert response == original
    if close_tool_calls:
        assert len(normalized) == 2
        assert len(normalized[1].parts) == 1
        result = normalized[1].parts[0]
        assert isinstance(result, ToolReturnPart)
        assert result.tool_name == "inspect"
        assert result.tool_call_id == "ordinary-complete"
        assert result.content == INTERRUPTED_TOOL_RESULT
        assert result.outcome == "failed"
    else:
        assert len(normalized) == 1
    assert normalize_interrupted_history(normalized, close_tool_calls=close_tool_calls) == (normalized, 0)
