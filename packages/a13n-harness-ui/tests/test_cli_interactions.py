from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from a13n_harness_ui.cli import CliRequest
from a13n_harness_ui.interactive.decisions import DecisionInteraction
from a13n_harness_ui.interactive.shell import CliShell
from a13n_harness_ui.surfaces import (
    ApprovalDecision,
    ApprovalRequestView,
    DecisionBatchView,
    ExternalToolResult,
    QuestionOptionView,
    QuestionView,
    StructuredQuestionRequestView,
    ThreadDeferredResponse,
)
from prompt_toolkit.application import create_app_session
from prompt_toolkit.document import Document
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput


def _batch() -> DecisionBatchView:
    options = (
        QuestionOptionView(label="One", description="First option"),
        QuestionOptionView(label="Two", description="Second option"),
    )
    return DecisionBatchView(
        continuation_id="a" * 64,
        requests=(
            StructuredQuestionRequestView(
                request_id="question",
                tool_name="ask_user_question",
                questions=(
                    QuestionView(header="Single", question="Which one?", options=options),
                    QuestionView(header="Multiple", question="Which several?", options=options, multi_select=True),
                ),
            ),
            ApprovalRequestView(request_id="shell", tool_name="shell_exec", arguments={"command": "echo example"}),
        ),
    )


@pytest.mark.parametrize(
    "path",
    ["\\\\server\\share\\picture.png", '"C:\\My Photos\\picture.png"'],
)
def test_attachment_paths_preserve_native_backslashes(path: str) -> None:
    from a13n_harness_ui.interactive.commands import CommandRegistry

    assert CommandRegistry().parse(f"/attach {path}").arguments == (path.strip("\"'"),)


def test_literal_command_tails_preserve_json_and_steering() -> None:
    from a13n_harness_ui.interactive.commands import CommandRegistry

    registry = CommandRegistry()
    value = r'{"path": "C:\\work\\image.png", "answer": "two words"}'
    with pytest.raises(ValueError, match="Unknown command"):
        registry.parse(f"/result request {value}")
    message = "Use 'this' path C:\\work\nand keep the spaces  here"
    assert registry.parse(f"/steer {message}", busy=True).arguments == (message,)
    with pytest.raises(ValueError, match="Usage"):
        registry.parse("/steer  ")


def test_question_timeout_is_per_question_and_never_approves_other_requests() -> None:
    interaction = DecisionInteraction(_batch(), timeout_seconds=30)
    assert interaction.accept("One") is None
    assert not interaction.expired
    interaction.timing.deadline -= 31
    assert interaction.expire() is None
    assert interaction.responses == [
        ExternalToolResult(
            request_id="question",
            denied=True,
            denial_message=interaction.responses[0].denial_message,
        )
    ]
    assert not interaction.answers
    assert isinstance(interaction.request, ApprovalRequestView)
    assert not interaction.expired
    assert interaction.selection().cursor == -1
    response = interaction.accept("deny")
    assert isinstance(response, ThreadDeferredResponse)
    assert response.expected_continuation_id == _batch().continuation_id
    assert isinstance(response.responses[1], ApprovalDecision) and not response.responses[1].approved


@pytest.mark.anyio
async def test_terminal_timeout_denies_questions_and_tool_approvals_uniformly(monkeypatch) -> None:
    from types import SimpleNamespace

    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        shell = CliShell(CliRequest())
        shell.backend = SimpleNamespace()
        completed = []
        original_finish = shell._finish_decision

        def finish(response):
            if response is None:
                original_finish(response)
            else:
                completed.append(response)
                shell.interaction = None

        monkeypatch.setattr(shell, "_finish_decision", finish)
        shell.ready = True
        shell.composer.text = "preserved draft"
        shell._save_draft()
        shell.interaction = DecisionInteraction(_batch(), timeout_seconds=0.01)
        shell.selection = shell.interaction.selection()
        flusher = asyncio.create_task(shell._flusher())
        try:
            async with asyncio.timeout(2):
                while shell.interaction.index == 0:
                    await asyncio.sleep(0.01)
            assert shell.interaction.responses[0].denied
            assert isinstance(shell.interaction.request, ApprovalRequestView)
            assert shell.job is None
            assert shell._saved_draft.text == "preserved draft"
            assert "Timed out" in "".join(block.source for block in shell.renderer.transcript.blocks.values())
            async with asyncio.timeout(2):
                while not completed:
                    await asyncio.sleep(0.01)
            assert len(completed) == 1
            assert completed[0].responses[0].denied
            assert not completed[0].responses[1].approved
        finally:
            shell.closing = True
            await flusher
            shell.renderer.transcript.close()


@pytest.mark.anyio
async def test_closing_during_question_wait_does_not_submit_a_timeout() -> None:
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        shell = CliShell(CliRequest())
        shell.ready = True
        shell.interaction = DecisionInteraction(_batch(), timeout_seconds=0.01)
        flusher = asyncio.create_task(shell._flusher())
        await asyncio.sleep(0)
        shell.closing = True
        await flusher
        assert not shell.interaction.responses
        assert shell.interaction.index == 0
        shell.renderer.transcript.close()


@pytest.mark.anyio
async def test_inline_decision_keys_preserve_preexisting_draft(tmp_path: Path, terminal_app) -> None:
    """Real prompt-toolkit input dispatch, also runnable on Windows without a PTY."""
    ready = asyncio.Event()
    submitted = asyncio.Event()
    finish_execution = asyncio.Event()
    allow_decision = asyncio.Event()
    responses = []

    class Backend:
        app = terminal_app
        thread_id = None
        receipt_id = None
        resumed_transcript = None

        async def skill_catalog(self):
            return None

        def thinking_choices(self):
            return ()

        async def initialize(self):
            ready.set()
            return True

        async def interaction(self):
            return DecisionInteraction(_batch()) if allow_decision.is_set() else None

        async def execute(self, renderer, *, response=None, prompt=None, flush=None, admitted=None):
            if response is not None:
                responses.append(response)
                allow_decision.clear()
            submitted.set()
            await finish_execution.wait()
            return ""

        async def cancel(self):
            return None

    backend = Backend()
    await backend.initialize()

    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        shell = CliShell(CliRequest(), directory=tmp_path)
        task = asyncio.create_task(shell.run(backend))
        try:
            await ready.wait()
            async with asyncio.timeout(3):
                while not shell.app.is_running:
                    await asyncio.sleep(0.01)
            shell.composer.buffer.document = Document("keep this draft", 5)
            allow_decision.set()
            await shell._activate_decisions()
            assert shell.composer.buffer.text == ""
            pipe.send_text("\x1b[B\r")  # choose One
            async with asyncio.timeout(3):
                while shell.interaction.question_index != 1:
                    await asyncio.sleep(0.01)
            pipe.send_text("\x1b[B \x1b[B \r")  # select both
            async with asyncio.timeout(3):
                while shell.interaction.index != 1:
                    await asyncio.sleep(0.01)
            pipe.send_text("yes\r")
            await asyncio.wait_for(submitted.wait(), 3)
            assert len(responses) == 1
            assert shell.busy
            assert not shell.can_steer
            finish_execution.set()
            async with asyncio.timeout(3):
                while shell.composer.buffer.text != "keep this draft":
                    await asyncio.sleep(0.01)
            assert shell.composer.buffer.cursor_position == 5
            assert shell.interaction is None
            async with asyncio.timeout(3):
                while shell.busy:
                    await asyncio.sleep(0.01)
            pipe.send_text("\x03/quit\r")
            await asyncio.wait_for(task, 3)
        finally:
            finish_execution.set()
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)


@pytest.mark.anyio
async def test_same_input_batch_cancellation_prevents_admission(tmp_path: Path, terminal_app) -> None:
    from unittest.mock import AsyncMock, Mock

    from a13n_harness_ui.app import HarnessUiApp
    from a13n_harness_ui.interactive.backend import SessionBackend
    from a13n_harness_ui.interactive.rendering import Status

    app = Mock(spec=HarnessUiApp)
    app.summary_events = terminal_app.summary_events
    backend = SessionBackend(app, CliRequest(), tmp_path, Status())
    backend.initialize = AsyncMock(return_value=True)
    backend.interaction = AsyncMock(return_value=None)
    backend.refresh = AsyncMock()

    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        shell = CliShell(CliRequest(), directory=tmp_path)
        task = asyncio.create_task(shell.run(backend))
        try:
            async with asyncio.timeout(3):
                while not shell.ready or not shell.app.is_running:
                    await asyncio.sleep(0.01)
            pipe.send_text("hello\r\x03")
            async with asyncio.timeout(3):
                while not backend.cancel_requested or shell.busy or shell.composer.text != "hello":
                    await asyncio.sleep(0.01)
            app.submit_thread.assert_not_called()
            backend.refresh.assert_not_called()
            assert shell.composer.text == "hello"
            pipe.send_text("\x03/quit\r")
            await asyncio.wait_for(task, 3)
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)


@pytest.mark.anyio
@pytest.mark.parametrize("newer_draft", [False, True])
async def test_rejected_resume_preserves_images_and_command(tmp_path: Path, newer_draft: bool) -> None:
    from unittest.mock import AsyncMock, Mock

    from a13n_harness_ui.interactive.attachments import AttachmentUpload
    from a13n_harness_ui.interactive.backend import SessionBackend

    release = asyncio.Event()

    async def reject(_argument):
        await release.wait()
        raise ValueError("Session does not exist")

    backend = Mock(spec=SessionBackend)
    backend.resume = AsyncMock(side_effect=reject)
    backend.interaction = AsyncMock(return_value=None)
    image = AttachmentUpload("image.png", b"test fixture", "image/png")
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        shell = CliShell(CliRequest(), directory=tmp_path)
        shell.backend = backend
        shell.insert_attachments((image,))
        original_draft = shell.composer.buffer.document
        await shell.command(shell.registry.parse("/resume missing"))
        if newer_draft:
            shell.composer.buffer.document = Document("new draft")
        release.set()
        await shell.job
        assert shell.images == (() if newer_draft else (image,))
        assert shell.composer.text == ("new draft" if newer_draft else original_draft.text)
        if newer_draft:
            await shell.command(shell.registry.parse("/recover"))
            assert shell.composer.buffer.document == original_draft
            assert shell.images == (image,)


@pytest.mark.anyio
async def test_steering_captures_receipt_and_does_not_retarget(tmp_path: Path) -> None:
    from unittest.mock import AsyncMock, Mock

    from a13n_harness_ui.app import HarnessUiApp
    from a13n_harness_ui.interactive.backend import SessionBackend
    from a13n_harness_ui.interactive.rendering import Status
    from a13n_harness_ui.surfaces import RootControlResult

    app = Mock(spec=HarnessUiApp)
    backend = SessionBackend(app, CliRequest(), tmp_path, Status())
    backend.receipt_id = "first"

    async def steer(*, receipt_id, message, skill_references):
        backend.receipt_id = "replacement"
        return RootControlResult(receipt_id=receipt_id, accepted=False)

    app.steer_root_operation = AsyncMock(side_effect=steer)
    with pytest.raises(ValueError, match="not accepted"):
        await backend.steer("keep changes small")
    app.steer_root_operation.assert_awaited_once_with(
        receipt_id="first", message="keep changes small", skill_references=()
    )
    app.steer_root_operation = AsyncMock(
        return_value=RootControlResult(receipt_id="replacement", accepted=True, enqueue_id="input-one")
    )
    assert await backend.steer("new guidance") == "Guidance sent."
    backend.receipt_id = None
    with pytest.raises(ValueError, match="No running receipt"):
        await backend.steer("not sent")


@pytest.mark.anyio
async def test_rejected_steering_can_be_recovered_without_overwriting_newer_draft(tmp_path: Path) -> None:
    from unittest.mock import AsyncMock, Mock

    from a13n_harness_ui.interactive.backend import SessionBackend

    entered, release = asyncio.Event(), asyncio.Event()

    async def reject(message, *, receipt_id, skill_references):
        entered.set()
        await release.wait()
        raise ValueError("Receipt is no longer running")

    backend = Mock(spec=SessionBackend, thread_id="thread-one", receipt_id="receipt-original")
    backend.steer = AsyncMock(side_effect=reject)
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        shell = CliShell(CliRequest(), directory=tmp_path)
        shell.backend = backend
        shell.ready = True
        shell.job_kind = "run"
        shell.job = asyncio.create_task(asyncio.Event().wait())
        try:
            shell.composer.text = "/steer important guidance"
            shell._submit_composer(shell.composer.buffer)
            task = shell._input_task
            assert task is not None
            await asyncio.wait_for(entered.wait(), 3)
            shell.composer.buffer.document = Document("new draft")
            release.set()
            await task
            assert shell.composer.text == "new draft"
            await shell.command(shell.registry.parse("/recover"))
            assert shell.composer.text == "/steer important guidance"
            from a13n_harness_ui.thread_files import ComposerInput

            backend.steer.assert_awaited_once_with(
                ComposerInput(("important guidance",)), receipt_id="receipt-original", skill_references=()
            )
        finally:
            shell.job.cancel()
            await asyncio.gather(shell.job, return_exceptions=True)


def _shell_approval(**changes) -> DecisionInteraction:
    request = ApprovalRequestView(
        request_id="shell-call",
        tool_name="shell_exec",
        arguments={"command": "rm report.txt", "cwd": "/workspace", "environment": {"TOKEN": "hidden-value"}},
        metadata={
            "a13n.harness.tool-approval": {"tool_id": "environment.shell_exec"},
            "a13n.harness.tool-review": {"risk": "high", "reason": "Deletes a report"},
        },
    ).model_copy(update=changes)
    return DecisionInteraction(DecisionBatchView(continuation_id="b" * 64, requests=(request,)))


def test_approval_panel_discloses_bounded_and_source_omissions() -> None:
    interaction = _shell_approval(arguments={"command": "echo line\n" * 1000}, metadata_omitted=True)
    text = interaction.prompt()
    assert len(text) < 8192
    assert "Preview truncated" in text and "/review shell-call" in text
    assert "Reason: Deletes a report" in text
    assert "No automatic approval" in text


@pytest.mark.parametrize("width", [24])
def test_approval_panel_renders_untrusted_reason_as_literal_terminal_safe_text(width) -> None:
    from a13n_harness_ui.interactive.rendering import Status, StreamRenderer

    interaction = _shell_approval(
        metadata={
            "a13n.harness.tool-approval": {"tool_id": "environment.shell_exec"},
            "a13n.harness.tool-review": {
                "risk": "high",
                "reason": "[red]reason[/red]\x1b[2J",
            },
        }
    )
    renderer = StreamRenderer(Status())
    try:
        renderer.append(interaction.display_prompt(), kind=interaction.prompt_kind)
        renderer.transcript.render(width)
        block = next(iter(renderer.transcript.blocks.values()))
        rendered = "\n".join("".join(text for _, text in line) for line in block.rows)
        assert "\x1b" not in block.source
        assert "[red]" in rendered and "[/red]" in rendered
        assert "Approval" in rendered
        assert block.kind == "approval"
    finally:
        renderer.transcript.close()


def test_approval_panel_handles_omitted_arguments_without_losing_reason_or_choices() -> None:
    text = _shell_approval(arguments=None, arguments_omitted=True).prompt()
    assert "Reason: Deletes a report" in text
    assert "/review shell-call" in text and "Approve once" not in text
    assert "1. Deny" in text and "Approval is unavailable" in text


def test_approval_panel_shows_risk_and_command_without_exposing_metadata() -> None:
    from a13n_harness_ui.interactive.approvals import approval_panel
    from a13n_harness_ui.interactive.theme import resolve_theme
    from rich.console import Console

    metadata = {
        "a13n.harness.tool-approval": {"tool_id": "environment.shell_exec"},
        "a13n.harness.tool-review": {"risk": "high", "reason": "Deletes a report"},
        "test.private-metadata": {"token": "details-only"},
    }
    interaction = _shell_approval(metadata=metadata)
    source = interaction.display_prompt()
    assert "details-only" not in source and "private-metadata" not in source
    assert json.loads(source)["reason"] == "Deletes a report"
    console = Console(width=100, color_system=None)
    with console.capture() as capture:
        console.print(approval_panel(source, resolve_theme("dark")))
    text = " ".join(capture.get().split())
    assert "Risk HIGH" in text and "Reason Deletes a report" in text
    assert "Command" in text and "rm report.txt" in text
    assert "Approve once" not in text
    assert interaction.request.metadata == metadata


@pytest.mark.parametrize("choice, approved", [("1", True), ("deny", False)])
def test_approval_action_choices(choice, approved):
    interaction = _shell_approval()
    response = interaction.accept(choice)
    assert isinstance(response, ThreadDeferredResponse)
    assert response.responses == (ApprovalDecision(request_id="shell-call", approved=approved),)


def test_denial_reason_editor_never_interprets_reason_as_approval():
    interaction = _shell_approval()
    started = interaction.timing.deadline
    assert interaction.accept("3") is None
    assert interaction.editor == "reason" and interaction.selection() is None
    assert interaction.timing.deadline == started
    with pytest.raises(ValueError, match="denial reason"):
        interaction.accept(" ")
    assert interaction.back()
    assert interaction.selection().cursor == -1
    assert interaction.timing.deadline == started
    assert interaction.accept("deny with reason") is None
    response = interaction.accept("approve")
    assert isinstance(response, ThreadDeferredResponse)
    assert response.responses == (ApprovalDecision(request_id="shell-call", approved=False, denial_message="approve"),)


def _external_interaction():
    from a13n_harness_ui.surfaces import ExternalRequestView

    return DecisionInteraction(
        DecisionBatchView(
            continuation_id="c" * 64,
            requests=(ExternalRequestView(request_id="external-call", tool_name="external_tool", arguments={}),),
        )
    )


def test_external_action_opens_result_editor_without_inventing_execution():
    interaction = _external_interaction()
    assert [choice.label for choice in interaction.selection().choices] == [
        "Provide result",
        "Deny",
        "Deny with reason",
    ]
    with pytest.raises(ValueError):
        interaction.accept("approve")
    assert interaction.accept("1") is None
    assert interaction.editor == "result" and not interaction.responses
    with pytest.raises(ValueError):
        interaction.accept("not JSON")
    assert interaction.editor == "result" and not interaction.responses
    response = interaction.accept("1")  # A numeric result is data only after opening the editor.
    assert isinstance(response, ThreadDeferredResponse)
    assert response.responses == (ExternalToolResult(request_id="external-call", result=1),)


@pytest.mark.parametrize("external", [False, True])
def test_timeout_while_editing_denies_without_resetting_clock(external, monkeypatch):
    interaction = _external_interaction() if external else _shell_approval()
    now = 10.0
    interaction.timing.deadline = now + interaction.timeout_seconds
    monkeypatch.setattr("a13n_harness_ui.interactive.decisions.time.monotonic", lambda: now)
    assert interaction.accept("1" if external else "3") is None
    assert interaction.timing.deadline == now + interaction.timeout_seconds
    now += interaction.timeout_seconds
    response = interaction.accept('{"ok": true}' if external else "too late")
    assert isinstance(response, ThreadDeferredResponse)
    item = response.responses[0]
    assert item.denied if external else not item.approved
    assert "timed out" in item.denial_message


@pytest.mark.parametrize("answer", ["approve", "edit arguments"])
def test_omitted_approval_cannot_be_authorized_by_text_alias(answer) -> None:
    interaction = _shell_approval(arguments=None, arguments_omitted=True)
    with pytest.raises(ValueError):
        interaction.accept(answer)
    assert interaction.responses == []
    selection = interaction.selection()
    assert selection is not None
    assert [choice.value for choice in selection.choices] == ["deny", "deny with reason"]
    response = interaction.accept("1")
    assert isinstance(response, ThreadDeferredResponse)
    assert isinstance(response.responses[0], ApprovalDecision)
    assert response.responses[0].approved is False


def test_terminal_argument_override_validates_json_and_keeps_timeout() -> None:
    interaction = _shell_approval(metadata=None, override_allowed=True)
    started = interaction.timing.deadline
    assert interaction.accept("4") is None
    assert interaction.editor == "arguments"
    for value in ("", "[]", "null", "broken"):
        with pytest.raises(ValueError):
            interaction.accept(value)
    assert interaction.responses == []
    assert interaction.back()
    assert interaction.timing.deadline == started
    interaction.accept("edit arguments")
    response = interaction.accept('{"command":"echo reviewed"}')
    assert isinstance(response, ThreadDeferredResponse)
    assert isinstance(response.responses[0], ApprovalDecision)
    assert response.responses[0].approved
    assert response.responses[0].override_arguments == {"command": "echo reviewed"}


def test_terminal_bound_approval_cannot_enter_override_editor() -> None:
    interaction = _shell_approval(override_allowed=False)
    assert "Approve with edited arguments" not in interaction.prompt()
    with pytest.raises(ValueError, match="does not allow"):
        interaction.accept("edit arguments")
    assert interaction.editor is None and not interaction.responses


@pytest.mark.parametrize("as_json", [False, True])
def test_external_preview_hides_environment_values_without_mutating_request(as_json) -> None:
    import json

    from a13n_harness_ui.surfaces import ExternalRequestView

    arguments = {"environment": {"TOKEN": "hidden-external-value"}}
    original = json.dumps(arguments) if as_json else arguments
    request = ExternalRequestView(request_id="external", tool_name="lookup", arguments=original)
    interaction = DecisionInteraction(DecisionBatchView(continuation_id="b" * 64, requests=(request,)))
    assert "hidden-external-value" not in interaction.prompt()
    assert "TOKEN" in interaction.prompt()
    assert request.arguments == original


def test_goal_command_preserves_multiline_objective_and_rejects_busy():
    from a13n_harness_ui.interactive.commands import CommandRegistry

    registry = CommandRegistry()
    invocation = registry.parse('/goal Check "all" requirements\nthen verify C:\\work')
    assert invocation.arguments == ('Check "all" requirements\nthen verify C:\\work',)
    assert "/goal [task description]" in registry.help("goal")
    assert any(name == "/goal" for name, _ in registry.completions("/go"))
    assert registry.parse("/goal   ").arguments == ()
    assert registry.parse("/goal", busy=True).arguments == ()
    assert registry.parse("/goal-edit --save-only", busy=True).arguments == ("--save-only",)
    with pytest.raises(ValueError, match="--save-only"):
        registry.parse("/goal-edit --notify")
    assert registry.parse("/goal-cancel").arguments == ()
    with pytest.raises(ValueError, match="Usage"):
        registry.parse("/goal-edit edit")
    with pytest.raises(ValueError, match="unavailable while working"):
        registry.parse("/goal new task", busy=True)


@pytest.mark.anyio
@pytest.mark.parametrize("save_only", [False, True])
async def test_goal_shell_inspects_live_then_edits_and_cancels_waiting(monkeypatch, save_only):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock

    from a13n_harness_ui.goal import GoalView

    saved = GoalView(goal_id="goal_one", objective="Original objective", revision=1, status="waiting")
    live = saved.model_copy(
        update={"objective": "Current objective", "revision": 2, "delivered_revision": 1, "status": "working"}
    )
    detail = SimpleNamespace(thread=SimpleNamespace(goal=saved), continuation_id="a" * 64)
    revised = saved.model_copy(update={"objective": "Revised objective", "revision": 2})
    app = SimpleNamespace(
        get_thread=AsyncMock(return_value=detail),
        active_root_operation=AsyncMock(return_value=SimpleNamespace(goal=live)),
        edit_thread_goal=AsyncMock(return_value=SimpleNamespace(thread=SimpleNamespace(goal=revised))),
        cancel_thread_goal=AsyncMock(),
    )
    editor = AsyncMock(return_value=revised.objective)
    monkeypatch.setattr("a13n_harness_ui.interactive.shell.edit_prompt", editor)
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        shell = CliShell(CliRequest())
        shell.backend = SimpleNamespace(thread_id="thread-one", app=app, refresh_goal=AsyncMock())
        emit = Mock()
        monkeypatch.setattr(shell, "emit", emit)
        await shell.command(shell.registry.parse("/goal", busy=True))
        assert emit.call_args.args[0] == f"Goal working · rev 2 · Agent received rev 1\n{live.objective}"
        with pytest.raises(ValueError, match="Use --save-only only for a waiting Goal"):
            await shell.command(shell.registry.parse("/goal-edit --save-only"))
        editor.assert_not_awaited()
        app.active_root_operation.return_value = None
        await shell.command(shell.registry.parse("/goal-edit --save-only" if save_only else "/goal-edit"))
        assert editor.await_args.args[0] == saved.objective
        app.edit_thread_goal.assert_awaited_once_with(
            thread_id="thread-one",
            objective=revised.objective,
            expected_revision=1,
            expected_goal_id="goal_one",
            expected_continuation_id=detail.continuation_id,
            notify=not save_only,
        )
        assert emit.call_args.args[0] == "Goal objective saved (rev 2)."
        await shell.command(shell.registry.parse("/goal-cancel"))
        app.cancel_thread_goal.assert_awaited_once_with(
            thread_id="thread-one", expected_continuation_id=detail.continuation_id
        )
        assert emit.call_args.args[0] == "Goal ended."


@pytest.mark.anyio
async def test_suspended_goal_edit_keeps_question_and_recovers_rejected_objective(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock

    from a13n_harness_ui.errors import StoreConflictError
    from a13n_harness_ui.goal import GoalView

    goal = GoalView(goal_id="goal_one", objective="Original", status="suspended")
    detail = SimpleNamespace(thread=SimpleNamespace(goal=goal), continuation_id="a" * 64)
    failure = StoreConflictError("The Goal changed.", code="goal_edit_conflict")
    app = SimpleNamespace(
        get_thread=AsyncMock(return_value=detail),
        active_root_operation=AsyncMock(return_value=None),
        edit_thread_goal=AsyncMock(side_effect=failure),
    )
    objective = "# Revised objective\n\nPreserve the authored text."
    monkeypatch.setattr("a13n_harness_ui.interactive.shell.edit_prompt", AsyncMock(return_value=objective))
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        shell = CliShell(CliRequest())
        shell.ready = True
        shell.backend = SimpleNamespace(thread_id="thread-one", receipt_id=None, app=app)
        shell.composer.text = "Unsent prompt"
        shell._save_draft()
        question = shell.interaction = DecisionInteraction(_batch(), timeout_seconds=60)
        emit = Mock()
        monkeypatch.setattr(shell, "emit", emit)
        inspect = shell._prepare_submission(Document("/goal"))
        assert inspect and inspect.kind == "command"
        await shell._dispatch_submission(inspect)
        assert emit.call_args.args[0] == "Goal suspended · rev 1\nOriginal"
        with pytest.raises(ValueError, match="Finish this interaction"):
            shell._prepare_submission(Document("/goal new objective"))
        edit = shell._prepare_submission(Document("/goal-edit"))
        assert edit and edit.kind == "command"
        await shell._dispatch_submission(edit)
        assert shell.interaction is question and not question.responses
        assert shell._saved_draft is not None and shell._saved_draft.text == "Unsent prompt"
        assert app.edit_thread_goal.await_args.kwargs["expected_continuation_id"] == detail.continuation_id
        assert any("/recover" in call.args[0] for call in emit.call_args_list)
        shell.interaction = None
        shell._restore_draft()
        await shell.command(shell.registry.parse("/recover"))
        assert shell.composer.text == objective
        shell.renderer.transcript.close()


def test_terminal_question_extension_caps_the_step_and_starts_a_fresh_window(monkeypatch):
    from types import SimpleNamespace

    now = 1000.0
    monkeypatch.setattr("a13n_harness_ui.interactive.decisions.time", SimpleNamespace(monotonic=lambda: now))
    interaction = DecisionInteraction(_batch(), timeout_seconds=30)
    assert interaction.remaining == 30
    for _ in range(24):
        now += 25
        interaction.extend()
    assert interaction.timing.deadline == 1630
    assert not interaction.can_extend
    now += 25
    interaction.extend()
    assert interaction.remaining == 5
    assert interaction.accept("One") is None
    assert interaction.question_index == 1 and interaction.remaining == 30 and interaction.can_extend
    now += 30
    interaction.extend()
    assert interaction.expired
