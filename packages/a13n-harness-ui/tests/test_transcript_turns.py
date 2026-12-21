from __future__ import annotations

import pytest
from a13n_harness import HarnessBuilder, HarnessState, RunBindings
from a13n_harness_ui.display_history import (
    DisplayHistory,
    DisplayHistoryCollector,
    import_display_history,
    saved_display_history,
    with_display_history,
)
from a13n_harness_ui.display_projection import display_entries, display_turns
from a13n_harness_ui.transcript_entries import transcript_turns
from pydantic_ai.agent.spec import AgentSpec
from pydantic_ai.messages import (
    ModelRequest,
    ModelResponse,
    TextContent,
    TextPart,
    ThinkingPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models.function import FunctionModel


def input_message(text: str, source: str) -> ModelRequest:
    return ModelRequest(parts=[UserPromptPart([TextContent(text, metadata={"source_id": source})])])


def test_app_presentations_are_turn_boundaries_independent_of_execution_pages():
    from a13n_harness_ui.mcp_apps.models import AppReference
    from a13n_harness_ui.mcp_apps.snapshots import METADATA_KEY

    reference = AppReference(
        app_id="app-one",
        thread_id="thread-one",
        run_id="run-one",
        tool_call_id="call-one",
        server_id="counter",
        tool_name="counter",
    )
    messages = (
        input_message("Show counter", "input-one"),
        ModelResponse(parts=[ToolCallPart("counter", {}, tool_call_id="call-one")]),
        ModelRequest(
            parts=[
                ToolReturnPart(
                    "counter",
                    {"count": 1},
                    tool_call_id="call-one",
                    metadata={METADATA_KEY: [reference.model_dump(mode="json")]},
                )
            ]
        ),
        ModelResponse(parts=[TextPart("Counter is ready")]),
    )
    turn = transcript_turns(messages, (3,))[0]
    assert turn.app_positions == (2,)
    assert turn.input_position == 0 and turn.output_position == 3


@pytest.mark.anyio
async def test_only_successful_saved_completion_marks_final_and_survives_reload():
    messages = [
        input_message("Question", "input-1"),
        ModelResponse(parts=[TextPart("Progress"), ToolCallPart("read", {}, tool_call_id="call-read")]),
        ModelRequest(parts=[ToolReturnPart("read", "ok", tool_call_id="call-read")]),
    ]
    collector = DisplayHistoryCollector(messages)

    async def model(messages, info):
        yield "First part Second part"

    executable = HarnessBuilder().build(AgentSpec(), output_type=str, model=FunctionModel(stream_function=model))
    result = await executable.run(
        None,
        previous_state=HarnessState.new(message_history=messages),
        bindings=RunBindings.embedded(producer_observer=collector.observe),
    )
    result.output_or_raise()
    assert collector.capture().completed == ()
    completed = collector.capture(completed=True)
    final_position = len(display_entries(completed)) - 1
    assert display_turns(completed)[0].final_position == final_position
    state = with_display_history(result.state, completed)
    reopened = saved_display_history(HarnessState.model_validate_json(state.model_dump_json()))
    assert reopened is not None
    assert display_turns(reopened)[0].final_position == final_position
    assert collector.capture(completed=True).completed == completed.completed
    # Further work without another ordinary input stays in the same turn, but
    # its old final is not evidence that the new work completed.
    continued = DisplayHistoryCollector(result.state.message_history, reopened)
    await executable.run(
        None, previous_state=result.state, bindings=RunBindings.embedded(producer_observer=continued.observe)
    )
    assert display_turns(continued.capture())[0].final_position is None


def test_steering_context_and_hidden_input_do_not_start_turns():
    messages = (
        input_message("Same input", "first"),
        ModelResponse(parts=[TextPart("Progress")]),
        ModelRequest(parts=[UserPromptPart("Steering")], metadata={"a13n.steering-run": "run-1"}),
        ModelRequest(parts=[UserPromptPart("Summary")], metadata={"a13n.context": "handoff"}),
        ModelRequest(parts=[UserPromptPart([TextContent("Internal", metadata={"display": False})])]),
        ModelResponse(parts=[TextPart("Answer")]),
        input_message("Same input", "second"),
        ModelResponse(parts=[TextPart("Next answer")]),
    )
    turns = transcript_turns(messages, (5, 7))
    assert [(turn.turn_id, turn.input_position, turn.end_position, turn.final_position) for turn in turns] == [
        ("first", 0, 6, 5),
        ("second", 6, 8, 7),
    ]
    assert turns[0].steering_count == 1
    assert transcript_turns(messages)[0].final_position is None


@pytest.mark.parametrize("source", ["async_subagent", "tool_execution", "background_process", "envd_session"])
def test_background_notice_sources_do_not_split_turns(source: str):
    from datetime import UTC, datetime

    from a13n_harness_ui.display_history import ordinary_input
    from a13n_stream_protocol.display import Item

    messages = (
        input_message("Build feature", "turn-1"),
        ModelResponse(parts=[TextPart("Working on it")]),
        ModelRequest(
            parts=[UserPromptPart([TextContent("Background update", metadata={"a13n.steering-source": source})])]
        ),
        ModelRequest(
            parts=[UserPromptPart("Idle wake notice")],
            metadata={"a13n.steering-source": source},
        ),
        ModelResponse(parts=[TextPart("Finished")]),
    )
    turns = transcript_turns(messages, (4,))
    assert len(turns) == 1
    assert (turns[0].turn_id, turns[0].input_position, turns[0].end_position, turns[0].final_position) == (
        "turn-1",
        0,
        5,
        4,
    )

    notice_item = Item(
        id="notice-1",
        ordinal=2,
        kind="text_message",
        state="completed",
        first_stream_id="1-1",
        last_stream_id="1-1",
        started_at=datetime(2026, 1, 1, tzinfo=UTC),
        content={
            "role": "user",
            "input_source": "user",
            "text": "Subagent result · Worker · execution_id=exec-1 · succeeded",
            "metadata": {"display": True, "a13n.steering-source": source},
        },
    )
    assert ordinary_input(notice_item) is False

    parent_item = notice_item.model_copy(
        update={
            "id": "parent-1",
            "content": {
                **notice_item.content,
                "metadata": {"display": True, "a13n.steering-source": "parent_agent"},
            },
        }
    )
    assert ordinary_input(parent_item) is True


def test_multiple_parts_and_attachment_only_input_are_single_turns():
    message = ModelRequest(
        parts=[
            UserPromptPart(
                [
                    TextContent("First", metadata={"source_id": "multipart"}),
                    TextContent("Second", metadata={"source_id": "multipart"}),
                ]
            ),
            UserPromptPart([TextContent("hidden", metadata={"display": False})]),
        ]
    )
    attachment = ModelRequest(
        parts=[
            UserPromptPart(
                [
                    TextContent(
                        "Internal attachment path",
                        metadata={"source_id": "attachment", "harness_ui": {"attachment": {"name": "image.png"}}},
                    )
                ]
            )
        ]
    )
    from a13n_harness_ui.display_projection import display_turns

    turns = transcript_turns((message, attachment))
    assert display_turns(import_display_history((message, attachment))) == turns
    assert [(turn.turn_id, turn.preview) for turn in turns] == [
        ("multipart", "First Second"),
        ("attachment", "image.png"),
    ]


def test_completion_preserves_legacy_envelope_and_never_changes_model_messages():
    old = import_display_history([input_message("Old", "old")])
    assert old.completed == ()
    messages = [input_message("New", "new"), ModelResponse(parts=[TextPart("Answer")])]
    completed = import_display_history(messages).model_copy(update={"completed": ("import:1",)})
    assert completed.model_dump().keys() == old.model_dump().keys()
    assert messages[-1].metadata is None
    assert DisplayHistory.model_validate_json(completed.model_dump_json()).completed == ("import:1",)


def test_legacy_closing_output_is_readable_without_claiming_success():
    turns = transcript_turns(
        (
            input_message("Question", "first"),
            ModelResponse(parts=[TextPart("Progress"), ToolCallPart("read", {})]),
            ModelRequest(parts=[ToolReturnPart("read", "ok")]),
            ModelResponse(parts=[ThinkingPart("Private reasoning"), TextPart("First part"), TextPart("Second part")]),
            input_message("Next question", "second"),
        )
    )
    assert turns[0].final_position is None
    assert turns[0].output_position == 3
    assert turns[0].output_preview == "First part Second part"
    assert turns[1].output_position is None
    assert turns[1].output_preview is None


def test_completed_output_preview_is_bounded_and_excludes_reasoning():
    turn = transcript_turns(
        (
            input_message("Question", "first"),
            ModelResponse(parts=[ThinkingPart("Private"), TextPart("Answer " * 200)]),
        ),
        (1,),
    )[0]
    assert turn.final_position == turn.output_position == 1
    assert turn.output_preview is not None
    assert len(turn.output_preview) <= 512
    assert turn.output_preview.startswith("Answer")
    assert "Private" not in turn.output_preview


def test_content_source_identity_deduplicates_additional_input_parts_across_requests():
    first = input_message("First part", "additional")
    second = input_message("Second part", "additional")
    first.metadata = second.metadata = {"a13n.steering-run": "run-1"}
    turn = transcript_turns((input_message("Question", "first"), first, second))[0]
    assert turn.steering_count == 1
