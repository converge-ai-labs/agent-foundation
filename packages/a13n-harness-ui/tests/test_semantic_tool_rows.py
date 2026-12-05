"""Concise presentation retains native authority, correlation, and expandable details."""

from __future__ import annotations

import itertools
import json

import pytest
from a13n_harness_ui.interactive.rendering import Status, StreamRenderer

from .display_test_support import render_snapshot


@pytest.fixture
def renderer():
    value = StreamRenderer(Status())
    yield value
    value.transcript.close()


def render(renderer, *, detailed=False, width=160):
    renderer.transcript.detailed = detailed
    renderer.transcript.dirty = True
    renderer.transcript.render(width)
    return "\n".join("".join(text for _, text in row) for row in renderer.transcript.rows)


def call(renderer, name, arguments, *, call_id="call-1", run_id="root", result=None, child=False):
    for kind, payload in [
        ("START", {"toolCallName": name}),
        ("ARGS", {"delta": json.dumps(arguments)}),
        ("END", {}),
    ]:
        renderer.ingest("TOOL_CALL_" + kind, {"toolCallId": call_id, **payload}, run_id=run_id, child=child)
    if result is not None:
        finish(renderer, call_id, result, run_id=run_id, child=child)


def finish(renderer, call_id, result, *, run_id="root", child=False):
    renderer.ingest(
        "TOOL_CALL_RESULT", {"toolCallId": call_id, "content": json.dumps(result)}, run_id=run_id, child=child
    )


def custom(renderer, name, event, **kwargs):
    renderer.ingest("CUSTOM", {"name": name, "value": {"event": event}}, **kwargs)


@pytest.mark.parametrize(
    "name,arguments,expected",
    [
        ("view", {"file_path": "/src/a.py"}, "Read /src/a.py"),
        ("glob", {"pattern": "*.{py,rs}", "root": "src"}, "Find *.{py,rs} in src"),
        ("grep", {"pattern": "foo|bar", "root": "src"}, "Search foo|bar in src"),
        ("ls", {"path": "src"}, "List src"),
        ("mkdir", {"paths": ["src/generated"]}, "Call mkdir src/generated"),
        ("mkdir", {"paths": ["src", "tests"]}, "Call mkdir src, tests"),
        ("unknown", {"input": "value"}, "Call unknown"),
    ],
)
def test_semantic_rows_hide_lifecycle_fields_but_retain_details(renderer, name, arguments, expected):
    call(renderer, name, arguments)
    assert expected in render(renderer)
    assert "…" in render(renderer)
    finish(renderer, "call-1", {"ok": True, "data": "raw-result"})
    concise = render(renderer)
    assert expected in concise
    assert not any(value in concise for value in ("completed", "returned", "call-1", "raw-result", " | "))
    details = render(renderer, detailed=True)
    assert "call-1" in details and "raw-result" in details
    assert render(renderer) == concise


def test_adjacent_reads_deduplicate_full_paths_and_keep_each_call(renderer):
    for index, path in enumerate(["a/file.py", "a/file.py", "b/file.py"]):
        call(renderer, "view", {"file_path": path}, call_id=f"call-{index}", result={"ok": True, "content": str(index)})
    concise = render(renderer)
    assert concise.count("Explored") == 1
    assert concise.count("Read a/file.py") == 1 and concise.count("Read b/file.py") == 1
    details = render(renderer, detailed=True)
    assert all(f"Arguments | call-{index}" in details for index in range(3))


def test_exploration_failure_is_not_deduplicated_or_hidden(renderer):
    call(renderer, "view", {"file_path": "a"}, result={"ok": True})
    call(
        renderer,
        "view",
        {"file_path": "a"},
        call_id="failed",
        result={"ok": False, "error": {"code": "environment_not_found"}},
    )
    concise = render(renderer)
    assert "Read a" in concise
    assert "Read failed: environment_not_found" in concise
    call(
        renderer,
        "grep",
        {"pattern": "("},
        call_id="bad-regex",
        result={"ok": False, "error": {"details": {"field": "pattern", "hint": "Use regex=false for literal text."}}},
    )
    assert "pattern: Use regex=false" in render(renderer, width=70)


def test_group_boundaries_and_late_results_remain_isolated(renderer):
    call(renderer, "view", {"file_path": "a"}, call_id="a")
    call(renderer, "grep", {"pattern": "old"}, call_id="b")
    renderer.ingest("TEXT_MESSAGE_CONTENT", {"messageId": "answer", "delta": "Boundary answer"})
    call(renderer, "view", {"file_path": "c"}, call_id="c", result={"ok": True})
    finish(renderer, "a", {"ok": True})
    finish(renderer, "b", {"ok": False})
    concise = render(renderer)
    assert concise.index("Read a") < concise.index("Boundary answer") < concise.index("Read c")
    assert "Search failed:" in concise and "Exploring" not in concise
    call(renderer, "view", {"file_path": "other"}, run_id="other", result={"ok": True})
    call(renderer, "view", {"file_path": "child"}, run_id="child", child=True, result={"ok": True})
    assert "Read other" in render(renderer) and "Read child" not in render(renderer)


def test_nonexploration_call_separates_groups(renderer):
    for index, name in enumerate(["view", "glob", "write", "grep", "ls"]):
        call(renderer, name, {"file_path": "a", "pattern": "b", "path": "c"}, call_id=str(index), result={"ok": True})
    assert render(renderer).count("Explored") == 2
    assert "Call write a" in render(renderer)


def test_shell_exit_facts_precede_command_without_output_preview(renderer):
    call(
        renderer,
        "shell_exec",
        {"command": "false | cat"},
        result={"ok": True, "status": {"phase": "exited", "exit_code": 7}, "stdout": {"text": "private output"}},
    )
    concise = render(renderer)
    assert "Run failed · exit 7 · false | cat" in concise
    assert "private output" not in concise
    assert "private output" in render(renderer, detailed=True)


@pytest.mark.parametrize("order", list(itertools.permutations(["prepared", "summary", "completed"])))
@pytest.mark.parametrize("prefix", ["handoff", "compaction"])
def test_context_native_completion_and_content_correlate_in_any_order(renderer, order, prefix):
    operation_id = prefix + "-1"
    title = "Summary" if prefix == "handoff" else "Compact"
    call(
        renderer,
        "summarize" if prefix == "handoff" else "compact",
        {"summary": "argument text is not authority"},
        result={"ok": True},
    )
    for kind in ["started", *order, "started", "summary", "completed"]:
        if kind == "summary":
            custom(
                renderer,
                f"a13n.context.{prefix}_summary",
                {"operation_id": operation_id, "summary": "Observed summary body", "files": ["/a.py"]},
            )
        else:
            custom(
                renderer,
                "a13n.harness.context",
                {"payload": {"type": f"{prefix}_{kind}", "operation_id": operation_id}},
            )
        concise = render(renderer)
        if kind == "prepared" and "completed" not in order[: order.index(kind)]:
            assert "Observed summary body" not in concise
    concise = render(renderer)
    assert concise.count("Observed summary body") == 1 and concise.count("/a.py") == 1
    assert title in concise
    assert not any(
        value in concise
        for value in ("argument text", operation_id, "prepared", "completed", "Call summarize", "Call compact")
    )
    details = render(renderer, detailed=True)
    assert operation_id in details and details.count("Observed summary body") == 1


def test_context_failure_is_terminal_and_children_cannot_supply_root_summary(renderer):
    custom(
        renderer,
        "a13n.harness.context",
        {
            "payload": {
                "type": "handoff_failed",
                "operation_id": "handoff-1",
                "error_code": "summary_failed",
                "failed_phase": "apply",
                "retryable": False,
            }
        },
    )
    custom(
        renderer,
        "a13n.context.handoff_summary",
        {"operation_id": "handoff-1", "summary": "Child body"},
        child=True,
        run_id="child",
    )
    custom(renderer, "a13n.harness.context", {"payload": {"type": "handoff_prepared", "operation_id": "handoff-1"}})
    assert "Summary failed: summary_failed" in render(renderer)
    assert "Child body" not in render(renderer)
    assert "apply" in render(renderer, detailed=True)


def test_write_notice_requires_actual_event_is_additive_and_deduplicated(renderer):
    call(renderer, "write", {"file_path": "/argument.txt", "content": "new"}, result={"ok": True})
    assert "Modified:" not in render(renderer)
    event = {
        "payload": {
            "type": "tool_extra",
            "tool_name": "write",
            "tool_id": "filesystem.write",
            "tool_call_id": "call-1",
            "name": "filesystem.changed",
            "value": {"changes": [{"action": "written", "path": "/actual.txt"}]},
        }
    }
    for _ in range(2):
        custom(renderer, "a13n.harness.tool", event)
    concise = render(renderer)
    assert "Call write /argument.txt" in concise
    assert concise.count("Modified: /actual.txt") == 1
    assert "Modified: /argument.txt" not in concise
    event["payload"]["tool_id"] = "filesystem.edit"
    event["payload"]["tool_call_id"] = "another"
    custom(renderer, "a13n.harness.tool", event)
    assert render(renderer).count("Modified:") == 1


def test_native_notice_separates_identical_reads(renderer):
    call(renderer, "view", {"file_path": "same"}, result={"ok": True})
    custom(
        renderer,
        "a13n.harness.tool",
        {
            "payload": {
                "type": "tool_extra",
                "tool_id": "filesystem.write",
                "tool_call_id": "write-1",
                "name": "filesystem.changed",
                "value": {"changes": [{"action": "written", "path": "/same"}]},
            }
        },
    )
    call(renderer, "view", {"file_path": "same"}, call_id="after", result={"ok": True})
    concise = render(renderer)
    assert concise.count("Read same") == 2
    assert concise.index("Read same") < concise.index("Modified:") < concise.rindex("Read same")


def test_evicted_group_anchor_does_not_hide_retained_failure(renderer):
    renderer.transcript.max_blocks = 3
    for index in range(3):
        call(
            renderer,
            "view",
            {"file_path": str(index)},
            call_id=str(index),
            result={"ok": False, "error": {"code": "environment_not_found"}} if index == 1 else {"ok": True},
        )
    renderer.ingest("TEXT_MESSAGE_CONTENT", {"messageId": "answer", "delta": "answer"})
    concise = render(renderer)
    assert "environment_not_found" in concise and "Read 2" in concise
    assert "Arguments | 1" in render(renderer, detailed=True)


def test_read_deduplication_uses_full_not_truncated_path(renderer):
    for index in range(2):
        call(renderer, "view", {"file_path": "directory/" * 60 + str(index)}, call_id=str(index), result={"ok": True})
    assert render(renderer).count("Read ") == 2


@pytest.mark.parametrize("native_retry", [False, True])
def test_context_validation_failure_without_lifecycle_remains_visible(renderer, native_retry):
    call(renderer, "summarize", {"content": ""})
    custom(
        renderer,
        "a13n.pydantic_ai.function_tool_result",
        {
            "part": {
                "tool_name": "summarize",
                "tool_call_id": "call-1",
                "part_kind": "tool-return" if native_retry else "retry-prompt",
                **({"outcome": "retried"} if native_retry else {}),
                "content": "content must not be empty",
            }
        },
    )
    assert "retry:" in render(renderer)
    assert "content must not be empty" in render(renderer, detailed=True)


def test_mkdir_preview_shortens_paths_and_discloses_omitted_targets(renderer, tmp_path):
    renderer.status.directory = tmp_path
    paths = [str(tmp_path / name) for name in ("first", "second", "third", "fourth")]
    call(renderer, "mkdir", {"paths": paths}, result={"ok": True})
    assert render(renderer) == "Call mkdir first, second, third (+1 more)"
    details = render(renderer, detailed=True, width=4096)
    assert all(json.dumps(path) in details for path in paths)


def test_mkdir_failure_keeps_target_and_does_not_claim_creation(renderer):
    call(renderer, "mkdir", {"paths": ["target"]}, result={"ok": False, "error": {"code": "environment_denied"}})
    visible = render(renderer)
    assert "environment_denied" in visible and "Call mkdir target" in visible
    assert "created" not in visible


def test_bounded_file_read_remains_successful_and_keeps_recovery_details(renderer):
    call(
        renderer,
        "view",
        {"file_path": "SKILL.md", "line_limit": 1000},
        result={
            "ok": True,
            "content": "bounded source prefix\n",
            "line_offset": 0,
            "lines_read": 1,
            "has_more": True,
            "next_line_offset": 1,
            "disclosure": {"truncated": True, "hint": "Use next_line_offset to continue."},
        },
    )
    assert render(renderer) == "Read SKILL.md"
    details = render(renderer, detailed=True)
    assert "bounded source prefix" in details and "Use next_line_offset" in details


_PROCESS_RESULT = (
    "shell_exec",
    {"command": "pytest -q"},
    {"ok": True, "process_id": "process-one", "status": {"phase": "running"}},
    "Run running · pytest -q",
)
_READ_ERROR = (
    "view",
    {"file_path": "missing.py"},
    {"ok": False, "error": {"message": "File not found"}},
    "Read failed: File not found — Read missing.py",
)


@pytest.mark.parametrize(
    ("name", "arguments", "result", "expected", "native_first", "delivery"),
    [
        # Correlation across delivery paths and event orders is exercised with
        # both a running native process and a failed tool result.
        pytest.param(*case, native_first, delivery, id=f"{label}-{native_first}-{delivery}")
        for label, case in (("process", _PROCESS_RESULT), ("failed-read", _READ_ERROR))
        for native_first in (False, True)
        for delivery in ("raw", "live", "snapshot")
    ]
    + [
        # Remaining labels use the same envelope merge; run each through replay.
        pytest.param(name, args, result, expected, True, "snapshot", id=f"{name}-snapshot")
        for name, args, result, expected in (
            ("view", {"file_path": "src/a.py"}, {"ok": True, "content": "file contents"}, "Read src/a.py"),
            ("grep", {"pattern": "needle", "root": "src"}, {"ok": True}, "Search needle in src"),
            ("ls", {"path": "src"}, {"ok": True}, "List src"),
            ("write", {"file_path": "src/a.py", "content": "hello"}, {"ok": True}, "Call write src/a.py"),
            (
                "note_write",
                {"key": "plan", "value": "hello"},
                {"ok": True, "action": "created"},
                "Call note_write plan · created",
            ),
        )
    ],
)
def test_tool_result_envelopes_preserve_one_row_and_semantics(
    renderer, delivery, native_first, name, arguments, result, expected
):
    from a13n_stream_protocol.display import DisplayFold

    fold = DisplayFold("root", full_content=True)

    def emit(event):
        observation = fold.fold([event])[0]
        if delivery == "raw":
            renderer.ingest(event["type"], event)
        elif delivery == "live":
            renderer.ingest(event["type"], event, display_position=fold.position, item=observation.item)

    for event in [
        {"type": "TOOL_CALL_START", "toolCallId": "call", "toolCallName": name},
        {"type": "TOOL_CALL_ARGS", "toolCallId": "call", "delta": json.dumps(arguments)},
        {"type": "TOOL_CALL_END", "toolCallId": "call"},
    ]:
        emit(event)
    native = {
        "type": "CUSTOM",
        "name": "a13n.pydantic_ai.function_tool_result",
        "value": {
            "event": {
                "part": {
                    "tool_call_id": "call",
                    "tool_name": name,
                    "part_kind": "tool-return",
                    "outcome": "success",
                    "content": result,
                }
            }
        },
    }
    protocol = {"type": "TOOL_CALL_RESULT", "toolCallId": "call", "content": json.dumps(result)}
    for event in [native, protocol] if native_first else [protocol, native]:
        emit(event)
    if delivery == "snapshot":
        render_snapshot(renderer, fold)
        render_snapshot(renderer, fold)
    assert len(renderer.transcript.blocks) == 1
    assert render(renderer) == expected
    details = render(renderer, detailed=True)
    assert "Arguments | call" in details
    assert all(str(value) in details for value in arguments.values())
    if name == "shell_exec":
        assert renderer.background_hint == "Background 1 observed · /ps"
        call(renderer, "shell_wait", {"process_id": "process-one"}, call_id="wait")
        assert render(renderer).splitlines()[-1] == "Run waiting · pytest -q"
        finish(renderer, "wait", {"process_id": "process-one", "status": {"phase": "exited", "exit_code": 2}})
        assert render(renderer).splitlines()[-1] == "Run failed · exit 2 · pytest -q"


@pytest.mark.parametrize(
    "name,arguments,result,expected",
    [
        ("shell_info", {"process_id": "process-one"}, {"ok": True, "status": {"phase": "running"}}, "Inspect process"),
        ("shell_info", {"alias": "remote"}, {"ok": True, "processes": [], "has_more": False}, "List processes"),
        ("shell_input", {"process_id": "process-one", "data": "yes"}, {"ok": True}, "Send process input"),
        (
            "shell_signal",
            {"process_id": "process-one", "signal": "terminate"},
            {"ok": True},
            "Signal process · terminate",
        ),
    ],
)
@pytest.mark.parametrize("known", [False, True])
def test_process_operations_do_not_require_launch_arguments(renderer, name, arguments, result, expected, known):
    if known:
        call(
            renderer,
            "shell_exec",
            {"command": "server"},
            call_id="launch",
            result={
                "ok": True,
                "process_id": "process-one",
                "status": {"phase": "running"},
            },
        )
    call(renderer, name, arguments, result=result)
    if known and "process_id" in arguments:
        expected += " · server"
    assert render(renderer).splitlines()[-1] == expected
    assert "unavailable" not in render(renderer)
    assert "process-one" not in render(renderer)


def test_late_native_failure_updates_the_original_tool_row(renderer):
    call(renderer, "view", {"file_path": "a.py"}, result={"ok": True})
    custom(
        renderer,
        "a13n.pydantic_ai.function_tool_result",
        {
            "part": {
                "tool_call_id": "call-1",
                "tool_name": "view",
                "part_kind": "tool-return",
                "outcome": "failed",
                "content": {"error": {"message": "Read failed"}},
            }
        },
    )
    assert len(renderer.transcript.blocks) == 1
    assert render(renderer) == "Read failed: Read failed — Read a.py"
    assert "Arguments | call-1" in render(renderer, detailed=True)


def test_completed_tool_correlation_is_bounded_and_releases_argument_budget(renderer):
    for index in range(140):
        call(renderer, "write", {"file_path": "a.py", "content": "x" * 2000}, call_id=str(index), result={"ok": True})
    assert len(renderer._tools) == 128
    assert all(
        not preview.arguments and preview.parts is None and preview.size == 0 for preview in renderer._tools.values()
    )


@pytest.mark.parametrize("later_completed", [False, True])
def test_active_tool_correlation_survives_many_starts_and_paired_results(renderer, later_completed):
    for index in range(129):
        call(
            renderer,
            "edit",
            {"file_path": f"{index}.py"},
            call_id=str(index),
            result={"ok": True} if later_completed and index else None,
        )
    first_block = next(iter(renderer.transcript.blocks))
    finish(renderer, "0", {"ok": True})
    custom(
        renderer,
        "a13n.pydantic_ai.function_tool_result",
        {"part": {"tool_call_id": "0", "tool_name": "edit", "part_kind": "tool-return", "content": {"ok": True}}},
        run_id="root",
    )
    assert len(renderer.transcript.blocks) == 129
    assert "running" not in renderer.transcript.blocks[first_block].source
    assert renderer._tools[("root", "0")].native_result_seen
    assert renderer._tools[("root", "0")].protocol_result_seen


@pytest.mark.parametrize("hidden", [False, True])
def test_active_tool_correlation_is_bounded_by_retained_rows_and_argument_budget(renderer, hidden):
    renderer.transcript.max_blocks = 16
    renderer._limit = 4096
    for index in range(200):
        renderer.ingest(
            "TOOL_CALL_START",
            {"toolCallId": str(index), "toolCallName": "edit"},
            run_id="child" if hidden else "root",
            child=hidden,
        )
        renderer.ingest(
            "TOOL_CALL_ARGS",
            {"toolCallId": str(index), "delta": "x" * 1000},
            run_id="child" if hidden else "root",
            child=hidden,
        )
    assert len(renderer._tools) <= 128 + len(renderer.transcript.blocks)
    assert sum(tool.size for tool in renderer._tools.values()) <= 4096
    assert ("child" if hidden else "root", "0") not in renderer._tools
    if not hidden:
        assert renderer.transcript.evicted


def test_execution_waits_group_without_claiming_completion_or_hiding_errors(renderer):
    observed = {"execution_id": "exec-one", "run_id": "run-one", "tool_name": "shell_exec", "status": "running"}
    for index in range(3):
        call(renderer, "tool_execution_wait", {"execution_id": "exec-one"}, call_id=f"wait-{index}", result=observed)
    concise = render(renderer)
    assert "Tool executions · 3 operations" in concise
    assert concise.count("running at last check") == 1 and "(3 checks)" in concise
    call(renderer, "tool_execution_wait", {"execution_id": "exec-one"}, call_id="pending")
    assert "…" in render(renderer)
    finish(renderer, "pending", {"ok": False, "error": {"code": "unavailable"}})
    assert "failed: unavailable" in render(renderer)
    assert all(f"Arguments | wait-{index}" in render(renderer, detailed=True) for index in range(3))
    call(renderer, "view", {"file_path": "one"}, call_id="read", result={"ok": True})
    call(renderer, "tool_execution_cancel", {"execution_id": "exec-one"}, call_id="cancel", result=observed)
    concise = render(renderer)
    assert "Read one" in concise and "cancellation requested" in concise
    assert "cancelled at last check" not in concise


def test_execution_groups_keep_message_and_run_boundaries(renderer):
    for index in range(2):
        call(renderer, "tool_execution_info", {}, call_id=f"inspect-{index}", result=[])
    renderer.ingest("TEXT_MESSAGE_CONTENT", {"messageId": "boundary", "delta": "Still working"})
    call(
        renderer,
        "tool_execution_result",
        {"execution_id": "exec-one"},
        call_id="result",
        result={"status": {"phase": "exited"}},
    )
    call(
        renderer,
        "tool_execution_wait",
        {"execution_id": "exec-two"},
        call_id="next",
        run_id="other",
        result={"status": "unavailable"},
    )
    concise = render(renderer)
    assert concise.count("Tool executions ·") == 1
    assert concise.index("Still working") < concise.index("Retrieve result") < concise.index("unavailable")
    assert "at last check" not in concise


def test_compact_snapshot_completes_original_row_after_many_active_calls(renderer):
    from a13n_stream_protocol.display import DisplayFold

    fold = DisplayFold("root", full_content=True)
    fold.fold([{"type": "TOOL_CALL_START", "toolCallId": str(index), "toolCallName": "edit"} for index in range(129)])

    render_snapshot(renderer, fold)
    first_block = next(iter(renderer.transcript.blocks))
    fold.fold([{"type": "TOOL_CALL_RESULT", "toolCallId": "0", "messageId": "result", "content": "done"}])
    render_snapshot(renderer, fold)
    render_snapshot(renderer, fold)
    assert len(renderer.transcript.blocks) == 129
    assert "running" not in renderer.transcript.blocks[first_block].source
