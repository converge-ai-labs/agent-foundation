import json

import pytest
from a13n_stream_protocol.acp import AcpRunStream
from a13n_stream_protocol.display import DisplayFold
from acp import schema


def test_acp_citation_patch_and_empty_replacement_fold_into_the_native_message():
    events = []
    stream = AcpRunStream("thread-test", "run-test", events.append)
    fold = DisplayFold("run-test")
    url = "https://example.test/source?q=term#anchor"
    profile = "dev.a13n.harness-ui"
    stream.update(schema.AgentMessageChunk(message_id="peer-message", content=schema.TextContentBlock(text="answer")))
    for citations, expected in [([{"sources": [{"kind": "web", "url": url}]}], [url]), ([], [])]:
        stream.update(
            schema.AgentMessageChunk(
                message_id="peer-message",
                content=schema.TextContentBlock(text=""),
                field_meta={profile: {"citations": citations, "replace": True}},
            )
        )
        fold.fold(events)
        events.clear()
        (message,) = [item for item in fold.items.values() if item.kind == "text_message"]
        assert [item["sources"][0]["url"] for item in message.content["citations"]] == expected


@pytest.mark.parametrize("server", ["harness-host", "other"])
def test_acp_mcp_envelope_only_unwraps_the_host_server(server):
    events = []
    stream = AcpRunStream("thread", "run", events.append)
    args = {"path": "example.codeact.py"}
    raw = {"ServerName": server, "ToolName": "run_program", "Arguments": args}
    stream.update(
        schema.ToolCallStart(tool_call_id="call", title="MCP Tool run_program", name="call_mcp_tool", raw_input=raw)
    )
    stream.update(schema.ToolCallProgress(tool_call_id="call", status="completed", raw_input=raw))
    stream.update(schema.ToolCallProgress(tool_call_id="call", name="call_mcp_tool", raw_output="late result"))
    host = server == "harness-host"
    expected = args if host else raw
    assert [json.loads(event["delta"]) for event in events if event["type"] == "TOOL_CALL_ARGS"] == [expected]
    fold = DisplayFold("run")
    fold.fold(events)
    (row,) = [item for item in fold.items.values() if item.kind == "tool_call"]
    content = row.model_dump(mode="json")["content"]
    assert content["toolCallName"] == ("run_program" if host else "call_mcp_tool")
    assert json.loads(content["arguments"]) == expected
    assert content["acp"].get("hostTool", False) is host
    assert content["result"] == "late result"


def test_acp_projection_owns_tool_cards_and_ignores_hidden_echoes():
    events = []
    stream = AcpRunStream("thread-test", "run-test", events.append)
    stream.update(schema.UserMessageChunk(content=schema.TextContentBlock(text="hidden")))
    stream.update(schema.AgentThoughtChunk(content=schema.TextContentBlock(text="reasoning")))
    assert events[-1]["acpReasoningSummary"] is True
    stream.update(schema.ToolCallStart(tool_call_id="call-1", title="Patch", name="edit", raw_input={"file": "a"}))
    stream.update(
        schema.ToolCallProgress(
            tool_call_id="call-1",
            status="failed",
            locations=[schema.ToolCallLocation(path="/workspace/a", line=3)],
            content=[schema.FileEditToolCallContent(path="/workspace/a", old_text="a", new_text="b")],
            raw_output="failed",
        )
    )
    stream.update(schema.ToolCallProgress(tool_call_id="call-1", status="failed"))
    stream.update(schema.UsageUpdate(used=20, size=100))
    stream.update(
        schema.AgentPlanUpdate(entries=[schema.PlanEntry(content="edit", priority="high", status="completed")])
    )
    stream.update(schema.AgentMessageChunk(content=schema.TextContentBlock(text="answer")))
    stream.finish()
    fold = DisplayFold("run-test")
    fold.fold(events)
    items = fold.export().items
    (tool,) = [item for item in items if item.kind == "tool_call"]
    assert tool.state == "failed"
    assert tool.content["acp"]["locations"] == [{"path": "/workspace/a", "line": 3}]
    assert tool.content["acp"]["content"][0]["newText"] == "b"
    assert [event["type"] for event in events].count("TOOL_CALL_START") == 1
    assert [event["type"] for event in events].count("TOOL_CALL_RESULT") == 1
    assert {item.content["name"] for item in items if item.kind == "observation" and "name" in item.content} == {
        "a13n.acp.plan",
        "a13n.acp.usage",
    }
    assert [item.content["text"] for item in items if item.kind == "text_message"] == ["answer"]
    assert stream.final_text == "answer"


@pytest.mark.parametrize("boundary", ["open_tool", "completed_tool", "duplicate_start", "new_start", "new_progress"])
def test_acp_only_new_tools_split_assistant_text(boundary):
    events = []
    stream = AcpRunStream("thread-test", "run-test", events.append)
    tracked = boundary in {"open_tool", "completed_tool", "duplicate_start"}
    if tracked:
        stream.update(schema.ToolCallStart(tool_call_id="call", title="Background command", status="in_progress"))
    if boundary == "completed_tool":
        stream.update(schema.ToolCallProgress(tool_call_id="call", status="completed"))

    stream.update(schema.AgentMessageChunk(content=schema.TextContentBlock(text="first ")))
    if boundary in {"duplicate_start", "new_start"}:
        stream.update(schema.ToolCallStart(tool_call_id="call", title="New command"))
    else:
        stream.update(schema.ToolCallProgress(tool_call_id="call", status="completed", raw_output="done"))
    stream.update(schema.AgentMessageChunk(content=schema.TextContentBlock(text="second")))
    stream.finish()

    fold = DisplayFold("run-test")
    fold.fold(events)
    assert [item.content["text"] for item in fold.export().items if item.kind == "text_message"] == (
        ["first second"] if tracked else ["first ", "second"]
    )


def test_acp_projects_sdk_usage_cost_notice_and_scoped_child_updates():
    root_events, child_events = [], []
    root = AcpRunStream("thread-test", "run-test", root_events.append)
    child = AcpRunStream("thread-test", "run-test", child_events.append, child_session_id="peer-child")
    root.update(schema.UsageUpdate(used=20, size=100, cost=schema.Cost(amount=0.125, currency="USD")))
    root.update(schema.SessionUpdateNotice(severity="warning", title="Retrying", description="Attempt 2."))
    root.update(
        schema.SessionUpdateSubagentUpdate(session_id="peer-child", title="Research", state=schema.StateUpdate1())
    )
    root.update(schema.AgentMessageChunk(content=schema.TextContentBlock(text="root")))
    child.update(schema.AgentMessageChunk(content=schema.TextContentBlock(text="child")))
    root.finish()
    child.finish()

    observations = {event["name"]: event["value"] for event in root_events if event["type"] == "CUSTOM"}
    assert observations == {
        "a13n.acp.usage": {"used": 20, "size": 100, "cost": {"amount": 0.125, "currency": "USD"}},
        "a13n.acp.notice": {"severity": "warning", "title": "Retrying", "description": "Attempt 2."},
        "a13n.acp.subagent": {"sessionId": "peer-child", "title": "Research", "state": {"state": "running"}},
    }
    assert root.final_text == "root" and child.final_text == "child"
    assert all(event["subagentRunId"] == "peer-child" for event in child_events)
    assert not any(event["type"].startswith("RUN_") for event in child_events)


@pytest.mark.parametrize("mark_first", [True, False])
def test_acp_host_tool_marker_survives_either_order(mark_first):
    events = []
    stream = AcpRunStream("thread-test", "run-test", events.append)
    if mark_first:
        stream.mark_host_tool("host-call")
    stream.update(schema.ToolCallStart(tool_call_id="host-call", title="Finish", name="finish_silently"))
    if not mark_first:
        stream.mark_host_tool("host-call")
    stream.update(schema.ToolCallProgress(tool_call_id="host-call", status="completed"))
    stream.update(schema.ToolCallStart(tool_call_id="peer-call", title="Peer tool", name="finish_silently"))
    stream.update(schema.ToolCallProgress(tool_call_id="peer-call", status="completed"))
    stream.finish()

    fold = DisplayFold("run-test")
    fold.fold(events)
    host, peer = [item for item in fold.export().items if item.kind == "tool_call"]
    assert host.content["acp"]["hostTool"] is True
    assert "hostTool" not in peer.content["acp"]


def test_acp_thought_is_closed_and_timed_at_tool_start_or_turn_settlement(monkeypatch):
    clock = iter((10.0, 10.1, 10.2, 12.1, 12.2, 12.3, 12.4, 12.5, 13.0, 13.1, 13.2, 13.3))
    monkeypatch.setattr("a13n_stream_protocol.acp.time", type("Clock", (), {"time": staticmethod(lambda: next(clock))}))
    events = []
    stream = AcpRunStream("thread-test", "run-test", events.append)
    stream.update(schema.AgentThoughtChunk(content=schema.TextContentBlock(text="before a tool")))
    stream.update(schema.ToolCallStart(tool_call_id="call-1", title="Read"))
    stream.update(schema.AgentThoughtChunk(content=schema.TextContentBlock(text="before cancellation")))
    stream.finish()
    reasoning = [event for event in events if event["type"].startswith("REASONING_")]
    assert [event["delta"] for event in reasoning if event["type"].endswith("CONTENT")] == [
        "before a tool",
        "before cancellation",
    ]
    assert reasoning[2]["timestamp"] - reasoning[0]["timestamp"] == 2000
    assert reasoning[5]["timestamp"] > reasoning[3]["timestamp"]
    assert events.index(reasoning[2]) < next(i for i, event in enumerate(events) if event["type"] == "TOOL_CALL_START")


def test_acp_compaction_aggregates_chunks_replaces_summary_bounds_size_and_upserts_in_display():
    events = []
    stream = AcpRunStream("thread-test", "run-test", events.append)
    stream.update(schema.AgentMessageChunk(content=schema.TextContentBlock(text="before")))
    # Chunk arriving before any CompactionUpdate defaults to in_progress and closes active text.
    stream.update(
        schema.SessionUpdateCompactionSummaryChunk(
            compaction_id="cmp-1",
            content=schema.TextContentBlock(text="First "),
        )
    )
    stream.update(
        schema.SessionUpdateCompactionSummaryChunk(
            compaction_id="cmp-1",
            content=schema.TextContentBlock(text="second."),
        )
    )
    stream.update(schema.SessionUpdateCompactionUpdate(compaction_id="cmp-1", status="completed"))
    # Complete replacement summary overwrites accumulated chunks.
    large_summary = "A" * (70 * 1024)
    stream.update(
        schema.SessionUpdateCompactionUpdate(
            compaction_id="cmp-1",
            status="completed",
            summary=[schema.TextContentBlock(text=large_summary)],
        )
    )
    stream.update(
        schema.SessionUpdateCompactionUpdate(
            compaction_id="cmp-2",
            status="failed",
            error="rate_limited",
        )
    )
    stream.update(schema.SessionUpdateCompactionUpdate(compaction_id="cmp-3", status="cancelled"))
    stream.update(schema.AgentMessageChunk(content=schema.TextContentBlock(text="after")))
    stream.finish()

    compaction_events = [
        event["value"] for event in events if event["type"] == "CUSTOM" and event.get("name") == "a13n.acp.compaction"
    ]
    assert compaction_events[0] == {"compactionId": "cmp-1", "status": "in_progress", "summary": "First "}
    assert compaction_events[1] == {"compactionId": "cmp-1", "status": "in_progress", "summary": "First second."}
    assert compaction_events[2] == {"compactionId": "cmp-1", "status": "completed", "summary": "First second."}
    assert compaction_events[3]["status"] == "completed"
    assert len(compaction_events[3]["summary"].encode("utf-8")) == 64 * 1024
    assert compaction_events[4] == {"compactionId": "cmp-2", "status": "failed", "error": "rate_limited"}
    assert compaction_events[5] == {"compactionId": "cmp-3", "status": "cancelled"}
    # Active assistant message was closed before compaction began and never included compaction text.
    assert stream.final_text == "beforeafter"
    assert stream.last_text == "after"
    end_idx = next(i for i, event in enumerate(events) if event["type"] == "TEXT_MESSAGE_END")
    first_cmp_idx = next(i for i, event in enumerate(events) if event.get("name") == "a13n.acp.compaction")
    assert end_idx < first_cmp_idx

    # DisplayFold upserts by per-compaction identity and retains >32 KiB summary under full_content=True.
    full_fold = DisplayFold("run-test", full_content=True)
    full_fold.fold(events)
    compaction_items = [
        item
        for item in full_fold.export().items
        if item.kind == "observation" and item.content.get("name") == "a13n.acp.compaction"
    ]
    assert len(compaction_items) == 3
    by_id = {item.content["value"]["compactionId"]: item.content["value"] for item in compaction_items}
    assert by_id["cmp-1"]["status"] == "completed"
    assert len(by_id["cmp-1"]["summary"].encode("utf-8")) == 64 * 1024
    assert by_id["cmp-2"] == {"compactionId": "cmp-2", "status": "failed", "error": "rate_limited"}
    assert by_id["cmp-3"] == {"compactionId": "cmp-3", "status": "cancelled"}

    compact_fold = DisplayFold("run-test", full_content=False)
    compact_fold.fold(events)
    compact_items = [
        item
        for item in compact_fold.export().items
        if item.kind == "observation" and item.content.get("name") == "a13n.acp.compaction"
    ]
    assert len(compact_items) == 3
    assert any(item.content["value"] == {"omitted": True} for item in compact_items)


def test_acp_compaction_patch_distinguishes_omission_from_null():
    events = []
    stream = AcpRunStream("thread-test", "run-test", events.append)
    stream.update(
        schema.SessionUpdateCompactionUpdate(
            compaction_id="cmp-1",
            status="failed",
            summary=[schema.TextContentBlock(text="old summary")],
            error="old error",
        )
    )
    stream.update(schema.SessionUpdateCompactionUpdate(compaction_id="cmp-1", status="completed"))
    stream.update(
        schema.SessionUpdateCompactionUpdate(compaction_id="cmp-1", status="completed", summary=None, error=None)
    )
    _, preserved, cleared = [event["value"] for event in events if event.get("name") == "a13n.acp.compaction"]
    assert preserved == {"compactionId": "cmp-1", "status": "completed", "summary": "old summary", "error": "old error"}
    assert cleared == {"compactionId": "cmp-1", "status": "completed"}


def test_acp_compaction_completed_clears_usage_slot_in_display_fold():
    events_cleared = []
    stream_cleared = AcpRunStream("thread-test", "run-cleared", events_cleared.append)
    stream_cleared.update(schema.UsageUpdate(used=900, size=1000))
    stream_cleared.update(schema.SessionUpdateCompactionUpdate(compaction_id="c1", status="in_progress"))
    stream_cleared.update(schema.SessionUpdateCompactionUpdate(compaction_id="c1", status="failed", error="err"))
    stream_cleared.update(schema.SessionUpdateCompactionUpdate(compaction_id="c2", status="cancelled"))
    usage_before_complete = [
        event["value"]
        for event in events_cleared
        if event["type"] == "CUSTOM" and event.get("name") == "a13n.acp.usage"
    ]
    assert usage_before_complete == [{"used": 900, "size": 1000}]

    stream_cleared.update(schema.SessionUpdateCompactionUpdate(compaction_id="c3", status="completed"))
    stream_cleared.finish()
    usage_after_complete = [
        event["value"]
        for event in events_cleared
        if event["type"] == "CUSTOM" and event.get("name") == "a13n.acp.usage"
    ]
    assert usage_after_complete == [{"used": 900, "size": 1000}, {"cleared": True}]

    fold_cleared = DisplayFold("run-cleared", full_content=True)
    fold_cleared.fold(events_cleared)
    (usage_item_cleared,) = [
        item
        for item in fold_cleared.export().items
        if item.kind == "observation" and item.content.get("name") == "a13n.acp.usage"
    ]
    assert usage_item_cleared.content["value"] == {"cleared": True}

    events_refreshed = []
    stream_refreshed = AcpRunStream("thread-test", "run-refreshed", events_refreshed.append)
    stream_refreshed.update(schema.UsageUpdate(used=900, size=1000))
    stream_refreshed.update(schema.SessionUpdateCompactionUpdate(compaction_id="c1", status="completed"))
    stream_refreshed.update(schema.UsageUpdate(used=150, size=1000))
    stream_refreshed.finish()

    fold_refreshed = DisplayFold("run-refreshed", full_content=True)
    fold_refreshed.fold(events_refreshed)
    exported = fold_refreshed.export().items
    (usage_item_refreshed,) = [
        item for item in exported if item.kind == "observation" and item.content.get("name") == "a13n.acp.usage"
    ]
    (compaction_item,) = [
        item for item in exported if item.kind == "observation" and item.content.get("name") == "a13n.acp.compaction"
    ]
    assert usage_item_refreshed.ordinal < compaction_item.ordinal
    assert usage_item_refreshed.content["value"] == {"used": 150, "size": 1000}


def test_acp_prompt_boundary_closes_unfinished_items_and_keeps_run_open():
    events = []
    stream = AcpRunStream("thread-test", "run-test", events.append)
    stream.update(schema.AgentMessageChunk(content=schema.TextContentBlock(text="partial")))
    stream.update(schema.ToolCallStart(tool_call_id="call-1", title="Waiting"))
    stream.update(schema.AgentThoughtChunk(content=schema.TextContentBlock(text="unfinished thought")))
    assert stream.last_text == "partial"

    stream.reset_reply()

    assert [event["type"] for event in events[-3:]] == ["REASONING_MESSAGE_END", "TOOL_CALL_END", "TOOL_CALL_RESULT"]
    assert not any(event["type"] in {"RUN_FINISHED", "RUN_ERROR"} for event in events)
    assert stream.last_text == ""
    stream.update(schema.AgentMessageChunk(content=schema.TextContentBlock(text="follow-up")))
    stream.finish()
    assert stream.last_text == "follow-up"
    assert sum(event["type"] == "TOOL_CALL_END" for event in events) == 1
    assert events[-1]["type"] == "RUN_FINISHED"


def test_scoped_acp_citations_envelope_and_empty_replace():
    events = []
    fold = DisplayFold("run-test")
    root = AcpRunStream("thread-test", "run-test", events.append)
    child = AcpRunStream("thread-test", "run-test", events.append, child_session_id="child")
    citation = {"sources": [{"kind": "web", "url": "https://example.com/reference", "title": "Reference"}]}

    def patch(scope, citations, *, replace):
        scope.update(
            schema.AgentMessageChunk(
                message_id="shared",
                content=schema.TextContentBlock(text=""),
                field_meta={"dev.a13n.harness-ui": {"citations": citations, "replace": replace}},
            )
        )

    for scope, text in ((root, "root answer"), (child, "child answer")):
        scope.update(schema.AgentMessageChunk(message_id="shared", content=schema.TextContentBlock(text=text)))
        patch(scope, [citation], replace=False)
    additions = [event for event in events if event.get("name") == "a13n.text_citations"]
    assert len(additions) == 2
    assert additions[1]["subagentRunId"] == "child"
    assert additions[0]["value"]["event"]["citations"][0]["sources"][0]["url"] == "https://example.com/reference"
    fold.fold(events)
    assert len([item for item in fold.export().items if item.content.get("citations")]) == 2

    patch(child, [{"sources": []}], replace=True)
    assert events[-1] is additions[-1]
    patch(child, [], replace=True)
    assert sum(event.get("name") == "a13n.text_citations" for event in events) == 3
    assert events[-1]["value"]["event"]["citations"] == []
    fold.fold(events[-1:])
    root_message, child_message = [item for item in fold.export().items if item.kind == "text_message"]
    assert root_message.content["citations"]
    assert not child_message.content.get("citations")


@pytest.mark.parametrize("root_id", ["shared", "child:shared"])
def test_acp_scoped_tools_keep_refinements_content_and_explicit_null_diff(root_id):
    events = []
    root = AcpRunStream("thread-test", "run-test", events.append)
    child = AcpRunStream("thread-test", "run-test", events.append, child_session_id="child")
    for scope, name, call_id in ((root, "root", root_id), (child, "child", "shared")):
        scope.update(schema.ToolCallStart(tool_call_id=call_id, title=name, raw_input={"draft": name}))
        scope.update(
            schema.ToolCallProgress(
                tool_call_id=call_id,
                name=f"{name}_edited",
                status="completed",
                locations=[schema.ToolCallLocation(path=f"/{name}/a", line=6)],
                raw_input={"refined": name},
                raw_output={"ok": True, "who": name},
                content=[
                    schema.FileEditToolCallContent(path=f"/{name}/a", old_text=None, new_text="new"),
                    schema.FileEditToolCallContent(path=f"/{name}/b", old_text="old", new_text="changed"),
                    schema.ContentToolCallContent(content=schema.TextContentBlock(text="note")),
                    schema.TerminalToolCallContent(terminal_id="terminal"),
                    schema.ToolCallContentSession(session_id="delegated"),
                ],
            )
        )
    fold = DisplayFold("run-test")
    fold.fold(events)
    tools = [item for item in fold.export().items if item.kind == "tool_call"]
    assert len(tools) == 2
    for item, name in zip(tools, ("root", "child"), strict=True):
        assert item.content["toolCallName"] == f"{name}_edited"
        assert item.content["arguments"] == f'{{"refined": "{name}"}}'
        assert name in item.content["result"]
        acp = item.content["acp"]
        assert acp["locations"] == [{"path": f"/{name}/a", "line": 6}]
        assert [entry["type"] for entry in acp["content"]] == ["diff", "diff", "content", "terminal", "session"]
        assert acp["content"][0]["oldText"] is None
        assert acp["content"][4]["sessionId"] == "delegated"


def test_acp_plans_replace_by_scope_and_removed_plan_leaves_other_plans_intact():
    events = []
    root = AcpRunStream("thread-test", "run-test", events.append)
    child = AcpRunStream("thread-test", "run-test", events.append, child_session_id="child")
    entry = schema.PlanEntry(content="Check changes", priority="high", status="pending")
    root.update(schema.AgentPlanUpdate(entries=[entry]))
    root.update(schema.AgentPlanContentUpdate(plan=schema.PlanUpdateItems(plan_id="same", entries=[entry])))
    root.update(schema.AgentPlanContentUpdate(plan=schema.PlanUpdateMarkdown(plan_id="same", content="Revised")))
    child.update(schema.AgentPlanContentUpdate(plan=schema.PlanUpdateMarkdown(plan_id="same", content="Child")))
    fold = DisplayFold("run-test")
    fold.fold(events)
    plans = [item.content["value"] for item in fold.export().items if item.content.get("name") == "a13n.acp.plan"]
    assert [(item["type"], item.get("content")) for item in plans] == [
        ("items", None),
        ("markdown", "Revised"),
        ("markdown", "Child"),
    ]
    root.update(schema.AgentPlanRemovedUpdate(plan_id="same"))
    fold.fold(events[-1:])
    assert [
        item.content["value"]["type"] for item in fold.export().items if item.content.get("name") == "a13n.acp.plan"
    ] == ["items", "removed", "markdown"]


def test_acp_session_message_and_subagent_patches_are_not_root_prose():
    events = []
    root = AcpRunStream("thread-test", "run-test", events.append)
    child = AcpRunStream("thread-test", "run-test", events.append, child_session_id="child")
    root.update(
        schema.SessionUpdateSubagentUpdate(
            session_id="child", title="Scan", description="Initial", state=schema.StateUpdate1()
        )
    )
    root.update(schema.SessionUpdateSubagentUpdate(session_id="child", description=None))
    child.update(
        schema.SessionUpdateSessionMessage(
            message_id="note", sender_session_id="root", content=[schema.TextContentBlock(text="One")]
        )
    )
    child.update(
        schema.SessionUpdateSessionMessageChunk(message_id="note", content=schema.TextContentBlock(text=" two"))
    )
    root.update(schema.AgentMessageChunk(content=schema.TextContentBlock(text="Done")))
    fold = DisplayFold("run-test")
    fold.fold(events)
    subagent, message, reply = [
        item for item in fold.export().items if item.kind == "text_message" or "name" in item.content
    ]
    assert subagent.content["value"] == {
        "sessionId": "child",
        "title": "Scan",
        "state": {"state": "running"},
        "description": None,
    }
    assert message.content["acpSessionId"] == "child"
    assert message.content["value"] == {"messageId": "note", "senderSessionId": "root", "text": "One two"}
    assert reply.content["text"] == root.final_text == "Done"


def test_peer_cost_survives_compaction_and_invalid_updates():
    events = []
    stream = AcpRunStream("thread-test", "run-test", events.append)
    stream.update(schema.UsageUpdate(used=11, size=20, cost=schema.Cost(amount=2.5, currency="credits")))
    stream.update(schema.UsageUpdate(used=14, size=20, cost=schema.Cost(amount=-1, currency="USD")))
    stream.update(schema.UsageUpdate(used=0, size=0, cost=schema.Cost(amount=3, currency="credits")))
    fold = DisplayFold("run-test")
    fold.fold(events)
    usage = next(item for item in fold.export().items if item.content.get("name") == "a13n.acp.usage")
    assert usage.content["value"] == {"used": 14, "size": 20, "cost": {"amount": 3, "currency": "credits"}}

    stream.update(schema.SessionUpdateCompactionUpdate(compaction_id="cmp", status="completed"))
    fold.fold(events[-1:])
    usage = next(item for item in fold.export().items if item.content.get("name") == "a13n.acp.usage")
    assert usage.content["value"] == {"cleared": True, "cost": {"amount": 3, "currency": "credits"}}


@pytest.mark.parametrize("late", [False, True])
@pytest.mark.parametrize("envelope", ["dict", "encoded", "bare"])
@pytest.mark.parametrize("case", ["receipt", "peer", "call-failed", "multiple", "media", "invalid"])
def test_acp_receipt_projection_normalizes_only_successful_host_mcp_receipts(late, envelope, case):
    receipt = {
        "type": "tool_execution_receipt",
        "execution_id": "exec-background",
        "tool_name": "run_code",
        "status": "running",
        "header": "Tool notification · run_code · execution_id=exec-background · running",
        "message": "Running in the background.",
    }
    if case == "invalid":
        receipt["status"] = "unrecognized"
    raw = {"isError": False, "content": [{"type": "text", "text": json.dumps(receipt)}]}
    if case == "multiple":
        raw["content"].append({"type": "text", "text": "additional data"})
    if case == "media":
        raw["content"] = [{"type": "image", "data": "AA==", "mimeType": "image/png"}]
    if envelope == "encoded":
        raw = json.dumps(raw, separators=(",", ":"))
    elif envelope == "bare":
        raw = raw["content"]
    events = []
    stream = AcpRunStream("thread-test", "run-test", events.append)
    stream.update(
        schema.ToolCallStart(
            tool_call_id="call", title="Runner", name="run_code" if case == "peer" else "mcp__harness-host__run_code"
        )
    )
    stream.update(
        schema.ToolCallProgress(
            tool_call_id="call",
            status="failed" if case == "call-failed" else "completed",
            raw_output=None if late else raw,
        )
    )
    if late:
        stream.update(schema.ToolCallProgress(tool_call_id="call", raw_output=raw))
    fold = DisplayFold("run-test")
    fold.fold(events)
    (row,) = [item for item in fold.export().items if item.kind == "tool_call"]
    if case == "receipt":
        assert json.loads(row.content["result"]) == receipt
    elif isinstance(raw, str):
        assert row.content["result"] == raw
    else:
        assert json.loads(row.content["result"]) == raw


@pytest.mark.parametrize("encoded", [False, True])
def test_acp_host_receipt_preserves_mcp_errors(encoded):
    from a13n_stream_protocol.acp import _host_receipt

    receipt = {
        "type": "tool_execution_receipt",
        "execution_id": "exec-error",
        "tool_name": "run_code",
        "status": "running",
        "header": "Execution header",
        "message": "Running",
    }
    raw = {"isError": True, "content": [{"type": "text", "text": json.dumps(receipt)}]}
    value = json.dumps(raw) if encoded else raw
    assert _host_receipt(value, host_tool=True, failed=False) is value
