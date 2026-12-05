"""Canonical content annotations and native tool-result boundary regressions."""

import pytest
from a13n_harness import HarnessBuilder, HarnessState, RunBindings
from a13n_harness.content import (
    ContentItem,
    ContentMetadata,
    annotate_prompt,
    input_request,
    native_content,
    project_input_content,
    request_input_content,
)
from a13n_harness.filters import ContentFilterCapability, ContentFilterConfiguration
from pydantic_ai import BinaryContent
from pydantic_ai.agent.spec import AgentSpec
from pydantic_ai.messages import ModelMessagesTypeAdapter, ModelRequest, ToolReturnPart, UserPromptPart
from pydantic_ai.models.function import FunctionModel


def test_content_preview_survives_canonical_annotations_without_entering_native_input() -> None:
    reference = "Read the retained input file."
    metadata = ContentMetadata(preview="Authored excerpt…", source_id="retained-input")
    items = [ContentItem(reference, metadata), ContentItem("plain text", ContentMetadata(preview=None))]
    native = native_content(items)
    assert native == [reference, "plain text"]
    request = annotate_prompt(ModelRequest(parts=[UserPromptPart(native)]), 0, items)
    assert request.metadata is not None
    annotations = request.metadata["a13n.content"]["0"]
    assert annotations[0]["preview"] == "Authored excerpt…"
    assert "preview" not in annotations[1]

    restored = ModelMessagesTypeAdapter.validate_json(ModelMessagesTypeAdapter.dump_json([request]))[0]
    assert isinstance(restored, ModelRequest)
    assert request_input_content(restored) == items
    assert project_input_content(request_input_content(restored)[0]) == (reference, metadata)


@pytest.mark.anyio
@pytest.mark.parametrize("filtered", [False, True])
async def test_input_envelope_reaches_canonical_history_not_model(filtered: bool) -> None:
    image = BinaryContent(b"image", media_type="image/png", vendor_metadata={"detail": "high"})
    input = [ContentItem(image, ContentMetadata(source_id="image#1", display=False))]

    async def model(messages, info):
        request = messages[-1]
        assert isinstance(request, ModelRequest)
        for part in request.parts:
            if isinstance(part, ToolReturnPart):
                continue
            content = part.content
            if isinstance(content, list):
                assert not any(isinstance(item, ContentItem) for item in content)
        yield "done"

    executable = HarnessBuilder().build(
        AgentSpec(),
        model=FunctionModel(stream_function=model),
        output_type=str,
        capabilities=[ContentFilterCapability(ContentFilterConfiguration(max_binary_bytes=0))] if filtered else [],
    )
    result = await executable.run(input, bindings=RunBindings.embedded())
    assert result.output_or_raise() == "done"
    restored = HarnessState.model_validate_json(result.state.model_dump_json())
    request = next(message for message in restored.message_history if isinstance(message, ModelRequest))
    items = request_input_content(request)
    # Filtering is outbound-only; canonical history retains its original media.
    item = next(item for item in items if item.metadata.source_id == "image#1")
    assert item.metadata.display is False
    assert image.vendor_metadata == {"detail": "high"}


@pytest.mark.anyio
@pytest.mark.parametrize("repair", ["orphan", "dangling", "interrupted"])
async def test_native_execution_repairs_history_without_annotation_reconstruction(repair: str) -> None:
    from dataclasses import replace

    from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart

    image = BinaryContent(b"same", media_type="image/png")
    request = input_request(
        [
            ContentItem(image, ContentMetadata(source_id="first", display=False)),
            ContentItem(image, ContentMetadata(source_id="second", attachment_id="two")),
        ]
    )
    if repair == "orphan":
        request = replace(
            request,
            parts=[ToolReturnPart("missing", "orphan", "gone"), *request.parts],
            metadata={"a13n.content": {"1": request.metadata["a13n.content"]["0"]}},
        )
        history = [request]
    else:
        response = ModelResponse(
            parts=[ToolCallPart("missing", "{}", "call-one")],
            state="interrupted" if repair == "interrupted" else "complete",
        )
        history = (
            [response, request, ModelResponse(parts=[TextPart("later")], model_name="test")]
            if repair == "dangling"
            else [request, response]
        )

    async def model(messages, info):
        tool_results = [
            part
            for message in messages
            if isinstance(message, ModelRequest)
            for part in message.parts
            if isinstance(part, ToolReturnPart)
        ]
        assert [part.tool_call_id for part in tool_results] == ([] if repair == "orphan" else ["call-one"])
        yield "done"

    executable = HarnessBuilder().build(AgentSpec(), model=FunctionModel(stream_function=model), output_type=str)
    previous = HarnessState.new(message_history=tuple(history))
    original = previous.model_dump_json()
    result = await executable.run("Continue", previous_state=HarnessState.model_validate_json(original))
    assert result.output_or_raise() == "done"
    restored = HarnessState.model_validate_json(result.state.model_dump_json())
    items = [
        item
        for message in restored.message_history
        if isinstance(message, ModelRequest)
        for item in request_input_content(message)
        if isinstance(item.value, BinaryContent)
    ]
    assert [(item.value.data, item.value.media_type) for item in items] == [(b"same", "image/png")] * 2
    if repair == "orphan":
        # Native removal moves the prompt. Missing annotations use normal
        # defaults rather than reconstructing the old positional association.
        assert [item.metadata for item in items] == [ContentMetadata(), ContentMetadata()]
    assert previous.model_dump_json() == original


@pytest.mark.anyio
async def test_compaction_rebuilds_annotations_without_inheriting_template_slots() -> None:
    from a13n_harness.capabilities import CompactionCapability, CompactionPolicy
    from pydantic_ai.messages import ModelResponse, TextPart
    from pydantic_ai.usage import RequestUsage

    original = input_request(
        [
            ContentItem("first", ContentMetadata(source_id="first")),
            ContentItem("second", ContentMetadata(source_id="second", display=False)),
        ]
    )
    previous = HarnessState.new(
        message_history=(
            original,
            ModelResponse(parts=[TextPart("old response")], usage=RequestUsage(input_tokens=2100)),
        )
    )
    calls = 0

    async def model(messages, info):
        nonlocal calls
        calls += 1
        yield "summary" if calls == 1 else "done"

    executable = HarnessBuilder().build(
        AgentSpec(),
        model=FunctionModel(stream_function=model),
        output_type=str,
        capabilities=[CompactionCapability(CompactionPolicy(trigger_tokens=2000))],
    )
    result = await executable.run("Continue", previous_state=previous)
    assert result.output_or_raise() == "done"
    assert calls == 2
    restored = HarnessState.model_validate_json(result.state.model_dump_json())
    items = [
        item
        for message in restored.message_history
        if isinstance(message, ModelRequest)
        for item in request_input_content(message)
    ]
    assert [item.value for item in items if item.metadata.display] == ["Continue"]


def test_handoff_rebuilds_annotations_and_preserves_replayed_request_annotations() -> None:
    from a13n_harness._handoff import _HandoffState
    from a13n_harness.capabilities.context import _build_restored_history

    original = input_request(
        [
            ContentItem("first", ContentMetadata(source_id="first")),
            ContentItem("second", ContentMetadata(source_id="second", display=False)),
        ]
    )
    messages = _build_restored_history(
        [original], _HandoffState(summary="summary", operation_id="handoff-one"), retained_requests=(original,)
    )
    restored = ModelMessagesTypeAdapter.validate_json(ModelMessagesTypeAdapter.dump_json(messages))
    summary_items = request_input_content(restored[0])
    assert all(item.metadata.source_id not in {"first", "second"} for item in summary_items)
    assert [item.metadata.source_id for item in request_input_content(restored[1])] == ["first", "second"]
    assert [item.metadata.display for item in request_input_content(restored[1])] == [True, False]
