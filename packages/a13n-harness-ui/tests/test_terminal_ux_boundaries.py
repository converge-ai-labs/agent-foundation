from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from a13n_harness.mcp_inputs import McpInputResponse
from a13n_harness_ui.cli import CliRequest
from a13n_harness_ui.interactive.decisions import DecisionInteraction
from a13n_harness_ui.interactive.history import HistoryBrowser
from a13n_harness_ui.interactive.mcp_inputs import McpInteraction
from a13n_harness_ui.interactive.rendering import Status
from a13n_harness_ui.interactive.selection import Choice
from a13n_harness_ui.interactive.shell import CliShell
from a13n_harness_ui.interactive.theme import resolve_theme
from a13n_harness_ui.mcp_runtime.inputs import McpInputRequestView, PermissionOptionView, PermissionRequestDetail
from a13n_harness_ui.surfaces import (
    ApprovalRequestView,
    DecisionBatchView,
    TranscriptPage,
)
from prompt_toolkit.application import create_app_session
from prompt_toolkit.document import Document
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput

from .terminal_test_support import start_terminal, stop_terminal


@pytest.mark.anyio
async def test_history_has_one_loader_and_can_retry_after_a_conflict() -> None:
    entered, release = asyncio.Event(), asyncio.Event()
    calls = 0

    async def load(cursor, continuation):
        nonlocal calls
        calls += 1
        if calls == 1:
            entered.set()
            await release.wait()
            raise ValueError("The selected continuation changed")
        return TranscriptPage(entries=(), total=0)

    browser = HistoryBrowser(Status(), load, lambda: None)
    task = asyncio.create_task(browser.navigate())
    try:
        await entered.wait()
        await browser.navigate()
        assert calls == 1
        release.set()
        await task
        assert "End reloads latest" in browser.message
        assert browser.page is None and not browser.loading
        await browser.navigate()
        assert browser.page is not None and calls == 2
    finally:
        release.set()
        await task
        browser.close()


@pytest.mark.anyio
async def test_history_ctrl_c_does_not_answer_or_cancel_a_pending_approval() -> None:
    async def until(predicate):
        async with asyncio.timeout(3):
            while not predicate():
                await asyncio.sleep(0.01)

    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        shell = CliShell(CliRequest())
        shell.backend = SimpleNamespace(
            thread_id="thread-pending",
            app=SimpleNamespace(get_thread_transcript=AsyncMock(return_value=TranscriptPage(entries=(), total=0))),
            cancel=AsyncMock(),
        )
        shell.composer.text = "preserve draft"
        shell._save_draft()
        decision = DecisionInteraction(
            DecisionBatchView(
                continuation_id="a" * 64,
                requests=(
                    ApprovalRequestView(
                        request_id="shell-one", tool_name="shell_exec", arguments={"command": "example"}
                    ),
                ),
            )
        )
        shell.interaction = decision
        shell.selection = decision.selection()
        selected = shell.selection
        saved = shell._saved_draft
        task = await start_terminal(shell.app)
        try:
            pipe.send_text("\x14")
            await until(lambda: shell.history_browser is not None and shell.history_browser.page is not None)
            pipe.send_text("\x03")
            await until(lambda: shell.history_browser is None)
            assert shell.interaction is decision and decision.responses == []
            assert shell.selection is selected and shell._saved_draft is saved
            assert saved is not None and saved.text == "preserve draft"
            shell.backend.cancel.assert_not_awaited()
            assert shell.app.is_running and not shell.app.is_done
        finally:
            shell.close_history()
            await stop_terminal(shell.app, task)
            shell.renderer.transcript.close()


@pytest.mark.anyio
@pytest.mark.parametrize("command", ["/usage"])
async def test_usage_without_a_selected_thread_does_not_create_one_or_open_reset(command: str) -> None:
    with create_pipe_input(), create_app_session(output=DummyOutput()):
        shell = CliShell(CliRequest(), status=Status(model="openai:test"))
        shell.backend = SimpleNamespace(thread_id=None, app=SimpleNamespace(thread_usage=AsyncMock()))
        await shell.command(shell.registry.parse(command, busy=True))
        assert "No session selected" in "\n".join(block.source for block in shell.renderer.transcript.blocks.values())
        shell.backend.app.thread_usage.assert_not_awaited()
        assert shell.job is None and shell.menu_handler is None and shell.pending_codex_reset is None
        shell.renderer.transcript.close()


def _permission(request_id: str, *options: PermissionOptionView) -> McpInteraction:
    return McpInteraction(
        McpInputRequestView(
            request_id=request_id,
            thread_id="thread-one",
            server_id="peer",
            source="acp",
            mode="permission",
            message="Permission requested",
            expires_at=datetime.now(UTC) + timedelta(minutes=1),
            permission=PermissionRequestDetail(
                options=options
                or (
                    PermissionOptionView(option_id="2", name="Allow", kind="allow_once"),
                    PermissionOptionView(option_id="reject_once", name="Reject", kind="reject_once"),
                    PermissionOptionView(option_id="reject_always", name="Reject", kind="reject_always"),
                )
            ),
        )
    )


def test_permission_numbers_follow_display_order_even_with_numeric_ids_or_duplicate_names() -> None:
    permission = _permission("request-one")
    assert "1. Allow" in permission.prompt() and "2. Reject" in permission.prompt()
    for text, option_id in (
        ("1", "2"),
        ("2", "reject_once"),
        ("3", "reject_always"),
        ("reject_once", "reject_once"),
        ("Allow", "2"),
    ):
        assert permission.answer(text) == McpInputResponse(action="accept", content={"option": option_id})
    for text, error in (("0", "from 1 to 3"), ("4", "from 1 to 3"), ("Reject", "Ambiguous"), ("unknown", "Unknown")):
        with pytest.raises(ValueError, match=error):
            permission.answer(text)


def _permission_with_id_name_collision() -> McpInteraction:
    return _permission(
        "request-one",
        PermissionOptionView(option_id="Reject", name="Allow", kind="allow_once"),
        PermissionOptionView(option_id="reject_once", name="Reject", kind="reject_once"),
    )


def test_permission_cross_option_id_and_name_collision_requires_a_number() -> None:
    permission = _permission_with_id_name_collision()
    with pytest.raises(ValueError, match=r"^Ambiguous permission option\. Use its displayed number\.$"):
        permission.answer("Reject")
    for text, option_id in (("1", "Reject"), ("2", "reject_once"), ("reject_once", "reject_once")):
        assert permission.answer(text) == McpInputResponse(action="accept", content={"option": option_id})


def test_permission_id_matching_its_own_name_counts_as_one_option() -> None:
    permission = _permission("request-one", PermissionOptionView(option_id="Reject", name="Reject", kind="reject_once"))
    assert permission.answer("Reject") == McpInputResponse(action="accept", content={"option": "Reject"})


@pytest.mark.anyio
async def test_ambiguous_permission_answer_is_not_submitted_and_can_be_retried_by_number() -> None:
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        shell = CliShell(CliRequest())
        shell.ready = True
        interaction = _permission_with_id_name_collision()
        respond = AsyncMock()
        shell.backend = SimpleNamespace(
            thread_id="thread-one",
            receipt_id=None,
            app=SimpleNamespace(respond_mcp_input=respond, mcp_input_requests=AsyncMock(return_value=())),
        )
        shell.mcp_input = interaction
        shell.composer.text = "Reject"
        try:
            shell._submit_composer(shell.composer.buffer)
            assert shell._input_task is not None
            await shell._input_task
            respond.assert_not_awaited()
            assert shell.mcp_input is interaction
            assert shell.composer.text == "Reject"
            assert "Ambiguous permission option. Use its displayed number." in shell.renderer.drain()

            shell.composer.text = "2"
            shell._submit_composer(shell.composer.buffer)
            assert shell._input_task is not None
            await shell._input_task
            respond.assert_awaited_once_with(
                "thread-one", "request-one", McpInputResponse(action="accept", content={"option": "reject_once"})
            )
            assert shell.mcp_input is None
        finally:
            shell.renderer.transcript.close()


@pytest.mark.anyio
@pytest.mark.parametrize("text", ["!printf literal", "/quit", "/btw literal"])
async def test_collapsed_paste_dispatches_as_literal_prompt(text: str, monkeypatch: pytest.MonkeyPatch) -> None:
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        shell = CliShell(CliRequest())
        shell.ready = True
        shell.backend = SimpleNamespace(thread_id="thread-one", receipt_id=None)
        send, command, local_shell = Mock(), AsyncMock(), AsyncMock()
        monkeypatch.setattr(shell, "send_prompt", send)
        monkeypatch.setattr(shell, "command", command)
        monkeypatch.setattr(shell, "_local_shell", local_shell)
        expanded = text + "\n" + "literal content " * 100
        shell.composer.text = shell.pastes.insert(expanded)
        assert shell.composer.text.startswith("[Pasted text #1:")
        try:
            shell._submit_composer(shell.composer.buffer)
            assert shell._input_task is not None
            await shell._input_task
            send.assert_called_once_with(expanded)
            command.assert_not_called()
            local_shell.assert_not_called()
        finally:
            shell.renderer.transcript.close()


@pytest.mark.anyio
@pytest.mark.parametrize("text", ["!printf local", "/new", "Reject", "unknown"])
async def test_mcp_input_rejects_commands_or_invalid_options_and_preserves_draft(text: str) -> None:
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        shell = CliShell(CliRequest())
        shell.ready = True
        respond = AsyncMock()
        shell.backend = SimpleNamespace(
            thread_id="thread-one", receipt_id=None, app=SimpleNamespace(respond_mcp_input=respond)
        )
        interaction = _permission("request-one")
        shell.mcp_input = interaction
        draft = Document(text, 1)
        shell.composer.buffer.document = draft
        try:
            shell._submit_composer(shell.composer.buffer)
            if text.startswith(("/", "!")):
                assert shell._input_task is None
            else:
                assert shell._input_task is not None
                await shell._input_task
                assert "MCP answer not submitted" in shell.renderer.drain()
            assert shell.composer.buffer.document == draft
            assert shell.mcp_input is interaction
            assert shell.job is None
            respond.assert_not_awaited()
        finally:
            shell.renderer.transcript.close()


@pytest.mark.anyio
@pytest.mark.parametrize("change", ["request", "step", "thread", "receipt"])
async def test_enter_never_retargets_pending_mcp_answer(change: str) -> None:
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        shell = CliShell(CliRequest())
        shell.ready = True
        first, replacement = _permission("request-one"), _permission("request-two")
        current_requests = AsyncMock(return_value=(replacement.request,))
        respond = AsyncMock()
        backend = SimpleNamespace(
            thread_id="thread-one",
            receipt_id="receipt-one",
            app=SimpleNamespace(respond_mcp_input=respond, mcp_input_requests=current_requests),
        )
        shell.backend = backend
        shell.mcp_input = first
        draft = Document("2", 1)
        shell.composer.buffer.document = draft
        try:
            shell._submit_composer(shell.composer.buffer)
            assert shell._input_task is not None
            # No yield between Enter and replacing the destination. The watcher's
            # already available result can update state before the input task starts.
            if change == "request":
                await shell._activate_mcp_inputs()
                assert shell.mcp_input is not None and shell.mcp_input.request is replacement.request
            elif change == "step":
                first.position += 1
            elif change == "thread":
                backend.thread_id = "thread-two"
            else:
                backend.receipt_id = "receipt-two"
            shell.composer.text = "new draft"
            await shell._input_task
            respond.assert_not_awaited()
            assert shell.composer.text == "new draft"
            assert shell._recoverable == draft
            assert "The input target changed. Nothing was sent." in shell.renderer.drain()
        finally:
            shell.renderer.transcript.close()


@pytest.mark.anyio
async def test_mcp_completion_keeps_replacement_request_and_its_draft() -> None:
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        shell = CliShell(CliRequest())
        shell.ready = True
        first, replacement = _permission("request-one"), _permission("request-two")
        entered, release = asyncio.Event(), asyncio.Event()

        async def respond(*args):
            entered.set()
            await release.wait()

        send = AsyncMock(side_effect=respond)
        shell.backend = SimpleNamespace(
            thread_id="thread-one",
            receipt_id=None,
            app=SimpleNamespace(
                respond_mcp_input=send, mcp_input_requests=AsyncMock(return_value=(replacement.request,))
            ),
        )
        shell.mcp_input = first
        shell.composer.text = "2"
        try:
            shell._submit_composer(shell.composer.buffer)
            assert shell._input_task is not None
            async with asyncio.timeout(3):
                await entered.wait()
            await shell._activate_mcp_inputs()
            current = shell.mcp_input
            shell.composer.text = "Answer for replacement only"
            release.set()
            await shell._input_task
            send.assert_awaited_once_with(
                "thread-one", "request-one", McpInputResponse(action="accept", content={"option": "reject_once"})
            )
            assert current is not None and current is not first and shell.mcp_input is current
            assert shell.composer.text == "Answer for replacement only"
        finally:
            release.set()
            shell.renderer.transcript.close()


@pytest.mark.anyio
async def test_selector_confirmation_keeps_original_menu_and_choice_target() -> None:
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        shell = CliShell(CliRequest())
        shell.ready = True
        first, replacement = AsyncMock(), AsyncMock()
        shell.open_menu("First", (Choice("A", "A"), Choice("B", "B")), first)
        try:
            assert shell.selection is not None
            shell.selection.move(1)
            shell._submit_composer(shell.composer.buffer)
            assert shell._input_task is not None
            shell.open_menu("Replacement", (Choice("A", "A"), Choice("C", "C")), replacement)
            await shell._input_task
            first.assert_not_awaited()
            replacement.assert_not_awaited()
            assert shell.menu_handler is replacement
            assert "The input target changed" in shell.renderer.drain()
        finally:
            shell.renderer.transcript.close()


def test_automatic_theme_keeps_passive_fallback_when_metadata_absent() -> None:
    auto = resolve_theme("auto", environ={})
    assert auto.source == "fallback" and auto.variant == "dark"
    assert resolve_theme("auto", environ={"COLORFGBG": "0;15"}).variant == "light"


@pytest.mark.anyio
async def test_menu_restores_saved_draft_when_choice_launches_work() -> None:
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        shell = CliShell(CliRequest())
        shell.ready = True
        saved = Document("Saved chat draft", 4)
        shell.composer.buffer.document = saved
        started, finish = asyncio.Event(), asyncio.Event()

        async def work():
            started.set()
            await finish.wait()
            return ""

        async def choose(value):
            assert value == "apply"
            shell.launch(work())

        shell.open_menu("Confirm", (Choice("apply", "Apply"),), choose)
        try:
            shell._submit_composer(shell.composer.buffer)
            assert shell._input_task is not None
            await shell._input_task
            async with asyncio.timeout(3):
                await started.wait()
            assert shell.busy
            assert shell.composer.buffer.document == saved
            assert shell._saved_draft is None and shell.menu_handler is None
        finally:
            finish.set()
            if shell.job is not None:
                await shell.job
            shell.renderer.transcript.close()
