"""Tests for shared control-marker parsing, excerpts, and TUI presentation."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest
from a13n_harness.content import ContentMetadata
from a13n_harness_ui.acp_execution import _QuietMarkerBuffer
from a13n_harness_ui.control_markers import (
    FINISH_SILENTLY_MARKER,
    GOAL_BLOCKED_MARKER,
    GOAL_COMPLETE_MARKER,
    is_quiet_completion_marker,
    is_quiet_completion_prefix,
    is_quiet_completion_tool,
    remap_citations,
    strip_control_markers,
    strip_control_markers_with_ranges,
)
from a13n_harness_ui.conversation import ConversationExcerpt, assistant_excerpt_text, checkpoint_excerpt
from a13n_harness_ui.interactive.citations import cited_text
from a13n_harness_ui.interactive.history import restore_transcript
from a13n_harness_ui.interactive.rendering import Status, StreamRenderer
from a13n_harness_ui.surfaces import TranscriptEntry, TranscriptPage, TranscriptPart
from a13n_stream_protocol.citations import Citation, CitationAnchor, WebCitationSource
from a13n_stream_protocol.display import Item
from acp import schema
from pydantic_ai.messages import ModelResponse, TextPart


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (FINISH_SILENTLY_MARKER, True),
        (f"  {FINISH_SILENTLY_MARKER} \n", True),
        (f"    {FINISH_SILENTLY_MARKER}\n", False),
        (f"\t{FINISH_SILENTLY_MARKER}\n", False),
        (f"```\n{FINISH_SILENTLY_MARKER}\n```", True),
        (f"```text\n{FINISH_SILENTLY_MARKER}\n```", False),
        (f"~~~\n  {FINISH_SILENTLY_MARKER}\n~~~", True),
        (f"Done.\n{FINISH_SILENTLY_MARKER}", False),
        ("", False),
        ("   \n", False),
    ],
)
def test_is_quiet_completion_marker(text: str, expected: bool) -> None:
    assert is_quiet_completion_marker(text) is expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("", True),
        ("  \n", True),
        ("[", True),
        ("[FINISH_", True),
        (f"  {FINISH_SILENTLY_MARKER}\n ", True),
        (f"    {FINISH_SILENTLY_MARKER}", False),
        ("    [FIN", False),
        ("```\n[FIN", True),
        ("```\n[FINISH_SILENTLY]\n``", True),
        ("```python\n", False),
        ("[Note]", False),
        ("Hello", False),
        (f"{FINISH_SILENTLY_MARKER}\nMore text", False),
    ],
)
def test_is_quiet_completion_prefix(text: str, expected: bool) -> None:
    assert is_quiet_completion_prefix(text) is expected


def test_strip_control_markers_preserves_inline_and_multiline_code() -> None:
    prose = f"Use `{GOAL_COMPLETE_MARKER}` or `{GOAL_BLOCKED_MARKER}` only when done.\n- {GOAL_COMPLETE_MARKER}"
    assert strip_control_markers(prose) == (prose, None)

    code = f'```python\nMARKER = "{GOAL_COMPLETE_MARKER}"\n{GOAL_COMPLETE_MARKER}\n```'
    assert strip_control_markers(code) == (code, None)

    indented_code = f"Example:\n\n    first line\n    {GOAL_COMPLETE_MARKER}\n    last line"
    assert strip_control_markers(indented_code) == (indented_code, None)
    assert strip_control_markers(f"\t{GOAL_BLOCKED_MARKER}") == (f"\t{GOAL_BLOCKED_MARKER}", None)
    assert strip_control_markers(f"    {GOAL_COMPLETE_MARKER[:6]}", streaming=True) == (
        f"    {GOAL_COMPLETE_MARKER[:6]}",
        None,
    )

    assert strip_control_markers(f"All checks passed.\n{GOAL_COMPLETE_MARKER}") == ("All checks passed.", "complete")
    assert strip_control_markers(f"Done.\r\n{GOAL_COMPLETE_MARKER}\r\n") == ("Done.", "complete")
    joined = f"Done.\u2028{GOAL_COMPLETE_MARKER}"
    assert strip_control_markers(joined) == (joined, None)
    assert strip_control_markers(f"```\n{GOAL_COMPLETE_MARKER}\n```") == ("", "complete")
    assert strip_control_markers(f"Need token.\n{GOAL_COMPLETE_MARKER}\n{GOAL_BLOCKED_MARKER}") == (
        "Need token.",
        "blocked",
    )
    assert strip_control_markers(f"Already posted.\n{FINISH_SILENTLY_MARKER}") == ("Already posted.", None)
    assert strip_control_markers(f"Done.\n{GOAL_COMPLETE_MARKER[:6]}", streaming=True) == ("Done.", None)
    assert strip_control_markers(GOAL_COMPLETE_MARKER, streaming=True) == ("", None)
    assert strip_control_markers("Done.\n[Note", streaming=True) == ("Done.\n[Note", None)
    tagged_quiet = f"```text\n{FINISH_SILENTLY_MARKER}\n```"
    assert strip_control_markers(tagged_quiet) == (tagged_quiet, None)


def test_quiet_marker_buffer_preserves_chunked_prose_and_citation_ordering() -> None:
    buf = _QuietMarkerBuffer()
    first = schema.AgentMessageChunk(
        session_update="agent_message_chunk",
        message_id="m-1",
        content=schema.TextContentBlock(type="text", text=FINISH_SILENTLY_MARKER),
    )
    second = schema.AgentMessageChunk(
        session_update="agent_message_chunk",
        message_id="m-1",
        content=schema.TextContentBlock(type="text", text=" is a marker"),
    )
    assert buf.accept(first) == []
    emitted = buf.accept(second)
    assert "".join(chunk.content.text for chunk in emitted if isinstance(chunk.content, schema.TextContentBlock)) == (
        f"{FINISH_SILENTLY_MARKER} is a marker"
    )

    # Steering in flight drops the earlier standalone quiet marker before emitting the steered reply.
    buf.reset()
    assert buf.accept(first) == []
    steered = schema.AgentMessageChunk(
        session_update="agent_message_chunk",
        message_id="m-1",
        content=schema.TextContentBlock(type="text", text="Steered answer."),
    )
    emitted_steered = buf.accept(steered, steering_in_flight=True)
    assert (
        "".join(chunk.content.text for chunk in emitted_steered if isinstance(chunk.content, schema.TextContentBlock))
        == "Steered answer."
    )

    # Empty citation profile chunks wait behind buffered prefix chunks instead of overtaking them.
    buf.reset()
    prefix = schema.AgentMessageChunk(
        session_update="agent_message_chunk",
        message_id="m-2",
        content=schema.TextContentBlock(type="text", text="["),
    )
    citation_chunk = schema.AgentMessageChunk(
        session_update="agent_message_chunk",
        message_id="m-2",
        content=schema.TextContentBlock(type="text", text=""),
        field_meta={"a13n.profile": {"citations": [{"sources": [{"kind": "web", "url": "https://example.com"}]}]}},
    )
    tail = schema.AgentMessageChunk(
        session_update="agent_message_chunk",
        message_id="m-2",
        content=schema.TextContentBlock(type="text", text="Note]"),
    )
    assert buf.accept(prefix) == []
    assert buf.accept(citation_chunk) == []
    flushed = buf.accept(tail)
    assert [
        (chunk.content.text if isinstance(chunk.content, schema.TextContentBlock) else None, chunk.field_meta)
        for chunk in flushed
    ] == [("[", None), ("", citation_chunk.field_meta), ("Note]", None)]


def test_strip_control_markers_remaps_citations_for_leading_and_trailing_markers() -> None:
    leading_text = f"{GOAL_COMPLETE_MARKER}\nClaim. More text"
    claim_start = leading_text.index("Claim.")
    claim_end = claim_start + len("Claim.")
    citation = Citation(
        sources=(WebCitationSource(url="https://example.com/spec", title="Spec"),),
        anchor=CitationAnchor(kind="content", start=claim_start, end=claim_end),
    )
    cleaned, marker, removed = strip_control_markers_with_ranges(leading_text)
    assert (cleaned, marker) == ("Claim. More text", "complete")
    remapped = remap_citations([citation], removed, len(cleaned))
    assert remapped is not None and remapped[0].anchor == CitationAnchor(kind="content", start=0, end=6)
    rendered = cited_text(cleaned, remapped)
    assert rendered.startswith("Claim.[1] More text")

    trailing_text = f"Claim.\n\n{GOAL_COMPLETE_MARKER}"
    trailing_citation = Citation(
        sources=(WebCitationSource(url="https://example.com/spec", title="Spec"),),
        anchor=CitationAnchor(kind="content", start=0, end=6),
    )
    t_cleaned, t_marker, t_removed = strip_control_markers_with_ranges(trailing_text)
    assert (t_cleaned, t_marker) == ("Claim.", "complete")
    assert t_removed == ((6, len(trailing_text)),)
    t_remapped = remap_citations([trailing_citation], t_removed, len(t_cleaned))
    assert t_remapped is not None and t_remapped[0].anchor == CitationAnchor(kind="content", start=0, end=6)


def test_is_quiet_completion_tool_recognizes_native_host_and_legacy_wrapped() -> None:
    assert is_quiet_completion_tool("finish_silently", None) is True
    assert is_quiet_completion_tool("finish_silently", None, acp_peer=True) is False
    assert is_quiet_completion_tool("finish_silently", {"hostTool": True}, acp_peer=True) is True
    assert is_quiet_completion_tool("finish_silently", {"title": "Peer command"}) is False
    wrapped_host = json.dumps({"ServerName": "harness-host", "ToolName": "finish_silently", "Arguments": {}})
    wrapped_other = json.dumps({"ServerName": "other", "ToolName": "finish_silently", "Arguments": {}})
    assert is_quiet_completion_tool("call_mcp_tool", {"name": "call_mcp_tool"}, wrapped_host) is True
    assert is_quiet_completion_tool("call_mcp_tool", {"name": "call_mcp_tool"}, wrapped_other) is False


def test_assistant_excerpts_omit_standalone_control_markers() -> None:
    assert assistant_excerpt_text(f"Verified fix.\n{GOAL_COMPLETE_MARKER}") == "Verified fix."
    assert assistant_excerpt_text(GOAL_COMPLETE_MARKER) == ""
    excerpt = checkpoint_excerpt(
        ConversationExcerpt(),
        [ModelResponse(parts=[TextPart(content=f"Waiting for credentials.\n{GOAL_BLOCKED_MARKER}")])],
    )
    assert excerpt.latest_reply == "Waiting for credentials."


def test_tui_hides_quiet_tools_and_formats_goal_markers() -> None:
    now = datetime.now(UTC)
    renderer = StreamRenderer(Status())
    wrapped_args = json.dumps({"ServerName": "harness-host", "ToolName": "finish_silently", "Arguments": {}})
    renderer._display_rows(
        [
            Item(
                id="itm-native-quiet",
                ordinal=1,
                kind="tool_call",
                state="completed",
                first_stream_id="1-1",
                last_stream_id="1-2",
                started_at=now,
                ended_at=now,
                content={"toolCallId": "quiet-1", "toolCallName": "finish_silently", "arguments": "{}", "result": ""},
            ),
            Item(
                id="itm-legacy-wrapped",
                ordinal=2,
                kind="tool_call",
                state="completed",
                first_stream_id="1-3",
                last_stream_id="1-4",
                started_at=now,
                ended_at=now,
                content={
                    "toolCallId": "call_legacy",
                    "toolCallName": "call_mcp_tool",
                    "acpPeerTool": True,
                    "arguments": wrapped_args,
                    "acp": {"title": "MCP Tool finish_silently", "name": "call_mcp_tool"},
                    "result": '{"ok": true}',
                },
            ),
            Item(
                id="itm-peer-private",
                ordinal=3,
                kind="tool_call",
                state="completed",
                first_stream_id="1-5",
                last_stream_id="1-6",
                started_at=now,
                ended_at=now,
                content={
                    "toolCallId": "peer-1",
                    "toolCallName": "finish_silently",
                    "acpPeerTool": True,
                    "arguments": "{}",
                    "acp": {"title": "Peer command"},
                    "result": "ok",
                },
            ),
            Item(
                id="itm-goal",
                ordinal=4,
                kind="text_message",
                state="completed",
                first_stream_id="1-7",
                last_stream_id="1-8",
                started_at=now,
                ended_at=now,
                content={
                    "messageId": "m-1",
                    "role": "assistant",
                    "text": f"All checks passed.\n{GOAL_COMPLETE_MARKER}",
                },
            ),
        ],
        run_id="run-1",
    )
    rendered = "\n".join(block.source for block in renderer.transcript.blocks.values())
    assert "MCP Tool finish_silently" not in rendered
    assert "call_mcp_tool" not in rendered
    assert "finish_silently | returned" in rendered
    assert "All checks passed." in rendered
    assert "Agent reported complete" in rendered
    assert GOAL_COMPLETE_MARKER not in rendered
    renderer.transcript.close()

    history_renderer = StreamRenderer(Status())
    page = TranscriptPage(
        total=1,
        entries=(
            TranscriptEntry(
                position=0,
                message_kind="response",
                parts=(
                    TranscriptPart(
                        kind="tool_call",
                        tool_name="call_mcp_tool",
                        tool_call_id="legacy-1",
                        value=wrapped_args,
                        metadata=ContentMetadata.model_validate(
                            {"acp": {"title": "MCP Tool finish_silently", "name": "call_mcp_tool"}}
                        ),
                    ),
                    TranscriptPart(
                        kind="tool_result",
                        tool_name="call_mcp_tool",
                        tool_call_id="legacy-1",
                        value='{"ok": true, "silent": true}',
                        metadata=ContentMetadata.model_validate(
                            {"acp": {"title": "MCP Tool finish_silently", "name": "call_mcp_tool"}}
                        ),
                    ),
                    TranscriptPart(
                        kind="assistant",
                        text=f"Waiting on external review.\n{GOAL_BLOCKED_MARKER}",
                    ),
                ),
            ),
        ),
    )
    restore_transcript(history_renderer, page)
    history_text = "\n".join(block.source for block in history_renderer.transcript.blocks.values())
    assert "call_mcp_tool" not in history_text
    assert "MCP Tool finish_silently" not in history_text
    assert "Waiting on external review." in history_text
    assert "Agent reported blocked" in history_text
    assert GOAL_BLOCKED_MARKER not in history_text
    history_renderer.transcript.close()


def test_tui_preserves_early_peer_tool_clears_stale_streaming_goal_and_avoids_call_id_collision() -> None:
    now = datetime.now(UTC)
    renderer = StreamRenderer(Status())
    # Private ACP peer tool arriving before a13n.acp.tool metadata must stay visible.
    renderer._display_rows(
        [
            Item(
                id="itm-peer-early",
                ordinal=1,
                kind="tool_call",
                state="in_progress",
                first_stream_id="1-1",
                last_stream_id="1-1",
                started_at=now,
                content={
                    "toolCallId": "peer-early-1",
                    "toolCallName": "finish_silently",
                    "acpPeerTool": True,
                    "arguments": "{}",
                },
            ),
            Item(
                id="itm-stream-goal",
                ordinal=2,
                kind="text_message",
                state="in_progress",
                first_stream_id="1-2",
                last_stream_id="1-2",
                started_at=now,
                content={
                    "messageId": "m-stream",
                    "role": "assistant",
                    "text": GOAL_COMPLETE_MARKER,
                },
            ),
        ],
        run_id="run-1",
    )
    mid_rendered = "\n".join(block.source for block in renderer.transcript.blocks.values())
    assert "finish_silently" in mid_rendered
    assert "Agent reported complete" not in mid_rendered

    # Completing as literal prose must not leave any stale Goal status block.
    renderer._display_rows(
        [
            Item(
                id="itm-stream-goal",
                ordinal=2,
                kind="text_message",
                state="completed",
                first_stream_id="1-2",
                last_stream_id="1-3",
                started_at=now,
                ended_at=now,
                content={
                    "messageId": "m-stream",
                    "role": "assistant",
                    "text": f"{GOAL_COMPLETE_MARKER} is a marker",
                },
            ),
        ],
        run_id="run-1",
    )
    final_rendered = "\n".join(block.source for block in renderer.transcript.blocks.values())
    assert f"{GOAL_COMPLETE_MARKER} is a marker" in final_rendered
    assert "Agent reported complete" not in final_rendered
    renderer.transcript.close()

    # Cross-Run tool_call_id reuse must only hide the quiet tool and its own paired result.
    wrapped_args = json.dumps({"ServerName": "harness-host", "ToolName": "finish_silently", "Arguments": {}})
    history_renderer = StreamRenderer(Status())
    page = TranscriptPage(
        total=2,
        entries=(
            TranscriptEntry(
                position=0,
                message_kind="response",
                parts=(
                    TranscriptPart(
                        kind="tool_call",
                        tool_name="call_mcp_tool",
                        tool_call_id="c1",
                        value=wrapped_args,
                        metadata=ContentMetadata.model_validate({"acp": {"name": "call_mcp_tool"}}),
                    ),
                    TranscriptPart(
                        kind="tool_result",
                        tool_name="call_mcp_tool",
                        tool_call_id="c1",
                        value='{"ok": true}',
                        metadata=ContentMetadata.model_validate({"acp": {"name": "call_mcp_tool"}}),
                    ),
                ),
            ),
            TranscriptEntry(
                position=1,
                message_kind="response",
                parts=(
                    TranscriptPart(kind="tool_call", tool_name="view", tool_call_id="c1", value={"file_path": "a.py"}),
                    TranscriptPart(kind="tool_result", tool_name="view", tool_call_id="c1", value="file contents"),
                ),
            ),
        ),
    )
    restore_transcript(history_renderer, page)
    history_text = "\n".join(block.source for block in history_renderer.transcript.blocks.values())
    assert "call_mcp_tool" not in history_text
    assert "view" in history_text
    assert "file contents" in history_text
    history_renderer.transcript.close()
