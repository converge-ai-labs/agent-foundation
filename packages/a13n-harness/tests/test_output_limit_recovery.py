from __future__ import annotations

from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import asynccontextmanager
from copy import deepcopy

import pytest
from a13n_harness import (
    ContextRecoveryPolicy,
    HarnessBuilder,
    HarnessEvent,
    HarnessState,
    ModelRecoveryPolicy,
    RunBindings,
)
from a13n_harness.events import HarnessExtensionEvent
from a13n_harness.recovery import DEFAULT_RECOVERY_PROMPT
from pydantic import BaseModel
from pydantic_ai.agent.spec import AgentSpec
from pydantic_ai.capabilities import Capability
from pydantic_ai.exceptions import ModelContextWindowExceededError, OutputTokenLimitExceeded
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models import ModelRequestParameters, StreamedResponse
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel
from pydantic_ai.models.wrapper import WrapperModel
from pydantic_ai.output import ToolOutput
from pydantic_ai.settings import ModelSettings
from pydantic_ai.tools import RunContext

pytestmark = pytest.mark.anyio


class FinishReasonModel(WrapperModel):
    """Use real native part events with scripted provider finish reasons."""

    def __init__(self, model, reasons, *, raw_reason: str | None = None):
        super().__init__(model)
        self.reasons = iter(reasons)
        self.raw_reason = raw_reason

    @asynccontextmanager
    async def request_stream(
        self,
        messages: list[ModelMessage],
        model_settings: ModelSettings | None,
        model_request_parameters: ModelRequestParameters,
        run_context: RunContext[object] | None = None,
    ) -> AsyncGenerator[StreamedResponse]:
        reason = next(self.reasons)
        async with super().request_stream(messages, model_settings, model_request_parameters, run_context) as response:
            response.finish_reason = reason
            if self.raw_reason is not None:
                response.provider_details = {"finish_reason": self.raw_reason}
            yield response


def policy(**kwargs) -> ModelRecoveryPolicy:
    return ModelRecoveryPolicy(enabled=True, backoff_initial_seconds=0, backoff_max_seconds=0, **kwargs)


@pytest.mark.parametrize("streaming", [True])
async def test_length_continues_inside_one_run_without_concatenating_output(streaming: bool) -> None:
    histories = []

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        del info
        histories.append(deepcopy(messages))
        yield "partial" if len(histories) == 1 else "continuation"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FinishReasonModel(FunctionModel(stream_function=stream), ["length", "stop"]),
        model_recovery=policy(max_attempts=2),
    )
    events = []
    if streaming:
        async with executable.stream("start", bindings=RunBindings.embedded()) as run:
            async for event in run:
                events.append(event)
            result = run.result
        assert result is not None
    else:
        result = await executable.run("start", bindings=RunBindings.embedded())
    assert result.output_or_raise() == "continuation"
    assert result.usage.requests == 2
    assert [
        p.content for m in histories[1] if isinstance(m, ModelRequest) for p in m.parts if isinstance(p, UserPromptPart)
    ][-1] == DEFAULT_RECOVERY_PROMPT
    partial = next(m for m in histories[1] if isinstance(m, ModelResponse))
    assert partial.state == "interrupted" and partial.parts == [TextPart("partial")]
    assert len({m.run_id for m in result.all_messages() if isinstance(m, ModelResponse)}) == 2
    assert result.state is not None
    restored = HarnessState.model_validate_json(result.state.model_dump_json())
    assert restored.message_history == result.all_messages()
    if streaming:
        notices = [
            e.event.payload
            for e in events
            if isinstance(e, HarnessEvent) and isinstance(e.event, HarnessExtensionEvent) and e.event.kind == "recovery"
        ]
        assert notices == [
            {
                "type": "model_retry_scheduled",
                "attempt": 2,
                "max_attempts": 2,
                "delay_seconds": 0.0,
                "reason": "output_token_limit",
            }
        ]


@pytest.mark.parametrize(
    ("raw_reason", "enabled", "exhausted", "args"),
    [
        ("model_context_window_exceeded", True, False, '{"unfinished":'),
    ],
)
async def test_explicit_context_finish_reason_uses_context_recovery_without_dispatch(
    raw_reason, enabled, exhausted, args
) -> None:
    from a13n_harness._context_recovery import CONTEXT_RECOVERY_STATE_ID
    from a13n_harness.capabilities.context import _COMPACTION_PROMPT

    histories = []
    invoked = []
    notices = []

    def action() -> str:
        invoked.append(True)
        return "executed"

    async def stream(messages, info):
        if any(isinstance(p, UserPromptPart) and p.content == _COMPACTION_PROMPT for m in messages for p in m.parts):
            raise ModelContextWindowExceededError("test", "summary overflow")
        histories.append(deepcopy(messages))
        if len(histories) == 1 or exhausted:
            yield "rejected partial"
            yield {0: DeltaToolCall(name="action", json_args=args, tool_call_id="context-cut")}
        else:
            yield "resumed"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        capabilities=(Capability(tools=[action]),),
        model=FinishReasonModel(
            FunctionModel(stream_function=stream),
            ["length", "stop", "length" if exhausted else "stop"],
            raw_reason=raw_reason,
        ),
        model_recovery=policy(max_attempts=5),
        context_recovery=ContextRecoveryPolicy(enabled=enabled, preserve_history=False),
    )
    async with executable.stream("finish task", bindings=RunBindings.embedded()) as run:
        async for event in run:
            if isinstance(event, HarnessEvent) and isinstance(event.event, HarnessExtensionEvent):
                if event.event.kind == "recovery":
                    notices.append(event.event.payload)
        result = run.result
    assert result is not None and result.state is not None
    assert invoked == []
    assert not any(notice.get("type") == "model_retry_scheduled" for notice in notices)
    assert not any(isinstance(p, ToolCallPart | ToolReturnPart) for m in result.all_messages() for p in m.parts)
    if not enabled:
        assert result.status == "failed" and result.usage.requests == 1
        assert len(histories) == 1
    else:
        assert len(histories) == 2 and result.usage.requests == 3
        assert "Latest task-start input" in str(histories[-1])
        assert "rejected partial" not in str(histories[-1])
        marker = result.state.agent_context_state.get(CONTEXT_RECOVERY_STATE_ID)
        assert marker is not None
        assert marker.data["outcome"] == ("overflow" if exhausted else "resumed")
        if exhausted:
            assert result.failure is not None and result.failure.code == "context_recovery_exhausted"
        else:
            assert result.output_or_raise() == "resumed"


@pytest.mark.parametrize(
    ("recovery", "args"),
    [
        (policy(retry_output_limit=False), '{"unfinished":'),
    ],
)
async def test_disabled_or_exhausted_length_drops_undispatched_calls(recovery, args: str) -> None:
    invoked = []

    def action() -> str:
        invoked.append(True)
        return "executed"

    async def stream(messages, info):
        yield "partial"
        yield {0: DeltaToolCall(name="action", json_args=args, tool_call_id="cut-call")}

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        capabilities=(Capability(tools=[action]),),
        model=FinishReasonModel(FunctionModel(stream_function=stream), ["length"]),
        model_recovery=recovery,
    )
    result = await executable.run("start", bindings=RunBindings.embedded())
    assert result.status == "failed" and invoked == []
    assert not any(isinstance(p, ToolCallPart | ToolReturnPart) for m in result.all_messages() for p in m.parts)
    assert result.state is not None
    assert result.state.message_history == result.all_messages()


@pytest.mark.parametrize(("native_error", "complete_args"), [(True, True)])
async def test_tool_output_limit_guides_smaller_calls_without_replaying_arguments(
    native_error: bool, complete_args: bool
) -> None:
    histories = []
    written = []
    large_args = '{"content":"discarded-large-argument' + ('"}' if complete_args else "")

    def write_chunk(content: str) -> str:
        written.append(content)
        return "written"

    async def stream(messages, info):
        histories.append(deepcopy(messages))
        if len(histories) == 1:
            yield {0: DeltaToolCall(name="write_chunk", json_args=large_args, tool_call_id="large")}
            if native_error:
                raise OutputTokenLimitExceeded("native truncation")
        elif len(histories) == 2:
            yield {0: DeltaToolCall(name="write_chunk", json_args='{"content":"small"}', tool_call_id="small")}
        else:
            yield "done"

    model = FunctionModel(stream_function=stream)
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        capabilities=(Capability(tools=[write_chunk]),),
        model=model if native_error else FinishReasonModel(model, ["length", "tool_call", "stop"]),
        model_recovery=policy(max_attempts=2),
    )
    result = await executable.run("start", bindings=RunBindings.embedded())
    assert result.output_or_raise() == "done" and written == ["small"]
    prompt = [
        p.content for m in histories[1] if isinstance(m, ModelRequest) for p in m.parts if isinstance(p, UserPromptPart)
    ][-1]
    assert isinstance(prompt, str)
    assert prompt.startswith(DEFAULT_RECOVERY_PROMPT)
    assert "tool calls were not executed (tools: write_chunk)" in prompt
    assert "Use smaller arguments per call" in prompt
    assert "where the available tools support them" in prompt
    assert "discarded-large-argument" not in repr(histories[1])
    assert not any(isinstance(p, ToolCallPart | ToolReturnPart) for m in histories[1] for p in m.parts)
    assert result.state is not None
    assert "discarded-large-argument" not in result.state.model_dump_json()


@pytest.mark.parametrize(("native_error", "ordinary_call"), [(True, False)])
async def test_structured_output_regenerates_a_complete_value(native_error: bool, ordinary_call: bool) -> None:
    class Answer(BaseModel):
        value: str

    histories = []
    written = []

    def write_chunk(content: str) -> str:
        written.append(content)
        return "written"

    async def stream(messages, info):
        histories.append(deepcopy(messages))
        calls = len(histories)
        if calls == 1 and ordinary_call:
            yield {0: DeltaToolCall(name="write_chunk", json_args='{"content":"discarded"}', tool_call_id="cut")}
        yield {
            1: DeltaToolCall(
                name=info.output_tools[0].name,
                json_args='{"value":' if calls == 1 else '{"value":"whole value"}',
                tool_call_id=f"output-{calls}",
            )
        }
        if calls == 1 and native_error:
            raise OutputTokenLimitExceeded("native truncation")

    model = FunctionModel(stream_function=stream)
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=ToolOutput(Answer, name="answer_payload"),
        capabilities=(Capability(tools=[write_chunk]),),
        model=model if native_error else FinishReasonModel(model, ["length", "stop"]),
        model_recovery=policy(max_attempts=2),
    )
    result = await executable.run("start", bindings=RunBindings.embedded())
    assert result.output_or_raise() == Answer(value="whole value") and len(histories) == 2
    assert written == []
    prompt = [
        part.content
        for message in histories[1]
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, UserPromptPart)
    ][-1]
    if ordinary_call:
        assert isinstance(prompt, str) and "tool calls were not executed (tools: write_chunk)" in prompt
        assert "answer_payload" not in prompt
    else:
        assert prompt == DEFAULT_RECOVERY_PROMPT


@pytest.mark.parametrize("during_stream", [True])
async def test_native_output_limit_exception_uses_the_same_primary_budget(during_stream: bool) -> None:
    calls = 0

    async def stream(messages, info):
        nonlocal calls
        calls += 1
        if during_stream:
            yield "partial"
        if calls == 1:
            raise OutputTokenLimitExceeded("native truncation")
        if not during_stream:
            yield "partial"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        model_recovery=policy(max_attempts=2),
    )
    result = await executable.run("start", bindings=RunBindings.embedded())
    assert result.output_or_raise() == "partial" and calls == 2
