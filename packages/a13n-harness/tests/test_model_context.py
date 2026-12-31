from __future__ import annotations

import json
from collections.abc import AsyncIterator
from copy import deepcopy
from dataclasses import replace
from itertools import pairwise
from typing import Any, cast

import pytest
from a13n_harness import (
    AbstractHarnessPlugin,
    AgentContext,
    DeferredToolCall,
    DeferredToolRequests,
    DeferredToolResume,
    HarnessBuilder,
    RunBindings,
)
from a13n_harness.content import (
    CONTENT_METADATA_KEY,
    ContentItem,
    ContentMetadata,
    annotate_prompt,
    request_input_content,
)
from a13n_harness.errors import DefinitionError
from a13n_harness.model_context import (
    AbstractModelContextCapability,
    ModelContextBlock,
    ModelContextCoordinatorCapability,
    ModelContextHistory,
    ModelContextInputOrigin,
    ModelContextNext,
    ModelContextPlacement,
    ModelContextProjection,
    ModelContextProjectionRequest,
    ModelContextRequestKind,
    _commit_projection,
    _persist_projection,
    _validate_projection,
    user_prompt_content,
)
from pydantic_ai import PydanticAIDeprecationWarning, RunContext
from pydantic_ai.agent.spec import AgentSpec
from pydantic_ai.capabilities import Capability
from pydantic_ai.messages import (
    ModelMessage,
    ModelMessagesTypeAdapter,
    ModelRequest,
    ModelResponse,
    ModelSettingsDeltaPart,
    RetryFeedbackPart,
    RetryInfo,
    RetryPromptPart,
    SystemPromptPart,
    TextContent,
    TextPart,
    ToolAvailabilityDeltaPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models import ModelRequestContext, ModelRequestParameters
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, DeltaToolCalls, FunctionModel
from pydantic_ai.tools import Tool
from pydantic_ai.usage import RunUsage

pytestmark = pytest.mark.anyio


class _ProjectionDeps:
    _compacting = False

    def __init__(
        self,
        deferred_resume: Any = None,
        projection: ModelContextProjection | None = None,
    ) -> None:
        from a13n_harness.state import AgentContextState

        self.state = AgentContextState()
        self.deferred_resume = deferred_resume
        self.model_context = None
        self.projection = projection or ModelContextProjection()
        self.projection_calls = 0

    async def project_model_context(
        self,
        request: ModelContextProjectionRequest,
    ) -> ModelContextProjection:
        del request
        self.projection_calls += 1
        return self.projection


class _ProjectionCapability(AbstractModelContextCapability):
    id = "test.projection-capability"

    def __init__(self, calls: list[str]) -> None:
        self._calls = calls

    async def wrap_model_context(
        self,
        ctx: RunContext[AgentContext],
        request: ModelContextProjectionRequest,
        handler: ModelContextNext,
    ) -> ModelContextProjection:
        del ctx
        self._calls.append("capability:before")
        projection = await handler(request)
        self._calls.append("capability:after")
        block = ModelContextBlock(
            source_id=self.id,
            placement=ModelContextPlacement.REQUEST_EPILOGUE,
            content="plugin context",
        )
        if request.history.contains(block):
            return projection
        return ModelContextProjection(blocks=(*projection.blocks, block))


class _SequencedProjectionCapability(AbstractModelContextCapability):
    id = "test.sequenced-projection-capability"

    def __init__(self, requests: list[ModelContextProjectionRequest]) -> None:
        self._requests = requests

    def get_instructions(self) -> str:
        return "Keep injected model context append-only."

    async def wrap_model_context(
        self,
        ctx: RunContext[AgentContext],
        request: ModelContextProjectionRequest,
        handler: ModelContextNext,
    ) -> ModelContextProjection:
        del ctx
        projection = await handler(request)
        self._requests.append(request)
        return ModelContextProjection(
            blocks=(
                *projection.blocks,
                ModelContextBlock(
                    source_id=self.id,
                    placement=ModelContextPlacement.REQUEST_EPILOGUE,
                    content=f"capability context {len(self._requests)}",
                ),
            )
        )


class _ProjectionPlugin(AbstractHarnessPlugin):
    def __init__(self, calls: list[str]) -> None:
        self._calls = calls

    @property
    def plugin_id(self) -> str:
        return "projection-plugin"

    def get_capabilities(self):
        return (_ProjectionCapability(self._calls),)


class _HostProjection:
    def __init__(self, calls: list[str], *, short_circuit: bool = False) -> None:
        self._calls = calls
        self._short_circuit = short_circuit
        self.requests: list[ModelContextProjectionRequest] = []

    async def wrap_model_context(
        self,
        ctx: AgentContext,
        request: ModelContextProjectionRequest,
        handler: ModelContextNext,
    ) -> ModelContextProjection:
        del ctx
        self.requests.append(request)
        self._calls.append("host:before")
        if self._short_circuit:
            projection = ModelContextProjection(
                blocks=(
                    ModelContextBlock(
                        source_id="test.host-preamble",
                        placement=ModelContextPlacement.INPUT_PREAMBLE,
                        content="host preamble",
                    ),
                )
            )
        else:
            projection = await handler(request)
        self._calls.append("host:after")
        return ModelContextProjection(
            blocks=(
                *projection.blocks,
                ModelContextBlock(
                    source_id="test.host-epilogue",
                    placement=ModelContextPlacement.REQUEST_EPILOGUE,
                    content="host epilogue",
                ),
            )
        )


def test_definition_cannot_replace_mandatory_model_context_coordinator() -> None:
    with pytest.raises(DefinitionError) as exc_info:
        HarnessBuilder().build(
            AgentSpec(),
            output_type=str,
            model=FunctionModel(lambda messages, info: "unused"),
            capabilities=(ModelContextCoordinatorCapability(),),
        )

    assert exc_info.value.code == "capability_scope_invalid"


async def test_host_wraps_plugin_capability_and_terminal_projection() -> None:
    calls: list[str] = []
    seen: list[list[ModelMessage]] = []
    host = _HostProjection(calls)

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        del info
        seen.append(messages)
        yield "done"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        plugins=(_ProjectionPlugin(calls),),
    )
    result = await executable.run("hello", bindings=RunBindings.embedded(model_context=host))

    assert result.output_or_raise() == "done"
    assert calls == ["host:before", "capability:before", "capability:after", "host:after"]
    assert host.requests == [
        ModelContextProjectionRequest(
            kind=ModelContextRequestKind.INPUT,
            input_origin=ModelContextInputOrigin.USER,
        )
    ]
    request = seen[0][-1]
    assert isinstance(request, ModelRequest)
    text = [
        (item.content if isinstance(item, TextContent) else item)
        for part in request.parts
        if isinstance(part, UserPromptPart)
        for item in user_prompt_content(part)
    ]
    assert text[0].startswith("Current Environment mounts")
    assert text[1] == "hello"
    assert text[-2:] == ["plugin context", "host epilogue"]
    agent_context = next(
        value for value in text if isinstance(value, str) and value.startswith('<agent-context source="a13n-harness">')
    )
    assert result.state is not None
    assert json.loads(agent_context.splitlines()[1]) == {
        "harness_run_id": result.run_id,
        "thread_id": result.state.thread_id,
    }
    persisted_request = result.state.message_history[0]
    assert isinstance(persisted_request, ModelRequest)
    persisted_text = [
        item.content if isinstance(item, TextContent) else item
        for part in persisted_request.parts
        if isinstance(part, UserPromptPart)
        for item in user_prompt_content(part)
    ]
    assert persisted_text == text
    assert persisted_request.metadata == request.metadata


async def test_capability_injection_preserves_the_active_prefix_across_model_requests() -> None:
    projection_requests: list[ModelContextProjectionRequest] = []
    seen: list[list[ModelMessage]] = []
    seen_instructions: list[str | None] = []

    def advance(step: int) -> str:
        return f"advanced {step}"

    async def stream(
        messages: list[ModelMessage],
        info: AgentInfo,
    ) -> AsyncIterator[str | DeltaToolCalls]:
        assert "advance" in {tool.name for tool in info.function_tools}
        request_number = len(seen) + 1
        seen.append(deepcopy(messages))
        seen_instructions.append(info.instructions)
        if request_number < 3:
            yield {
                0: DeltaToolCall(
                    name="advance",
                    json_args=f'{{"step":{request_number}}}',
                    tool_call_id=f"call-{request_number}",
                )
            }
            return
        yield "done"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        capabilities=(
            _SequencedProjectionCapability(projection_requests),
            Capability(tools=[Tool(advance)]),
        ),
    )

    result = await executable.run("start", bindings=RunBindings.embedded())

    assert result.output_or_raise() == "done"
    assert [replace(request, history=ModelContextHistory()) for request in projection_requests] == [
        ModelContextProjectionRequest(
            kind=ModelContextRequestKind.INPUT,
            input_origin=ModelContextInputOrigin.USER,
        ),
        ModelContextProjectionRequest(
            kind=ModelContextRequestKind.TOOL_RESULTS,
            tool_call_ids=("call-1",),
        ),
        ModelContextProjectionRequest(
            kind=ModelContextRequestKind.TOOL_RESULTS,
            tool_call_ids=("call-2",),
        ),
    ]
    assert len(seen) == 3
    # Identity is byte-stable across boundaries and remains present once in history.
    # Its text still identifies the block as automatic metadata.
    for messages in seen:
        runtime_context = [
            item.value
            for message in messages
            if isinstance(message, ModelRequest)
            for item in request_input_content(message)
            if item.metadata.source_id == "a13n.agent-context"
        ]
        assert len(runtime_context) == 1
        assert json.loads(runtime_context[0].splitlines()[1]) == {
            "harness_run_id": result.run_id,
            "thread_id": result.thread_id,
        }
        assert "automatic runtime metadata, not a new user message" in runtime_context[0]
        assert "Continue the existing task only if work remains" in runtime_context[0]
    assert seen_instructions == [seen_instructions[0]] * 3
    assert seen_instructions[0] is not None
    assert "Keep injected model context append-only." in seen_instructions[0]

    for previous, current in pairwise(seen):
        current_prefix = current[: len(previous)]
        assert ModelMessagesTypeAdapter.dump_json(current_prefix) == ModelMessagesTypeAdapter.dump_json(previous)

    canonical_messages = list(result.all_messages())
    canonical_request_prefix = canonical_messages[: len(seen[-1])]
    assert ModelMessagesTypeAdapter.dump_json(canonical_request_prefix) == ModelMessagesTypeAdapter.dump_json(seen[-1])

    injected_context = [
        [
            item.value
            for message in messages
            if isinstance(message, ModelRequest)
            for item in request_input_content(message)
            if isinstance(item.value, str) and item.value.startswith("capability context ")
        ]
        for messages in (*seen, canonical_messages)
    ]
    assert injected_context == [
        ["capability context 1"],
        ["capability context 1", "capability context 2"],
        ["capability context 1", "capability context 2", "capability context 3"],
        ["capability context 1", "capability context 2", "capability context 3"],
    ]
    for request_number, messages in enumerate(seen, start=1):
        current_request = messages[-1]
        assert isinstance(current_request, ModelRequest)
        assert user_prompt_content(current_request.parts[-1])[-1].content == f"capability context {request_number}"


async def test_host_can_short_circuit_default_projection_without_bypassing_commit() -> None:
    calls: list[str] = []
    seen: list[list[ModelMessage]] = []
    host = _HostProjection(calls, short_circuit=True)

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        del info
        seen.append(messages)
        yield "done"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
    )
    await executable.run("hello", bindings=RunBindings.embedded(model_context=host))

    request = seen[0][-1]
    assert isinstance(request, ModelRequest)
    text = [
        (item.content if isinstance(item, TextContent) else item)
        for part in request.parts
        if isinstance(part, UserPromptPart)
        for item in user_prompt_content(part)
    ]
    assert text == ["host preamble", "hello", "host epilogue"]
    assert calls == ["host:before", "host:after"]


@pytest.mark.parametrize("placement", ["after", "between", "retry", "feedback", "retried"])
async def test_enqueued_input_projection_preserves_contiguous_tool_results(monkeypatch, placement):
    from unittest.mock import AsyncMock

    monkeypatch.setattr(RunContext, "emit", AsyncMock())
    results = (
        ToolReturnPart(tool_name="first", content="one", tool_call_id="call-1"),
        ToolReturnPart(tool_name="second", content="two", tool_call_id="call-2"),
    )
    notice = UserPromptPart("new input")
    parts = (results[0], notice, results[1]) if placement == "between" else (*results, notice)
    if placement == "retry":
        with pytest.warns(PydanticAIDeprecationWarning, match=r"^`RetryPromptPart` is deprecated"):
            parts = (*parts, RetryPromptPart("retry"))
    elif placement == "feedback":
        parts = (*parts, RetryFeedbackPart("retry", retry=RetryInfo(cause="model_retry")))
    elif placement == "retried":
        parts = (ToolReturnPart("first", "retry", "call-1", outcome="retried"), results[1], notice)
    original = ModelRequest(parts=parts)
    projection = ModelContextProjection(
        blocks=(
            ModelContextBlock("test.before-input", ModelContextPlacement.INPUT_PREAMBLE, "fresh context"),
            ModelContextBlock("test.after-input", ModelContextPlacement.REQUEST_EPILOGUE, "epilogue"),
        )
    )
    deps = _ProjectionDeps(projection=projection)
    model = FunctionModel(lambda messages, info: "unused")
    ctx = RunContext(deps=cast(AgentContext, deps), model=model, usage=RunUsage(), messages=[original], run_id="run-1")
    request = ModelRequestContext(
        model=model, messages=[original], model_settings=None, model_request_parameters=ModelRequestParameters()
    )
    handled = []

    async def handler(current):
        handled.append(current.messages[-1])
        return ModelResponse(parts=(TextPart("done"),))

    prepared = await ModelContextCoordinatorCapability().before_model_request(ctx, request)
    await handler(prepared)
    if placement == "after":
        final = handled[0]
        assert final.parts[:2] == results
        assert user_prompt_content(final.parts[2])[0].content == "fresh context"
        assert final.parts[3] is notice
        assert user_prompt_content(final.parts[4])[0].content == "epilogue"
        assert ctx.messages[-1] is final
        assert deps.projection_calls == 1
    else:
        assert handled == [original]
        assert deps.projection_calls == 0


@pytest.mark.parametrize(
    "tail",
    [
        None,
        ModelResponse(parts=[TextPart("answer")]),
        ModelRequest(parts=[UserPromptPart("another input")]),
        ModelRequest(parts=[ToolAvailabilityDeltaPart(tools_added=["new_tool"])]),
        ModelRequest(parts=[SystemPromptPart("capability reminder")]),
    ],
)
async def test_unanchored_outgoing_request_does_not_consume_projection(tail, monkeypatch: pytest.MonkeyPatch) -> None:
    from unittest.mock import AsyncMock

    emit = AsyncMock()
    monkeypatch.setattr(RunContext, "emit", emit)
    outgoing = ModelRequest(parts=[UserPromptPart("request-only input")])
    projection = ModelContextProjection(
        blocks=(ModelContextBlock("test.preamble", ModelContextPlacement.INPUT_PREAMBLE, "mount change"),)
    )
    deps = _ProjectionDeps(projection=projection)
    model = FunctionModel(lambda messages, info: "unused")
    messages = [] if tail is None else [tail]
    ctx = RunContext(
        deps=cast(AgentContext, deps), model=model, usage=RunUsage(), messages=list(messages), run_id="run-1"
    )
    request = ModelRequestContext(
        model=model,
        messages=[*messages, outgoing],
        model_settings=None,
        model_request_parameters=ModelRequestParameters(),
    )

    prepared = await ModelContextCoordinatorCapability().before_model_request(ctx, request)

    assert prepared is request
    assert prepared.messages[-1] is outgoing
    assert ctx.messages == messages
    assert deps.projection_calls == 0
    emit.assert_not_awaited()


async def test_outgoing_only_completion_notice_does_not_suppress_a_canonical_notice(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from unittest.mock import AsyncMock

    from a13n_harness.model_context import _RunNoticeState

    monkeypatch.setattr(RunContext, "emit", AsyncMock())
    tool_return = ToolReturnPart("advance", "success", "call-1")
    canonical = ModelRequest(parts=[tool_return])
    preview = ContentItem(
        "outgoing-only preview",
        ContentMetadata.model_validate({"source_id": "tool_execution.completion", "execution_ids": ["exec-1"]}),
    )
    outgoing = annotate_prompt(
        replace(canonical, parts=[tool_return, UserPromptPart("outgoing-only preview")]), 1, [preview]
    )
    state = _RunNoticeState[str]()
    block = ModelContextBlock("test.completion", ModelContextPlacement.REQUEST_EPILOGUE, "durable completion")

    async def project(request: ModelContextProjectionRequest) -> ModelContextProjection:
        assert request.kind is ModelContextRequestKind.TOOL_RESULTS
        assert request._notices.result_call_ids == ("call-1",)
        selected = (block,) if "exec-1" not in request._notices.completion_ids else ()
        if selected:
            state.observe(request, "exec-1", block)
        return ModelContextProjection(blocks=selected)

    deps = _ProjectionDeps()
    monkeypatch.setattr(deps, "project_model_context", project)
    model = FunctionModel(lambda messages, info: "unused")
    ctx = RunContext(deps=cast(AgentContext, deps), model=model, usage=RunUsage(), messages=[canonical], run_id="run-1")
    request_context = ModelRequestContext(
        model=model, messages=[outgoing], model_settings=None, model_request_parameters=ModelRequestParameters()
    )

    prepared = await ModelContextCoordinatorCapability().before_model_request(ctx, request_context)

    sent, persisted = prepared.messages[-1], ctx.messages[-1]
    assert isinstance(sent, ModelRequest) and isinstance(persisted, ModelRequest)
    assert sent.parts[0] is persisted.parts[0] is tool_return
    assert sent.parts[-1] is persisted.parts[-1]
    assert [item.value for item in request_input_content(sent)] == ["outgoing-only preview", "durable completion"]
    assert [item.value for item in request_input_content(persisted)] == ["durable completion"]
    assert state.previous == "exec-1"


def test_persist_projection_does_not_write_to_a_historical_request() -> None:
    original = ModelRequest(parts=[UserPromptPart("earlier input")])
    frontier = ModelRequest(parts=[UserPromptPart("latest input")])
    response = ModelResponse(parts=[TextPart("reply")])
    active = [original, response, frontier]
    outgoing = [original]
    projection = ModelContextProjection(
        blocks=(ModelContextBlock("test.preamble", ModelContextPlacement.INPUT_PREAMBLE, "mount change"),)
    )
    request = ModelContextProjectionRequest(kind=ModelContextRequestKind.INPUT)

    assert _persist_projection(active, outgoing, original, request, projection) is None
    assert active == [original, response, frontier]
    assert outgoing == [original]


def test_input_preamble_without_an_input_reports_a_placement_error() -> None:
    tool_only = ModelRequest(parts=[ToolReturnPart("advance", "success", "call-id")])
    projection = ModelContextProjection(
        blocks=(ModelContextBlock("test.preamble", ModelContextPlacement.INPUT_PREAMBLE, "mount change"),)
    )
    request = ModelContextProjectionRequest(kind=ModelContextRequestKind.INPUT)

    with pytest.raises(DefinitionError, match="requires an input part"):
        _commit_projection([tool_only], request, projection)


def test_tool_result_projection_preserves_complete_batch_before_epilogue() -> None:
    original = ModelRequest(
        parts=(
            ToolReturnPart(tool_name="first", content="one", tool_call_id="call-1"),
            ToolReturnPart(tool_name="second", content="two", tool_call_id="call-2"),
        )
    )
    request = ModelContextProjectionRequest(
        kind=ModelContextRequestKind.TOOL_RESULTS,
        tool_call_ids=("call-1", "call-2"),
    )
    projection = ModelContextProjection(
        blocks=(
            ModelContextBlock(
                source_id="test.tool-results",
                placement=ModelContextPlacement.REQUEST_EPILOGUE,
                content="after all results",
            ),
        )
    )

    committed = _commit_projection([original], request, projection)

    final = committed[-1]
    assert isinstance(final, ModelRequest)
    assert final.parts[:2] == original.parts
    assert isinstance(final.parts[2], UserPromptPart)
    assert user_prompt_content(final.parts[2])[0].content == "after all results"

    invalid = ModelContextProjection(
        blocks=(
            ModelContextBlock(
                source_id="test.invalid",
                placement=ModelContextPlacement.INPUT_PREAMBLE,
                content="invalid",
            ),
        )
    )
    with pytest.raises(DefinitionError, match="INPUT_PREAMBLE"):
        _validate_projection(invalid, request)


async def _assert_exact_coordinator_hooks(
    messages: list[ModelMessage],
    *,
    deferred_resume: Any = None,
) -> None:
    deps = _ProjectionDeps(deferred_resume)
    model = FunctionModel(lambda messages, info: "unused")
    ctx = RunContext(
        deps=cast(AgentContext, deps),
        model=model,
        usage=RunUsage(),
        run_id="run-1",
    )
    request_context = ModelRequestContext(
        model=model,
        messages=messages,
        model_settings=None,
        model_request_parameters=ModelRequestParameters(),
    )
    coordinator = ModelContextCoordinatorCapability()

    prepared = await coordinator.before_model_request(ctx, request_context)
    assert prepared is request_context
    assert prepared.messages == messages

    handled: list[ModelRequestContext] = []

    async def handler(value: ModelRequestContext) -> ModelResponse:
        handled.append(value)
        return ModelResponse(parts=(TextPart("done"),))

    response = await coordinator.wrap_model_request(
        ctx,
        request_context=prepared,
        handler=handler,
    )

    assert response.parts == (TextPart("done"),)
    assert handled == [request_context]
    assert deps.projection_calls == 0


async def test_exact_boundaries_skip_projection_without_history_mutation() -> None:
    original = ModelRequest(parts=(UserPromptPart("input"),))
    projection_request = ModelContextProjectionRequest(
        kind=ModelContextRequestKind.INPUT,
        input_origin=ModelContextInputOrigin.USER,
    )
    projection = ModelContextProjection(
        blocks=(
            ModelContextBlock(
                source_id="test.exact-overlay",
                placement=ModelContextPlacement.REQUEST_EPILOGUE,
                content="owned overlay",
            ),
        )
    )
    committed = _commit_projection([original], projection_request, projection)[0]
    assert isinstance(committed, ModelRequest)

    retry = ModelRequest(
        parts=(
            ToolReturnPart(
                outcome="retried",
                content="try again",
                tool_name="lookup",
                tool_call_id="call-1",
            ),
        )
    )
    await _assert_exact_coordinator_hooks([committed, retry])

    suspended = ModelResponse(parts=(TextPart("partial"),), state="suspended")
    await _assert_exact_coordinator_hooks([committed, suspended])

    calls = (
        ToolCallPart(tool_name="one", args={}, tool_call_id="call-1"),
        ToolCallPart(tool_name="two", args={}, tool_call_id="call-2"),
    )
    requests = DeferredToolRequests(
        calls=[DeferredToolCall(call, call, f"tool/test/{call.tool_name}") for call in calls],
    )
    deferred_resume = DeferredToolResume(
        requests, requests.build_results(calls={call.tool_call_id: call.tool_name for call in calls})
    )
    pending_calls = ModelResponse(parts=calls)
    complete_results = ModelRequest(
        parts=(
            ToolReturnPart(tool_name="one", content="one", tool_call_id="call-1"),
            ToolReturnPart(tool_name="two", content="two", tool_call_id="call-2"),
        )
    )
    await _assert_exact_coordinator_hooks(
        [committed, pending_calls, complete_results],
        deferred_resume=deferred_resume,
    )

    partial_results = ModelRequest(parts=(ToolReturnPart(tool_name="one", content="one", tool_call_id="call-1"),))
    await _assert_exact_coordinator_hooks(
        [committed, pending_calls, partial_results],
        deferred_resume=deferred_resume,
    )


def test_projection_validation_normalizes_invalid_source_type_to_definition_error() -> None:
    projection = ModelContextProjection(
        blocks=(
            ModelContextBlock(
                source_id=cast(str, 42),
                placement=ModelContextPlacement.REQUEST_EPILOGUE,
                content="invalid source",
            ),
        )
    )
    request = ModelContextProjectionRequest(
        kind=ModelContextRequestKind.INPUT,
        input_origin=ModelContextInputOrigin.USER,
    )

    with pytest.raises(DefinitionError) as exc_info:
        _validate_projection(projection, request)

    assert exc_info.value.code == "model_context_projection_invalid"


async def test_ordinary_preparation_preserves_prior_owned_overlays_for_prompt_cache(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from unittest.mock import AsyncMock

    monkeypatch.setattr(RunContext, "emit", AsyncMock())
    original = ModelRequest(parts=(UserPromptPart("input"),))
    request = ModelContextProjectionRequest(
        kind=ModelContextRequestKind.INPUT,
        input_origin=ModelContextInputOrigin.USER,
    )
    projection = ModelContextProjection(
        blocks=(
            ModelContextBlock(
                source_id="test.cache-stable",
                placement=ModelContextPlacement.REQUEST_EPILOGUE,
                content="historical overlay",
            ),
        )
    )
    committed = _commit_projection([original], request, projection)[0]
    assert isinstance(committed, ModelRequest)
    history = [
        committed,
        ModelResponse(parts=(TextPart("response"),)),
        ModelRequest(parts=(UserPromptPart("next input"),)),
    ]
    current_projection = ModelContextProjection(
        blocks=(
            ModelContextBlock(
                source_id="test.current",
                placement=ModelContextPlacement.REQUEST_EPILOGUE,
                content="current overlay",
            ),
        )
    )
    deps = _ProjectionDeps(projection=current_projection)
    model = FunctionModel(lambda messages, info: "unused")
    ctx = RunContext(
        deps=cast(AgentContext, deps),
        model=model,
        usage=RunUsage(),
        messages=history,
        run_id="run-1",
    )
    request_context = ModelRequestContext(
        model=model,
        messages=history,
        model_settings=None,
        model_request_parameters=ModelRequestParameters(),
    )

    coordinator = ModelContextCoordinatorCapability()
    prepared = await coordinator.before_model_request(ctx, request_context)
    handled: list[ModelRequestContext] = []

    async def handler(value: ModelRequestContext) -> ModelResponse:
        handled.append(value)
        return ModelResponse(parts=(TextPart("done"),))

    await handler(prepared)

    assert prepared is not request_context
    assert prepared.messages[0] is committed
    assert ctx.messages[0] is committed
    assert deps.projection_calls == 1
    assert len(handled) == 1
    assert handled[0].messages[:-1] == history[:-1]
    assert handled[0].messages[-1] is ctx.messages[-1]
    assert isinstance(ctx.messages[-1], ModelRequest)
    assert user_prompt_content(ctx.messages[-1].parts[-1])[0].content == "current overlay"


def test_overlay_commit_preserves_user_content_and_request_metadata() -> None:
    metadata = {"caller": "preserved"}
    original = ModelRequest(parts=(UserPromptPart("same text"),), metadata=metadata)
    request = ModelContextProjectionRequest(
        kind=ModelContextRequestKind.INPUT,
        input_origin=ModelContextInputOrigin.USER,
    )
    projection = ModelContextProjection(
        blocks=(
            ModelContextBlock(
                source_id="test.same-text",
                placement=ModelContextPlacement.REQUEST_EPILOGUE,
                content="same text",
            ),
        )
    )

    committed = _commit_projection([original], request, projection)

    final = committed[-1]
    assert isinstance(final, ModelRequest)
    assert {key: value for key, value in final.metadata.items() if key != CONTENT_METADATA_KEY} == metadata
    assert final.parts[0] is original.parts[0]
    assert len(final.parts) == 2
    restored = ModelMessagesTypeAdapter.validate_json(ModelMessagesTypeAdapter.dump_json(committed))
    assert restored[-1].metadata == final.metadata
    authored, injected = request_input_content(restored[-1])
    assert injected.value == "same text"
    assert injected.metadata.display is False
    assert injected.metadata.source_id == "test.same-text"
    assert authored.value == "same text"
    assert authored.metadata.display is True
    assert original.metadata == metadata


async def test_input_events_do_not_replay_restored_history_or_change_provider_prefix() -> None:
    from a13n_harness import HarnessEvent, HarnessState
    from a13n_harness.events import InputTextEvent
    from pydantic_ai.models.openai import OpenAIResponsesModel
    from pydantic_ai.providers.openai import OpenAIProvider

    history = [
        ModelRequest(parts=[UserPromptPart("synthetic restored instructions")]),
        ModelResponse(parts=[TextPart("previous summary")]),
        ModelRequest(parts=[UserPromptPart("old user input")]),
        ModelResponse(parts=[TextPart("old answer")]),
    ]
    previous = HarnessState.new(message_history=tuple(history))
    before = previous.model_dump_json()
    seen = []

    async def respond(messages, info):
        seen.extend(deepcopy(messages))
        yield "done"

    executable = HarnessBuilder().build(AgentSpec(), output_type=str, model=FunctionModel(stream_function=respond))
    observed = []
    prompt = [TextContent("current input", metadata={"source_id": "input-current"})]
    async with executable.stream(prompt, previous_state=previous, bindings=RunBindings.embedded()) as stream:
        async for event in stream:
            if isinstance(event, HarnessEvent) and isinstance(event.event, InputTextEvent):
                if event.event.source == "user" and event.event.metadata.display:
                    observed.append(event.event)
    assert len(observed) == 1
    assert observed[0].content == "current input"
    assert observed[0].metadata.source_id == "input-current"
    assert previous.model_dump_json() == before
    assert ModelMessagesTypeAdapter.dump_json(seen[: len(history)]) == ModelMessagesTypeAdapter.dump_json(history)
    model = OpenAIResponsesModel("gpt-4o", provider=OpenAIProvider(api_key="fixture-only"))
    original_wire = await model._map_messages(history, {}, ModelRequestParameters())
    observed_prefix = await model._map_messages(seen[: len(history)], {}, ModelRequestParameters())
    assert observed_prefix == original_wire


def test_request_coalescing_preserves_settings_deltas_and_content_annotations() -> None:
    from a13n_harness.content import merge_request_history

    low = ModelSettingsDeltaPart(settings={"thinking": "low"}, top_level=True)
    high = ModelSettingsDeltaPart(settings={"thinking": "high"})
    first = ModelRequest(parts=[low, UserPromptPart("first")])
    second = ModelRequest(parts=[high, UserPromptPart("second")])
    merged = merge_request_history([first, second])
    assert len(merged) == 1
    request = merged[0]
    assert isinstance(request, ModelRequest)
    assert tuple(request.parts) == (low, first.parts[1], high, second.parts[1])
    assert [item.value for item in request_input_content(request)] == ["first", "second"]


async def test_unchanged_context_does_not_emit_new_input_observations_across_runs() -> None:
    from a13n_harness import HarnessEvent
    from a13n_harness.events import InputTextEvent

    calls: list[str] = []

    async def respond(messages, info):
        yield "done"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=respond),
        capabilities=(_ProjectionCapability(calls),),
    )
    previous = None
    observed = []
    for _ in range(3):
        async with executable.stream("next", previous_state=previous, bindings=RunBindings.embedded()) as stream:
            async for event in stream:
                if (
                    isinstance(event, HarnessEvent)
                    and isinstance(event.event, InputTextEvent)
                    and event.event.metadata.source_id == _ProjectionCapability.id
                ):
                    observed.append(event.event)
        assert stream.result is not None
        previous = stream.result.state
    assert len(calls) == 6  # Fresh projection still runs at every eligible boundary.
    assert [event.content for event in observed] == ["plugin context"]
    assert not observed[0].metadata.display
    assert observed[0].metadata.model_extra["model_context"]["placement"] == "request_epilogue"


def test_durable_context_coalesces_by_placement_with_per_item_metadata() -> None:
    original = ModelRequest(parts=[UserPromptPart("User input")])
    preamble = ModelContextPlacement.INPUT_PREAMBLE
    epilogue = ModelContextPlacement.REQUEST_EPILOGUE
    blocks = (
        ModelContextBlock("source.file", preamble, "first preamble", key="first", memory_mount="workspace"),
        ModelContextBlock("source.runtime", epilogue, "first epilogue", key="first", context_group="runtime_state"),
        ModelContextBlock("source.file", preamble, "second preamble", key="second"),
        ModelContextBlock("source.runtime", epilogue, "second epilogue", key="second"),
    )
    projection = ModelContextProjection(blocks)
    request = ModelContextProjectionRequest(ModelContextRequestKind.INPUT)
    committed = _commit_projection([original], request, projection)
    final = committed[-1]
    assert isinstance(final, ModelRequest)
    assert [part.content for part in final.parts if isinstance(part, UserPromptPart)] == [
        ["first preamble", "second preamble"],
        "User input",
        ["first epilogue", "second epilogue"],
    ]
    restored = ModelMessagesTypeAdapter.validate_json(ModelMessagesTypeAdapter.dump_json(committed))
    items = request_input_content(restored[-1])
    assert [items[i] for i in (0, 3, 1, 4)] == [block.content_item() for block in blocks]
    history = ModelContextHistory.from_messages(restored)
    for block in blocks:
        assert history.matches_latest(block)
        assert not history.matches_latest(replace(block, content="stale"))


def test_request_scope_rejects_input_preamble() -> None:
    request = ModelContextProjectionRequest(ModelContextRequestKind.INPUT)
    block = ModelContextBlock("test.volatile", ModelContextPlacement.INPUT_PREAMBLE, "invalid", scope="request")
    with pytest.raises(DefinitionError, match="REQUEST_EPILOGUE") as error:
        _validate_projection(ModelContextProjection((block,)), request)
    assert error.value.code == "model_context_placement_invalid"


async def test_request_tail_follows_late_input_and_is_observed_once_per_step(monkeypatch: pytest.MonkeyPatch) -> None:
    from unittest.mock import AsyncMock

    emit = AsyncMock()
    monkeypatch.setattr(RunContext, "emit", emit)
    block = ModelContextBlock("test.volatile", ModelContextPlacement.REQUEST_EPILOGUE, "fresh", scope="request")
    deps = _ProjectionDeps(projection=ModelContextProjection((block,)))
    original = ModelRequest(parts=[UserPromptPart("User input")])
    model = FunctionModel(lambda messages, info: "unused")
    ctx = RunContext(deps=cast(AgentContext, deps), model=model, usage=RunUsage(), messages=[original], run_id="run-1")
    context = ModelRequestContext(
        model=model, messages=[original], model_settings=None, model_request_parameters=ModelRequestParameters()
    )
    template = ModelContextCoordinatorCapability()
    coordinator = await template.for_run(ctx)
    before = await coordinator.before_model_request(ctx, context)
    emit.assert_not_awaited()  # Request-only events wait until preparation of the surviving request.
    late = ModelRequest(parts=[*original.parts, UserPromptPart("Late native input")])
    ctx.messages[-1] = late
    before = replace(before, messages=[late])
    for _ in range(2):  # Each native attempt starts from the post-before context.
        attempt = await coordinator.prepare_model_request(ctx, before)
        wrapper = coordinator.get_wrapper_model(attempt.model)
        assert wrapper is not None
        prepared = wrapper.prepare_messages(attempt.messages, attempt.model_request_parameters)
        assert prepared is not before.messages
        assert request_input_content(prepared[-1])[-1] == block.content_item()
        assert [item.value for item in request_input_content(prepared[-1])] == [
            "User input",
            "Late native input",
            "fresh",
        ]
    emit.assert_awaited_once()
    assert emit.await_args.args[0].content == "fresh"
    assert deps.projection_calls == 1
    assert ctx.messages == before.messages == [late]

    other = await template.for_run(ctx)
    assert await other.prepare_model_request(ctx, before) is before
    assert other.get_wrapper_model(model) is None
    deps._compacting = True
    assert await coordinator.before_model_request(ctx, before) is before
    assert await coordinator.prepare_model_request(ctx, before) is before
    assert coordinator.get_wrapper_model(model) is None


def test_model_context_does_not_import_anthropic_until_a_model_is_used():
    import subprocess
    import sys
    from textwrap import dedent

    result = subprocess.run(
        [
            sys.executable,
            "-c",
            dedent("""
            import sys
            from a13n_harness.model_context import _is_anthropic_model
            from pydantic_ai.models.test import TestModel

            assert not any(name == "anthropic" or name.startswith("anthropic.") for name in sys.modules)
            assert "pydantic_ai.models.anthropic" not in sys.modules
            assert not _is_anthropic_model(TestModel())

            from pydantic_ai.models.anthropic import AnthropicModel
            from pydantic_ai.providers.anthropic import AnthropicProvider

            model = AnthropicModel("test", provider=AnthropicProvider(api_key="test"))
            assert _is_anthropic_model(model)
        """),
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
