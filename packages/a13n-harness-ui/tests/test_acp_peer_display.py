import json
from pathlib import Path

import pytest
from a13n_harness.context_breakdown import measure_context
from a13n_harness_ui.acp_peer_display import TERMINAL_PREVIEW_BYTES, PeerToolDisplay, usage_coverage
from a13n_harness_ui.guest_tool_privacy import guest_item
from a13n_stream_protocol.acp import AcpRunStream
from a13n_stream_protocol.display import DisplayFold
from acp import schema
from pydantic_ai.models import ModelRequestParameters
from pydantic_ai.tools import ToolDefinition


def test_peer_usage_accepts_large_canonical_context_breakdown():
    breakdown = measure_context(
        [],
        ModelRequestParameters(
            function_tools=[
                ToolDefinition(
                    name=f"sample_workspace_tool_{index:03}_with_a_descriptive_programmatic_name",
                    parameters_json_schema={"type": "object"},
                )
                for index in range(260)
            ]
        ),
    )
    assert 16 * 1024 < len(breakdown.model_dump_json().encode()) < 48 * 1024
    coverage = usage_coverage({"context": {"contextBreakdown": breakdown.model_dump(mode="json")}}, None)
    assert coverage is not None and coverage.context_breakdown == breakdown


@pytest.mark.parametrize(
    "replacement",
    [
        None,
        [],
        {"groups": {}},
        {
            "counted_input_characters": 2000,
            "groups": {"tools": {"characters": 2000, "items": {f"tool_{i}": {"characters": 1} for i in range(2000)}}},
        },
    ],
    ids=["null", "not-an-object", "invalid-model", "oversized"],
)
def test_peer_usage_clears_replaced_context_breakdowns(replacement):
    breakdown = measure_context([], ModelRequestParameters())
    previous = usage_coverage({"context": {"contextBreakdown": breakdown.model_dump(mode="json")}}, None)
    assert previous is not None and previous.context_breakdown == breakdown
    assert usage_coverage({"context": {}}, previous) == previous
    coverage = usage_coverage(
        {
            "usage": {"combined": {"costPartial": True, "unknownModelCosts": 2}},
            "context": {"contextBreakdown": replacement},
        },
        previous,
    )
    assert coverage is not None
    assert coverage.context_breakdown is None
    assert coverage.cost_partial is True and coverage.unknown_model_costs == 2


def test_peer_terminal_is_a_bounded_read_only_preview_for_the_matching_tool():
    events = []
    stream = AcpRunStream("thread-test", "run-test", events.append)
    compat = PeerToolDisplay()

    def update(call, **meta):
        compat.update(stream, schema.ToolCallProgress(tool_call_id=call, field_meta=meta))

    update("terminal-tool", terminal_info={"terminal_id": "t", "cwd": "/project", "env": {"TOKEN": "private-env"}})
    update("intruder", terminal_info={"terminal_id": "t"}, terminal_output={"terminal_id": "t", "data": "spoof"})
    update("terminal-tool", terminal_output={"terminal_id": "other", "data": "spoof"})
    update("terminal-tool", terminal_output={"terminal_id": "t", "data": "first\x1b[3"})
    update("terminal-tool", terminal_output={"terminal_id": "t", "data": "1m second\x1b]0;private-title"})
    update("terminal-tool", terminal_output={"terminal_id": "t", "data": "\a\n"})
    live = DisplayFold("run-test")
    live.fold(events)
    tool = next(item for item in live.export().items if item.content.get("toolCallId") == "terminal-tool")
    assert tool.content["acp"]["terminalPreview"]["text"] == "first second\n"

    update("terminal-tool", terminal_output={"terminal_id": "t", "data": "é" * 5000 + "\nlast"})
    compat.update(stream, schema.ToolCallProgress(tool_call_id="terminal-tool", status="failed"))
    update("terminal-tool", terminal_exit={"terminal_id": "other", "exit_code": 4})
    compat.update(
        stream,
        schema.ToolCallProgress(
            tool_call_id="terminal-tool",
            content=[schema.ToolCallContentSession(session_id="peer-child")],
            field_meta={"terminal_exit": {"terminal_id": "t", "exit_code": 2, "signal": "SIGTERM"}},
        ),
    )
    update("terminal-tool", terminal_output={"terminal_id": "t", "data": "after exit"})
    stream.finish()
    replay = DisplayFold("run-test", full_content=True)
    replay.fold(events)
    root, other = [item for item in replay.export().items if item.kind == "tool_call"]
    preview = root.content["acp"]["terminalPreview"]
    assert preview == {
        "cwd": "/project",
        "text": preview["text"],
        "truncated": True,
        "exited": True,
        "exitCode": 2,
        "signal": "SIGTERM",
    }
    assert preview["text"].endswith("\nlast")
    assert TERMINAL_PREVIEW_BYTES - 1 <= len(preview["text"].encode()) <= TERMINAL_PREVIEW_BYTES
    assert root.content["acp"]["content"] == [{"type": "session", "sessionId": "peer-child"}]
    assert (
        len(
            [
                event
                for event in events
                if event["type"] == "TOOL_CALL_RESULT" and event["toolCallId"] == "terminal-tool"
            ]
        )
        == 1
    )
    assert "acp" not in other.content
    assert "private-env" not in repr(events)
    assert "spoof" not in repr(events)
    assert "after exit" not in repr(events)
    assert "private-title" not in repr(events)
    visible = guest_item(root)
    assert visible is not None
    assert visible.content == {"toolCallId": "terminal-tool", "toolCallName": "Tool", "outcome": "failed"}


def test_claude_legacy_name_and_parent_hint_yield_to_standard_name():
    events = []
    stream = AcpRunStream("thread-test", "run-test", events.append)
    compat = PeerToolDisplay()
    compat.update(
        stream,
        schema.ToolCallStart(
            tool_call_id="call-child",
            title="Generic",
            field_meta={
                "claudeCode": {
                    "toolName": "LegacyRead",
                    "parentToolUseId": "call-parent",
                    "toolResponse": "private-response",
                }
            },
        ),
    )
    fold = DisplayFold("run-test")
    fold.fold(events)
    (initial,) = [item for item in fold.export().items if item.kind == "tool_call"]
    assert initial.content["toolCallName"] == "LegacyRead"
    compat.update(stream, schema.ToolCallProgress(tool_call_id="call-child", name="StandardRead", status="completed"))
    replay = DisplayFold("run-test")
    replay.fold(events)
    (tool,) = [item for item in replay.export().items if item.kind == "tool_call"]
    assert tool.content["toolCallName"] == "StandardRead"
    assert tool.content["acp"]["parentToolUseId"] == "call-parent"
    assert "private-response" not in repr(events)


def test_agy_wire_shape_uses_standard_diffs_completed_output_and_context_usage():
    # Reduced from observed agy 1.5.20 wire shapes; identifiers, paths,
    # command, prose, and token counts are anonymized fixture values.
    source = Path(__file__).parent / "fixtures" / "agy-1.5.20-updates.json"
    updates = [
        schema.SessionNotification.model_validate({"sessionId": "peer", "update": update}).update
        for update in json.loads(source.read_bytes())
    ]
    events = []
    stream = AcpRunStream("thread-test", "run-test", events.append)
    compat = PeerToolDisplay()
    for update in updates:
        compat.update(stream, update)
    fold = DisplayFold("run-test", full_content=True)
    fold.fold(events)
    items = fold.export().items
    read, edit, run = [item.content for item in items if item.kind == "tool_call"]
    assert read["toolCallName"] == "read_file"
    assert json.loads(read["arguments"]) == {"Path": "/workspace/notes.txt"}
    assert read["result"] == "Original note"
    assert edit["acp"]["content"] == [
        {"type": "diff", "path": "/workspace/notes.txt", "oldText": "Original note", "newText": "Updated note"}
    ]
    assert json.loads(run["result"]) == {"output": "check\n", "exit_code": 0}
    assert json.loads(run["arguments"])["WaitMsBeforeAsync"] == 1000
    assert "terminalPreview" not in run["acp"]
    assert next(item for item in items if item.content.get("name") == "a13n.acp.usage").content["value"] == {
        "used": 1661,
        "size": 128000,
    }


def test_guest_hides_child_text_whenever_the_peer_scope_marker_is_present():
    events = []
    stream = AcpRunStream("thread-test", "run-test", events.append, child_session_id="")
    stream.update(schema.AgentMessageChunk(content=schema.TextContentBlock(text="Private child text")))
    fold = DisplayFold("run-test")
    fold.fold(events)
    (child,) = fold.export().items
    assert child.content["acpSessionId"] == ""
    assert guest_item(child) is None


def test_terminal_peer_display_formats_notice_plan_compaction_cost_and_tool_details():
    from a13n_harness_ui.interactive.peer_display import peer_observation_text, peer_tool_text
    from a13n_harness_ui.interactive.rendering import Status
    from a13n_harness_ui.surfaces import PeerSessionCost

    assert (
        peer_observation_text("a13n.acp.notice", {"title": "Retrying", "severity": "warning"})
        == "ACP warning: Retrying"
    )
    assert (
        peer_observation_text("a13n.acp.plan", {"planId": "p", "type": "markdown", "content": "Check paths"})
        == "Agent plan · p\nCheck paths"
    )
    assert peer_observation_text("a13n.acp.plan", {"planId": "p", "type": "removed"}) == ""
    assert (
        peer_observation_text("a13n.acp.compaction", {"summary": "Kept the user request", "status": "completed"})
        == "Context compaction · completed\nKept the user request"
    )
    assert (
        peer_observation_text("a13n.acp.subagent", {"title": "Review", "state": {"state": "running"}})
        == "Peer session · Review · running"
    )
    tool = peer_tool_text(
        {
            "locations": [{"path": "new.py", "line": 12}],
            "content": [
                {"type": "diff", "path": "new.py", "oldText": None},
                {"type": "diff", "path": "other.py", "oldText": "old"},
            ],
            "terminalPreview": {"exitCode": 2, "text": "Output"},
        }
    )
    assert all(line in tool for line in ("new.py:12", "New file · new.py", "Diff · other.py", "exit 2", "Output"))
    status = Status(peer_cost=PeerSessionCost(amount=1.5, currency="credits"))
    assert "Peer cost 1.5 credits" in status.line()
    assert status.usage_details().endswith("Peer-reported session cost: 1.5 credits")
