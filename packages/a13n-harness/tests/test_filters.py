from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from a13n_harness import AgentSpec as HarnessAgentSpec
from a13n_harness import HarnessBuilder, HarnessState, RunBindings
from a13n_harness.capability_types import CapabilityTypeCatalog
from a13n_harness.filters import (
    ColdStartFilterCapability,
    ColdStartFilterConfiguration,
    MessageIntegrityFilterCapability,
)
from pydantic_ai import AgentSpec, PydanticAIDeprecationWarning, RunContext
from pydantic_ai.capabilities import CombinedCapability, PrefixTools, WrapperCapability
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    RetryFeedbackPart,
    RetryInfo,
    RetryPromptPart,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models import ModelRequestContext, ModelRequestParameters
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.models.test import TestModel
from pydantic_ai.usage import RunUsage

pytestmark = pytest.mark.anyio


def _run_context(messages, *, compacting=False):
    return RunContext(
        deps=SimpleNamespace(_compacting=compacting),
        model=TestModel(),
        usage=RunUsage(),
        messages=list(messages),
    )


def _request_context(messages):
    async def model(messages, info):
        del messages, info
        return "unused"

    return ModelRequestContext(
        model=FunctionModel(model),
        messages=messages,
        model_settings=None,
        model_request_parameters=ModelRequestParameters(),
    )


async def test_filters_preserve_full_history_during_explicit_compaction() -> None:
    for capability_type in (MessageIntegrityFilterCapability, ColdStartFilterCapability):
        messages = [
            ModelRequest(parts=[ToolReturnPart("lookup", "x" * 5000, tool_call_id="orphan")]),
            ModelResponse(parts=[TextPart("Consumed")], timestamp=datetime.now(UTC) - timedelta(days=2)),
        ]
        ctx = _run_context(messages, compacting=True)
        request = _request_context(messages)

        prepared = await capability_type().before_model_request(ctx, request)

        assert prepared is request
        assert prepared.messages is messages
        assert ctx.messages == messages
        assert prepared.messages[0].parts[0].content == "x" * 5000


async def test_message_integrity_filter_persists_the_processed_history() -> None:
    current = ToolReturnPart(tool_name="lookup", tool_call_id="call-2", content="current")
    duplicate = ToolReturnPart(tool_name="lookup", tool_call_id="call-2", content="duplicate")
    orphan = ToolReturnPart(tool_name="lookup", tool_call_id="call-1", content="orphan")
    previous = HarnessState.new(
        message_history=(
            ModelRequest(parts=[UserPromptPart("start")]),
            ModelResponse(parts=[ToolCallPart("lookup", {}, tool_call_id="call-2")]),
            ModelRequest(parts=[orphan, current, duplicate, UserPromptPart("continue")]),
        )
    )

    seen: list[list[ModelMessage]] = []

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        del info
        seen.append(messages)
        yield "done"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
    )
    result = await executable.run("next", bindings=RunBindings.embedded(), previous_state=previous)

    assert result.state is not None

    def tool_results(messages: list[ModelMessage] | tuple[ModelMessage, ...]) -> list[ToolReturnPart]:
        return [
            part
            for message in messages
            if isinstance(message, ModelRequest)
            for part in message.parts
            if isinstance(part, ToolReturnPart)
        ]

    assert tool_results(seen[0]) == [current]
    assert tool_results(result.all_messages()) == [current]
    assert tool_results(result.state.message_history) == [current]


async def test_message_integrity_filter_preserves_model_level_retry_and_final_request() -> None:
    with pytest.warns(PydanticAIDeprecationWarning, match=r"^`RetryPromptPart` is deprecated"):
        legacy_retry = RetryPromptPart(content="try again")
    for retry in (
        legacy_retry,
        RetryFeedbackPart(content="try again", retry=RetryInfo(cause="model_retry")),
    ):
        orphan = ToolReturnPart(tool_name="lookup", tool_call_id="call-1", content="orphan")
        messages = [
            ModelResponse(parts=[ToolCallPart("lookup", {}, tool_call_id="call-1")]),
            ModelRequest(parts=[retry, orphan]),
        ]

        if isinstance(retry, RetryPromptPart):
            # The filter copies retained parts, which also reconstructs the legacy part.
            with pytest.warns(PydanticAIDeprecationWarning, match=r"^`RetryPromptPart` is deprecated"):
                filtered = await MessageIntegrityFilterCapability().before_model_request(
                    _run_context(messages), _request_context(messages)
                )
        else:
            filtered = await MessageIntegrityFilterCapability().before_model_request(
                _run_context(messages), _request_context(messages)
            )

        assert len(filtered.messages) == 2
        request = filtered.messages[-1]
        assert isinstance(request, ModelRequest)
        assert request.parts == (retry,)


async def test_agent_spec_cold_start_policy_commits_only_consumed_results() -> None:
    old_text = "a" * 4000
    current_text = "b" * 4000
    for spec, idle_seconds, trimmed in (
        (HarnessAgentSpec(), 3590, False),
        (HarnessAgentSpec(), 3610, True),
        (AgentSpec(), 3610, True),
        (HarnessAgentSpec(cold_start_filter=None), 7200, False),
        (HarnessAgentSpec(cold_start_filter=ColdStartFilterConfiguration(idle_seconds=7200)), 3610, False),
    ):
        previous = HarnessState.new(
            message_history=(
                ModelRequest(parts=[UserPromptPart("Original input")]),
                ModelResponse(parts=[ToolCallPart("read", {}, tool_call_id="old")]),
                ModelRequest(parts=[ToolReturnPart("read", old_text, tool_call_id="old")]),
                ModelResponse(
                    parts=[TextPart("Consumed"), ToolCallPart("read", {}, tool_call_id="pending")],
                    timestamp=datetime.now(UTC) - timedelta(seconds=idle_seconds),
                ),
                ModelRequest(parts=[ToolReturnPart("read", current_text, tool_call_id="pending")]),
            )
        )
        seen: list[list[ModelMessage]] = []

        async def stream(messages: list[ModelMessage], info: AgentInfo, *, seen=seen) -> AsyncIterator[str]:
            del info
            seen.append(messages)
            yield "done"

        executable = HarnessBuilder().build(spec, output_type=str, model=FunctionModel(stream_function=stream))
        result = await executable.run("Continue", previous_state=previous, bindings=RunBindings.embedded())
        assert result.output_or_raise() == "done"
        assert result.state is not None
        for messages in (seen[0], result.state.message_history):
            returns = {
                part.tool_call_id: part.content
                for message in messages
                if isinstance(message, ModelRequest)
                for part in message.parts
                if isinstance(part, ToolReturnPart)
            }
            assert ("chars removed after cold start" in returns["old"]) is trimmed
            assert returns["pending"] == current_text
        original = previous.message_history[2]
        assert isinstance(original, ModelRequest)
        assert original.parts[0].content == old_text


def test_explicit_and_declarative_cold_start_capability_suppress_default() -> None:
    def _cold_start_filters(executable) -> list[ColdStartFilterCapability]:
        leaves = []
        executable._agent.root_capability.apply(leaves.append)
        filters = []
        for item in leaves:
            while isinstance(item, WrapperCapability):
                item = item.wrapped
            if isinstance(item, ColdStartFilterCapability):
                filters.append(item)
        return filters

    for composition in ("direct", "combined", "wrapped"):
        explicit = ColdStartFilterCapability(ColdStartFilterConfiguration(idle_seconds=7200))
        capability = (
            CombinedCapability([explicit])
            if composition == "combined"
            else PrefixTools(wrapped=explicit, prefix="custom", id="test.wrapper")
            if composition == "wrapped"
            else explicit
        )
        # The automatic filter stays enabled, so a single filter proves the explicit one replaced it.
        executable = HarnessBuilder().build(
            HarnessAgentSpec(), output_type=str, model=TestModel(), capabilities=(capability,)
        )
        filters = _cold_start_filters(executable)
        assert len(filters) == 1 and filters[0].configuration.idle_seconds == 7200

    builder = HarnessBuilder(capability_type_catalog=CapabilityTypeCatalog.from_types((ColdStartFilterCapability,)))
    for wrapped in (False, True):
        declaration = {
            "name": "ColdStartFilterCapability",
            "arguments": {"configuration": {"idle_seconds": 7200}},
        }
        if wrapped:
            declaration = {"name": "PrefixTools", "arguments": {"prefix": "x", "capability": declaration}}
        executable = builder.build(
            HarnessAgentSpec.from_dict({"capabilities": [declaration]}), output_type=str, model=TestModel()
        )
        filters = _cold_start_filters(executable)
        assert len(filters) == 1 and filters[0].configuration.idle_seconds == 7200


async def test_cold_start_filter_trims_only_consumed_tool_return_string_leaves() -> None:
    old_text = "a" * 400
    current_text = "b" * 400
    old = ToolReturnPart(
        tool_name="read",
        tool_call_id="call-1",
        content={"content": old_text, "hint": "preserved"},
    )
    current = ToolReturnPart(tool_name="read", tool_call_id="call-2", content=current_text)
    messages = [
        ModelResponse(parts=[ToolCallPart("read", {}, tool_call_id="call-1")]),
        ModelRequest(parts=[old]),
        ModelResponse(
            parts=[TextPart("processed"), ToolCallPart("read", {}, tool_call_id="call-2")],
            timestamp=datetime.now(UTC) - timedelta(hours=2),
        ),
        ModelRequest(parts=[current]),
    ]
    capability = ColdStartFilterCapability(
        ColdStartFilterConfiguration(
            idle_seconds=60,
            max_string_chars=128,
            keep_head_chars=40,
            keep_tail_chars=40,
        )
    )

    filtered = await capability.before_model_request(
        _run_context(messages),
        _request_context(messages),
    )

    old_request = filtered.messages[1]
    assert isinstance(old_request, ModelRequest)
    old_result = old_request.parts[0]
    assert isinstance(old_result, ToolReturnPart)
    assert old_result.content["hint"] == "preserved"
    assert old_result.content["content"] == f"{'a' * 40}\n[... 320 chars removed after cold start ...]\n{'a' * 40}"
    current_request = filtered.messages[-1]
    assert isinstance(current_request, ModelRequest)
    assert current_request.parts[0].content == current_text
    assert old.content["content"] == old_text


@pytest.mark.parametrize(("keep_head", "keep_tail"), [(64, 63), (127, 0), (0, 127)])
async def test_cold_start_trimming_stays_within_budget_on_repeated_requests(keep_head: int, keep_tail: int) -> None:
    original = "h" * 64 + "x" + "t" * 64
    capability = ColdStartFilterCapability(
        ColdStartFilterConfiguration(max_string_chars=128, keep_head_chars=keep_head, keep_tail_chars=keep_tail)
    )
    request = _request_context(
        [
            ModelRequest(parts=[ToolReturnPart("read", original)]),
            ModelResponse(parts=[TextPart("consumed")], timestamp=datetime.now(UTC) - timedelta(hours=2)),
        ]
    )
    ctx = _run_context(request.messages)

    filtered = await capability.before_model_request(ctx, request)

    trimmed = filtered.messages[0].parts[0].content
    assert len(trimmed) <= 128
    head, marker, tail = trimmed.split("\n")
    assert original.startswith(head) and original.endswith(tail)
    assert len(head) <= keep_head and len(tail) <= keep_tail
    assert bool(head) == bool(keep_head) and bool(tail) == bool(keep_tail)
    assert marker == f"[... {len(original) - len(head) - len(tail)} chars removed after cold start ...]"
    assert await capability.before_model_request(ctx, filtered) is filtered


async def test_cold_start_only_honors_result_metadata_not_content() -> None:
    for metadata, preserved in (
        ({"a13n.cold-start": "preserve", "other": {"value": 1}}, True),
        (None, False),
        ({"a13n.cold-start": True}, False),
        ("preserve", False),
    ):
        part = ToolReturnPart(
            "view",
            {"content": "x" * 4000, "a13n.cold-start": "preserve"},
            metadata=metadata,
        )
        request = _request_context(
            [
                ModelRequest(parts=[part]),
                ModelResponse(parts=[TextPart("consumed")], timestamp=datetime.now(UTC) - timedelta(hours=2)),
            ]
        )
        filtered = await ColdStartFilterCapability().before_model_request(_run_context(request.messages), request)
        actual = filtered.messages[0].parts[0]
        assert actual.metadata == metadata
        assert ("chars removed after cold start" in actual.content["content"]) is not preserved
        assert (filtered is request) is preserved
        assert part.content["content"] == "x" * 4000


async def test_filters_copy_only_changed_history_and_detach_all_nested_values(monkeypatch):
    from copy import deepcopy
    from unittest.mock import Mock

    from a13n_harness.content import ContentItem, ContentMetadata, annotate_prompt, prompt_content
    from a13n_harness.filters import cold_start, content, integrity
    from pydantic_ai import ImageUrl, TextContent

    modules = {"integrity": integrity, "cold_start": cold_start, "content": content}
    capabilities = {
        "integrity": MessageIntegrityFilterCapability(),
        "cold_start": ColdStartFilterCapability(),
        "content": content.ContentFilterCapability(),
    }
    media_metadata = {"display": False, "source_id": "test.input", "nested": {"values": [1]}}
    for kind in ("integrity", "cold_start", "content"):
        for changed in (False, True):
            part = ToolReturnPart(
                tool_name="lookup",
                tool_call_id="orphan" if changed and kind == "integrity" else "call-1",
                content={"value": "x" * 3000 if changed and kind == "cold_start" else "short"},
            )
            image = ImageUrl(
                "https://example.com/image.png" + ("?api_key=secret" if changed and kind == "content" else ""),
                vendor_metadata={"detail": "high"},
            )
            messages = [
                ModelResponse(parts=[ToolCallPart("lookup", {"nested": [1]}, tool_call_id="call-1")]),
                ModelRequest(parts=[part, UserPromptPart([image])]),
                ModelResponse(parts=[TextPart("consumed")], timestamp=datetime.now(UTC) - timedelta(hours=2)),
            ]
            messages[1] = annotate_prompt(
                messages[1], 1, [ContentItem(image, ContentMetadata.model_validate(media_metadata))]
            )
            original = deepcopy(messages)
            request = _request_context(messages)
            copy_spy = Mock(wraps=deepcopy)
            monkeypatch.setattr(modules[kind], "deepcopy", copy_spy)

            filtered = await capabilities[kind].before_model_request(_run_context(request.messages), request)

            assert messages == original
            assert copy_spy.call_count == int(changed)
            if not changed:
                assert filtered is request
                continue
            assert filtered is not request
            # Even unchanged nested values in a changed request remain detached.
            filtered.messages[0].parts[0].args["nested"].append(2)
            assert messages[0].parts[0].args == {"nested": [1]}
            if kind == "content":
                replacement = filtered.messages[1].parts[-1].content[0]
                assert isinstance(replacement, TextContent)
                annotation = prompt_content(filtered.messages[1], len(filtered.messages[1].parts) - 1)[0].metadata
                assert annotation.model_dump(exclude_defaults=True) == ContentMetadata.model_validate(
                    media_metadata
                ).model_dump(exclude_defaults=True)
                annotation.model_extra["nested"]["values"].append(2)
                assert prompt_content(messages[1], 1)[0].metadata.model_extra["nested"] == {"values": [1]}
                assert image.vendor_metadata == {"detail": "high"}


def test_cold_start_trim_value_reuses_unchanged_paths() -> None:
    from a13n_harness.filters.cold_start import _trim_value

    config = ColdStartFilterConfiguration()
    for container in (list, tuple, dict):
        unchanged_values = [{"values": [1, 2], "hint": "short"}, {"nested": ("unchanged",)}]
        unchanged_original = dict(enumerate(unchanged_values)) if container is dict else container(unchanged_values)
        trimmed, changed = _trim_value(unchanged_original, config)
        assert not changed
        assert trimmed is unchanged_original

        for changed_index in (0, 1, 2):
            values = [{"text": "short"} for _ in range(3)]
            values[changed_index] = {"text": "x" * 4000}
            original = dict(enumerate(values)) if container is dict else container(values)
            trimmed, changed = _trim_value(original, config)
            assert changed
            assert type(trimmed) is container
            assert trimmed is not original
            assert "chars removed after cold start" in trimmed[changed_index]["text"]
            assert original[changed_index]["text"] == "x" * 4000
            for index in range(3):
                if index != changed_index:
                    assert trimmed[index] is original[index]
