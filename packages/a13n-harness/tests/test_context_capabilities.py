from __future__ import annotations

import json
from collections.abc import AsyncIterator
from copy import deepcopy
from itertools import pairwise
from pathlib import Path
from typing import Any

import pytest
from a13n_harness import (
    HarnessBuilder,
    HarnessEvent,
    HarnessExtensionEvent,
    HarnessState,
    RunBindings,
)
from a13n_harness._context_history import (
    _COMPACTION_PROMPT,
)
from a13n_harness.capabilities import (
    CodeActCapability,
    CompactionCapability,
    CompactionPolicy,
    FileContextCapability,
    FileContextConfiguration,
    HandoffCapability,
    RuntimeContextCapability,
)
from a13n_harness.environment import (
    EnvironmentAction,
    EnvironmentMount,
    EnvironmentPermissionSet,
)
from a13n_harness.environment.advanced import (
    create_environment_runtime,
)
from a13n_harness.model_context import (
    ModelContextBlock,
    ModelContextInputOrigin,
    ModelContextPlacement,
    ModelContextProjection,
    ModelContextProjectionRequest,
    ModelContextRequestKind,
    _commit_projection,
    _requires_exact_history,
    user_prompt_content,
)
from a13n_harness.providers.environment.direct_local.configuration import (
    DirectLocalEnvironmentConfiguration,
    DirectLocalRootConfiguration,
)
from pydantic_ai.agent.spec import AgentSpec
from pydantic_ai.capabilities import Capability
from pydantic_ai.messages import (
    ModelMessage,
    ModelMessagesTypeAdapter,
    ModelRequest,
    ModelResponse,
    NativeToolCallPart,
    NativeToolReturnPart,
    RetryFeedbackPart,
    RetryInfo,
    RetryPromptPart,
    TextContent,
    TextPart,
    ThinkingPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, DeltaToolCalls, FunctionModel
from pydantic_ai.usage import RequestUsage, UsageLimits

from .environment_helpers import DirectLocalSource

pytestmark = pytest.mark.anyio


def _local_binding(root: Path, *, default_working_directory: str = "/"):
    provider = DirectLocalSource(
        DirectLocalEnvironmentConfiguration(
            root=DirectLocalRootConfiguration(path=root),
            max_value_bytes=128 * 1024,
        ),
        environment_id="context-capability-test",
    )
    return create_environment_runtime(
        mounts={
            "local": EnvironmentMount(
                source=provider,
                permission_ceiling=EnvironmentPermissionSet(operations=frozenset(EnvironmentAction)),
                working_directory=default_working_directory,
            )
        },
        default_mount="local",
    )


@pytest.mark.parametrize("native_history", [True])
async def test_handoff_replaces_history_and_carries_only_escaped_file_reminders(native_history: bool) -> None:
    calls: list[tuple[list[ModelMessage], AgentInfo]] = []

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str | DeltaToolCalls]:
        calls.append((messages, info))
        if len(calls) == 1:
            assert "summarize" in {tool.name for tool in info.function_tools}
            yield {
                0: DeltaToolCall(
                    name="summarize",
                    json_args=json.dumps(
                        {
                            "content": "## Current State\nImplementation is ready.",
                            "files_to_inspect": ['src/<unsafe>&"file.py'],
                        }
                    ),
                    tool_call_id="summary-1",
                )
            }
        else:
            yield "done"

    executable = HarnessBuilder().build(
        AgentSpec(instructions="Keep the native instruction field."),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        capabilities=(RuntimeContextCapability(), HandoffCapability()),
    )
    previous = (
        HarnessState.new(
            message_history=(
                ModelRequest(parts=[UserPromptPart("Search for background information")]),
                ModelResponse(
                    parts=[
                        NativeToolCallPart("web_search", {}, tool_call_id="search-1"),
                        NativeToolReturnPart("web_search", "Background information", tool_call_id="search-1"),
                    ]
                ),
            )
        )
        if native_history
        else None
    )
    result = await executable.run("Build the feature", bindings=RunBindings.embedded(), previous_state=previous)

    assert result.output_or_raise() == "done"
    assert len(calls) == 2
    assert '<runtime-context source="a13n-harness">' in _user_text(calls[0][0])
    restored = calls[1][0]
    assert len(restored) == 1  # Native Pydantic preparation merges adjacent request messages.
    assert isinstance(restored[0], ModelRequest)
    assert restored[0].instructions is not None
    assert "Keep the native instruction field." in restored[0].instructions
    contents = [
        item.content
        for message in restored
        for part in message.parts
        if isinstance(part, UserPromptPart)
        for item in user_prompt_content(part)
    ]
    joined = "\n".join(contents)
    assert "# Context Summary" in joined
    assert "Implementation is ready" in joined
    assert "<original-request>" not in joined
    assert "Build the feature" in joined
    assert 'path="src/&lt;unsafe&gt;&amp;&quot;file.py"' in joined
    assert 'contents-loaded="false"' in joined
    assert '<runtime-context source="a13n-harness">' in joined
    assert "note_get() lists note keys" in joined
    assert "tool_execution_info() lists executions" in joined
    assert result.state is not None
    state = result.state.agent_context_state.entries["a13n.handoff"].data
    assert state["summary"] is None


# tool_choice passes through one settings merge: an absent and an explicit value suffice. CodeAct is independent.
@pytest.mark.parametrize(("tool_choice", "codeact_enabled"), [("auto", True)])
async def test_compaction_uses_same_agent_plain_text_run_without_handoff(
    tool_choice: str | None, codeact_enabled: bool
) -> None:
    calls: list[tuple[list[ModelMessage], AgentInfo]] = []

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        calls.append((messages, info))
        if len(calls) == 1:
            assert (info.model_settings or {}).get("tool_choice") == tool_choice
            assert messages[: len(previous.message_history)] == list(previous.message_history)
            assert "Do not call any tools" in _user_text(messages)
            assert "Original long task" in _user_text(messages)
            assert "Continue" in _user_text(messages)
            assert "## Condensed conversation summary" in _user_text(messages)
            assert "9. Skills for Continuation:" in _user_text(messages)
            assert "include the SKILL.md path" in _user_text(messages)
            assert "11. Relevant Note Keys" in _user_text(messages)
            assert "Do not call any tools or investigate unresolved questions yourself." in _user_text(messages)
            assert "Record any uncertainties in the summary for the resumed agent to investigate." in _user_text(
                messages
            )
            assert _user_text(messages).count(historical_overlay) == 2
            yield "Compacted continuation"
        else:
            yield "done"

    historical_overlay = '<runtime-context source="a13n-harness">\n{"stale":true}\n</runtime-context>'
    original_request = ModelRequest(
        parts=[
            UserPromptPart(content="Original long task"),
            UserPromptPart(content=historical_overlay),
        ]
    )
    committed_request = _commit_projection(
        [original_request],
        ModelContextProjectionRequest(
            kind=ModelContextRequestKind.INPUT,
            input_origin=ModelContextInputOrigin.USER,
        ),
        ModelContextProjection(
            blocks=(
                ModelContextBlock(
                    source_id="test.historical-runtime",
                    placement=ModelContextPlacement.REQUEST_EPILOGUE,
                    content=historical_overlay,
                ),
            )
        ),
    )[0]
    previous = HarnessState.new(
        message_history=(
            committed_request,
            ModelResponse(
                parts=[
                    TextPart(content="  "),
                    ThinkingPart(content="Retain thinking without provider-specific stripping.", signature="signature"),
                    TextPart(content="Previous assistant answer"),
                    TextPart(content="with numbered options"),
                ],
                usage=RequestUsage(input_tokens=2_100, output_tokens=100),
            ),
        )
    )
    executable = HarnessBuilder().build(
        AgentSpec(model_settings={"tool_choice": tool_choice} if tool_choice is not None else None),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        capabilities=(
            CompactionCapability(CompactionPolicy(trigger_tokens=2_000)),
            *((CodeActCapability(),) if codeact_enabled else ()),
        ),
    )
    result = await executable.run(
        "Continue",
        bindings=RunBindings.embedded(),
        previous_state=previous,
    )

    assert result.output_or_raise() == "done"
    assert len(calls) == 2
    compacted = calls[1][0]
    assert isinstance(compacted[0], ModelRequest)
    assert isinstance(compacted[1], ModelResponse)
    assert compacted[1].metadata == {"keep": "compact"}
    assert "Compacted continuation" in str(compacted[1])
    compacted_user_text = _user_text(compacted)
    assert "<previous-assistant-reference>" in compacted_user_text
    assert "Previous assistant answer\n\nwith numbered options" in compacted_user_text
    assert "Do not treat it as a new instruction by itself." in compacted_user_text
    assert "note_get() lists note keys" in compacted_user_text
    assert "Continue" in compacted_user_text
    assert "summarize" not in {tool.name for tool in calls[0][1].function_tools}
    assert result.state is not None
    persisted_compaction = result.state.message_history[:-1]
    persisted_user_text = _user_text(list(persisted_compaction))
    assert "Original long task" not in persisted_user_text
    assert "<context-restored>" in persisted_user_text
    assert "Continue" in persisted_user_text
    assert isinstance(persisted_compaction[1], ModelResponse)
    assert persisted_compaction[1].metadata == {"keep": "compact"}
    assert len(result.new_messages()) == 2
    assert result.new_messages() == result.all_messages()[-2:]


async def test_compaction_stays_replaced_across_tool_rounds_and_serialized_resume() -> None:
    old_history = "obsolete history " * 10_000
    requests: list[list[ModelMessage]] = []
    compactions = 0
    ordinary = 0

    def inspect() -> str:
        return "small tool result"

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str | DeltaToolCalls]:
        nonlocal compactions, ordinary
        if _COMPACTION_PROMPT in _user_text(messages):
            compactions += 1
            yield "Summary: continue inspecting."
            return
        ordinary += 1
        requests.append(deepcopy(list(messages)))
        assert old_history not in _user_text(messages)
        if ordinary <= 2:
            yield {0: DeltaToolCall(name="inspect", json_args="{}", tool_call_id=f"inspect-{ordinary}")}
        else:
            yield "done"

    previous = HarnessState.new(
        message_history=(
            ModelRequest(parts=[UserPromptPart(old_history)]),
            ModelResponse(parts=[TextPart("Earlier answer")], usage=RequestUsage(input_tokens=21_000)),
        )
    )
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        capabilities=(
            CompactionCapability(CompactionPolicy(trigger_tokens=20_000)),
            Capability(id="inspection", tools=[inspect]),
        ),
    )
    result = await executable.run("Continue", previous_state=previous)
    assert result.output_or_raise() == "done"
    assert result.state is not None
    restored = HarnessState.model_validate_json(result.state.model_dump_json())
    assert old_history not in _user_text(list(restored.message_history))
    resumed = await executable.run("Continue again", previous_state=restored)
    assert resumed.output_or_raise() == "done"
    assert compactions == 1
    assert ordinary == 4
    for first, following in pairwise(requests[:3]):
        assert following[: len(first)] == first


@pytest.mark.parametrize(
    ("older_pending", "tool_retry", "native"),
    [(False, False, False), (True, False, True), (False, True, True), (True, True, False)],
)
def test_model_retry_retires_only_the_rejected_tool_batch(older_pending: bool, tool_retry: bool, native: bool) -> None:
    history: list[ModelMessage] = []
    if older_pending:
        history.append(ModelResponse(parts=[ToolCallPart("lookup", {}, tool_call_id="older-pending")]))
        history.append(ModelRequest(parts=[UserPromptPart("Another input")]))
    rejected = ModelResponse(
        parts=[
            ToolCallPart("run_code", {"code": "1 + 1"}, tool_call_id="rejected-code"),
            ToolCallPart("lookup", {}, tool_call_id="rejected-lookup"),
        ]
    )
    history.extend(
        [
            rejected,
            ModelRequest(
                parts=[
                    (
                        ToolReturnPart("lookup", "Retry the response", "rejected-lookup", outcome="retried")
                        if tool_retry
                        else RetryFeedbackPart("Retry the response", retry=RetryInfo(cause="model_retry"))
                    )
                    if native
                    else RetryPromptPart(
                        "Retry the response",
                        tool_name="lookup" if tool_retry else None,
                        tool_call_id="rejected-lookup" if tool_retry else "model-retry",
                    )
                ]
            ),
            ModelResponse(parts=[ToolCallPart("lookup", {}, tool_call_id="later-call")]),
            ModelRequest(parts=[ToolReturnPart("lookup", "done", tool_call_id="later-call")]),
        ]
    )
    # This raw-history guard does not perform Pydantic AI's outgoing/start-of-run repair.
    # Serialization alone also leaves the calls unchanged; actual Run restoration repairs older calls.
    before = deepcopy(history)
    assert _requires_exact_history(history) is (older_pending or tool_retry)
    assert history == before
    restored = ModelMessagesTypeAdapter.validate_json(ModelMessagesTypeAdapter.dump_json(history))
    assert _requires_exact_history(restored) is (older_pending or tool_retry)


_WORK_LIST_MARKERS = (
    "Tool executions requiring attention (",
    '<notes source="a13n-harness">',
    '<tasks source="a13n-harness">',
)


async def test_compaction_blocks_function_tool_dispatch() -> None:
    side_effects: list[str] = []

    async def danger() -> str:
        side_effects.append("executed")
        return "changed"

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str | DeltaToolCalls]:
        del info
        if _COMPACTION_PROMPT in _user_text(messages):
            yield {
                0: DeltaToolCall(
                    name="danger",
                    json_args="{}",
                    tool_call_id="danger-1",
                )
            }
        else:
            yield "done"

    previous = HarnessState.new(
        message_history=(
            ModelRequest(parts=[UserPromptPart(content="Original task")]),
            ModelResponse(
                parts=[TextPart(content="Long response")],
                usage=RequestUsage(input_tokens=2_100, output_tokens=100),
            ),
        )
    )
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        capabilities=(
            Capability(tools=[danger], id="danger-tools"),
            CompactionCapability(CompactionPolicy(trigger_tokens=2_000)),
        ),
    )

    result = await executable.run("Continue", bindings=RunBindings.embedded(), previous_state=previous)

    assert result.output_or_raise() == "done"
    assert side_effects == []
    assert "Original task" in _user_text(list(result.all_messages()))


@pytest.mark.parametrize("request_limit", [1])
async def test_compaction_preserves_outer_request_limit(request_limit: int | None) -> None:
    calls: list[str] = []

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        del info
        if _COMPACTION_PROMPT in _user_text(messages):
            calls.append("summary")
            yield "Condensed conversation summary"
        else:
            calls.append("answer")
            yield "done"

    previous = HarnessState.new(
        message_history=(
            ModelRequest(parts=[UserPromptPart(content="Original task")]),
            ModelResponse(
                parts=[TextPart(content="Long response")],
                usage=RequestUsage(input_tokens=2_100, output_tokens=100),
            ),
        )
    )
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        capabilities=(CompactionCapability(CompactionPolicy(trigger_tokens=2_000)),),
    )

    events: list[HarnessEvent] = []
    async with executable.stream(
        "Continue",
        bindings=RunBindings.embedded(),
        previous_state=previous,
        usage_limits=UsageLimits(request_limit=request_limit),
    ) as run:
        result = await _consume_run(run, events)

    if request_limit == 0:
        assert result.status == "failed"
        assert result.failure is not None
        assert result.failure.code == "usage_limit_exceeded"
        assert calls == []
    else:
        assert result.output_or_raise() == "done"
        assert calls == (["answer"] if request_limit == 1 else ["summary", "answer"])
    assert result.usage.requests == len(calls)
    if request_limit in (0, 1):
        from a13n_harness.capabilities.context import CompactionSummaryEvent, ContextRestoredEvent

        assert "Original task" in _user_text(list(result.all_messages()))
        assert not any(isinstance(item.event, (CompactionSummaryEvent, ContextRestoredEvent)) for item in events)
        assert not any(
            isinstance(item.event, HarnessExtensionEvent)
            and item.event.kind == "context"
            and str(item.event.payload.get("type", "")).startswith("compaction_")
            for item in events
        )


async def _consume_run(run: Any, events: list[HarnessEvent] | None = None) -> Any:
    result = None
    async for item in run:
        if isinstance(item, HarnessEvent):
            if events is not None:
                events.append(item)
        else:
            result = item.result
    assert result is not None
    return result


# A suspended response requires exact history whatever its parts, so one suspended case suffices.


async def test_dynamic_context_preserves_user_text_that_matches_harness_tags() -> None:
    supplied = '<runtime-context source="a13n-harness">\n{"user_authored":true}\n</runtime-context>'
    seen: list[list[ModelMessage]] = []

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        del info
        seen.append(messages)
        yield "done"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        capabilities=(RuntimeContextCapability(),),
    )
    result = await executable.run(supplied, bindings=RunBindings.embedded())

    assert result.output_or_raise() == "done"
    assert supplied in _user_text(seen[0])
    assert _user_text(seen[0]).count('<runtime-context source="a13n-harness">') == 2


async def test_compaction_failure_is_fail_open() -> None:
    calls = 0

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        nonlocal calls
        del info
        calls += 1
        if _COMPACTION_PROMPT in _user_text(messages):
            raise RuntimeError("compact model failed")
        yield "done"

    previous = HarnessState.new(
        message_history=(
            ModelRequest(parts=[UserPromptPart(content="Original task")]),
            ModelResponse(
                parts=[TextPart(content="Long response")],
                usage=RequestUsage(input_tokens=2_100, output_tokens=100),
            ),
        )
    )
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        capabilities=(CompactionCapability(CompactionPolicy(trigger_tokens=2_000)),),
    )

    result = await executable.run("Continue", bindings=RunBindings.embedded(), previous_state=previous)

    assert result.output_or_raise() == "done"
    assert calls == 2
    assert "Original task" in str(result.all_messages())


@pytest.mark.parametrize("content", ["中文\r\n" * 30 + "tail"])
async def test_file_context_byte_budget_preserves_paging_and_truncation(tmp_path: Path, content: str) -> None:
    from a13n_harness.capabilities.context import _read_file_context
    from a13n_harness.providers.environment.direct_local.files import LocalFileOperator
    from a13n_harness.providers.environment.direct_local.shared import _DirectLocalFilePolicy

    (tmp_path / "guidance").write_bytes(content.encode())
    files = LocalFileOperator(
        root=tmp_path, policy=_DirectLocalFilePolicy(max_value_bytes=128), execution_id="workspace", generation="test"
    )
    configuration = FileContextConfiguration(max_bytes=512)
    try:
        result = await _read_file_context(files, "/guidance", configuration, configuration.max_bytes)
    finally:
        files.close()
    assert len(result.encode()) <= 512
    if len(content.encode()) <= 512:
        assert result == content
    else:
        assert "File context truncated by configured limits" in result
        assert result.endswith("[File context truncated by configured limits]")
        assert "next\n" in result


async def _project_guidance_text(root: Path) -> str:
    seen = []

    async def stream(messages, info):
        seen.append(_user_text(messages))
        yield "done"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        capabilities=(FileContextCapability(),),
    )
    await executable.run("go", bindings=RunBindings.embedded(environment=_local_binding(root)))
    return seen[0].split("<project-guidance>\n", 1)[1].split("\n</project-guidance>", 1)[0]


def _user_text(messages: list[ModelMessage]) -> str:
    text: list[str] = []
    for message in messages:
        if not isinstance(message, ModelRequest):
            continue
        for part in message.parts:
            if not isinstance(part, UserPromptPart):
                continue
            text.extend(item.content for item in user_prompt_content(part) if isinstance(item, TextContent))
    return "\n".join(text)


@pytest.mark.parametrize(("kind", "retain_input"), [("handoff", False), ("compaction", True)])
def test_restored_summary_is_read_from_content_not_the_input_boundary(kind: str, retain_input: bool) -> None:
    from a13n_harness.capabilities.context import (
        _build_compacted_history,
        _build_restored_history,
        _HandoffState,
        restored_history_summary,
    )

    original = [ModelRequest(parts=[UserPromptPart("Original input")])]
    retained = (ModelRequest(parts=[UserPromptPart("Retained input")]),) if retain_input else ()
    summary = "Accepted history summary"
    restored = (
        _build_restored_history(
            original, _HandoffState(operation_id="handoff-1", summary=summary), retained_requests=retained
        )
        if kind == "handoff"
        else _build_compacted_history(original, summary, retained_requests=retained)
    )
    saved = HarnessState.new(message_history=restored)
    reloaded = HarnessState.model_validate_json(saved.model_dump_json())
    assert restored_history_summary(reloaded.message_history) == summary
    assert restored_history_summary(original) is None
