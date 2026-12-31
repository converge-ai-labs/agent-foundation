"""Full semantic blocks, paged layout, and explicit regional interaction."""

from __future__ import annotations

import json

import pytest
from a13n_harness_ui.interactive.rendering import Status, StreamRenderer
from a13n_harness_ui.interactive.transcript import Transcript, TranscriptControl
from a13n_stream_protocol.display import DisplayFold

from .display_test_support import render_snapshot


def _source(renderer: StreamRenderer) -> str:
    return "\n".join(block.source for block in renderer.transcript.blocks.values())


def _text(transcript: Transcript) -> str:
    return "\n".join("".join(fragment[1] for fragment in row) for row in transcript.rows)


def _tool(renderer: StreamRenderer, name: str, args: dict, result: str = "done") -> None:
    renderer.ingest("TOOL_CALL_START", {"toolCallId": "call-1", "toolCallName": name})
    arguments = json.dumps(args)
    for start in range(0, len(arguments), 127):
        renderer.ingest("TOOL_CALL_ARGS", {"toolCallId": "call-1", "delta": arguments[start : start + 127]})
    renderer.ingest("TOOL_CALL_END", {"toolCallId": "call-1"})
    renderer.ingest("TOOL_CALL_RESULT", {"toolCallId": "call-1", "content": result})


def test_large_edit_bypasses_unbounded_diff_work(monkeypatch) -> None:
    import a13n_harness_ui.interactive.panels as panels

    def forbidden(*args, **kwargs):
        raise AssertionError("Large edits must not enter quadratic diff matching")

    monkeypatch.setattr(panels.difflib, "unified_diff", forbidden)
    before = "x\n" * 6000
    renderer = StreamRenderer(Status())
    renderer.ingest("TOOL_CALL_START", {"toolCallId": "edit-1", "toolCallName": "edit"})
    renderer.ingest(
        "CUSTOM",
        {
            "name": "a13n.filesystem.edit_applied",
            "value": {
                "event": {"tool_call_id": "edit-1", "file_path": "a.py", "before": before, "after": before + "last"}
            },
        },
    )
    renderer.ingest("TOOL_CALL_RESULT", {"toolCallId": "edit-1", "content": '{"ok":true}'})
    try:
        renderer.transcript.render(100)
        assert "diff preview omitted (size limit)" in _text(renderer.transcript)
        (block,) = renderer.transcript.blocks.values()
        assert block.kind == "tool"
        assert json.dumps(before + "last") in block.source
        assert json.dumps(before) in block.source
    finally:
        renderer.transcript.close()


def test_regular_tool_folds_without_discarding_full_result() -> None:
    renderer = StreamRenderer(Status())
    _tool(renderer, "read", {"file_path": "a.py"}, "\n".join(f"line {i}" for i in range(100)))
    transcript = renderer.transcript
    transcript.render(80)
    assert "Folded" not in _text(transcript)
    assert len(transcript.blocks) == 1
    assert "Call read a.py" in _text(transcript)
    assert "line 99" not in _text(transcript)
    assert "line 99" in _source(renderer)
    transcript.detailed = True
    transcript.dirty = True
    transcript.render(80)
    assert "line 99" in _text(transcript)
    assert "Folded" not in _text(transcript)
    transcript.close()


def test_long_message_pages_rehydrate_without_4000_row_cutoff() -> None:
    transcript = Transcript()
    source = "\n".join(f"row {i:05d}" for i in range(12000))
    block_id = transcript.append(source)
    transcript.render(80)
    assert "Display truncated" not in transcript.blocks[block_id].source
    assert len(transcript.rows) > 12000
    assert "row 00000" in str(transcript.rows[0])
    assert "row 11999" in str(transcript.rows[-2])
    view = TranscriptControl(transcript)
    view.create_content(80, 20)
    view.scroll(-10000)
    view.create_content(80, 20)
    assert not view.follow
    view.scroll(20000)
    assert view.follow
    transcript.close()


def test_large_stream_reuses_stable_chunks_then_reflows_final_markdown() -> None:
    transcript = Transcript()
    block_id = transcript.append("# Title\n\n" + "streaming line\n" * 3000, markdown=True, streaming=True)
    transcript.render(80)
    block = transcript.blocks[block_id]
    stable = block.chunks[0][1]
    transcript.extend(block_id, "final tail")
    transcript.render(80)
    assert block.chunks[0][1] is stable
    transcript.complete(block_id)
    transcript.render(80)
    assert not block.chunks
    assert stable.closed
    text = _text(transcript)
    assert "Title" in text and "final tail" in " ".join(text.split())
    assert any("bold" in style for style, text in transcript.rows[0])
    transcript.close()


def test_render_cache_does_not_hold_one_descriptor_per_block() -> None:
    import os
    import subprocess
    import sys

    if os.name == "nt":
        pytest.skip("POSIX resource limits")
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            """
import resource
from a13n_harness_ui.interactive.transcript import Transcript
soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
limit = 128 if hard == resource.RLIM_INFINITY else min(128, hard)
resource.setrlimit(resource.RLIMIT_NOFILE, (limit, hard))
assert resource.getrlimit(resource.RLIMIT_NOFILE)[0] <= 128
t = Transcript()
for i in range(400):
    t.append(f'block {i}')
t.render(80)
assert 'block 0' in str(t.rows[0])
assert 'block 399' in str(t.rows[-2])
t.render(40)
t.close()
""",
        ],
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr


def test_input_events_hide_context_without_marking_user_as_assistant() -> None:
    from datetime import UTC, datetime

    from a13n_harness import HarnessEvent
    from a13n_harness.events import input_events
    from a13n_stream_protocol import HarnessAguiObserver
    from pydantic_ai.messages import TextContent

    renderer = StreamRenderer(Status(state="running", mode="detailed"))
    observer = HarnessAguiObserver()
    for sequence, observation in enumerate(
        input_events(
            [
                TextContent("AGENTS.md user question"),
                TextContent("HIDDEN GUIDANCE", metadata={"display": False, "source_id": "test"}),
            ],
            source="user",
            input_id="input-one",
        )
    ):
        source = HarnessEvent(
            thread_id="thread-input",
            run_id="run-input",
            sequence=sequence,
            occurred_at=datetime.now(UTC),
            event=observation,
        )
        for event in observer.observe(source):
            payload = event.model_dump(mode="json")
            renderer.ingest(payload["type"], payload, run_id="run-input")
    assert _source(renderer) == "> AGENTS.md user question"
    assert "HIDDEN" not in renderer.drain()
    assert not renderer.assistant_seen
    assert renderer.status.state == "running"
    # CONTENT remains safe even after a bounded consumer loses START.
    renderer.ingest(
        "TEXT_MESSAGE_CONTENT",
        {
            "messageId": "lost-start",
            "role": "user",
            "delta": "HIDDEN",
            "metadata": {"display": False},
        },
    )
    assert "HIDDEN" not in _source(renderer)

    notice = "Background process process-1 has exited."
    renderer.ingest("TEXT_MESSAGE_CONTENT", {"role": "user", "messageId": "user-notice", "delta": notice})
    renderer.ingest(
        "TEXT_MESSAGE_CONTENT",
        {
            "role": "user",
            "messageId": "activity-notice",
            "delta": notice,
            "metadata": {"a13n.steering-source": "background_process"},
        },
    )
    notices = [block.kind for block in renderer.transcript.blocks.values() if notice in block.source]
    assert notices == ["user", "tool"]
    renderer.transcript.close()


def _unpadded_text(transcript: Transcript) -> str:
    return "\n".join(line.rstrip() for line in _text(transcript).split("\n"))


def test_retained_display_index_is_bounded_across_runs_without_dropping_active_item_bases() -> None:
    renderer = StreamRenderer(Status())
    renderer.transcript.max_blocks = 3

    def ingest(fold, payload):
        (observation,) = fold.fold([payload])
        renderer.ingest(
            payload["type"], payload, run_id=fold.run_id, display_position=fold.position, item=observation.item
        )

    try:
        for index in range(12):
            run_id = f"run-{index}"
            fold = DisplayFold(run_id, full_content=True)
            ingest(fold, {"type": "TEXT_MESSAGE_START", "messageId": "same", "role": "assistant"})
            ingest(fold, {"type": "TEXT_MESSAGE_CONTENT", "messageId": "same", "delta": f"First {index}"})
            (key,) = [key for key in renderer.transcript.semantic_blocks if key[0] == run_id]
            block = renderer.transcript.semantic_blocks[key]
            for number in range(3):
                renderer.append(f"Notice {number}", kind="notice")
            assert block not in renderer.transcript.blocks and key not in renderer.transcript.semantic_blocks
            assert len(renderer._display_items[run_id]) == 1

            ingest(fold, {"type": "TEXT_MESSAGE_CONTENT", "messageId": "same", "delta": " and last"})
            assert not renderer.display_gap
            assert (
                renderer.transcript.blocks[renderer.transcript.semantic_blocks[key]].source == f"First {index} and last"
            )
            renderer.end_live_observation()
            assert not renderer._display_items
            assert len(renderer.transcript.semantic_blocks) <= renderer.transcript.max_blocks
        assert renderer.transcript.evicted
    finally:
        renderer.transcript.close()


def test_reset_replaces_patch_baselines_with_authoritative_snapshot() -> None:
    renderer = StreamRenderer(Status())
    fold = DisplayFold("run-one", full_content=True)
    try:
        fold.fold(
            [
                {"type": "TEXT_MESSAGE_START", "messageId": "old", "role": "assistant"},
                {"type": "TEXT_MESSAGE_CONTENT", "messageId": "old", "delta": "Old attempt"},
            ]
        )
        render_snapshot(renderer, fold)
        assert renderer._display_items["run-one"]
        renderer.ingest("CUSTOM", {"name": "a13n.display.reset", "value": {}}, run_id="run-one")
        assert renderer.display_gap
        new_fold = DisplayFold("run-one", full_content=True)
        new_fold.fold([{"type": "TEXT_MESSAGE_START", "messageId": "new", "role": "assistant"}])
        render_snapshot(renderer, new_fold)
        assert not renderer.display_gap
        assert renderer._display_items["run-one"].keys() == new_fold.items.keys()
        assert "Old attempt" in _source(renderer)
    finally:
        renderer.transcript.close()


def test_terminal_renders_late_acp_host_receipt_as_handoff() -> None:
    from a13n_stream_protocol.acp import AcpRunStream
    from acp import schema

    events = []
    stream = AcpRunStream("thread-test", "run-test", events.append)
    stream.update(schema.ToolCallStart(tool_call_id="call", title="Run code", name="mcp__harness-host__run_code"))
    stream.update(schema.ToolCallProgress(tool_call_id="call", status="completed"))
    receipt = {
        "type": "tool_execution_receipt",
        "execution_id": "exec-late",
        "tool_name": "run_code",
        "status": "running",
        "header": "Tool notification · run_code · execution_id=exec-late · running",
        "message": "Running in the background.",
    }
    stream.update(
        schema.ToolCallProgress(
            tool_call_id="call",
            raw_output={"isError": False, "content": [{"type": "text", "text": json.dumps(receipt)}]},
        )
    )
    fold = DisplayFold("run-test")
    fold.fold(events)
    renderer = StreamRenderer(Status())
    try:
        render_snapshot(renderer, fold)
        renderer.transcript.render(100)
        assert "execution handed off | exec-late" in _text(renderer.transcript)
    finally:
        renderer.transcript.close()
