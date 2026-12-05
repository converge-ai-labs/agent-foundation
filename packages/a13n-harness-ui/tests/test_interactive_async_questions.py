"""Async question discovery and navigation through the terminal's real key processor."""

from __future__ import annotations

import asyncio
import threading
from contextlib import asynccontextmanager, suppress
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from a13n_harness.toolsets.interaction import AskUserQuestionRequest, UserQuestion, UserQuestionOption
from a13n_harness_ui.cli import CliRequest
from a13n_harness_ui.errors import RunCoordinationError, ThreadError
from a13n_harness_ui.interactive.backend import SessionBackend
from a13n_harness_ui.interactive.shell import CliShell
from a13n_harness_ui.surfaces import ExternalQuestionView, ThreadPage, ToolExecutionView, TranscriptPage
from a13n_harness_ui.thread_files import AttachmentUpload
from prompt_toolkit.application import create_app_session
from prompt_toolkit.application.current import set_app
from prompt_toolkit.data_structures import Size
from prompt_toolkit.document import Document
from prompt_toolkit.formatted_text import fragment_list_to_text
from prompt_toolkit.input import create_pipe_input

from .test_question_card import Output, interaction, keys, until

pytestmark = pytest.mark.anyio

F3 = "\x1bOR"
ALT_Q = "\x1bq"
ESC = "\x1b"
LEFT = "\x1b[D"
RIGHT = "\x1b[C"


def question(header, text, *, multiple=False):
    return UserQuestion(
        header=header,
        question=text,
        multi_select=multiple,
        options=(
            UserQuestionOption(label="First", description="First description"),
            UserQuestionOption(label="Second", description="Second description"),
        ),
    )


def request(execution_id, *questions, thread_id="thread-one"):
    return ToolExecutionView(
        execution_id=execution_id,
        thread_id=thread_id,
        run_id="run-source",
        tool_call_id=f"call-{execution_id}",
        tool_name="ask_user_question_async",
        status="running",
        created_at=datetime.now(UTC),
        external_kind="ask_user_question",
        external=ExternalQuestionView(
            kind="ask_user_question", awaiting_response=True, arguments=AskUserQuestionRequest(questions=questions)
        ),
    )


@asynccontextmanager
async def terminal(tmp_path, records, *, busy=False):
    async def list_open(thread_id, *, active=False, kind=None, limit=None):
        if active:
            assert kind == "external"
        return tuple(record for record in records if record.thread_id == thread_id)

    async def remove(thread_id, execution_id, response=None):
        records[:] = [
            record for record in records if (record.thread_id, record.execution_id) != (thread_id, execution_id)
        ]

    output = Output()
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=output):
        launch = CliRequest(thread_id="thread-one")
        shell = CliShell(launch, directory=tmp_path)
        app = Mock(
            tool_executions=AsyncMock(side_effect=list_open),
            respond_tool_execution=AsyncMock(side_effect=remove),
            cancel_tool_execution=AsyncMock(side_effect=remove),
        )
        shell.backend = SessionBackend(app, launch, tmp_path, shell.status)
        shell.ready = True
        shell.bell = Mock()
        if busy:
            shell.job_kind = "run"
            shell.backend.receipt_id = "receipt-current"
            shell.job = asyncio.create_task(asyncio.Event().wait())
        shell.app.ttimeoutlen = shell.app.timeoutlen = 0.05
        task = asyncio.create_task(shell.app.run_async())
        try:
            await until(lambda: shell.app.is_running)
            with set_app(shell.app):
                await shell._refresh_async_questions()
                yield shell, pipe, app, output
        finally:
            if shell.job is not None and not shell.job.done():
                shell.job.cancel()
                with suppress(asyncio.CancelledError):
                    await shell.job
            if shell.app.is_running:
                shell.app.exit()
            await task


def notices(shell):
    return shell.renderer.drain()


async def test_discovery_shows_responsive_hints_and_rings_once_per_id(tmp_path):
    rollout = request("exec-one", question("Rollout", "When should we ship?"))
    records = [rollout]
    async with terminal(tmp_path, records) as (shell, pipe, _, output):
        chat = Document("unsent draft", 3)
        shell.composer.buffer.document = chat
        assert shell.async_questions == (rollout,)
        assert shell.bell.call_count == 1
        assert "Question: Rollout · F3 · Enter to send" in fragment_list_to_text(shell._composer_header())
        assert "F3 questions" in shell._hints().splitlines()[0]
        output.size = Size(rows=24, columns=42)
        assert "Questions (1) · F3" in fragment_list_to_text(shell._composer_header())
        output.size = Size(rows=24, columns=20)
        assert "Q(1) F3" in fragment_list_to_text(shell._composer_header())

        records.clear()
        await shell._refresh_async_questions()
        assert "F3 questions" not in shell._hints()
        assert shell.bell.call_count == 1
        await keys(pipe, F3 + ALT_Q)
        assert not notices(shell)
        await shell.command(shell.registry.parse("/questions"))
        assert "No open questions." in notices(shell)
        assert shell.composer.buffer.document == chat

        records.extend([rollout, request("exec-two", question("Check", "Is this OK?"))])
        await shell._refresh_async_questions()
        await shell._refresh_async_questions()
        output.size = Size(rows=24, columns=80)
        assert "Questions (2) · F3" in fragment_list_to_text(shell._composer_header())
        assert shell.bell.call_count == 2
        assert shell.composer.buffer.document == chat
        assert shell.app.layout.has_focus(shell.composer)
        assert shell.selection is shell.question_card is None


@pytest.mark.parametrize("count", [1, 2])
async def test_open_directly_or_through_picker_while_streaming(tmp_path, count):
    records = [request(f"exec-{i}", question("Rollout", f"Plan {i}?")) for i in range(count)]
    async with terminal(tmp_path, records, busy=True) as (shell, pipe, app, _):
        for shortcut in (F3, ALT_Q, "/questions\r"):
            await keys(pipe, shortcut)
            if count == 2:
                assert shell.question_card is None and shell.selection is not None
                picker = fragment_list_to_text(shell.selection.lines())
                assert "Rollout (1) — Plan 0?" in picker and "Rollout (2) — Plan 1?" in picker
                await keys(pipe, "\x1b[B\r")
            assert shell.question_card is not None
            assert shell.question_card.question.question == f"Plan {count - 1}?"
            hint = shell.question_card.hint()
            assert "Enter send" in hint and "Ctrl+X dismiss" in hint and "Esc close" in hint
            if count == 2:
                assert "Request 2/2" in shell.question_card.interaction.title(
                    80, request_position=shell.question_card.request_position()
                )
            await keys(pipe, "\x03")  # Ctrl+C minimizes the card, not the Run.
            assert shell.question_card is None and shell.busy
            app.respond_tool_execution.assert_not_awaited()
            app.cancel_tool_execution.assert_not_awaited()
            await keys(pipe, F3)
            assert (shell.selection if count == 2 else shell.question_card) is not None
            await keys(pipe, F3)  # Second F3 toggles the async question view closed.
            assert shell.question_card is None and shell.selection is None and shell.busy


async def test_batched_questions_keep_chat_and_per_question_drafts_and_send_while_busy(tmp_path):
    records = [request("exec-batch", question("Rollout", "Plan?"), question("Verify", "Which checks?", multiple=True))]
    async with terminal(tmp_path, records, busy=True) as (shell, pipe, app, _):
        pasted = shell.pastes.insert("pasted text\n" * 140)
        chat = Document(f"unsent {pasted}", 4)
        shell.composer.buffer.document = chat
        await keys(pipe, F3)
        card = shell.question_card
        assert card is not None
        assert "[1 Rollout]  2 Verify · 1/2" == card.interaction.title(80)
        assert "Rollout · 1/2" == card.interaction.title(18)
        assert "Enter next" in card.hint()
        await keys(pipe, "2\tcustom draft\nsecond line")
        await keys(pipe, ESC)
        await until(lambda: not card.editing)
        assert card.editor.text == "custom draft\nsecond line"
        assert any("Type another answer… (custom draft second line)" in row.text for row in card.rows(80))
        await keys(pipe, RIGHT + "1 2 ")
        assert card.question.question == "Which checks?"
        assert card.selection.cursor == 1 and card.selection.checked == {0, 1}
        assert any(row.text == "Select multiple" for row in card.rows(80))
        await keys(pipe, LEFT)
        assert card.selection.cursor == 1 and card.editor.text == "custom draft\nsecond line"
        await keys(pipe, ESC)
        await until(lambda: shell.question_card is None)
        assert shell.composer.buffer.document == chat
        assert shell.pastes.expand(shell.composer.text) == "unsent " + "pasted text\n" * 140

        await keys(pipe, ALT_Q)
        card = shell.question_card
        assert card is not None
        assert card.question.question == "Plan?" and card.selection.cursor == 1
        await keys(pipe, "\t\r")
        assert "✓ Rollout  [2 Verify] · 2/2" == card.interaction.title(80)
        assert "Enter send" in card.hint()
        assert card.selection.checked == {0, 1}
        app.respond_tool_execution.assert_not_awaited()
        await keys(pipe, "\r")
        await until(lambda: shell.question_card is None)
        app.respond_tool_execution.assert_awaited_once()
        thread_id, execution_id, response = app.respond_tool_execution.await_args.args
        assert (thread_id, execution_id) == ("thread-one", "exec-batch")
        assert response.value == {
            "answers": {"Plan?": "custom draft\nsecond line", "Which checks?": ["First", "Second"]}
        }
        assert not shell.async_questions and not shell._async_question_drafts
        assert shell.busy and shell.composer.buffer.document == chat
        assert "Answer sent." in notices(shell)


async def test_switch_requests_and_dismiss_routes_to_picker_then_remaining_card(tmp_path):
    records = [request(f"exec-{i}", question("Rollout", f"Plan {i}?")) for i in range(3)]
    async with terminal(tmp_path, records, busy=True) as (shell, pipe, app, _):
        chat = Document("chat draft", 3)
        shell.composer.buffer.document = chat
        await keys(pipe, F3 + "\r")
        await keys(pipe, "2\tfirst draft")
        await keys(pipe, ESC)
        await until(lambda: not shell.question_card.editing)
        await keys(pipe, "\x0e")  # Ctrl+N
        assert shell.question_card.question.question == "Plan 1?"
        await keys(pipe, "\x10")  # Ctrl+P
        assert shell.question_card.question.question == "Plan 0?"
        assert shell.question_card.selection.cursor == 1
        assert shell.question_card.editor.text == "first draft"
        await keys(pipe, "\x0e\x18")  # Ctrl+N then Ctrl+X
        await until(lambda: shell.selection is not None)
        app.cancel_tool_execution.assert_awaited_once_with("thread-one", "exec-1")
        assert "Question dismissed." in notices(shell)
        picker = fragment_list_to_text(shell.selection.lines())
        assert "Rollout (1) [draft] — Plan 0?" in picker
        assert "Plan 1?" not in picker
        await keys(pipe, "\x1b[B\r\x18")
        await until(lambda: shell.question_card is not None and len(shell.async_questions) == 1)
        assert shell.question_card.question.question == "Plan 0?"
        assert shell.question_card.editor.text == "first draft"
        await keys(pipe, ESC)
        await until(lambda: shell.question_card is None)
        app.respond_tool_execution.assert_not_awaited()
        assert shell.busy and shell.composer.buffer.document == chat


@pytest.mark.parametrize("outcome", ["answer-conflict", "dismiss-missing", "thread-missing"])
async def test_other_client_settlement_refreshes_and_preserves_chat(tmp_path, outcome):
    records = [request("exec-race", question("Rollout", "Plan?"))]
    async with terminal(tmp_path, records) as (shell, pipe, app, _):
        started, finish = asyncio.Event(), asyncio.Event()
        dismiss = outcome == "dismiss-missing"
        missing_thread = ThreadError("missing", code="thread_missing")

        async def already_settled(*args):
            started.set()
            await finish.wait()
            if dismiss:
                raise RunCoordinationError("missing", code="tool_execution_unavailable")
            if outcome == "thread-missing":
                raise missing_thread
            raise ThreadError("conflict", code="external_execution_conflict")

        target = app.cancel_tool_execution if dismiss else app.respond_tool_execution
        target.side_effect = already_settled
        chat = Document("unsent", 1)
        shell.composer.buffer.document = chat
        await keys(pipe, F3)
        await keys(pipe, "\x18" if dismiss else "1\r")
        await until(started.is_set)
        records.clear()
        if outcome == "thread-missing":
            app.tool_executions.side_effect = missing_thread
        await shell._refresh_async_questions()  # Watcher can observe settlement before the command returns.
        finish.set()
        await until(lambda: shell.question_card is None)
        assert notices(shell).count("That question is no longer open.") == 1
        assert not shell.async_questions and not shell._async_question_drafts
        assert shell.app.layout.has_focus(shell.composer) and shell.composer.buffer.document == chat


async def test_blocking_card_takes_precedence_over_async_picker(tmp_path):
    records = [request(f"exec-{i}", question("Rollout", f"Plan {i}?")) for i in range(2)]
    async with terminal(tmp_path, records) as (shell, pipe, _, _):
        chat = Document("unsent", 2)
        shell.composer.buffer.document = chat
        await keys(pipe, F3)
        assert shell.selection is not None
        blocking = interaction()
        shell.backend.interaction = AsyncMock(return_value=blocking)
        await shell._activate_decisions()
        await keys(pipe, F3 + ALT_Q)
        assert shell.question_card is not None and shell.question_card.interaction is blocking
        assert shell._saved_draft == chat


async def test_picker_enter_followed_by_interrupt_never_sends_menu_choice_as_chat(tmp_path):
    records = [request(f"exec-{i}", question("Rollout", f"Plan {i}?")) for i in range(2)]
    async with terminal(tmp_path, records) as (shell, pipe, _, _):
        shell.send_prompt = Mock()
        chat = Document("keep this", 4)
        shell.composer.buffer.document = chat
        await keys(pipe, F3)
        assert shell.selection is not None
        await keys(pipe, "\r\r\x03")
        assert shell.selection is shell.question_card is None
        assert shell.composer.buffer.document == chat
        shell.send_prompt.assert_not_called()


async def test_question_shortcuts_leave_history_and_resume_in_control(tmp_path):
    records = [request(f"exec-{i}", question("Rollout", f"Plan {i}?")) for i in range(2)]
    async with terminal(tmp_path, records) as (shell, pipe, app, _):
        app.get_thread_transcript = AsyncMock(return_value=TranscriptPage(entries=(), total=0))
        app.current_configuration = AsyncMock(return_value=None)
        app.cwd_project_ids = AsyncMock(return_value=())
        shell.backend.resume_sessions = AsyncMock(return_value=ThreadPage(threads=(), total=0))
        chat = Document("chat draft", 4)
        shell.composer.buffer.document = chat
        await keys(pipe, F3)
        await keys(pipe, "\r\x14")  # Enter then Ctrl+T in the same input batch.
        history = shell.history_browser
        assert history is not None and shell.app.layout.has_focus(history.view)
        await keys(pipe, F3 + ALT_Q)
        assert shell.history_browser is history and shell.app.layout.has_focus(history.view)
        assert shell.question_card is None
        shell.close_history()
        await keys(pipe, "\x03")
        assert shell.composer.buffer.document == chat
        shell.open_resume()
        resume = shell.resume_browser
        assert resume is not None
        await keys(pipe, F3 + ALT_Q)
        assert shell.resume_browser is resume and shell.app.layout.has_focus(resume.search)
        assert shell.question_card is None and shell.selection is None
        shell.close_resume()
        assert shell.composer.buffer.document == chat


async def test_thread_change_drops_only_async_question_drafts(tmp_path):
    records = [request("exec-one", question("Rollout", "Plan?"))]
    async with terminal(tmp_path, records) as (shell, pipe, _, _):
        chat = Document("chat draft", 4)
        shell.composer.buffer.document = chat
        await keys(pipe, F3 + "\tpartial answer")
        assert shell._async_question_drafts.keys() == {"exec-one"}
        records.append(request("exec-other", question("Check", "New question?"), thread_id="thread-two"))
        shell.backend.thread_id = "thread-two"
        await shell._refresh_async_questions()
        assert shell.question_card is None and not shell._async_question_drafts
        assert shell.async_questions == (records[-1],)
        assert shell.composer.buffer.document == chat and shell.bell.call_count == 2


async def test_recognized_editor_commands_never_become_answers(tmp_path):
    records = [request("exec-one", question("Rollout", "Plan?"))]
    async with terminal(tmp_path, records, busy=True) as (shell, pipe, app, _):
        await keys(pipe, F3 + "\t/model\r")
        assert "Finish this interaction" in shell.question_card.error or "while" in shell.question_card.error
        await keys(pipe, "\x15/cancel\r")  # Ctrl+U replaces the editor line.
        await until(lambda: shell.question_card is None)
        assert shell.busy
        app.cancel_tool_execution.assert_not_awaited()
        app.respond_tool_execution.assert_not_awaited()


async def test_summary_updates_discover_requests_while_foreground_reader_is_busy(tmp_path):
    records = []
    async with terminal(tmp_path, records, busy=True) as (shell, _, app, _):
        subscribed = asyncio.Event()
        events = asyncio.Queue()

        async def summary():
            while True:
                yield await events.get()

        @asynccontextmanager
        async def subscribe():
            subscribed.set()
            yield summary()

        app.summary_events = subscribe
        watcher = asyncio.create_task(shell._watch_background_runs())
        try:
            await subscribed.wait()
            for i in range(2):
                records.append(request(f"exec-{i}", question("Rollout", f"Plan {i}?")))
                events.put_nowait(SimpleNamespace(thread_id="thread-one", kind="tool_execution", notice=None))
                await until(lambda count=i + 1: len(shell.async_questions) == count)
                assert shell.bell.call_count == i + 1
                assert shell.busy and shell.app.layout.has_focus(shell.composer)
                assert shell.question_card is shell.selection is None
        finally:
            watcher.cancel()
            with suppress(asyncio.CancelledError):
                await watcher


@pytest.mark.parametrize("count", [0, 7], ids=["attach", "saved-draft-limit"])
async def test_loading_attachment_completes_while_chat_draft_is_saved(tmp_path, monkeypatch, count):
    records = [request("exec-one", question("Rollout", "Plan?"))]
    async with terminal(tmp_path, records) as (shell, pipe, _, _):
        release = threading.Event()

        def read_files():
            assert release.wait(3)
            return (
                AttachmentUpload("first.png", b"first", "image/png"),
                AttachmentUpload("second.png", b"second", "image/png"),
            )

        monkeypatch.setattr("a13n_harness_ui.interactive.shell.clipboard_images", read_files)

        shell.composer.buffer.document = Document("unsent draft", 6)
        shell.insert_attachments(tuple(AttachmentUpload(f"existing-{i}.png", b"data") for i in range(count)))
        anchor = shell._begin_attachment()
        assert anchor is not None
        loading = asyncio.create_task(shell.acquire_images(anchor=anchor))
        await keys(pipe, F3)
        release.set()
        await loading
        assert shell.question_card is not None and not shell.question_card.editor.text
        await keys(pipe, ESC)
        await until(lambda: shell.question_card is None)
        assert "unsent" in shell.composer.text and " draft" in shell.composer.text
        if count:
            assert len(shell.inline.uploads(shell.composer.text)) == count
            assert "A draft supports up to eight attachments" in notices(shell)
        else:
            assert len(shell.inline.tokens(shell.composer.text)) == 2
            assert tuple(upload.name for upload in shell.inline.compile(shell.composer.text).attachments) == (
                "first.png",
                "second.png",
            )
