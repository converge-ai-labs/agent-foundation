from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Sequence
from copy import deepcopy
from dataclasses import replace
from typing import Any

import httpx2
import pytest
from a13n_harness import (
    AgentContext,
    ContextRecoveryPolicy,
    DeferredToolResume,
    HarnessBuilder,
    HarnessEvent,
    HarnessModelCharacteristics,
    HarnessState,
    InputTextEvent,
    RunBindings,
)
from a13n_harness import AgentSpec as HarnessAgentSpec
from a13n_harness._context_recovery import (
    CONTEXT_RECOVERY_STATE_ID,
    DEFAULT_RECOVERY_CHARS,
    WARNING,
    mark_input,
    reconstruct,
)
from a13n_harness.capabilities.context import _COMPACTION_PROMPT, CompactionCapability, CompactionPolicy
from a13n_harness.capabilities.context_recovery import ContextRecoveryCapability
from a13n_harness.content import (
    CONTENT_METADATA_KEY,
    ContentItem,
    content_items,
    input_request,
    merge_request_history,
    replace_request_parts,
)
from a13n_harness.environment import EnvironmentFileRef
from a13n_harness.model_context import ModelContextBlock, ModelContextPlacement, user_prompt_content
from pydantic_ai import Tool
from pydantic_ai.agent.spec import AgentSpec
from pydantic_ai.capabilities import AbstractCapability, Capability, CapabilityOrdering
from pydantic_ai.capabilities.model_fallback import ModelFallback
from pydantic_ai.exceptions import ModelContextWindowExceededError, ModelHTTPError
from pydantic_ai.messages import (
    CompactionPart,
    ImageUrl,
    ModelMessage,
    ModelRequest,
    ModelResponse,
    SystemPromptPart,
    TextContent,
    TextPart,
    ThinkingPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models import ModelRequestContext
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel
from pydantic_ai.models.openai import OpenAIResponsesModel, OpenAIResponsesModelSettings
from pydantic_ai.providers.openai import OpenAIProvider
from pydantic_ai.tools import RunContext
from pydantic_ai.usage import RequestUsage

_ITEM_LIMIT_BODY = {"code": 5005, "param": "input", "message": "input: Maximum of 1000 items allowed in input"}
_STALE_RUNTIME = "<runtime-context>stale</runtime-context>"
_STALE_HANDOFF = '<context-reminder source="a13n.handoff">stale</context-reminder>'
_CURRENT_RUNTIME = "<runtime-context>current</runtime-context>"
_CURRENT_HANDOFF = '<context-reminder source="a13n.handoff">current</context-reminder>'
_LITERAL_USER_TEXT = "User text mentioning <runtime-context> literally."


def _overlay(source: str, text: str, key: str | None = None) -> ContentItem:
    return ModelContextBlock(source, ModelContextPlacement.REQUEST_EPILOGUE, text, key=key).content_item()


def _overlay_history() -> list[ModelMessage]:
    runtime = "a13n.runtime-context"
    handoff = "a13n.handoff"
    provenance = mark_input([_overlay(runtime, "marked user input")], kind="task", run_id="run-old")
    wrong_digest = _overlay(runtime, "original marker text")
    wrong_digest = ContentItem("wrong digest", wrong_digest.metadata)
    native_only = _overlay(runtime, "native metadata only")
    return [
        replace_request_parts(
            ModelRequest(parts=[]),
            [
                (UserPromptPart(_LITERAL_USER_TEXT), None),
                (UserPromptPart(_STALE_RUNTIME), [_overlay(runtime, _STALE_RUNTIME)]),
                (UserPromptPart(_STALE_HANDOFF), [_overlay(handoff, _STALE_HANDOFF)]),
                (
                    UserPromptPart(["old mixed overlay", "user text in a mixed part"]),
                    [_overlay(runtime, "old mixed overlay"), ContentItem("user text in a mixed part")],
                ),
                (UserPromptPart("independent key"), [_overlay(runtime, "independent key", key="other")]),
                (UserPromptPart("marked user input"), provenance),
                (UserPromptPart("wrong digest"), [wrong_digest]),
                (
                    UserPromptPart([TextContent("native metadata only", metadata=native_only.metadata.model_dump())]),
                    None,
                ),
                (UserPromptPart("notes snapshot"), [_overlay("a13n.notes", "notes snapshot")]),
            ],
        ),
        ModelResponse(
            parts=[
                ThinkingPart("kept reasoning", id="rs_test", provider_name="openai"),
                ToolCallPart("lookup", {"question": "status"}, tool_call_id="call-test"),
            ],
            provider_name="openai",
            provider_url="https://api.openai.com/v1/",
        ),
        replace_request_parts(
            ModelRequest(parts=[]),
            [
                (ToolReturnPart("lookup", "unchanged result", tool_call_id="call-test"), None),
                (UserPromptPart(_CURRENT_RUNTIME), [_overlay(runtime, _CURRENT_RUNTIME)]),
                (UserPromptPart(_CURRENT_HANDOFF), [_overlay(handoff, _CURRENT_HANDOFF)]),
                (UserPromptPart("current notes snapshot"), [_overlay("a13n.notes", "current notes snapshot")]),
            ],
        ),
        ModelResponse(parts=[TextPart("ready")]),
    ]


def _completed_responses_stream() -> httpx2.Response:
    message = {
        "id": "msg_test",
        "type": "message",
        "role": "assistant",
        "status": "completed",
        "content": [{"type": "output_text", "text": "done", "annotations": []}],
    }
    response = {
        "id": "resp_test",
        "object": "response",
        "created_at": 1,
        "model": "gpt-5.5",
        "status": "completed",
        "output": [message],
        "usage": {"input_tokens": 20, "output_tokens": 1, "total_tokens": 21},
    }
    events = [
        {"type": "response.created", "response": {**response, "status": "in_progress", "output": [], "usage": None}},
        {
            "type": "response.output_item.added",
            "output_index": 0,
            "item": {**message, "status": "in_progress", "content": []},
        },
        {
            "type": "response.output_text.delta",
            "item_id": "msg_test",
            "output_index": 0,
            "content_index": 0,
            "delta": "done",
        },
        {"type": "response.completed", "response": response},
    ]
    content = "".join(f"data: {json.dumps({**event, 'sequence_number': i})}\n\n" for i, event in enumerate(events))
    return httpx2.Response(200, headers={"content-type": "text/event-stream"}, content=content)


def _history_text(messages: Sequence[ModelMessage]) -> list[str]:
    return [
        value.content if isinstance(value, TextContent) else value
        for message in messages
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, UserPromptPart)
        for value in user_prompt_content(part)
        if isinstance(value, str | TextContent)
    ]


class _ObserveItemLimitRetry(AbstractCapability[AgentContext]):
    id = "test.item-limit-observer"

    def __init__(self) -> None:
        self.history: list[tuple[ModelMessage, ...]] = []
        self.errors: list[Exception] = []

    async def before_model_request(
        self, ctx: RunContext[AgentContext], request_context: ModelRequestContext
    ) -> ModelRequestContext:
        self.history.append(tuple(ctx.messages))
        return request_context

    async def on_model_request_error(
        self, ctx: RunContext[AgentContext], *, request_context: ModelRequestContext, error: Exception
    ) -> ModelResponse:
        self.errors.append(error)
        raise error


@pytest.mark.anyio
@pytest.mark.parametrize("with_image", [False, True])
async def test_responses_item_limit_retries_with_pruned_canonical_history(with_image: bool) -> None:
    previous = HarnessState.new(message_history=_overlay_history())
    prior_history = previous.message_history
    wire_inputs: list[list[dict[str, Any]]] = []

    def handle(request: httpx2.Request) -> httpx2.Response:
        wire_inputs.append(json.loads(request.content)["input"])
        if len(wire_inputs) == 1:
            return httpx2.Response(400, json={"error": _ITEM_LIMIT_BODY})
        return _completed_responses_stream()

    observer = _ObserveItemLimitRetry()
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handle)) as client:
        model = OpenAIResponsesModel("gpt-5.5", provider=OpenAIProvider(api_key="test", http_client=client))
        executable = HarnessBuilder().build(AgentSpec(), output_type=str, model=model, capabilities=[observer])
        prompt = ["continue", ImageUrl("https://example.com/input.png")] if with_image else ["continue"]
        async with executable.stream(prompt, previous_state=previous) as stream:
            events = [event async for event in stream]
            result = stream.result

    assert result is not None
    assert result.output_or_raise() == "done"
    assert len(wire_inputs) == 2
    initial, retried = wire_inputs
    assert len(retried) == len(initial) - 2
    for text in (_STALE_RUNTIME, _STALE_HANDOFF, "old mixed overlay"):
        assert json.dumps(text) in json.dumps(initial)
        assert json.dumps(text) not in json.dumps(retried)
    retained = (
        _CURRENT_RUNTIME,
        _CURRENT_HANDOFF,
        _LITERAL_USER_TEXT,
        "user text in a mixed part",
        "independent key",
        "marked user input",
        "wrong digest",
        "native metadata only",
        "notes snapshot",
        "current notes snapshot",
        "continue",
    )
    for text in retained:
        assert json.dumps(text) in json.dumps(retried)
    assert ("https://example.com/input.png" in json.dumps(retried)) == with_image
    protected_types = {"reasoning", "function_call", "function_call_output"}
    protected = [item for item in initial if item.get("type") in protected_types]
    assert {item["type"] for item in protected} == protected_types
    assert [item for item in retried if item.get("type") in protected_types] == protected

    assert [
        item.event.content
        for item in events
        if isinstance(item, HarnessEvent) and isinstance(item.event, InputTextEvent) and item.event.source == "user"
    ] == ["continue"]
    assert len(observer.history) == 1
    assert result.state is not None
    for history in (observer.history[0], result.state.message_history):
        texts = _history_text(history)
        assert all(text in texts for text in retained)
        assert not {_STALE_RUNTIME, _STALE_HANDOFF, "old mixed overlay"}.intersection(texts)
        assert any(isinstance(part, ThinkingPart) for message in history for part in message.parts)
        original = history[0]
        assert isinstance(original, ModelRequest)
        native_index = next(
            i
            for i, part in enumerate(original.parts)
            if isinstance(part, UserPromptPart)
            and any(
                isinstance(value, TextContent) and value.content == "native metadata only"
                for value in user_prompt_content(part)
            )
        )
        assert str(native_index) not in (original.metadata or {})[CONTENT_METADATA_KEY]
    assert previous.message_history == prior_history
    assert _STALE_RUNTIME in _history_text(previous.message_history)


@pytest.mark.anyio
@pytest.mark.parametrize("boundary", ["conversation", "compaction"])
async def test_responses_item_limit_keeps_history_outside_the_native_input_window(boundary: str) -> None:
    history = _overlay_history()
    history[-1] = ModelResponse(
        parts=[TextPart("ready")]
        if boundary == "conversation"
        else [CompactionPart(encrypted_content="opaque", provider_name="openai")],
        provider_name="openai",
        provider_url="https://api.openai.com/v1/",
        provider_response_id="resp_previous",
        provider_details={"conversation_id": "conv_test"} if boundary == "conversation" else None,
    )
    wire_requests: list[dict[str, Any]] = []

    def reject(request: httpx2.Request) -> httpx2.Response:
        wire_requests.append(json.loads(request.content))
        return httpx2.Response(400, json={"error": _ITEM_LIMIT_BODY})

    observer = _ObserveItemLimitRetry()
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(reject)) as client:
        model = OpenAIResponsesModel(
            "gpt-5.5",
            provider=OpenAIProvider(api_key="test", http_client=client),
            settings=OpenAIResponsesModelSettings(openai_conversation_id="conv_test")
            if boundary == "conversation"
            else None,
        )
        executable = HarnessBuilder().build(AgentSpec(), output_type=str, model=model, capabilities=[observer])
        result = await executable.run("continue", previous_state=HarnessState.new(message_history=history))

    assert result.status == "failed"
    assert len(wire_requests) == 1
    if boundary == "conversation":
        assert wire_requests[0]["conversation"] == "conv_test"
    else:
        assert wire_requests[0]["input"][0]["type"] == "compaction"
    assert json.dumps(_STALE_RUNTIME) not in json.dumps(wire_requests[0]["input"])
    assert _STALE_RUNTIME in _history_text(observer.history[0])


class _DetachBeforeModelRequest(AbstractCapability[AgentContext]):
    id = "test.detached-baseline"

    def get_ordering(self) -> CapabilityOrdering:
        return CapabilityOrdering(position="innermost", wrapped_by=(ContextRecoveryCapability,))

    async def before_model_request(
        self, ctx: RunContext[AgentContext], request_context: ModelRequestContext
    ) -> ModelRequestContext:
        return replace(request_context, messages=deepcopy(list(request_context.messages)))


@pytest.mark.anyio
@pytest.mark.parametrize(
    "case", ["unique", "empty_request", "partial_part", "disabled", "detached_baseline", "repeated"]
)
async def test_item_limit_propagates_original_rejection_without_another_safe_retry(case: str) -> None:
    overlay = _overlay("a13n.runtime-context", _STALE_RUNTIME)
    if case == "empty_request":
        history: list[ModelMessage] = [input_request([overlay]), ModelResponse(parts=[TextPart("ready")])]
    elif case == "partial_part":
        history = [input_request([overlay, ContentItem("keep me")]), ModelResponse(parts=[TextPart("ready")])]
    elif case == "unique":
        history = [ModelRequest(parts=[UserPromptPart(_LITERAL_USER_TEXT)]), ModelResponse(parts=[TextPart("ready")])]
    else:
        history = _overlay_history()
    if case in {"unique", "empty_request", "partial_part"}:
        history.extend(
            [
                input_request([_overlay("a13n.runtime-context", _CURRENT_RUNTIME)]),
                ModelResponse(parts=[TextPart("ready again")]),
            ]
        )
    calls: list[list[str]] = []
    errors: list[ModelHTTPError] = []

    async def reject(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        calls.append(_history_text(messages))
        error = ModelHTTPError(400, "reasoning-model", _ITEM_LIMIT_BODY)
        errors.append(error)
        raise error
        yield "unreachable"

    observer = _ObserveItemLimitRetry()
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=reject),
        context_recovery=ContextRecoveryPolicy(enabled=case != "disabled"),
        capabilities=[observer, _DetachBeforeModelRequest()] if case == "detached_baseline" else [observer],
    )
    result = await executable.run("continue", previous_state=HarnessState.new(message_history=history))

    assert result.status == "failed"
    assert observer.errors == [errors[-1]]
    assert len(calls) == (2 if case == "repeated" else 1)
    if case == "repeated":
        assert _STALE_RUNTIME in calls[0] and _STALE_RUNTIME not in calls[1]
    if case in {"empty_request", "partial_part", "disabled", "detached_baseline"}:
        assert _STALE_RUNTIME in calls[0]
        assert _STALE_RUNTIME in _history_text(observer.history[0])


@pytest.mark.anyio
async def test_item_limit_stream_stays_lazy_when_no_whole_prompt_part_can_be_pruned() -> None:
    source = "a13n.runtime-context"
    history = [
        input_request([_overlay(source, _STALE_RUNTIME), ContentItem("keep me")]),
        ModelResponse(parts=[TextPart("ready")]),
        input_request([_overlay(source, _CURRENT_RUNTIME)]),
        ModelResponse(parts=[TextPart("ready again")]),
    ]
    started = asyncio.Event()
    release = asyncio.Event()

    async def respond(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        started.set()
        await release.wait()
        yield "done"

    executable = HarnessBuilder().build(AgentSpec(), output_type=str, model=FunctionModel(stream_function=respond))
    async with executable.stream(
        "continue", bindings=RunBindings.embedded(), previous_state=HarnessState.new(message_history=history)
    ) as stream:
        user_inputs: list[str] = []
        context_sources: set[str | None] = set()
        async with asyncio.timeout(2):
            async for event in stream:
                if not isinstance(event, HarnessEvent) or not isinstance(event.event, InputTextEvent):
                    continue
                if event.event.source == "user":
                    user_inputs.append(event.event.content)
                elif event.event.source == "context":
                    context_sources.add(event.event.metadata.source_id)
                if (
                    not release.is_set()
                    and user_inputs
                    and {"a13n.environment-mounts", "a13n.agent-context"} <= context_sources
                ):
                    assert not started.is_set()
                    release.set()
        assert user_inputs == ["continue"]
        assert release.is_set()
        assert stream.result is not None and stream.result.output == "done"


@pytest.mark.anyio
async def test_item_limit_keeps_the_exact_deferred_resume_boundary() -> None:
    calls: list[list[str]] = []
    tool_calls: list[int] = []
    rejection = ModelHTTPError(400, "test", _ITEM_LIMIT_BODY)

    def approve(value: int) -> int:
        tool_calls.append(value)
        return value

    async def respond(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str | dict[int, DeltaToolCall]]:
        calls.append(_history_text(messages))
        if len(calls) == 1:
            yield {0: DeltaToolCall(name="approve", json_args='{"value": 1}', tool_call_id="call-approve")}
        else:
            raise rejection

    observer = _ObserveItemLimitRetry()
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=respond),
        capabilities=[Capability(id="approval", tools=[Tool(approve, requires_approval=True)]), observer],
    )
    suspended = await executable.run(
        "approval needed", previous_state=HarnessState.new(message_history=_overlay_history())
    )
    assert suspended.state is not None and suspended.deferred is not None
    requests = suspended.deferred
    resumed = await executable.run(
        previous_state=suspended.state,
        deferred_resume=DeferredToolResume(requests, requests.build_results(approve_all=True)),
    )
    assert resumed.status == "failed"
    assert observer.errors == [rejection]
    assert tool_calls == [1]
    assert len(calls) == 2 and _STALE_RUNTIME in calls[1]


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


def test_recovery_does_not_pair_a_task_with_an_internal_summary() -> None:
    task = input_request(mark_input(content_items("Choose the second option"), kind="task", run_id="new"))
    summary = ModelResponse(parts=[TextPart("Internal summary")], metadata={"keep": "compact"})
    prompt = reconstruct([summary, task]).prompt
    assert "Choose the second option" in prompt
    assert "Immediately preceding assistant reference" not in prompt
    assert "compaction summary: Internal summary" in prompt
    assert "assistant: Internal summary" not in prompt


def test_reconstruction_total_budget_and_huge_inputs() -> None:
    messages = [
        input_request(mark_input(content_items("task " * 100_000), kind="task", run_id="run")),
        input_request(mark_input(content_items("correction " * 10_000), kind="steer", run_id="run")),
        *[ModelResponse(parts=[TextPart(f"record {i} " + "x" * 500)]) for i in range(500)],
    ]
    for budget in (2048, 4096, DEFAULT_RECOVERY_CHARS):
        first = reconstruct(messages, max_chars=budget)
        second = reconstruct(messages, max_chars=budget)
        assert first.prompt == second.prompt
        assert len(first.prompt) <= budget
        assert "task " in first.prompt and "correction " in first.prompt
        assert first.omitted > 0
        assert "could not be retained" in first.prompt
        assert "Immediate root-cause investigation" in first.prompt


def test_reconstruction_keeps_correction_after_empty_task() -> None:
    correction = "Do not publish the draft."
    messages = [
        input_request(mark_input(content_items([""]), kind="task", run_id="run")),
        input_request(mark_input(content_items(correction + " Additional details." * 10), kind="steer", run_id="run")),
    ]

    rebuilt = reconstruct(messages, max_chars=2048, retained_reference="/" + "x" * 1023)

    assert correction in rebuilt.prompt
    assert len(rebuilt.prompt) <= 2048


def test_legacy_reconstruction_budgets_the_complete_retained_reference() -> None:
    messages = [ModelRequest(parts=[UserPromptPart("legacy task")])]
    for budget, reference_chars, kept in (
        (2048, 1021, True),
        (2048, 1022, False),
        (2048, 1024, False),
        (4096, 1024, True),
        (2048, 1025, False),
    ):
        reference = ("/" + "segment/" * 128 + "history.txt")[:reference_chars]
        rebuilt = reconstruct(messages, max_chars=budget, retained_reference=reference)
        assert len(rebuilt.prompt) <= budget
        assert WARNING in rebuilt.prompt
        assert "provenance is unavailable" in rebuilt.prompt
        assert "## Resume instructions" in rebuilt.prompt
        if kept:
            assert f"Retained original history: {reference}\n" in rebuilt.prompt
        else:
            assert "Retained original history:" not in rebuilt.prompt
            assert reference[:128] not in rebuilt.prompt
            if reference_chars <= 1024:
                assert "history reference omitted" in rebuilt.prompt


@pytest.mark.anyio
async def test_legacy_run_recovers_with_a_long_retained_reference(monkeypatch: pytest.MonkeyPatch) -> None:
    import a13n_harness._context_recovery as recovery

    async def run_case(segments: int, reference_kept: bool) -> None:
        reference = "/" + "segment/" * segments + "history"
        calls: list[list[ModelMessage]] = []

        async def retained(*args, **kwargs):
            return reference, "retained"

        monkeypatch.setattr(recovery, "preserve_history", retained)

        async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
            calls.append(deepcopy(messages))
            if len(calls) <= 2:
                raise ModelContextWindowExceededError("test", "too large")
            yield "resumed"

        previous = HarnessState.new(message_history=[ModelRequest(parts=[UserPromptPart("legacy task")])])
        executable = HarnessBuilder().build(
            AgentSpec(),
            output_type=str,
            model=FunctionModel(stream_function=stream),
            context_recovery=ContextRecoveryPolicy(max_history_chars=2048),
        )
        result = await executable.run(None, previous_state=previous)
        assert result.output_or_raise() == "resumed"
        assert len(calls) == 3
        resumed = str(calls[-1])
        assert "legacy task" in resumed
        if reference_kept:
            assert reference in resumed
        else:
            assert "history reference omitted" in resumed
        state = result.state.agent_context_state.get(recovery.CONTEXT_RECOVERY_STATE_ID)
        assert state is not None and isinstance(state.data, dict)
        assert state.data["after_chars"] <= 2048
        assert state.data["outcome"] == "resumed"

    for segments, reference_kept in ((117, True), (127, False)):
        await run_case(segments, reference_kept)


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
async def test_primary_then_summary_overflow_resumes_without_transient_retry() -> None:
    async def run_case(proactive: bool) -> None:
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

    for proactive in (False, True):
        await run_case(proactive)


@pytest.mark.anyio
async def test_context_recovery_does_not_pair_overflows_from_distinct_model_candidates() -> None:
    async def run_case(fallback_phase: str) -> None:
        calls = []

        def request_phase(messages):
            is_summary = any(
                isinstance(part, UserPromptPart) and part.content == _COMPACTION_PROMPT
                for message in messages
                for part in message.parts
            )
            return "summary" if is_summary else "ordinary"

        async def primary(messages, info):
            phase = request_phase(messages)
            calls.append(("primary", phase))
            if "Latest task-start input" in str(messages):
                pytest.fail("overflow from two different models must not discard history")
            if phase == fallback_phase:
                raise ModelHTTPError(503, "shared-name", {"error": "unavailable"})
            raise ModelContextWindowExceededError("shared-name", "too large")
            yield  # pragma: no cover

        async def secondary(messages, info):
            calls.append(("secondary", request_phase(messages)))
            raise ModelContextWindowExceededError("shared-name", "too large")
            yield  # pragma: no cover

        previous = HarnessState.new(
            message_history=[
                ModelRequest(parts=[UserPromptPart("full history")]),
                ModelResponse(parts=[TextPart("answer")], usage=RequestUsage(input_tokens=9000)),
            ]
        )
        executable = HarnessBuilder().build(
            AgentSpec(),
            output_type=str,
            model=FunctionModel(stream_function=primary, model_name="shared-name"),
            capabilities=(
                CompactionCapability(CompactionPolicy(trigger_tokens=1000)),
                ModelFallback(
                    FunctionModel(stream_function=secondary, model_name="shared-name"), fallback_on=(ModelHTTPError,)
                ),
            ),
        )
        result = await executable.run("continue", previous_state=previous)
        assert result.status == "failed"
        assert ("secondary", fallback_phase) in calls
        assert result.usage.requests == len(calls)
        assert result.state.agent_context_state.get(CONTEXT_RECOVERY_STATE_ID) is None
        assert "full history" in str(result.state.message_history)

    for fallback_phase in ("ordinary", "summary"):
        await run_case(fallback_phase)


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
async def test_context_recovery_requires_native_summary_overflow_and_enabled_policy() -> None:
    async def run_case(enabled: bool) -> None:
        calls = 0

        async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
            nonlocal calls
            calls += 1
            if calls == 2:
                raise ValueError("not a context overflow")
            raise ModelContextWindowExceededError("test", "too large")
            yield "unreachable"

        async def summary(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
            nonlocal calls
            calls += 1
            raise ValueError("not a context overflow")

        executable = HarnessBuilder().build(
            AgentSpec(),
            output_type=str,
            model=FunctionModel(function=summary, stream_function=stream),
            context_recovery=ContextRecoveryPolicy(enabled=enabled),
        )
        result = await executable.run("task", bindings=RunBindings.embedded())
        assert result.status == "failed"
        assert calls == (2 if enabled else 1)
        assert "Context recovery" not in str(result.state)

    for enabled in (True, False):
        await run_case(enabled)


@pytest.mark.anyio
async def test_summary_first_failure_is_reused_only_when_primary_overflows() -> None:
    from a13n_harness import HarnessState
    from a13n_harness._context_recovery import CONTEXT_RECOVERY_STATE_ID
    from a13n_harness.capabilities.context import _COMPACTION_PROMPT, CompactionPolicy
    from pydantic_ai.messages import UserPromptPart
    from pydantic_ai.usage import RequestUsage

    async def run_case(primary_overflows: bool) -> None:
        calls: list[str] = []

        async def stream(messages, info):
            is_summary = any(
                isinstance(p, UserPromptPart) and p.content == _COMPACTION_PROMPT for m in messages for p in m.parts
            )
            calls.append("summary" if is_summary else "primary")
            if is_summary or (primary_overflows and calls == ["summary", "primary"]):
                raise ModelContextWindowExceededError("test", "too large")
            yield "done"

        previous = HarnessState.new(
            message_history=[
                ModelRequest(parts=[UserPromptPart("old task")]),
                ModelResponse(parts=[TextPart("old answer")], usage=RequestUsage(input_tokens=9000)),
            ]
        )
        executable = HarnessBuilder().build(
            AgentSpec(),
            output_type=str,
            model=FunctionModel(stream_function=stream),
            capabilities=[CompactionCapability(CompactionPolicy(trigger_tokens=1000))],
        )
        result = await executable.run("continue", previous_state=previous)
        assert result.output_or_raise() == "done"
        assert calls == (["summary", "primary", "primary"] if primary_overflows else ["summary", "primary"])
        assert (result.state.agent_context_state.get(CONTEXT_RECOVERY_STATE_ID) is not None) is primary_overflows

    for primary_overflows in (False, True):
        await run_case(primary_overflows)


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
async def test_context_recovery_shares_request_limit() -> None:
    from pydantic_ai.usage import UsageLimits

    for limit in (1, 2, 3):
        calls = 0

        async def stream(messages, info):
            nonlocal calls
            calls += 1
            if calls <= 2:
                raise ModelContextWindowExceededError("test", "too large")
            yield "done"

        executable = HarnessBuilder().build(
            AgentSpec(),
            output_type=str,
            model=FunctionModel(stream_function=stream),
            capabilities=[CompactionCapability()],
        )
        result = await executable.run("task", usage_limits=UsageLimits(request_limit=limit))
        assert calls <= limit
        assert (result.status == "completed") is (limit == 3)


@pytest.mark.anyio
async def test_retained_history_is_readable_after_run_and_failures_do_not_block(tmp_path) -> None:
    import json

    from a13n_harness.environment import (
        DynamicEnvironmentCapability,
        DynamicEnvironmentConfiguration,
        EnvironmentAction,
        EnvironmentMount,
        EnvironmentPermissionSet,
    )
    from a13n_harness.environment.advanced import create_environment_runtime
    from a13n_harness.providers.environment.direct_local.configuration import (
        DirectLocalEnvironmentConfiguration,
        DirectLocalRootConfiguration,
    )
    from pydantic_ai.models.function import DeltaToolCall

    from .environment_helpers import DirectLocalSource

    async def run_case(storage: str) -> None:
        root = tmp_path / storage
        root.mkdir()
        source = DirectLocalSource(
            DirectLocalEnvironmentConfiguration(root=DirectLocalRootConfiguration(path=root)),
            environment_id="context-recovery-test",
        )
        environment = create_environment_runtime(
            mounts={
                "local": EnvironmentMount(
                    source=source, permission_ceiling=EnvironmentPermissionSet(operations=frozenset(EnvironmentAction))
                )
            },
            default_mount="local",
        )
        if storage == "write-failure":
            (root / "history").write_text("not a directory")
        calls = []

        async def stream(messages, info):
            calls.append(deepcopy(messages))
            if len(calls) <= 2:
                raise ModelContextWindowExceededError("test", "too large")
            if len(calls) == 3 and storage == "readable":
                path = next((root / "history").iterdir())
                yield {
                    0: DeltaToolCall(
                        name="view",
                        json_args=json.dumps(
                            {"alias": "local", "file_path": path.as_posix(), "line_offset": 2, "line_limit": 20}
                        ),
                        tool_call_id="read-history",
                    )
                }
            else:
                yield "done"

        capabilities = [CompactionCapability()]
        if storage != "missing-reader":
            capabilities.append(DynamicEnvironmentCapability(DynamicEnvironmentConfiguration()))
        executable = HarnessBuilder().build(
            AgentSpec(), output_type=str, model=FunctionModel(stream_function=stream), capabilities=capabilities
        )
        text = "original evidence left\u2028right\u0085end " + "x" * (
            11 * 1024 * 1024 if storage == "too-large" else 40000
        )
        result = await executable.run(
            text,
            bindings=RunBindings.embedded(
                environment=environment,
                retained_history_directory=EnvironmentFileRef(
                    alias="local", path="history" if storage == "readable" else (root / "history").as_posix()
                ),
            ),
        )
        assert result.output_or_raise() == "done"
        assert "Context recovery" in str(calls[2])
        if storage in {"readable", "too-large"}:
            retained = next((root / "history").iterdir())
            content = retained.read_text(encoding="utf-8")
            assert "original evidence left\u2028right\u0085end" in content
            assert max(map(len, content.splitlines())) <= 1002
            assert "Historical evidence" in content
            if storage == "readable":
                assert retained.as_posix() in str(calls[2])
                returns = [p for m in calls[3] for p in m.parts if isinstance(p, ToolReturnPart)]
                assert returns and "original evidence" in str(returns[-1].content)
            else:
                assert retained.stat().st_size > 10 * 1024 * 1024
        else:
            assert "Retained original history:" not in str(calls[2])
            assert "History preservation:" in str(calls[2])
            if storage != "write-failure":
                assert not (root / "history").exists()

    for storage in ("readable", "missing-reader", "write-failure", "too-large"):
        await run_case(storage)


def test_media_loss_and_unknown_provenance_are_explicit() -> None:
    from pydantic_ai.messages import BinaryContent, UserPromptPart

    rebuilt = reconstruct(
        [ModelRequest(parts=[UserPromptPart(["legacy task", BinaryContent(b"binary", media_type="image/png")])])]
    )
    assert "provenance is unavailable" in rebuilt.prompt
    assert "payload_omitted" in rebuilt.prompt
    assert "legacy task" in rebuilt.prompt
    assert "Latest task-start input" not in rebuilt.prompt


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
async def test_default_recovery_compaction_replays_delivered_steering() -> None:
    import asyncio

    started = asyncio.Event()
    release = asyncio.Event()
    calls: list[list[ModelMessage]] = []

    async def stream(messages, info):
        calls.append(deepcopy(messages))
        if len(calls) == 1:
            started.set()
            await release.wait()
            yield "first response"
        elif len(calls) == 2:
            raise ModelContextWindowExceededError("test", "too large")
        elif len(calls) == 3:
            yield "Semantic summary of unfinished work"
        else:
            yield "done"

    executable = HarnessBuilder().build(AgentSpec(), output_type=str, model=FunctionModel(stream_function=stream))
    async with executable.stream("initial task", bindings=RunBindings.embedded()) as run:

        async def consume() -> None:
            async for _ in run:
                pass

        consumer = asyncio.create_task(consume())
        await started.wait()
        await run.steer("adjust the plan", input_id="input_one")
        release.set()
        await asyncio.wait_for(consumer, timeout=5)
    result = run.result
    assert result is not None and result.output_or_raise() == "done"
    assert len(calls) == 4
    replayed = _user_texts(calls[-1])
    assert "initial task" in replayed and "adjust the plan" in replayed
    assert replayed.index("initial task") < replayed.index("adjust the plan")


@pytest.mark.anyio
async def test_disabled_recovery_without_compaction_keeps_no_input_ledger() -> None:
    async def stream(messages, info):
        yield "done"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        context_recovery=ContextRecoveryPolicy(enabled=False),
    )
    result = await executable.run("task")
    assert result.state.agent_context_state.entries["a13n.steering"].data["retained_requests"] == []


@pytest.mark.anyio
async def test_recovery_policy_controls_default_runtime(monkeypatch) -> None:
    import a13n_harness._context_recovery as recovery

    with pytest.raises(ValueError, match="max_history_chars"):
        ContextRecoveryPolicy(max_history_chars=2047)

    async def unexpected_preservation(*args, **kwargs):
        raise AssertionError("preservation is disabled")

    monkeypatch.setattr(recovery, "preserve_history", unexpected_preservation)

    async def run_case(enabled: bool) -> None:
        calls = []

        async def stream(messages, info):
            calls.append(deepcopy(messages))
            if len(calls) <= 2:
                raise ModelContextWindowExceededError("test", "too large")
            yield "done"

        policy = ContextRecoveryPolicy(enabled=enabled, max_history_chars=3000, preserve_history=False)
        executable = HarnessBuilder().build(
            AgentSpec(), output_type=str, model=FunctionModel(stream_function=stream), context_recovery=policy
        )
        result = await executable.run("task" * 5000)
        if enabled:
            assert result.output_or_raise() == "done"
            state = result.state.agent_context_state.get(recovery.CONTEXT_RECOVERY_STATE_ID)
            assert state is not None and isinstance(state.data, dict)
            assert state.data["after_chars"] <= 3000
            assert state.data["preservation"] == "disabled by context recovery policy"
        else:
            assert result.status == "failed"
            assert len(calls) == 1

    for enabled in (False, True):
        await run_case(enabled)


@pytest.mark.anyio
async def test_cancellation_during_preservation_propagates(monkeypatch) -> None:
    import asyncio

    import a13n_harness._context_recovery as recovery

    async def cancelled(*args, **kwargs):
        raise asyncio.CancelledError()

    monkeypatch.setattr(recovery, "preserve_history", cancelled)

    async def stream(messages, info):
        raise ModelContextWindowExceededError("test", "too large")
        yield "unreachable"

    with pytest.raises(asyncio.CancelledError):
        await (
            HarnessBuilder()
            .build(AgentSpec(), output_type=str, model=FunctionModel(stream_function=stream))
            .run("task")
        )


@pytest.mark.anyio
async def test_primary_progress_allows_compaction_for_a_later_overflow() -> None:
    from a13n_harness._context_recovery import CONTEXT_RECOVERY_STATE_ID
    from pydantic_ai.capabilities import Capability
    from pydantic_ai.models.function import DeltaToolCall

    async def run_case(proactive: bool, summary_overflows: bool) -> None:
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

    for proactive, summary_overflows in ((False, False), (True, True)):
        await run_case(proactive, summary_overflows)


@pytest.mark.anyio
async def test_successful_summary_does_not_reset_compaction_without_primary_progress() -> None:
    from a13n_harness._context_recovery import CONTEXT_RECOVERY_STATE_ID

    calls = 0

    async def stream(messages, info):
        nonlocal calls
        calls += 1
        if calls == 2:
            yield "Semantic summary"
        else:
            raise ModelContextWindowExceededError("test", "too large")

    result = (
        await HarnessBuilder()
        .build(AgentSpec(), output_type=str, model=FunctionModel(stream_function=stream))
        .run("task")
    )
    assert result.status == "failed"
    assert calls == 3
    assert result.state.agent_context_state.get(CONTEXT_RECOVERY_STATE_ID) is None


@pytest.mark.anyio
async def test_reconstruction_records_terminal_outcome_after_transient_retries() -> None:
    from a13n_harness import HarnessEvent, HarnessExtensionEvent, ModelRecoveryPolicy
    from a13n_harness._context_recovery import CONTEXT_RECOVERY_STATE_ID
    from pydantic_ai.exceptions import ModelHTTPError
    from pydantic_ai.usage import UsageLimits

    async def run_case(ending: str) -> None:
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

    for ending in ("value-error", "http-error", "usage-limit", "retry-exhausted", "resumed", "overflow"):
        await run_case(ending)


@pytest.mark.anyio
async def test_compaction_after_resumed_reconstruction_never_reconstructs_twice() -> None:
    from a13n_harness._context_recovery import CONTEXT_RECOVERY_STATE_ID
    from pydantic_ai.capabilities import Capability
    from pydantic_ai.models.function import DeltaToolCall

    async def run_case(summary_succeeds: bool) -> None:
        calls: list[list[ModelMessage]] = []
        executions = 0

        async def work() -> str:
            nonlocal executions
            executions += 1
            return "completed work"

        async def stream(messages, info):
            calls.append(deepcopy(messages))
            count = len(calls)
            if count in (1, 2, 4):
                raise ModelContextWindowExceededError("test", "too large")
            if count == 3:
                yield {0: DeltaToolCall(name="work", json_args="{}", tool_call_id="work-once")}
            elif count == 5 and summary_succeeds:
                yield "Semantic summary of unfinished work"
            elif count == 5:
                raise ModelContextWindowExceededError("test", "too large")
            else:
                yield "done"

        executable = HarnessBuilder().build(
            AgentSpec(),
            output_type=str,
            model=FunctionModel(stream_function=stream),
            capabilities=[Capability(id="work", tools=[work])],
            context_recovery=ContextRecoveryPolicy(preserve_history=False),
        )
        result = await executable.run("task", bindings=RunBindings.embedded(context_recovery_scope_id="host-run"))
        marker = result.state.agent_context_state.get(CONTEXT_RECOVERY_STATE_ID)
        assert marker is not None and executions == 1
        if summary_succeeds:
            assert result.output_or_raise() == "done"
            assert len(calls) == 6
            assert marker.data["outcome"] == "resumed"
            assert "Semantic summary of unfinished work" in str(calls[-1])
            assert "Context recovery" in str(calls[-1]) and "task" in str(calls[-1])
        else:
            assert result.failure is not None and result.failure.code == "context_recovery_exhausted"
            assert len(calls) == 5
            assert marker.data["outcome"] == "overflow"

    for summary_succeeds in (True, False):
        await run_case(summary_succeeds)
