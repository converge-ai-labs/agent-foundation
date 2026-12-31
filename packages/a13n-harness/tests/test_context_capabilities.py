from __future__ import annotations

import asyncio
import base64
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from copy import deepcopy
from itertools import pairwise
from pathlib import Path
from typing import Any

import pytest
from a13n_harness import AgentSpec as HarnessAgentSpec
from a13n_harness import (
    DeferredToolResume,
    HarnessBuilder,
    HarnessEvent,
    HarnessExtensionEvent,
    HarnessModelCharacteristics,
    HarnessState,
    ModelCapability,
    ModelRecoveryPolicy,
    RunBindings,
)
from a13n_harness._context_history import (
    _COMPACTION_PROMPT,
    _previous_assistant_reference,
)
from a13n_harness.capabilities import (
    CodeActCapability,
    CompactionCapability,
    CompactionPolicy,
    FileContextCapability,
    FileContextConfiguration,
    HandoffCapability,
    HandoffConfiguration,
    RuntimeContextCapability,
    RuntimeContextConfiguration,
    WorkingStateCapability,
    WorkspaceOutlineCapability,
    WorkspaceOutlineConfiguration,
)
from a13n_harness.capabilities.tool_execution import ToolExecutionCapability
from a13n_harness.content import request_input_content
from a13n_harness.environment import (
    EnvironmentAction,
    EnvironmentMount,
    EnvironmentPermissionSet,
)
from a13n_harness.environment.advanced import (
    create_environment_runtime,
)
from a13n_harness.events import InputTextEvent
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
from a13n_harness.state import AgentContextStateSnapshot, CapabilityState
from a13n_harness.tool_execution import ToolExecutionRuntime
from pydantic_ai import ModelRetry, PydanticAIDeprecationWarning, Tool
from pydantic_ai.agent.spec import AgentSpec
from pydantic_ai.capabilities import Capability
from pydantic_ai.messages import (
    BinaryContent,
    FunctionToolResultEvent,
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
from pydantic_ai.models.anthropic import AnthropicModel
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, DeltaToolCalls, FunctionModel
from pydantic_ai.models.openai import OpenAIChatModel, OpenAIResponsesModel
from pydantic_ai.providers.anthropic import AnthropicProvider
from pydantic_ai.providers.openai import OpenAIProvider
from pydantic_ai.usage import RequestUsage, UsageLimits

from .environment_helpers import DeferredDirectLocalSource, DirectLocalSource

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
                working_directory=(root / default_working_directory.lstrip("/")).as_posix()
                if default_working_directory
                else None,
            )
        },
        default_mount="local",
    )


def test_agent_spec_model_config_derives_context_capability_thresholds() -> None:
    spec = HarnessAgentSpec(
        model_characteristics=HarnessModelCharacteristics(
            capabilities=frozenset(
                {
                    ModelCapability.IMAGE_UNDERSTANDING,
                    ModelCapability.VIDEO_UNDERSTANDING,
                    ModelCapability.AUDIO_UNDERSTANDING,
                }
            ),
            context_window_tokens=200_000,
            proactive_context_management_threshold=0.65,
            compact_threshold=0.90,
        ),
    )
    executable = HarnessBuilder().build(
        spec,
        output_type=str,
        model=FunctionModel(lambda messages, info: ModelResponse(parts=[TextPart("done")])),
        capabilities=(HandoffCapability(), CompactionCapability()),
    )
    leaves: list[Any] = []
    executable._agent.root_capability.apply(leaves.append)
    handoff = next(capability for capability in leaves if isinstance(capability, HandoffCapability))
    compaction = next(capability for capability in leaves if isinstance(capability, CompactionCapability))

    assert spec.model_characteristics is not None
    dumped_configuration = spec.model_dump(mode="json", by_alias=True)["model_characteristics"]
    assert dumped_configuration["context_window_tokens"] == 200_000
    assert set(dumped_configuration["capabilities"]) == {
        "image_understanding",
        "video_understanding",
        "audio_understanding",
    }
    schema = HarnessAgentSpec.model_json_schema_with_capabilities()
    assert "model_characteristics" in schema["properties"]
    assert set(schema["$defs"]["ModelCapability"]["enum"]) == {
        "image_understanding",
        "video_understanding",
        "audio_understanding",
        "document_understanding",
    }
    assert handoff.configuration.include_summary_reminder
    assert handoff.configuration.summary_reminder_tokens == 130_000
    assert compaction.policy is None


def test_handoff_model_config_distinguishes_unknown_context_from_disabled_reminder() -> None:
    cases = (
        (HarnessModelCharacteristics(), True, 0),
        (
            HarnessModelCharacteristics(
                context_window_tokens=200_000,
                proactive_context_management_threshold=None,
            ),
            True,
            None,
        ),
    )
    for model_characteristics, expected_enabled, expected_tokens in cases:
        executable = HarnessBuilder().build(
            HarnessAgentSpec(model_characteristics=model_characteristics),
            output_type=str,
            model=FunctionModel(lambda messages, info: ModelResponse(parts=[TextPart("done")])),
            capabilities=(HandoffCapability(),),
        )
        leaves: list[Any] = []
        executable._agent.root_capability.apply(leaves.append)
        handoff = next(capability for capability in leaves if isinstance(capability, HandoffCapability))

        assert handoff.configuration.include_summary_reminder is expected_enabled
        assert handoff.configuration.summary_reminder_tokens == expected_tokens


def test_explicit_context_capability_thresholds_override_agent_model_config() -> None:
    spec = HarnessAgentSpec(
        model_characteristics=HarnessModelCharacteristics(context_window_tokens=200_000),
    )
    executable = HarnessBuilder().build(
        spec,
        output_type=str,
        model=FunctionModel(lambda messages, info: ModelResponse(parts=[TextPart("done")])),
        capabilities=(
            HandoffCapability(HandoffConfiguration(summary_reminder_tokens=12_345)),
            CompactionCapability(CompactionPolicy(trigger_tokens=23_456)),
        ),
    )
    leaves: list[Any] = []
    executable._agent.root_capability.apply(leaves.append)
    handoff = next(capability for capability in leaves if isinstance(capability, HandoffCapability))
    compaction = next(capability for capability in leaves if isinstance(capability, CompactionCapability))

    assert handoff.configuration.summary_reminder_tokens == 12_345
    assert compaction.policy == CompactionPolicy(trigger_tokens=23_456)


@pytest.mark.parametrize("native_history", [False, True])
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
                            "files_to_inspect": [{"alias": "local", "path": 'src/<unsafe>&"file.py'}],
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


async def test_handoff_retains_run_notice_state_and_points_to_queries_after_history_replacement() -> None:
    calls: list[list[ModelMessage]] = []

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str | DeltaToolCalls]:
        del info
        calls.append(messages)
        returns = [
            part
            for message in messages
            if isinstance(message, ModelRequest)
            for part in message.parts
            if isinstance(part, ToolReturnPart)
        ]
        if not returns and len(calls) == 1:
            yield {
                0: DeltaToolCall(
                    name="note_write",
                    json_args=json.dumps({"key": "decision", "value": "Keep current state"}),
                    tool_call_id="note-before-handoff",
                )
            }
        elif len(calls) == 2:
            yield {
                0: DeltaToolCall(
                    name="summarize",
                    json_args=json.dumps({"content": "Continue after the explicit handoff."}),
                    tool_call_id="handoff-after-note",
                )
            }
        else:
            yield "done"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        capabilities=(HandoffCapability(), WorkingStateCapability()),
    )
    result = await executable.run("Track and continue", bindings=RunBindings.embedded())

    assert result.output_or_raise() == "done"
    assert len(calls) == 3
    restored_text = _user_text(calls[-1])
    assert '<notes source="a13n-harness">' not in restored_text
    assert "note_get() lists note keys" in restored_text
    assert "note-before-handoff" not in str(calls[-1])


async def test_handoff_preserves_structured_multimodal_original_request(png_image_bytes: bytes) -> None:
    calls: list[list[ModelMessage]] = []
    image = BinaryContent(data=png_image_bytes, media_type="image/png")

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str | DeltaToolCalls]:
        calls.append(messages)
        if len(calls) == 1:
            yield {
                0: DeltaToolCall(
                    name="summarize",
                    json_args=json.dumps({"content": "Continue with the supplied image"}),
                    tool_call_id="summary-multimodal-1",
                )
            }
        else:
            del info
            yield "done"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        capabilities=(HandoffCapability(),),
    )
    result = await executable.run(
        ("Describe the image", image),
        bindings=RunBindings.embedded(),
    )

    assert result.output_or_raise() == "done"
    restored_contents = [
        part.content
        for message in calls[1]
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, UserPromptPart)
        and not isinstance(part.content, str)
        and any(isinstance(item, BinaryContent) for item in part.content)
    ]
    assert len(restored_contents) == 1
    restored = restored_contents[0]
    assert "Describe the image" in restored
    restored_image = next(item for item in restored if isinstance(item, BinaryContent))
    assert restored_image.data == image.data
    assert restored_image.media_type == image.media_type
    assert result.state is not None
    assert base64.urlsafe_b64encode(image.data).decode() in result.state.model_dump_json()


async def test_handoff_replays_delivered_multimodal_steering_in_order(png_image_bytes: bytes) -> None:
    started = asyncio.Event()
    release = asyncio.Event()
    calls: list[list[ModelMessage]] = []
    image = BinaryContent(data=png_image_bytes, media_type="image/png")

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str | DeltaToolCalls]:
        del info
        calls.append(messages)
        if len(calls) == 1:
            started.set()
            await release.wait()
            yield "Acknowledged"
        elif len(calls) == 2:
            yield {
                0: DeltaToolCall(
                    name="summarize",
                    json_args=json.dumps({"content": "Continue implementation."}),
                    tool_call_id="handoff-steering",
                )
            }
        else:
            yield "done"

    executable = HarnessBuilder().build(
        HarnessAgentSpec(system_prompt="Keep the real system prompt."),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        capabilities=(HandoffCapability(),),
    )
    previous = HarnessState.new(
        message_history=(
            ModelRequest(parts=[UserPromptPart("Previous run input")]),
            ModelResponse(parts=[TextPart("Previous answer")]),
        )
    )
    events: list[HarnessEvent] = []
    async with executable.stream(
        "Initial current task", bindings=RunBindings.embedded(), previous_state=previous
    ) as run:
        consumer = asyncio.create_task(_consume_run(run, events))
        await started.wait()
        await run.steer(("Do not deploy; follow this image", image))
        pending_state = await run.export_state()
        assert len(pending_state.agent_context_state.entries["a13n.steering"].data["retained_requests"]) == 1
        release.set()
        result = await asyncio.wait_for(consumer, timeout=2)

    assert result.output_or_raise() == "done"
    assert len(calls) == 3
    restored_text = _user_text(calls[-1])
    assert "Previous run input" not in restored_text
    assert restored_text.count("Initial current task") == 1
    assert restored_text.count("Do not deploy; follow this image") == 1
    assert restored_text.index("Continue implementation.") < restored_text.index("Initial current task")
    assert restored_text.index("Initial current task") < restored_text.index("Do not deploy;")
    assert "Keep the real system prompt." in str(calls[-1])
    assert "Placeholder system prompt" not in str(calls[-1])
    restored_images = [
        item
        for message in calls[-1]
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, UserPromptPart) and not isinstance(part.content, str)
        for item in part.content
        if isinstance(item, BinaryContent)
    ]
    assert restored_images == [image]
    assert result.state is not None
    assert "Do not deploy; follow this image" in _user_text(list(result.state.message_history))
    # Restoring history is not another input delivery, even when it retains steering.
    fresh = [
        item.event.content
        for item in events
        if isinstance(item.event, InputTextEvent) and item.event.source == "user" and item.event.metadata.display
    ]
    assert fresh == ["Initial current task"]
    from pydantic_ai.messages import EnqueuedMessagesEvent

    assert sum(isinstance(item.event, EnqueuedMessagesEvent) for item in events) == 1
    restored = [
        content
        for message in result.state.message_history
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, UserPromptPart)
        for content in user_prompt_content(part)
        if isinstance(content, TextContent)
    ]
    summary = next(content for content in restored if "# Context Summary" in content.content)
    assert summary.metadata["a13n.context"] == "handoff"
    protocol = [content for content in restored if (content.metadata or {}).get("source_id") == "a13n.context.protocol"]
    assert protocol and all(content.metadata["display"] is False for content in protocol)


# tool_choice passes through one settings merge: an absent and an explicit value suffice. CodeAct is independent.
@pytest.mark.parametrize(("tool_choice", "codeact_enabled"), [(None, False), ("auto", True)])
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


@pytest.mark.parametrize("tool_name", ["web_search", "image_generation"])
async def test_compaction_resumes_after_completed_native_tools(tool_name: str) -> None:
    calls: list[list[ModelMessage]] = []

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        del info
        calls.append(deepcopy(messages))
        if _COMPACTION_PROMPT in _user_text(messages):
            yield "Compacted native tool history"
        else:
            yield "done"

    previous = HarnessState.new(
        message_history=(
            ModelRequest(parts=[UserPromptPart("Original long task")]),
            ModelResponse(
                parts=[
                    NativeToolCallPart(tool_name, {}, tool_call_id="native-1"),
                    NativeToolReturnPart(tool_name, "Native result", tool_call_id="native-1"),
                ],
            ),
            ModelRequest(parts=[UserPromptPart("Follow up after the native tool")]),
            ModelResponse(
                parts=[TextPart("Previous ordinary answer")],
                usage=RequestUsage(input_tokens=320_000, output_tokens=100),
            ),
        )
    )
    executable = HarnessBuilder().build(
        HarnessAgentSpec(
            model_characteristics=HarnessModelCharacteristics(context_window_tokens=350_000, compact_threshold=0.9)
        ),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        capabilities=(CompactionCapability(), RuntimeContextCapability()),
    )
    result = await executable.run("Continue", bindings=RunBindings.embedded(), previous_state=previous)

    assert result.output_or_raise() == "done"
    assert len(calls) == 2
    assert calls[0][: len(previous.message_history)] == list(previous.message_history)
    assert _COMPACTION_PROMPT in _user_text(calls[0])
    assert _COMPACTION_PROMPT not in _user_text(calls[1])
    assert "Original long task" not in _user_text(calls[1])
    assert '<runtime-context source="a13n-harness">' in _user_text(calls[1])
    assert result.state is not None
    assert any(
        isinstance(message, ModelResponse)
        and message.metadata == {"keep": "compact"}
        and any(
            isinstance(part, TextPart) and part.content == "Compacted native tool history" for part in message.parts
        )
        for message in result.state.message_history
    )
    assert not any(
        isinstance(part, NativeToolCallPart | NativeToolReturnPart)
        for message in result.state.message_history
        for part in message.parts
    )


async def test_compaction_resumes_after_codeact_rejects_a_streamed_tool_batch() -> None:
    compactions = 0
    ordinary = 0
    executed: list[str] = []
    requests: list[list[ModelMessage]] = []
    old_history = "Synthetic historical context. " * 10_000

    class UsageModel(FunctionModel):
        @asynccontextmanager
        async def request_stream(self, messages, model_settings, model_request_parameters, run_context=None):
            first_request = ordinary == 0
            async with super().request_stream(
                messages, model_settings, model_request_parameters, run_context
            ) as response:
                # FunctionModel streams do not estimate input usage from their messages.
                if first_request:
                    response.usage.input_tokens = 21_000
                yield response

    def inspect_sample() -> str:
        executed.append("inspected")
        return "Synthetic sample result"

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str | DeltaToolCalls]:
        nonlocal compactions, ordinary
        del info
        requests.append(deepcopy(messages))
        if _COMPACTION_PROMPT in _user_text(messages):
            compactions += 1
            assert executed == []
            assert any(
                isinstance(part, UserPromptPart) and "only executable tool call" in str(part.content)
                for message in messages
                for part in message.parts
            )
            assert {
                part.tool_call_id
                for message in messages
                for part in message.parts
                if isinstance(part, ToolReturnPart) and part.outcome == "interrupted"
            } == {"rejected-code", "rejected-inspection"}
            yield "Summary: inspect the synthetic sample. The rejected tool batch was not executed."
            return
        ordinary += 1
        if ordinary == 1:
            yield {
                0: DeltaToolCall(
                    name="run_code", json_args='{"code":"inspect_sample()"}', tool_call_id="rejected-code"
                ),
                1: DeltaToolCall(name="inspect_sample", json_args="{}", tool_call_id="rejected-inspection"),
            }
        elif ordinary == 2:
            yield {0: DeltaToolCall(name="inspect_sample", json_args="{}", tool_call_id="accepted-inspection")}
        else:
            yield "done"

    previous = HarnessState.new(
        message_history=(
            ModelRequest(parts=[UserPromptPart(old_history)]),
            # Usage is first reported by the rejected streamed response below.
            ModelResponse(parts=[TextPart("Earlier answer")]),
        )
    )
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=UsageModel(stream_function=stream),
        capabilities=(
            CodeActCapability(),
            Capability(id="sample", tools=[inspect_sample]),
            CompactionCapability(CompactionPolicy(trigger_tokens=20_000)),
        ),
    )
    result = await executable.run("Continue the inspection", bindings=RunBindings.embedded(), previous_state=previous)
    assert result.output_or_raise() == "done"
    assert compactions == 1
    assert executed == ["inspected"]
    assert ordinary == 3
    assert old_history not in _user_text(requests[-1])
    assert result.state is not None
    restored = HarnessState.model_validate_json(result.state.model_dump_json())
    resumed = await executable.run("Continue again", bindings=RunBindings.embedded(), previous_state=restored)
    assert resumed.output_or_raise() == "done"
    assert compactions == 1
    assert executed == ["inspected"]
    assert old_history not in _user_text(requests[-1])


async def test_compaction_after_restore_uses_native_repair_of_older_function_calls() -> None:
    requests: list[list[ModelMessage]] = []
    old_history = "Synthetic historical context. " * 10_000

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        del info
        requests.append(deepcopy(messages))
        if _COMPACTION_PROMPT in _user_text(messages):
            assert any(
                isinstance(part, ToolReturnPart)
                and part.tool_call_id == "older-pending"
                and part.outcome == "interrupted"
                for message in messages
                for part in message.parts
            )
            yield "Summary: the older tool call was interrupted."
        else:
            yield "done"

    previous = HarnessState.new(
        message_history=(
            ModelRequest(parts=[UserPromptPart(old_history)]),
            ModelResponse(parts=[ToolCallPart("lookup", {}, tool_call_id="older-pending")]),
            ModelRequest(parts=[UserPromptPart("Continue after the interruption")]),
            ModelResponse(parts=[TextPart("Earlier answer")], usage=RequestUsage(input_tokens=21_000)),
        )
    )
    restored = HarnessState.model_validate_json(previous.model_dump_json())
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        capabilities=(CompactionCapability(CompactionPolicy(trigger_tokens=20_000)),),
    )
    result = await executable.run("Continue", bindings=RunBindings.embedded(), previous_state=restored)

    assert result.output_or_raise() == "done"
    assert len(requests) == 2
    assert _COMPACTION_PROMPT in _user_text(requests[0])
    assert old_history not in _user_text(requests[-1])


def test_model_retry_retires_only_the_rejected_tool_batch() -> None:
    for older_pending in (False, True):
        for tool_retry in (False, True):
            for native in (False, True):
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
                if native:
                    retry = (
                        ToolReturnPart("lookup", "Retry the response", "rejected-lookup", outcome="retried")
                        if tool_retry
                        else RetryFeedbackPart("Retry the response", retry=RetryInfo(cause="model_retry"))
                    )
                else:
                    with pytest.warns(PydanticAIDeprecationWarning, match=r"^`RetryPromptPart` is deprecated"):
                        retry = RetryPromptPart(
                            "Retry the response",
                            tool_name="lookup" if tool_retry else None,
                            tool_call_id="rejected-lookup" if tool_retry else "model-retry",
                        )
                history.extend(
                    [
                        rejected,
                        ModelRequest(parts=[retry]),
                        ModelResponse(parts=[ToolCallPart("lookup", {}, tool_call_id="later-call")]),
                        ModelRequest(parts=[ToolReturnPart("lookup", "done", tool_call_id="later-call")]),
                    ]
                )
                # This raw-history guard does not perform Pydantic AI's outgoing/start-of-run repair.
                # Serialization alone also leaves the calls unchanged; actual Run restoration repairs older calls.
                before = ModelMessagesTypeAdapter.dump_json(history)
                assert _requires_exact_history(history) is (older_pending or tool_retry)
                assert ModelMessagesTypeAdapter.dump_json(history) == before
                restored = ModelMessagesTypeAdapter.validate_json(before)
                assert _requires_exact_history(restored) is (older_pending or tool_retry)


@pytest.mark.parametrize("native_completed", [False, True])
def test_model_retry_preserves_unresolved_native_tools(native_completed: bool) -> None:
    history: list[ModelMessage] = [
        ModelResponse(
            parts=[
                NativeToolCallPart("web_search", {}, tool_call_id="native-call"),
                *(
                    [NativeToolReturnPart("web_search", "result", tool_call_id="native-call")]
                    if native_completed
                    else []
                ),
                ToolCallPart("lookup", {}, tool_call_id="rejected-call"),
            ]
        ),
        ModelRequest(parts=[RetryFeedbackPart("Retry the response", retry=RetryInfo(cause="model_retry"))]),
    ]

    assert _requires_exact_history(history) is (not native_completed)


def test_model_retry_before_a_response_keeps_pending_calls() -> None:
    history: list[ModelMessage] = [
        ModelResponse(parts=[ToolCallPart("lookup", {}, tool_call_id="pending-call")]),
        ModelRequest(parts=[UserPromptPart("Another input")]),
        ModelRequest(
            parts=[RetryFeedbackPart("Retry before requesting a response", retry=RetryInfo(cause="model_retry"))]
        ),
    ]

    assert _requires_exact_history(history)


async def test_compaction_preserves_native_provider_cache_prefixes() -> None:
    calls = []

    class RecordingModel(FunctionModel):
        @asynccontextmanager
        async def request_stream(self, messages, model_settings, model_request_parameters, run_context=None):
            calls.append((deepcopy(messages), deepcopy(model_settings), deepcopy(model_request_parameters)))
            async with super().request_stream(
                messages, model_settings, model_request_parameters, run_context
            ) as response:
                yield response

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str | DeltaToolCalls]:
        del info
        if _COMPACTION_PROMPT in _user_text(messages):
            yield "Summary: continue the requested work."
        elif len(calls) == 1:
            yield {
                0: DeltaToolCall(
                    name="note_write",
                    json_args=json.dumps({"key": "decision", "value": "Keep the decision"}),
                    tool_call_id="cache-note",
                )
            }
        else:
            yield "Ordinary answer."

    model = RecordingModel(stream_function=stream)

    def build(threshold: int):
        return HarnessBuilder().build(
            HarnessAgentSpec(system_prompt="Stable system prompt.", instructions="Stable instructions."),
            output_type=str,
            model=model,
            capabilities=(
                WorkingStateCapability(),
                CompactionCapability(CompactionPolicy(trigger_tokens=threshold)),
            ),
        )

    first = await build(1000000).run("First input.", bindings=RunBindings.embedded())
    assert first.output_or_raise() == "Ordinary answer."
    second = await build(1).run("Continue.", previous_state=first.state, bindings=RunBindings.embedded())
    assert second.output_or_raise() == "Ordinary answer."
    assert len(calls) == 4
    assert _COMPACTION_PROMPT in _user_text(calls[2][0])

    chat = OpenAIChatModel("gpt-4.1", provider=OpenAIProvider(api_key="test-only"))
    responses = OpenAIResponsesModel("gpt-4.1", provider=OpenAIProvider(api_key="test-only"))
    claude = AnthropicModel("claude-sonnet-4-6", provider=AnthropicProvider(api_key="test-only"))
    projections = []
    for messages, settings, parameters in calls[:3]:
        settings = settings or {}
        chat_messages = await chat._map_messages(messages, parameters, model_settings=settings)
        responses_instructions, responses_messages = await responses._map_messages(messages, settings, parameters)
        claude_system, claude_messages = await claude._map_message(messages, parameters, settings)
        claude_tools = claude._prepare_tools_and_tool_choice(settings, parameters)
        projections.append((chat_messages, responses_messages, claude_messages))
        if len(projections) == 1:
            stable = (responses_instructions, claude_system, claude_tools, parameters.function_tools, settings)
        else:
            assert (responses_instructions, claude_system, claude_tools, parameters.function_tools, settings) == stable
    for previous, current in pairwise(projections):
        for prefix, extended in zip(previous, current, strict=True):
            assert extended[: len(prefix)] == prefix


def test_previous_assistant_reference_is_bounded_with_head_and_tail() -> None:
    visible = "h" * 24_000 + "removed" * 1_000 + "t" * 6_000
    reference = _previous_assistant_reference(
        [
            ModelResponse(parts=[TextPart(content="older")]),
            ModelResponse(
                parts=[TextPart(content=visible), ToolCallPart(tool_name="ignored", args={}, tool_call_id="1")]
            ),
            ModelRequest(parts=[UserPromptPart(content="select 1")]),
        ]
    )

    assert reference is not None
    assert reference.startswith("h" * 24_000)
    assert "[... 7000 chars truncated from previous assistant response ...]" in reference
    assert reference.endswith("t" * 6_000)
    assert "removed" not in reference


async def test_compaction_retains_only_applied_inputs_from_the_current_logical_run() -> None:
    started = asyncio.Event()
    release = asyncio.Event()
    phase = "steer"
    calls: list[tuple[list[ModelMessage], AgentInfo]] = []

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        calls.append((messages, info))
        if phase == "steer" and len(calls) == 1:
            started.set()
            await release.wait()
            yield "first response"
        elif _COMPACTION_PROMPT in _user_text(messages):
            yield "Retained compact summary"
        else:
            yield "done"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        capabilities=(CompactionCapability(CompactionPolicy(trigger_tokens=1_000)),),
    )
    async with executable.stream("Initial task", bindings=RunBindings.embedded()) as run:
        consumer = asyncio.create_task(_consume_run(run))
        await started.wait()
        enqueue_id = await run.steer(("Steer toward the new requirement",))
        accepted_state = await run.export_state()
        accepted = accepted_state.agent_context_state.entries["a13n.steering"].data["retained_requests"]
        assert len(accepted) == 1
        release.set()
        first = await asyncio.wait_for(consumer, timeout=2)

    assert enqueue_id
    assert first.state is not None
    retained_state = first.state.agent_context_state
    retained = retained_state.entries["a13n.steering"].data["retained_requests"]
    assert len(retained) == 2

    previous = HarnessState(
        schema_version="1",
        thread_id=first.state.thread_id,
        message_history=(
            ModelRequest(parts=[UserPromptPart(content="History to summarize")]),
            ModelResponse(
                parts=[TextPart(content="Previous response")],
                usage=RequestUsage(input_tokens=1_100, output_tokens=100),
            ),
        ),
        agent_context_state=retained_state,
        environment_states=first.state.environment_states,
    )
    phase = "compact"
    calls.clear()
    events: list[HarnessEvent] = []
    async with executable.stream("Next request", bindings=RunBindings.embedded(), previous_state=previous) as run:
        result = await _consume_run(run, events)
    fresh = [
        item.event.content
        for item in events
        if isinstance(item.event, InputTextEvent) and item.event.source == "user" and item.event.metadata.display
    ]
    assert fresh == ["Next request"]

    assert result.output_or_raise() == "done"
    assert len(calls) == 2
    final_text = _user_text(calls[-1][0])
    assert "Retained compact summary" in str(calls[-1][0])
    assert "Initial task" not in final_text
    assert "Steer toward the new requirement" not in final_text
    assert "Next request" in final_text


_WORK_LIST_MARKERS = (
    "Tool executions requiring attention (",
    '<notes source="a13n-harness">',
    '<tasks source="a13n-harness">',
)


async def test_unapplied_steering_is_redelivered_across_model_recovery() -> None:
    started = asyncio.Event()
    release = asyncio.Event()
    calls: list[list[ModelMessage]] = []

    runtime = ToolExecutionRuntime()
    bindings = RunBindings.embedded(tool_execution=runtime)

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        del info
        calls.append(messages)
        if len(calls) == 1:
            started.set()
            await release.wait()
            raise ConnectionResetError("stream disconnected before steering delivery")
        yield "done"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        capabilities=(ToolExecutionCapability(), WorkingStateCapability()),
        model_recovery=ModelRecoveryPolicy(
            enabled=True,
            max_attempts=2,
            backoff_initial_seconds=0,
            backoff_max_seconds=0,
        ),
    )

    async with executable.stream("initial", bindings=bindings) as run:
        consumer = asyncio.create_task(_consume_run(run))
        await started.wait()
        enqueue_id = await run.steer("recover this steering input")
        release.set()
        result = await asyncio.wait_for(consumer, timeout=2)

    assert enqueue_id
    assert result.output_or_raise() == "done"
    assert len(calls) == 2
    for marker in _WORK_LIST_MARKERS:
        assert _user_text(calls[0]).count(marker) == 1
        # Recovery can merge the original input and its committed overlay into the retry request.
        assert _user_text(calls[1]).count(marker) == 1
    await runtime.close()
    assert _user_text(calls[1]).count("recover this steering input") == 1


async def test_model_retry_keeps_exactly_one_initial_work_list() -> None:
    requests = []

    async def model(messages, info):
        requests.append(deepcopy(messages))
        yield "retry me" if len(requests) == 1 else "done"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=model),
        capabilities=(ToolExecutionCapability(), WorkingStateCapability()),
    )

    @executable._agent.output_validator
    def validate_answer(answer: str) -> str:
        if answer != "done":
            raise ModelRetry("Return the final answer")
        return answer

    runtime = ToolExecutionRuntime()
    try:
        result = await executable.run("Start", bindings=RunBindings.embedded(tool_execution=runtime))
        assert result.output_or_raise() == "done"
        assert len(requests) == 2
        assert "Return the final answer" in str(requests[1][-1])
        for request in requests:
            for marker in _WORK_LIST_MARKERS:
                assert _user_text(request).count(marker) == 1
    finally:
        await runtime.close()


async def test_compaction_preserves_new_message_boundary_across_same_run_steering() -> None:
    first_ordinary_started = asyncio.Event()
    release_first_ordinary = asyncio.Event()
    calls: list[tuple[list[ModelMessage], AgentInfo]] = []
    compact_calls = 0
    ordinary_calls = 0

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        nonlocal compact_calls, ordinary_calls
        calls.append((messages, info))
        if _COMPACTION_PROMPT in _user_text(messages):
            compact_calls += 1
            yield f"compact-summary-{compact_calls}"
            return
        ordinary_calls += 1
        if ordinary_calls == 1:
            first_ordinary_started.set()
            await release_first_ordinary.wait()
            yield "first ordinary response"
            return
        yield "done"

    runtime = ToolExecutionRuntime()
    bindings = RunBindings.embedded(tool_execution=runtime)
    previous = HarnessState.new(
        message_history=(
            ModelRequest(parts=[UserPromptPart(content="old request")]),
            ModelResponse(
                parts=[TextPart(content="old response")],
                usage=RequestUsage(input_tokens=10, output_tokens=1),
            ),
        )
    )
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        capabilities=(
            CompactionCapability(CompactionPolicy(trigger_tokens=1)),
            WorkingStateCapability(),
            ToolExecutionCapability(),
        ),
    )

    async with executable.stream(
        "initial-current-input",
        bindings=bindings,
        previous_state=previous,
    ) as run:
        consumer = asyncio.create_task(_consume_run(run))
        await first_ordinary_started.wait()
        enqueue_id = await run.steer("current-steering-input")
        release_first_ordinary.set()
        result = await asyncio.wait_for(consumer, timeout=2)

    assert enqueue_id
    assert result.output_or_raise() == "done"
    assert len(calls) == 4
    assert compact_calls == 2
    assert ordinary_calls == 2
    new_messages = result.new_messages()
    assert len(new_messages) == 3
    assert new_messages == result.all_messages()[-3:]
    assert isinstance(new_messages[0], ModelRequest)
    assert isinstance(new_messages[1], ModelRequest)
    assert isinstance(new_messages[2], ModelResponse)
    new_user_text = _user_text(list(new_messages))
    assert "initial-current-input" in new_user_text
    assert "current-steering-input" in new_user_text
    native_run_ids = {message.run_id for message in new_messages}
    assert None not in native_run_ids
    assert len(native_run_ids) == 1

    for marker in _WORK_LIST_MARKERS:
        assert marker not in _user_text(calls[0][0])
        assert _user_text(calls[1][0]).count(marker) == 1
        assert marker not in _user_text(calls[3][0])
    resumed = await executable.run("Continue in a new Run", previous_state=result.state, bindings=bindings)
    assert resumed.output_or_raise() == "done" and resumed.run_id != result.run_id
    for marker in _WORK_LIST_MARKERS:
        assert _user_text([calls[-1][0][-1]]).count(marker) == 1
    await runtime.close()


async def test_compaction_clears_output_validators_only_on_the_agent_copy() -> None:
    validated: list[str] = []

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        del info
        if _COMPACTION_PROMPT in _user_text(messages):
            yield "Summary that is not the business output"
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
        capabilities=(CompactionCapability(CompactionPolicy(trigger_tokens=2_000)),),
    )

    @executable._agent.output_validator
    def validate_business_output(output: str) -> str:
        validated.append(output)
        if output != "done":
            raise ModelRetry("not the business output")
        return output

    result = await executable.run("Continue", bindings=RunBindings.embedded(), previous_state=previous)

    assert result.output_or_raise() == "done"
    assert validated == ["done"]
    assert len(executable._agent._output_validators) == 1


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


@pytest.mark.parametrize("request_limit", [0, 1, 2, None])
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


async def test_compaction_leaves_last_request_after_current_run_usage() -> None:
    calls: list[str] = []

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        del info
        if _COMPACTION_PROMPT in _user_text(messages):
            calls.append("summary")
            yield "Condensed conversation summary"
        else:
            calls.append("answer")
            yield "long response " * 2_000 if len(calls) == 1 else "done"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        capabilities=(CompactionCapability(CompactionPolicy(trigger_tokens=2_000)),),
    )

    @executable._agent.output_validator
    def validate_output(output: str) -> str:
        if output != "done":
            raise ModelRetry("Try again")
        return output

    events: list[HarnessEvent] = []
    async with executable.stream(
        "Original task", bindings=RunBindings.embedded(), usage_limits=UsageLimits(request_limit=2)
    ) as run:
        result = await _consume_run(run, events)

    assert result.output_or_raise() == "done"
    assert calls == ["answer", "answer"]
    assert result.usage.requests == 2
    snapshots = [
        item.event.payload
        for item in events
        if isinstance(item.event, HarnessExtensionEvent) and item.event.payload.get("type") == "context_snapshot"
    ]
    assert any(snapshot["request_tokens"] >= 2_000 for snapshot in snapshots)
    assert "Original task" in _user_text(list(result.all_messages()))


async def test_compaction_fails_open_on_blank_summary() -> None:
    calls = 0

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        nonlocal calls
        del info
        calls += 1
        if _COMPACTION_PROMPT in _user_text(messages):
            yield "   "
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
        capabilities=(CompactionCapability(CompactionPolicy(trigger_tokens=2_000)),),
    )

    result = await executable.run("Continue", bindings=RunBindings.embedded(), previous_state=previous)

    assert result.output_or_raise() == "done"
    assert calls == 2
    assert "Original task" in _user_text(list(result.all_messages()))
    assert not any(
        isinstance(message, ModelResponse) and message.metadata == {"keep": "compact"}
        for message in result.all_messages()
    )


@pytest.mark.parametrize("kind", ["handoff", "compaction"])
async def test_handoff_migrates_legacy_v1_state(kind: str) -> None:
    operation_id = f"{kind}-legacy"
    previous = HarnessState.new(
        agent_context_state=AgentContextStateSnapshot(
            entries={
                "a13n.handoff": CapabilityState(
                    version="1",
                    data={
                        "operation_id": operation_id,
                        "summary": "Legacy summary",
                        "files": [],
                        "kind": kind,
                        "preserve_recent_user_turns": 1,
                        "target_tokens": 1_000,
                    },
                )
            }
        )
    )

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        del messages, info
        yield "done"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        capabilities=(HandoffCapability(),),
    )
    result = await executable.run("Continue", bindings=RunBindings.embedded(), previous_state=previous)

    assert result.output_or_raise() == "done"
    assert result.state is not None
    migrated = result.state.agent_context_state.entries["a13n.handoff"].data
    assert "kind" not in migrated
    assert "preserve_recent_user_turns" not in migrated
    assert "target_tokens" not in migrated
    if kind == "compaction":
        assert migrated == {"files": [], "operation_id": None, "summary": None}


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
def test_exact_history_tracks_native_results_without_clearing_other_pending_calls() -> None:
    for native_completed, local_pending, suspended in (
        (False, False, False),
        (False, True, False),
        (True, False, False),
        (True, True, False),
        (True, False, True),
    ):
        response = ModelResponse(
            parts=[
                NativeToolCallPart("web_search", {}, tool_call_id="native-1"),
                *([NativeToolReturnPart("web_search", "result", tool_call_id="native-1")] if native_completed else []),
                *([ToolCallPart("external", {}, tool_call_id="local-1")] if local_pending else []),
            ],
            state="suspended" if suspended else "complete",
        )
        history: list[ModelMessage] = [ModelRequest(parts=[UserPromptPart("start")]), response]

        assert _requires_exact_history(history) is (suspended or local_pending or not native_completed)
        if not suspended:
            history.extend(
                [ModelRequest(parts=[UserPromptPart("follow up")]), ModelResponse(parts=[TextPart("ordinary answer")])]
            )
            assert _requires_exact_history(history) is (local_pending or not native_completed)
            if local_pending:
                history.append(ModelRequest(parts=[ToolReturnPart("external", "done", tool_call_id="local-1")]))
                assert _requires_exact_history(history) is (not native_completed)


async def test_compaction_does_not_estimate_history_without_provider_usage() -> None:
    calls: list[AgentInfo] = []

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        del messages
        calls.append(info)
        yield "done"

    previous = HarnessState.new(
        message_history=(
            ModelRequest(parts=[UserPromptPart(content="x" * 12_000)]),
            ModelResponse(parts=[TextPart(content="response without usage")]),
        )
    )
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        capabilities=(CompactionCapability(CompactionPolicy(trigger_tokens=1)),),
    )

    result = await executable.run("Continue", bindings=RunBindings.embedded(), previous_state=previous)

    assert result.output_or_raise() == "done"
    assert len(calls) == 1
    assert calls[0].model_settings is None or calls[0].model_settings.get("tool_choice") != "none"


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


@pytest.mark.parametrize("line_ending", ["\n", "\r\n"], ids=["lf", "crlf"])
async def test_file_context_reads_short_lines_in_one_bounded_page(
    tmp_path: Path, monkeypatch, line_ending: str
) -> None:
    from a13n_harness.capabilities.context import _read_file_context
    from a13n_harness.providers.environment.direct_local.files import LocalFileOperator
    from a13n_harness.providers.environment.direct_local.shared import _DirectLocalFilePolicy

    content = ("x" * 79 + line_ending) * 1000
    (tmp_path / "guidance").write_text(content, encoding="utf-8", newline="")
    files = LocalFileOperator(
        root=tmp_path,
        policy=_DirectLocalFilePolicy(max_value_bytes=128 * 1024),
        execution_id="workspace",
        generation="test",
    )
    reads = []
    read_text = files.read_text

    async def read(path, **kwargs):
        reads.append(kwargs)
        return await read_text(path, **kwargs)

    monkeypatch.setattr(files, "read_text", read)
    configuration = FileContextConfiguration()
    try:
        assert (
            await _read_file_context(files, (tmp_path / "guidance").as_posix(), configuration, configuration.max_bytes)
            == content
        )
    finally:
        files.close()
    assert len(reads) == 1
    assert reads[0]["line_limit"] == configuration.max_lines_per_file
    assert reads[0]["max_bytes"] == configuration.max_bytes


async def test_file_context_byte_budget_preserves_paging_and_truncation(tmp_path: Path) -> None:
    from a13n_harness.capabilities.context import _read_file_context
    from a13n_harness.providers.environment.direct_local.files import LocalFileOperator
    from a13n_harness.providers.environment.direct_local.shared import _DirectLocalFilePolicy

    files = LocalFileOperator(
        root=tmp_path, policy=_DirectLocalFilePolicy(max_value_bytes=128), execution_id="workspace", generation="test"
    )
    configuration = FileContextConfiguration(max_bytes=512)
    try:
        for content in ("", "tail", "中文\r\n" * 30 + "tail", "😀" * 300 + "\nnext\n"):
            (tmp_path / "guidance").write_bytes(content.encode())
            result = await _read_file_context(
                files, (tmp_path / "guidance").as_posix(), configuration, configuration.max_bytes
            )
            assert len(result.encode()) <= 512
            if len(content.encode()) <= 512:
                assert result == content
            else:
                assert "File context truncated by configured limits" in result
                assert result.endswith("[File context truncated by configured limits]")
                assert "next\n" in result
    finally:
        files.close()


async def test_required_file_context_resolves_a_deferred_directory(tmp_path: Path) -> None:
    (tmp_path / "AGENTS.md").write_text("Required workspace guidance\n", encoding="utf-8")
    source = DeferredDirectLocalSource(tmp_path)
    runtime = create_environment_runtime(mounts={"local": EnvironmentMount(source=source)}, default_mount="local")
    seen: list[list[ModelMessage]] = []

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        seen.append(messages)
        yield "done"

    executable = HarnessBuilder().build(
        HarnessAgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        capabilities=(FileContextCapability(FileContextConfiguration(paths=("AGENTS.md",), required=True)),),
    )
    await executable.run("Inspect", bindings=RunBindings.embedded(environment=runtime))
    assert _user_text(seen[0]).count("Required workspace guidance") == 1
    assert source.ready_calls == 1


async def test_deferred_guidance_capture_uses_live_root_and_replays_like_a_scan(tmp_path: Path, symlink) -> None:
    from a13n_harness.capabilities.context import _render_project_guidance

    captures = {}

    class LazySource(DeferredDirectLocalSource):
        defer_bootstrap = True
        bootstrap_snapshot = None

        def observe_bootstrap(self, key, capture):
            captures[key] = capture

    workspace = tmp_path / "workspace"
    (workspace / ".agents/skills").mkdir(parents=True)
    (workspace / "child").mkdir()
    inside = workspace / "child/AGENTS.md"
    inside.write_text("Internal guidance")
    outside = tmp_path / "external.md"
    outside.write_text("External bootstrap sentinel")
    symlink(workspace / "AGENTS.md", outside)
    source = LazySource(workspace, host_paths=True)
    runtime = create_environment_runtime(mounts={"local": EnvironmentMount(source=source)}, default_mount="local")

    async def stream(messages, info):
        yield "done"

    executable = HarnessBuilder().build(
        HarnessAgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        capabilities=(FileContextCapability(),),
    )
    result = await executable.run("Inspect", bindings=RunBindings.embedded(environment=runtime))
    assert result.output_or_raise() == "done" and source.ready_calls == 0
    async with await source.connector.open() as execution:
        observation = await captures[("project_guidance",)](execution)
        (capture_file,) = (capture for key, capture in captures.items() if key[:2] == ("file", "AGENTS.md"))
        external_file = await capture_file(execution)
        assert external_file.status == "absent" and "External bootstrap sentinel" not in external_file.text
        (workspace / "AGENTS.md").unlink()
        symlink(workspace / "AGENTS.md", inside)
        internal_file = await capture_file(execution)
        assert internal_file.status == "present" and internal_file.text == "Internal guidance"
    assert observation.agents_md == ("child/AGENTS.md",)
    assert observation.skill_directories == (".agents/skills",)
    root = workspace.as_posix()
    replayed = _render_project_guidance(observation, root, alias="local")
    assert f"{root}/.agents/skills" in replayed and f"{root}/child/AGENTS.md" in replayed


async def test_file_context_pre_read_budget_is_utf8_byte_safe(tmp_path: Path) -> None:
    (tmp_path / "AGENTS.md").write_text("😀" * 10_000, encoding="utf-8")
    seen: list[list[ModelMessage]] = []

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        del info
        seen.append(messages)
        yield "done"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        capabilities=(FileContextCapability(FileContextConfiguration(paths=("AGENTS.md",), max_bytes=512)),),
    )
    await executable.run(
        "Inspect",
        bindings=RunBindings.embedded(environment=_local_binding(tmp_path)),
    )

    text = _user_text(seen[0])
    content = text.split('<file alias="local" path="AGENTS.md">', 1)[1].split("</file>", 1)[0]
    assert len(content.strip().encode("utf-8")) <= 512
    assert "File context truncated by configured limits" in content
    assert len(content.split("\n[File context", 1)[0].strip()) <= 127


@pytest.mark.parametrize("root_guidance", [False, True])
async def test_project_guidance_discovers_only_entrypoints_in_the_selected_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, root_guidance: bool
) -> None:
    from a13n_harness.providers.environment.direct_local.files import LocalFileOperator

    workspace = tmp_path / "selected"
    workspace.mkdir()
    (tmp_path / "AGENTS.md").write_text("ANCESTOR BODY")
    if root_guidance:
        (workspace / "AGENTS.md").write_text("ROOT BODY")
    for relative in (".agents/skills", "backend/.agents/skills", "frontend", "backend/deeper", ".hidden"):
        (workspace / relative).mkdir(parents=True, exist_ok=True)
    for relative in ("backend", "frontend", "backend/deeper", ".hidden"):
        (workspace / relative / "AGENTS.md").write_text("CHILD BODY")
    (workspace / "backend/.agents/skills/SKILL.md").write_text("INVALID SKILL BODY")
    reads = []
    read_text = LocalFileOperator.read_text

    async def read(self, path, **kwargs):
        reads.append(path)
        return await read_text(self, path, **kwargs)

    monkeypatch.setattr(LocalFileOperator, "read_text", read)
    seen = []

    async def stream(messages, info):
        seen.append(_user_text(messages))
        assert "<available-skills>" not in (info.instructions or "")
        yield "done"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        capabilities=(FileContextCapability(),),
    )
    await executable.run(
        "Work on backend",
        bindings=RunBindings.embedded(environment=_local_binding(tmp_path, default_working_directory="/selected")),
    )
    text = seen[0]
    payload = json.loads(text.split("<project-guidance>\n", 1)[1].split("\n</project-guidance>", 1)[0].splitlines()[-1])
    assert payload == {
        "alias": "local",
        "agents_md": [(workspace / name / "AGENTS.md").as_posix() for name in ("backend", "frontend")],
        "skill_directories": [(workspace / name / ".agents/skills").as_posix() for name in (".", "backend")],
        "incomplete": False,
    }
    assert ("ROOT BODY" in text) is root_guidance
    assert "ANCESTOR BODY" not in text and "CHILD BODY" not in text and "INVALID SKILL BODY" not in text
    assert reads == [(workspace / "AGENTS.md").as_posix()]


async def test_project_guidance_can_be_disabled_without_disabling_root_contents(tmp_path: Path) -> None:
    (tmp_path / "AGENTS.md").write_text("ROOT BODY")
    (tmp_path / "child").mkdir()
    (tmp_path / "child/AGENTS.md").write_text("CHILD BODY")
    seen = []

    async def stream(messages, info):
        seen.append(_user_text(messages))
        yield "done"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        capabilities=(FileContextCapability(FileContextConfiguration(include_project_guidance=False)),),
    )
    await executable.run("go", bindings=RunBindings.embedded(environment=_local_binding(tmp_path)))
    assert "ROOT BODY" in seen[0] and "project-guidance" not in seen[0] and "CHILD BODY" not in seen[0]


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


@pytest.mark.parametrize("count,long_names", [(65, False), (60, True)])
async def test_project_guidance_bounds_scanning_and_output(tmp_path: Path, count: int, long_names: bool) -> None:
    for index in range(count):
        name = f"project-{index:02d}" + ("项目" * 30 if long_names else "")
        directory = tmp_path / name
        directory.mkdir()
        (directory / "AGENTS.md").write_text("BODY")
        (directory / ".agents/skills").mkdir(parents=True)
    text = await _project_guidance_text(tmp_path)
    assert text is not None and len(text.encode()) <= 8 * 1024
    payload = json.loads(text.splitlines()[-1])
    assert payload["incomplete"] is True
    assert 0 < len(payload["agents_md"]) <= 64
    assert all(path.endswith("/AGENTS.md") for path in payload["agents_md"])
    assert all(path.endswith("/.agents/skills") for path in payload["skill_directories"])


@pytest.mark.parametrize("linked_child", [False, True], ids=["failed-probe", "with-symlink"])
async def test_project_guidance_marks_failed_probes_and_skips_symlink_children(
    tmp_path: Path, monkeypatch, linked_child, symlink
) -> None:
    from a13n_harness.environment.models import EnvironmentError
    from a13n_harness.providers.environment.direct_local.files import LocalFileOperator

    for name in ("allowed", "denied"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "AGENTS.md").write_text("BODY")
    if linked_child:
        symlink(tmp_path / "linked", tmp_path / "allowed", target_is_directory=True)
    original = LocalFileOperator.stat

    async def stat(self, path):
        if "/denied/" in path:
            raise EnvironmentError("denied", code="environment_permission_denied")
        return await original(self, path)

    monkeypatch.setattr(LocalFileOperator, "stat", stat)
    text = await _project_guidance_text(tmp_path)
    assert text is not None
    payload = json.loads(text.splitlines()[-1])
    assert payload["agents_md"] == [(tmp_path / "allowed/AGENTS.md").as_posix()]
    assert payload["incomplete"] is True


async def test_file_context_caches_live_failures_after_activation(tmp_path: Path, monkeypatch) -> None:
    from types import SimpleNamespace

    from a13n_harness import AgentIdentityRef, AgentInstanceContext
    from a13n_harness.capabilities.context import _FileContextRunCapability
    from a13n_harness.environment.models import EnvironmentError
    from a13n_harness.providers.environment.direct_local.files import LocalFileOperator

    calls = []

    async def read_text(self, path, **kwargs):
        calls.append("read")
        raise EnvironmentError("cannot read", code="environment_unavailable")

    async def list_files(self, path, **kwargs):
        calls.append("list")
        raise EnvironmentError("cannot list", code="environment_unavailable")

    monkeypatch.setattr(LocalFileOperator, "read_text", read_text)
    monkeypatch.setattr(LocalFileOperator, "list", list_files)
    capability = _FileContextRunCapability(FileContextConfiguration())
    instance = AgentInstanceContext(
        identity=AgentIdentityRef(issuer="test", subject="agent"), agent_instance_id="agent"
    )
    async with _local_binding(tmp_path).bind(
        thread_id="thread", run_id="run", instance=instance, host_refs={}
    ) as environment:
        context = SimpleNamespace(environment=environment)
        initial = environment.select_files("AGENTS.md")
        for _ in range(2):
            assert (
                await capability._file_observation(context, "AGENTS.md", "local", False, 512)
                == "environment_unavailable"
            )
            assert await capability._project_guidance(context) == (
                "Project guidance discovery is unavailable (environment_unavailable)."
            )
        assert environment.select_files("AGENTS.md") != initial
    assert calls == ["read", "list"]


async def test_new_task_summary_reminder_only_precedes_the_first_request() -> None:
    custom = HandoffConfiguration(new_task_summary_reminder_threshold=0.75)
    for tokens, window, native_window, initial_input, configuration, expected in (
        (100_000, 200_000, None, True, None, True),
        (99_999, 200_000, None, True, None, False),
        (16_001, 32_001, None, True, None, True),
        (16_000, 32_001, None, True, None, False),
        (150_000, 200_000, None, True, custom, True),
        (149_999, 200_000, None, True, custom, False),
        (100_000, 200_000, None, True, HandoffConfiguration(summary_reminder_tokens=200_000), True),
        (99_999, 200_000, None, True, HandoffConfiguration(summary_reminder_tokens=0), False),
        (100_000, 200_000, None, True, HandoffConfiguration(new_task_summary_reminder_threshold=None), False),
        (100_000, 200_000, None, True, HandoffConfiguration(max_reminder_bytes=256), False),
        (50_000, None, 100_000, True, None, True),
        (50_000, None, None, True, None, False),
        (50_000, None, 0, True, None, False),
        (100_000, 200_000, None, False, None, False),
        (0, 200_000, None, True, None, False),
    ):
        seen: list[str] = []

        async def stream(
            messages: list[ModelMessage], info: AgentInfo, *, seen=seen, expected=expected
        ) -> AsyncIterator[str | DeltaToolCalls]:
            del info
            seen.append(_user_text([messages[-1]]))
            if len(seen) == 1 and expected:
                yield {
                    0: DeltaToolCall(
                        name="summarize",
                        json_args=json.dumps({"content": "Keep the verified result."}),
                        tool_call_id="summary-1",
                    )
                }
                return
            yield "done"

        executable = HarnessBuilder().build(
            HarnessAgentSpec(
                model_characteristics=HarnessModelCharacteristics(
                    context_window_tokens=window,
                )
            ),
            output_type=str,
            model=FunctionModel(stream_function=stream, profile={"context_window": native_window}),
            capabilities=(HandoffCapability(configuration),),
        )
        previous_state = HarnessState.new(
            message_history=(
                ModelRequest(parts=[UserPromptPart("Earlier task")]),
                ModelResponse(parts=[TextPart("Earlier result")], usage=RequestUsage(input_tokens=tokens)),
            )
        )
        result = await executable.run(
            "New assignment",
            previous_state=previous_state,
            bindings=RunBindings.embedded(
                task_summary_reminder="initial_input" if initial_input else "inline_children"
            ),
        )

        assert result.output_or_raise() == "done"
        assert ('<context-reminder source="a13n.handoff">' in seen[0]) is expected
        if expected:
            window = window or native_window
            assert window is not None
            assert f"Last observed context: {tokens:,} tokens." in seen[0]
            assert f"Model context window: {window:,} tokens ({tokens / window:.0%})." in seen[0]
            assert len(seen) == 2
            assert "Keep the verified result." in seen[1]
            assert "New assignment" in seen[1]
            assert "<context-reminder" not in seen[1]


@pytest.mark.parametrize(
    ("model_threshold", "configuration", "initial_expected", "tool_results_expected"),
    [
        (None, None, True, False),
        (None, HandoffConfiguration(summary_reminder_tokens=0), True, True),
        (0.65, HandoffConfiguration(summary_reminder_tokens=None), True, False),
        (0.65, HandoffConfiguration(new_task_summary_reminder_threshold=None, summary_reminder_tokens=0), False, True),
        (0.65, HandoffConfiguration(include_summary_reminder=False), False, False),
    ],
)
async def test_handoff_reminder_switches_independently_control_each_phase(
    model_threshold: float | None,
    configuration: HandoffConfiguration | None,
    initial_expected: bool,
    tool_results_expected: bool,
) -> None:
    requests: list[str] = []

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str | DeltaToolCalls]:
        del info
        requests.append(_user_text([messages[-1]]))
        if len(requests) == 1:
            yield {0: DeltaToolCall(name="action", json_args="{}", tool_call_id="action-1")}
            return
        yield "done"

    def action() -> str:
        return "completed"

    executable = HarnessBuilder().build(
        HarnessAgentSpec(
            model_characteristics=HarnessModelCharacteristics(
                context_window_tokens=200_000,
                proactive_context_management_threshold=model_threshold,
            ),
        ),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        capabilities=(Capability(tools=[Tool(action)]), HandoffCapability(configuration)),
    )
    result = await executable.run(
        "New task",
        bindings=RunBindings.embedded(task_summary_reminder="initial_input"),
        previous_state=HarnessState.new(
            message_history=(
                ModelRequest(parts=[UserPromptPart("Old task")]),
                ModelResponse(parts=[TextPart("Old answer")], usage=RequestUsage(input_tokens=100_000)),
            )
        ),
    )

    assert result.output_or_raise() == "done"
    assert len(requests) == 2
    assert ("Last observed context:" in requests[0]) is initial_expected
    assert ("Use `summarize` when the current phase" in requests[1]) is tool_results_expected


async def test_new_task_summary_reminder_is_not_replayed_from_recovery_history() -> None:
    calls: list[str] = []

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        del info
        calls.append(_user_text(messages))
        if len(calls) == 1:
            raise ConnectionResetError("Retry generation")
        yield "done"

    executable = HarnessBuilder().build(
        HarnessAgentSpec(model_characteristics=HarnessModelCharacteristics(context_window_tokens=200_000)),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        capabilities=(HandoffCapability(),),
        model_recovery=ModelRecoveryPolicy(
            enabled=True, max_attempts=2, backoff_initial_seconds=0, backoff_max_seconds=0
        ),
    )
    result = await executable.run(
        "New task",
        bindings=RunBindings.embedded(task_summary_reminder="initial_input"),
        previous_state=HarnessState.new(
            message_history=(
                ModelRequest(parts=[UserPromptPart("Old task")]),
                ModelResponse(parts=[TextPart("Old answer")], usage=RequestUsage(input_tokens=100_000)),
            )
        ),
    )
    assert result.output_or_raise() == "done"
    assert [call.count("Last observed context:") for call in calls] == [1, 0]
    assert "Last observed context:" not in _user_text(list(result.state.message_history))


async def test_deferred_resume_skips_summary_reminders_at_the_exact_boundary() -> None:
    requests: list[ModelMessage] = []

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str | DeltaToolCalls]:
        del info
        requests.append(messages[-1])
        if len(requests) == 1:
            yield {0: DeltaToolCall(name="action", json_args="{}", tool_call_id="approval")}
            return
        yield "done"

    async def action() -> str:
        return "approved"

    executable = HarnessBuilder().build(
        HarnessAgentSpec(model_characteristics=HarnessModelCharacteristics(context_window_tokens=200_000)),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        capabilities=(
            Capability(tools=[Tool(action, requires_approval=True)], id="approval-test"),
            HandoffCapability(HandoffConfiguration(summary_reminder_tokens=0)),
        ),
    )
    first = await executable.run("Request approval")
    assert first.deferred is not None
    result = await executable.run(
        previous_state=first.state,
        bindings=RunBindings.embedded(task_summary_reminder="initial_input"),
        deferred_resume=DeferredToolResume(first.deferred, first.deferred.build_results(approve_all=True)),
    )

    assert result.output_or_raise() == "done"
    assert len(requests) == 2
    assert "<context-reminder" not in _user_text([requests[-1]])


async def test_notes_workspace_and_file_context_are_input_only_while_runtime_and_handoff_follow_tools(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "project"
    workspace.mkdir()
    (workspace / "AGENTS.md").write_text("Default repository guidance", encoding="utf-8")
    (workspace / "extra.md").write_text("Explicit file guidance", encoding="utf-8")
    (workspace / "src").mkdir()
    (workspace / "src" / "module.py").write_text("value = 1", encoding="utf-8")
    (workspace / "src" / "AGENTS.md").write_text("LOCAL BODY", encoding="utf-8")
    seen: list[list[ModelMessage]] = []

    async def inspect_workspace() -> str:
        return "inspected"

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str | DeltaToolCalls]:
        seen.append(messages)
        if len(seen) == 1:
            assert "inspect_workspace" in {tool.name for tool in info.function_tools}
            yield {
                0: DeltaToolCall(
                    name="inspect_workspace",
                    json_args="{}",
                    tool_call_id="inspect-1",
                )
            }
        else:
            yield "done"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        capabilities=(
            Capability(tools=[inspect_workspace], id="test-tools"),
            WorkspaceOutlineCapability(WorkspaceOutlineConfiguration(max_depth=3)),
            FileContextCapability(FileContextConfiguration(paths=("extra.md",))),
            RuntimeContextCapability(RuntimeContextConfiguration(context_window_tokens=200_000)),
            HandoffCapability(HandoffConfiguration(summary_reminder_tokens=0)),
            WorkingStateCapability(),
        ),
    )
    result = await executable.run(
        "Inspect",
        bindings=RunBindings.embedded(environment=_local_binding(tmp_path, default_working_directory="/project")),
        previous_state=HarnessState.new(
            agent_context_state=AgentContextStateSnapshot(
                entries={
                    "a13n.working-state": CapabilityState(version="1", data={"notes": {"decision": "Keep prefix"}})
                }
            )
        ),
    )

    assert result.output_or_raise() == "done"
    assert len(seen) == 2
    input_text = _user_text(seen[0])
    assert "Workspace file outline (content not loaded)" in input_text
    assert f'"path":"{workspace.as_posix()}/src/module.py"' in input_text
    assert "Default repository guidance" in input_text
    assert "Explicit file guidance" in input_text
    assert "<project-guidance>" in input_text and "LOCAL BODY" not in input_text
    assert '<note-key key="decision" />' in input_text
    assert "Keep prefix" not in input_text
    assert '<context-reminder source="a13n.handoff">' not in input_text

    assert _user_text([seen[1][0]]) == _user_text([result.state.message_history[0]])
    assert '<runtime-context source="a13n-harness">' not in _user_text([seen[1][0]])
    tool_results_text = _user_text([seen[1][-1]])
    assert "Workspace file outline (content not loaded)" not in tool_results_text
    assert "Default repository guidance" not in tool_results_text
    assert "Explicit file guidance" not in tool_results_text
    assert "<project-guidance>" not in tool_results_text
    assert '<notes source="a13n-harness">' not in tool_results_text
    assert '"latest_request_tokens":' in tool_results_text
    assert '"context_window_tokens":200000' in tool_results_text
    assert '"elapsed_seconds":' in tool_results_text
    assert '<context-reminder source="a13n.handoff">' in tool_results_text


async def test_runtime_and_file_context_preserve_history_and_refresh_current_values(tmp_path: Path) -> None:
    (tmp_path / "AGENTS.md").write_text("Repository guidance v1")
    seen: list[list[ModelMessage]] = []

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        del info
        seen.append(messages)
        yield "done"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        capabilities=(
            RuntimeContextCapability(RuntimeContextConfiguration(metadata_keys=("tenant",))),
            FileContextCapability(FileContextConfiguration(paths=("AGENTS.md",))),
        ),
    )
    first = await executable.run(
        "Inspect",
        bindings=RunBindings.embedded(
            environment=_local_binding(tmp_path), metadata={"tenant": "alpha", "secret": "no"}
        ),
    )
    (tmp_path / "AGENTS.md").write_text("Repository guidance v2")
    (tmp_path / "new-project").mkdir()
    (tmp_path / "new-project/AGENTS.md").write_text("NEW PROJECT BODY")
    second = await executable.run(
        "Continue",
        bindings=RunBindings.embedded(
            environment=_local_binding(tmp_path), metadata={"tenant": "beta", "secret": "no"}
        ),
        previous_state=first.state,
    )

    assert second.output_or_raise() == "done"
    first_text = _user_text(seen[0])
    second_text = _user_text(seen[1])
    assert "Repository guidance v1" in first_text
    assert ModelMessagesTypeAdapter.dump_json([seen[1][0]]) == ModelMessagesTypeAdapter.dump_json(
        [first.state.message_history[0]]
    )
    assert "Repository guidance v1" in second_text
    assert "Repository guidance v2" in second_text
    assert (tmp_path / "new-project/AGENTS.md").as_posix() not in first_text
    assert (tmp_path / "new-project/AGENTS.md").as_posix() in second_text
    assert "NEW PROJECT BODY" not in second_text
    assert '"tenant":"alpha"' in second_text
    assert '"tenant":"beta"' in second_text
    assert "secret" not in second_text
    assert second_text.count('<runtime-context source="a13n-harness">') == 3
    assert _user_text(list(second.state.message_history)).count('<runtime-context source="a13n-harness">') == 2
    # Paths stay selected; only the independent body and guidance index change.
    assert second_text.count("Current file context paths:") == 1
    assert second_text.count('<file-context source="a13n-harness">') == 5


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


async def test_concurrent_handoff_summaries_are_rejected_before_state_transition() -> None:
    calls: list[list[ModelMessage]] = []

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str | DeltaToolCalls]:
        del info
        calls.append(messages)
        if len(calls) == 1:
            yield {
                0: DeltaToolCall(
                    name="summarize",
                    json_args=json.dumps({"content": "first-summary-only"}),
                    tool_call_id="summary-concurrent-1",
                ),
                1: DeltaToolCall(
                    name="summarize",
                    json_args=json.dumps({"content": "second-summary-only"}),
                    tool_call_id="summary-concurrent-2",
                ),
            }
            return
        yield "done"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        capabilities=(HandoffCapability(),),
    )
    events: list[HarnessEvent] = []
    async with executable.stream("start", bindings=RunBindings.embedded()) as run:
        async for item in run:
            if isinstance(item, HarnessEvent):
                events.append(item)
            else:
                result = item.result

    assert result.output_or_raise() == "done"
    tool_results = [
        event.event.part
        for event in events
        if isinstance(event.event, FunctionToolResultEvent) and event.event.part.tool_name == "summarize"
    ]
    assert tool_results == []
    context_payloads = [
        event.event.payload
        for event in events
        if isinstance(event.event, HarnessExtensionEvent)
        and event.event.kind == "context"
        and str(event.event.payload.get("type", "")).startswith("handoff_")
    ]
    assert context_payloads == []
    from a13n_harness.toolsets.events import HandoffSummaryEvent

    assert not any(isinstance(item.event, HandoffSummaryEvent) for item in events)
    assert "Handoff must be the only executable tool call in a model response." in str(calls[1])
    assert "start" in _user_text(calls[1])


async def test_handoff_repeat_preserves_the_pending_summary_and_operation() -> None:
    steps = 0

    async def model(messages, _info):
        nonlocal steps
        steps += 1
        if steps == 1:
            # Unresolved provider work keeps the first handoff pending across the next tool step.
            yield {0: NativeToolCallPart("web_search", {}, tool_call_id="native")}
            content, files = "first summary", [{"alias": "local", "path": "first.md"}]
        elif steps == 2:
            content, files = "replacement summary", [{"alias": "local", "path": "replacement.md"}]
        else:
            [duplicate] = [
                part
                for part in messages[-1].parts
                if isinstance(part, ToolReturnPart) and part.tool_call_id == "handoff-2"
            ]
            assert duplicate.outcome == "success"
            assert duplicate.content == {
                "status": "already_prepared",
                "accepted": False,
                "message": "An earlier summary is already pending. This submission did not replace it.",
            }
            yield "done"
            return
        yield {
            1: DeltaToolCall(
                name="summarize",
                json_args=json.dumps({"content": content, "files_to_inspect": files}),
                tool_call_id=f"handoff-{steps}",
            )
        }

    executable = HarnessBuilder().build(
        AgentSpec(retries=0),
        output_type=str,
        model=FunctionModel(stream_function=model),
        capabilities=(HandoffCapability(),),
    )
    handoff_events = []
    async with executable.stream("start", bindings=RunBindings.embedded()) as run:
        async for item in run:
            if (
                isinstance(item, HarnessEvent)
                and isinstance(item.event, HarnessExtensionEvent)
                and item.event.kind == "context"
            ):
                handoff_events.append(item.event.payload)
    assert run.result is not None and run.result.output_or_raise() == "done"
    assert [event["type"] for event in handoff_events] == ["handoff_started", "handoff_prepared"]
    state = run.result.state.agent_context_state.entries["a13n.handoff"].data
    assert state == {
        "operation_id": handoff_events[0]["operation_id"],
        "summary": "# Context Summary\n\nfirst summary",
        "files": [{"alias": "local", "path": "first.md"}],
    }
    assert state["operation_id"] == handoff_events[1]["operation_id"]


async def test_compaction_preserves_the_effective_request_model() -> None:
    from dataclasses import replace

    from pydantic_ai.capabilities import AbstractCapability, CapabilityOrdering

    calls: list[tuple[str, bool]] = []

    async def original(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        calls.append(("original", _COMPACTION_PROMPT in _user_text(messages)))
        yield "wrong model"

    async def selected(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        compacting = _COMPACTION_PROMPT in _user_text(messages)
        calls.append(("selected", compacting))
        yield "summary" if compacting else "done"

    selected_model = FunctionModel(stream_function=selected)

    class SelectModel(AbstractCapability):
        outer_run_id: str | None = None

        def get_ordering(self) -> CapabilityOrdering:
            return CapabilityOrdering(wraps=(CompactionCapability,))

        async def before_model_request(self, ctx, request_context):
            if self.outer_run_id is None:
                self.outer_run_id = ctx.run_id
            return (
                replace(request_context, model=selected_model) if ctx.run_id == self.outer_run_id else request_context
            )

    previous = HarnessState.new(
        message_history=(
            ModelRequest(parts=[UserPromptPart("prior task")]),
            ModelResponse(parts=[TextPart("prior response")], usage=RequestUsage(input_tokens=2100, output_tokens=100)),
        )
    )
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=original),
        capabilities=(SelectModel(), CompactionCapability(CompactionPolicy(trigger_tokens=2000))),
    )
    result = await executable.run("continue", previous_state=previous)
    assert result.output_or_raise() == "done"
    assert calls == [("selected", True), ("selected", False)]


def test_restored_summary_is_read_from_content_not_the_input_boundary() -> None:
    from a13n_harness.capabilities.context import (
        _build_compacted_history,
        _build_restored_history,
        _HandoffState,
        restored_history_summary,
    )

    original = [ModelRequest(parts=[UserPromptPart("Original input")])]
    summary = "Accepted history summary"
    for kind in ("handoff", "compaction"):
        for retain_input in (False, True):
            retained = (ModelRequest(parts=[UserPromptPart("Retained input")]),) if retain_input else ()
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


async def test_workspace_outline_owner_reports_a_b_a_and_skips_unchanged(tmp_path: Path) -> None:
    seen = []

    async def stream(messages, info):
        request = messages[-1]
        seen.append(
            [item for item in request_input_content(request) if item.metadata.source_id == "a13n.workspace-outline"]
        )
        yield "done"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        capabilities=(WorkspaceOutlineCapability(WorkspaceOutlineConfiguration(root=tmp_path.as_posix())),),
    )
    previous = None
    for present in (False, False, True, False):
        if present:
            (tmp_path / "new.txt").write_text("not loaded")
        else:
            (tmp_path / "new.txt").unlink(missing_ok=True)
        result = await executable.run(
            "inspect", previous_state=previous, bindings=RunBindings.embedded(environment=_local_binding(tmp_path))
        )
        previous = result.state
    assert [len(items) for items in seen] == [1, 0, 1, 1]
    assert seen[0][0].value == seen[3][0].value
    assert seen[0][0].value != seen[2][0].value
    assert seen[0][0].metadata.model_extra["model_context"]["key"] == tmp_path.as_posix()
