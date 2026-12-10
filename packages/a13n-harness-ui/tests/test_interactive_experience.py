"""Observable terminal UX invariants without network access."""

from __future__ import annotations

import asyncio
import json
import os
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from a13n_harness_ui.cli import CliRequest
from a13n_harness_ui.interactive.commands import CommandRegistry
from a13n_harness_ui.interactive.diagnostics import exception_report
from a13n_harness_ui.interactive.rendering import Status, StreamRenderer
from a13n_harness_ui.interactive.shell import CliShell
from a13n_harness_ui.interactive.tasks import TaskPanel
from a13n_harness_ui.storage.usage import UsageTotals
from a13n_harness_ui.surfaces import ContextUsageView, RootOperationStatus, SkillCatalogView, TaskPage
from prompt_toolkit.application import create_app_session
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput

from .display_test_support import render_snapshot


def _text(renderer: StreamRenderer) -> str:
    return "\n".join(block.source for block in renderer.transcript.blocks.values())


def test_local_input_is_immediate_and_deduplicates_only_explicit_source() -> None:
    renderer = StreamRenderer(Status())
    renderer.local_input("input-one", "same words")
    assert _text(renderer) == "> same words"
    for source in ("input-one", "input-two"):
        renderer.ingest(
            "TEXT_MESSAGE_CONTENT",
            {"messageId": source, "role": "user", "delta": "same words", "metadata": {"source_id": source}},
        )
    assert _text(renderer).count("same words") == 2


@pytest.mark.anyio
async def test_input_appears_before_admission_and_rejection_preserves_draft() -> None:
    release = asyncio.Event()

    async def execute(*args, **kwargs):
        await release.wait()
        raise ValueError("Admission rejected")

    backend = SimpleNamespace(
        execute=execute,
        interaction=AsyncMock(return_value=None),
        skill_catalog=AsyncMock(return_value=None),
        thread_id=None,
    )
    with create_pipe_input(), create_app_session(output=DummyOutput()):
        shell = CliShell(CliRequest())
        shell.backend = backend
        shell.send_prompt("immediate input")
        assert "immediate input" in _text(shell.renderer)
        release.set()
        await shell.job
        assert shell.composer.text == "immediate input"
        assert "not admitted" in _text(shell.renderer)


def _usage_totals(*, requests: int = 3, cost: Decimal = Decimal("0.3"), unknown: int = 0) -> UsageTotals:
    return UsageTotals(
        model_requests=requests,
        provider_receipts=1,
        tokens=(("input_tokens", 300), ("output_tokens", 60), ("cache_read_tokens", 180)),
        model_cost_usd=cost,
        unknown_model_costs=unknown,
        provider_costs=(("USD", Decimal("99")),),
        unknown_provider_costs=0,
        omitted_currency_receipts=0,
    )


def test_task_panel_applies_distinct_tasks_at_same_version_and_ignores_stale() -> None:
    panel = TaskPanel()
    for identifier in ("task-1", "task-2"):
        panel.ingest(
            {
                "type": "task_changed",
                "operation_id": "task-change-one",
                "task_state_version": 2,
                "reason": "created",
                "task": {"id": identifier, "version": 1, "subject": identifier, "status": "pending"},
            }
        )
    assert len(panel.tasks) == 2
    panel.ingest(
        {
            "type": "task_changed",
            "operation_id": "task-change-two",
            "task_state_version": 1,
            "reason": "completed",
            "task": {"id": "task-1", "version": 2, "subject": "old", "status": "completed"},
        }
    )
    assert panel.tasks["task-1"].status == "pending"
    panel.expanded = True
    assert "[pending] 1 · task-1" in panel.lines()
    panel.restore(TaskPage(available=False))
    assert "unavailable" in panel.lines()[0] and not panel.tasks


def test_skill_completion_has_its_own_namespace_and_authoritative_references() -> None:
    registry = CommandRegistry()
    catalog = SkillCatalogView(
        catalog_id="a" * 64,
        context_kind="draft",
        items=tuple(
            {
                "item_id": str(index) * 64,
                "name": name,
                "description": "Authoritative skill",
                "source_id": "project",
                "logical_path": f"skills/{name}/SKILL.md",
            }
            for index, name in enumerate(("inspect", "status"), 1)
        ),
    )
    registry.set_skills(catalog)
    assert ("$inspect", "Authoritative skill") in registry.completions("$ins")
    assert registry.skill_references("use $inspect this")[0].catalog_id == catalog.catalog_id
    assert registry.skill_references("/status") == ()
    assert registry.skill_references("$status")[0].name == "status"
    assert registry.completions("/ins") == ()
    assert len(registry.completions("$")) == 2
    registry.set_skills(None)
    assert registry.skill_references("/inspect") == ()
    assert "/login" not in {value for value, _ in registry.completions("/")}


def test_exception_report_is_private_and_preserves_actionable_resume_paths(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    request = CliRequest(config_path=tmp_path / "custom config.yaml", data_root=tmp_path / "data root")
    local_secret = "this-local-value-must-not-be-included"
    try:
        raise RuntimeError("fixture failure")
    except RuntimeError as error:
        message = exception_report(
            error, session_id="thread-one", phase="terminal", request=request, directory=tmp_path
        )
    report = next(tmp_path.glob("a13n-harness-ui-error-*.json"))
    content = report.read_text()
    assert local_secret not in content and "locals" not in content
    assert json.loads(content)["phase"] == "terminal"
    if os.name != "nt":
        assert report.stat().st_mode & 0o777 == 0o600
    assert "--config" in message and "--data-root" in message and "--resume thread-one" in message
    assert "Nothing was uploaded" in message


@pytest.mark.anyio
async def test_subscription_close_invalidates_outliving_child_process_observations(tmp_path: Path) -> None:
    from a13n_harness_ui.interactive.backend import SessionBackend
    from a13n_harness_ui.live import HarnessUiLiveHub

    hub = HarnessUiLiveHub()
    renderer = StreamRenderer(Status())

    async def submit(**kwargs):
        renderer._observe_shell_result(
            json.dumps({"process_id": "process-child", "status": {"phase": "running"}}), "sleep 30", "child-run"
        )
        assert "Background 1" in renderer.background_hint
        return SimpleNamespace(receipt_id="receipt-one")

    app = SimpleNamespace(
        live_events=hub.subscribe,
        submit_thread=submit,
        get_root_operation=AsyncMock(return_value=SimpleNamespace(goal=None, main_account=None)),
        wait_root_operation=AsyncMock(
            return_value=SimpleNamespace(
                status=RootOperationStatus.cancelled, outcome=None, failure=None, goal=None, main_account=None
            )
        ),
        context_usage=AsyncMock(return_value=ContextUsageView(thread_id="thread-one", latest_request_tokens=0)),
        thread_usage=AsyncMock(return_value=SimpleNamespace(combined=_usage_totals(requests=0))),
    )
    backend = SessionBackend(app, CliRequest(), tmp_path, renderer.status)
    backend.refresh = AsyncMock(return_value=True)
    backend.ensure_session = AsyncMock(return_value="thread-one")
    try:
        await backend.execute(renderer, prompt="test")
        assert renderer.background_hint == ""
        assert "process-child · unavailable" in renderer.process_details()
    finally:
        renderer.transcript.close()
        await hub.close()


@pytest.mark.anyio
@pytest.mark.parametrize("execution_id", [None, "execution-one"])
async def test_subagent_inspection_discards_results_after_conversation_switch(execution_id) -> None:
    from a13n_harness_ui.interactive.backend import SessionBackend
    from a13n_harness_ui.surfaces import ChildExecutionPage, ReviewView

    pending = asyncio.Future()

    async def delayed(**kwargs):
        assert kwargs["parent_thread_id"] == "thread-one"
        return await pending

    backend = SessionBackend(
        SimpleNamespace(query_child_executions=delayed, child_review=delayed), CliRequest(), Path.cwd(), Status()
    )
    backend.thread_id = "thread-one"
    query = asyncio.create_task(backend.subagents(execution_id))
    await asyncio.sleep(0)
    backend.thread_id = "thread-two"
    pending.set_result(
        ChildExecutionPage(executions=(), total=21, next_cursor="old-cursor")
        if execution_id is None
        else ReviewView(lifecycle="closed", kind="child", title="Old child", content="Old output")
    )
    assert "discarded" in await query
    assert backend._child_page_thread is None
    assert "No next page" in await backend.subagents("next")


@pytest.mark.anyio
async def test_activity_refresh_is_thread_scoped_and_does_not_publish_stale_results() -> None:
    from a13n_harness_ui.surfaces import ChildExecutionPage

    with create_pipe_input(), create_app_session(output=DummyOutput()):
        shell = CliShell(CliRequest())
        query = AsyncMock(return_value=ChildExecutionPage(executions=(), total=3))
        shell.backend = SimpleNamespace(thread_id="thread-one", app=SimpleNamespace(query_child_executions=query))
        await shell._refresh_activities()
        assert "Subagents 3 total · /subagents" in shell._activity_hint()
        query.assert_awaited_once_with(parent_thread_id="thread-one", limit=1)
        pending = asyncio.Future()

        async def delayed(**kwargs):
            return await pending

        query.side_effect = delayed
        refresh = asyncio.create_task(shell._refresh_activities())
        await asyncio.sleep(0)
        shell.backend.thread_id = "thread-two"
        pending.set_result(ChildExecutionPage(executions=(), total=7))
        await refresh
        assert shell._activity_hint() == ""
        query.side_effect = RuntimeError("offline")
        await shell._refresh_activities()
        assert "Subagents unavailable" in shell._activity_hint()
        shell.renderer.transcript.close()


@pytest.mark.parametrize("cut", [0, 3, 6])
def test_active_snapshot_with_item_patches_keeps_cli_text_and_tools_single(cut: int) -> None:
    from a13n_stream_protocol.display import DisplayFold

    events = [
        {"type": "TEXT_MESSAGE_START", "messageId": "message", "role": "assistant"},
        {"type": "TEXT_MESSAGE_CONTENT", "messageId": "message", "delta": "hello"},
        {"type": "TOOL_CALL_START", "toolCallId": "call", "toolCallName": "shell_exec"},
        {"type": "TOOL_CALL_ARGS", "toolCallId": "call", "delta": '{"command":"echo'},
        {"type": "TEXT_MESSAGE_CONTENT", "messageId": "message", "delta": " world"},
        {"type": "TOOL_CALL_ARGS", "toolCallId": "call", "delta": ' hello"}'},
        {"type": "TOOL_CALL_END", "toolCallId": "call"},
    ]
    fold = DisplayFold("run", full_content=True)
    fold.fold(events[:cut])
    renderer = StreamRenderer(Status())
    render_snapshot(renderer, fold)
    for payload in events[cut:]:
        observation = fold.fold([payload])[0]
        renderer.ingest(payload["type"], payload, run_id="run", display_position=fold.position, item=observation.item)
    assert len(renderer._display_blocks) == 1
    assert len(renderer._tools) == 1
    assert json.loads(renderer._tools[("run", "call")].arguments) == {"command": "echo hello"}
    assert renderer._tools[("run", "call")].summary == "echo hello"
    assert (
        next(item for item in renderer._display_items.values() if item.kind == "text_message").content["text"]
        == "hello world"
    )
    assert not renderer.gap


@pytest.mark.anyio
async def test_steer_uses_app_policy_and_rejection_keeps_draft() -> None:
    backend = SimpleNamespace(steer=AsyncMock(return_value="Guidance sent."))
    with create_pipe_input(), create_app_session(output=DummyOutput()):
        shell = CliShell(CliRequest())
        shell.backend = backend
        await shell.command(shell.registry.parse("/steer change direction", busy=True))
        assert backend.steer.call_args.args[0].text == "change direction"
        assert "immediate" not in backend.steer.call_args.kwargs
        backend.steer.side_effect = ValueError("Unsupported handoff")
        await shell.handle("keep my input", steering_receipt="receipt-original")
        assert backend.steer.call_args.kwargs["receipt_id"] == "receipt-original"
        assert shell.composer.text == "keep my input"
