"""Tests for bounded async question answer receipts across backend, privacy, and TUI."""

from __future__ import annotations

from datetime import UTC, datetime

from a13n_harness._json import dump_json_bytes
from a13n_harness.tool_execution import ExternalExecutionState, StoredToolExecution, ToolExecutionRecord
from a13n_harness_ui.background_input import background_input
from a13n_harness_ui.display_history import DisplayHistory
from a13n_harness_ui.display_projection import display_entries, display_turns
from a13n_harness_ui.guest_tool_privacy import guest_changes, guest_item
from a13n_harness_ui.interactive.history import restore_transcript
from a13n_harness_ui.interactive.rendering import Status, StreamRenderer
from a13n_harness_ui.live import RootStreamEvent
from a13n_harness_ui.question_receipts import (
    MAX_RECEIPT_BYTES,
    MAX_TOTAL_RECEIPTS_BYTES,
    bound_question_receipts,
    build_question_receipt,
    question_receipts_from_metadata,
)
from a13n_harness_ui.sharing import GuestToolEvents, guest_transcript
from a13n_harness_ui.surfaces import TranscriptPage
from a13n_stream_protocol.display import DisplayFold, Item, StreamPosition


def _stored_question(
    execution_id: str,
    *,
    questions: list[dict[str, object]],
    result: dict[str, object] | None,
    status: str = "succeeded",
) -> StoredToolExecution:
    now = datetime.now(UTC)
    record = ToolExecutionRecord(
        execution_id=execution_id,
        thread_id="thread-1",
        run_id="run-1",
        tool_call_id=f"call-{execution_id}",
        tool_name="ask_user_question_async",
        status=status,  # type: ignore[arg-type]
        foreground_released=True,
        external_kind="ask_user_question",
        created_at=now,
        completed_at=now if status != "running" else None,
        result_available=status == "succeeded",
    )
    external = ExternalExecutionState(
        kind="ask_user_question",
        tool_identity="interaction.ask_user_question_async",
        arguments={"questions": questions},
        awaiting_response=status == "running",
    )
    return StoredToolExecution(record=record, result=result, external=external)


def _render_tui(renderer: StreamRenderer, *, detailed: bool = False, width: int = 120) -> str:
    renderer.transcript.detailed = detailed
    renderer.transcript.dirty = True
    renderer.transcript.render(width)
    return "\n".join("".join(text for _, text in row) for row in renderer.transcript.rows).strip()


def test_build_question_receipt_ignores_non_succeeded_and_bounds_oversized_payloads() -> None:
    cancelled = _stored_question(
        "exec_cancel",
        questions=[
            {
                "header": "Choice",
                "question": "Pick one",
                "options": [{"label": "A", "description": "a"}, {"label": "B", "description": "b"}],
            }
        ],
        result=None,
        status="cancelled",
    )
    assert build_question_receipt(cancelled) is None

    huge_question = "Q" * 6_000
    huge_response = "R" * 40_000
    oversized = _stored_question(
        "exec_big",
        questions=[
            {
                "header": "Large",
                "question": huge_question,
                "options": [
                    {"label": "OptA", "description": "D" * 3_000},
                    {"label": "OptB", "description": "Other"},
                ],
            }
        ],
        result={"answers": {huge_question: "OptA"}, "response": huge_response},
    )
    bounded = build_question_receipt(oversized)
    assert bounded is not None
    assert bounded.get("truncated") is True
    assert len(dump_json_bytes(bounded)) <= MAX_RECEIPT_BYTES

    batch = bound_question_receipts(
        [
            _stored_question(
                f"exec_batch_{i}",
                questions=[
                    {
                        "header": f"Q{i}",
                        "question": f"Question {i} " + ("x" * 2_000),
                        "options": [
                            {"label": "Yes", "description": "d" * 400},
                            {"label": "No", "description": "d" * 400},
                        ],
                    }
                ],
                result={"answers": {f"Question {i} " + ("x" * 2_000): "Yes"}, "response": "r" * 4_000},
            )
            for i in range(6)
        ]
    )
    assert len(batch) == 6
    assert len(dump_json_bytes(list(batch))) <= MAX_TOTAL_RECEIPTS_BYTES


def test_display_projection_preserves_receipt_without_fake_turn_or_steering_count() -> None:
    execution = _stored_question(
        "exec_proj",
        questions=[
            {
                "header": "Mode",
                "question": "Sync or async?",
                "options": [
                    {"label": "Async", "description": "Non-blocking"},
                    {"label": "Sync", "description": "Blocking"},
                ],
            }
        ],
        result={"answers": {"Sync or async?": "Async"}},
    )
    receipts = bound_question_receipts([execution])
    (item,) = background_input(
        "hidden prompt", ("exec_proj",), source="tool_execution", private=True, question_receipts=receipts
    )
    meta = item.metadata.model_dump(mode="json")

    now = datetime.now(UTC)
    display = DisplayHistory(
        run_id="run-1",
        position=StreamPosition(attempt=1, sequence=4),
        completed=("item-assistant",),
        items=(
            Item(
                id="item-user",
                kind="text_message",
                state="completed",
                ordinal=1,
                started_at=now,
                ended_at=now,
                first_stream_id="1-1",
                last_stream_id="1-1",
                content={"role": "user", "input_source": "user", "input_group": "g1", "text": "Start work"},
            ),
            Item(
                id="item-assistant",
                kind="text_message",
                state="completed",
                ordinal=2,
                started_at=now,
                ended_at=now,
                first_stream_id="1-2",
                last_stream_id="1-2",
                content={"role": "assistant", "responseGroup": "rg1", "text": "Asked an async question."},
            ),
            # Native active steer observation whose value was omitted by size cap.
            Item(
                id="item-receipt-obs",
                kind="observation",
                state="completed",
                ordinal=3,
                started_at=now,
                ended_at=now,
                first_stream_id="1-3",
                last_stream_id="1-3",
                content={"name": "a13n.input.tool_execution", "value": "[Content omitted]", "metadata": meta},
            ),
            # ACP queued steer text_message must not inflate steering_count or create a turn.
            Item(
                id="item-receipt-acp",
                kind="text_message",
                state="completed",
                ordinal=4,
                started_at=now,
                ended_at=now,
                first_stream_id="1-4",
                last_stream_id="1-4",
                content={
                    "role": "user",
                    "input_source": "steering",
                    "input_group": "g-acp",
                    "text": "hidden",
                    "metadata": meta,
                },
            ),
        ),
    )

    turns = display_turns(display)
    assert len(turns) == 1
    assert turns[0].input_position == 0
    assert turns[0].output_position == 1
    assert turns[0].final_position == 1
    assert turns[0].steering_count == 0

    entries = display_entries(display)
    extracted = [r for entry in entries for part in entry.parts for r in question_receipts_from_metadata(part.metadata)]
    assert len(extracted) == 2
    assert extracted[0].execution_id == "exec_proj"

    # Guest projections scrub receipts from entries, items, patches, and raw events.
    sentinel = "Sync or async?"
    page = TranscriptPage(entries=entries, boundary_entries=entries, total=len(entries))
    assert sentinel not in guest_transcript(page).model_dump_json()
    assert "Async" not in guest_transcript(page).model_dump_json()
    assert guest_item(display.items[2]) is None
    assert guest_item(display.items[3]) is None

    fold = DisplayFold("run-guest", full_content=True)
    obs_event = {
        "type": "CUSTOM",
        "name": "a13n.input.tool_execution",
        "metadata": meta,
        "value": {"event": {"content": "hidden", "role": "user", "source": "tool_execution", "message_id": "m1"}},
    }
    folded = fold.fold([obs_event])[0]
    _, guest_patch = guest_changes({}, folded.item)
    assert guest_patch is None

    guest_events = GuestToolEvents()
    scrubbed_event = guest_events.event(
        "run-guest",
        RootStreamEvent(index=0, event_type="CUSTOM", payload=obs_event, payload_omitted=False),
    )
    assert scrubbed_event.payload is None


def test_tui_restore_transcript_respects_history_byte_budget_for_receipts(monkeypatch) -> None:
    from a13n_harness_ui.interactive import history as interactive_history
    from a13n_harness_ui.question_receipts import format_tui_question_receipt

    now = datetime.now(UTC)
    items = []
    single_size = 0
    for idx in range(3):
        execution = _stored_question(
            f"exec_budget_{idx}",
            questions=[
                {
                    "header": f"Topic {idx}",
                    "question": f"Question {idx}: " + ("detail " * 18),
                    "options": [
                        {"label": f"Choice {idx}", "description": "Option description " * 6},
                        {"label": "Other", "description": "Fallback"},
                    ],
                }
            ],
            result={"answers": {f"Question {idx}: " + ("detail " * 18): f"Choice {idx}"}},
        )
        receipts = bound_question_receipts([execution])
        single_size = max(
            single_size,
            len(
                format_tui_question_receipt(
                    question_receipts_from_metadata(
                        {"source_id": "tool_execution.completion", "harness_ui": {"question_receipts": list(receipts)}}
                    )[0]
                )[1].encode("utf-8")
            ),
        )
        (content_item,) = background_input(
            "hidden", (f"exec_budget_{idx}",), source="tool_execution", private=True, question_receipts=receipts
        )
        items.append(
            Item(
                id=f"item-{idx}",
                kind="text_message",
                state="completed",
                ordinal=idx + 1,
                started_at=now,
                ended_at=now,
                first_stream_id=f"1-{idx + 1}",
                last_stream_id=f"1-{idx + 1}",
                content={
                    "role": "user",
                    "input_source": "user",
                    "text": "hidden",
                    "metadata": content_item.metadata.model_dump(mode="json"),
                },
            )
        )

    display = DisplayHistory(run_id="run-budget", position=StreamPosition(attempt=1, sequence=3), items=tuple(items))
    entries = display_entries(display)
    page = TranscriptPage(entries=entries, total=len(entries))

    monkeypatch.setattr(interactive_history, "_HISTORY_BYTES", single_size + 32)
    renderer = StreamRenderer(Status())
    try:
        restore_transcript(renderer, page)
        assert renderer.transcript.evicted is True
        text = _render_tui(renderer, detailed=False)
        assert "Recent history only" in text
        assert "Topic 2" in text
        assert "Topic 0" not in text
    finally:
        renderer.transcript.close()
