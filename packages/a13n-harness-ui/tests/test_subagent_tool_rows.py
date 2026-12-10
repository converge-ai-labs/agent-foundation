"""Subagent rows show instructions and return facts without claiming live state."""

from __future__ import annotations

import json

import pytest
from a13n_harness_ui.interactive.rendering import terminal_text
from a13n_harness_ui.interactive.tool_rows import semantic_tool_row, subagent_result_row


@pytest.mark.parametrize("status", ["running"])
def test_delegate_result_reports_only_observed_status_at_return(status):
    semantic = "Delegate to reviewer\n  Review the API."
    result = {"execution_id": "exec-123", "status": status, "output": "not previewed"}
    assert subagent_result_row("delegate", semantic, json.dumps(result)) == (
        f"Delegate to reviewer · exec-123 · {status} at return\n  Review the API."
    )


@pytest.mark.parametrize("accepted,expected", [(True, "accepted for delivery"), (False, "not accepted")])
def test_steering_acknowledgement_is_not_child_consumption_or_completion(accepted, expected):
    semantic = "Steer exec-123\n  Focus on cancellation."
    result = {"execution_id": "exec-123", "accepted": accepted, "enqueue_id": "enqueue-1"}
    assert subagent_result_row("steer_subagent", semantic, json.dumps(result)) == (
        f"Steer exec-123 · {expected}\n  Focus on cancellation."
    )


def test_steer_does_not_acknowledge_a_different_execution():
    result = {"execution_id": "exec-other", "accepted": True}
    assert subagent_result_row("steer_subagent", "Steer exec-123", json.dumps(result)) is None


@pytest.mark.parametrize("name", ["delegate"])
def test_rows_use_existing_renderer_sanitization_boundary(name):
    arguments = {
        "subagent_name": "reviewer\x07",
        "execution_id": "exec-123\x07",
        "prompt": "Inspect \x1b[31mred\x1b[0m\x00 text.",
        "message": "Inspect \x1b[31mred\x1b[0m\x00 text.",
    }
    semantic, _ = semantic_tool_row(name, json.dumps(arguments))
    result = {"execution_id": "exec-123\x07", "status": "running", "accepted": True}
    enriched = subagent_result_row(name, semantic, json.dumps(result))
    assert enriched is not None
    for row in (semantic, enriched):
        sanitized = terminal_text(row)
        assert "\n  Inspect" in sanitized
        assert not any(char in sanitized for char in "\x00\x07\x1b")


@pytest.mark.parametrize("native_first", [True])
@pytest.mark.parametrize("name", ["delegate"])
def test_streamed_subagent_receipts_wrap_and_deduplicate_native_protocol_results(name, native_first):
    from a13n_harness_ui.interactive.rendering import Status, StreamRenderer

    renderer = StreamRenderer(Status())
    arguments = {
        "subagent_name": "reviewer",
        "execution_id": "exec-123",
        "prompt": "Inspect " + "wrapped tasks " * 12,
        "message": "Focus on " + "wrapped guidance " * 12,
    }
    result = (
        {"execution_id": "exec-123", "status": "running"}
        if name == "delegate"
        else {"execution_id": "exec-123", "accepted": True}
    )
    part = {
        "part_kind": "tool-return",
        "tool_name": name,
        "tool_call_id": "call",
        "outcome": "success",
        "content": result,
    }
    native = ("CUSTOM", {"name": "a13n.pydantic_ai.function_tool_result", "value": {"event": {"part": part}}})
    protocol = ("TOOL_CALL_RESULT", {"toolCallId": "call", "content": json.dumps(result)})
    try:
        renderer.ingest("TOOL_CALL_START", {"toolCallId": "call", "toolCallName": name})
        renderer.ingest("TOOL_CALL_ARGS", {"toolCallId": "call", "delta": json.dumps(arguments)})
        renderer.ingest("TOOL_CALL_END", {"toolCallId": "call"})
        renderer.transcript.render(24)
        pending = "\n".join("".join(text for _, text in row) for row in renderer.transcript.rows)
        assert "wrapped" in pending and "…" in pending
        assert "at return" not in pending and "accepted" not in pending
        events = [native, protocol] if native_first else [protocol, native]
        for event in events + events:
            renderer.ingest(*event)
        assert len(renderer.transcript.blocks) == 1
        renderer.transcript.render(24)
        visible = "\n".join("".join(text for _, text in row) for row in renderer.transcript.rows)
        assert "wrapped" in visible and "exec-123" in visible
        assert ("at return" if name == "delegate" else "accepted for delivery") in " ".join(visible.split())
        assert "Call tool" not in visible and len(visible.splitlines()) > 4
        source = next(iter(renderer.transcript.blocks.values())).source
        assert "part_kind" in source and "Additional tool result" in source
        assert "wrapped tasks" in source or "wrapped guidance" in source
    finally:
        renderer.transcript.close()


def test_native_subagent_failure_is_not_overwritten_by_protocol_success():
    from a13n_harness_ui.interactive.rendering import Status, StreamRenderer

    renderer = StreamRenderer(Status())
    try:
        renderer.ingest("TOOL_CALL_START", {"toolCallId": "call", "toolCallName": "steer_subagent"})
        renderer.ingest(
            "TOOL_CALL_ARGS", {"toolCallId": "call", "delta": '{"execution_id":"exec-123","message":"new guidance"}'}
        )
        renderer.ingest("TOOL_CALL_END", {"toolCallId": "call"})
        part = {
            "part_kind": "tool-return",
            "tool_name": "steer_subagent",
            "tool_call_id": "call",
            "outcome": "denied",
            "content": "not allowed",
        }
        renderer.ingest("CUSTOM", {"name": "a13n.pydantic_ai.function_tool_result", "value": {"event": {"part": part}}})
        renderer.ingest(
            "TOOL_CALL_RESULT", {"toolCallId": "call", "content": '{"execution_id":"exec-123","accepted":true}'}
        )
        block = next(iter(renderer.transcript.blocks.values()))
        assert "denied" in block.preview and "accepted for delivery" not in block.preview
        assert len(renderer.transcript.blocks) == 1
    finally:
        renderer.transcript.close()
