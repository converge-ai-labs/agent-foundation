"""Known slash commands are explicit; unmatched slash prose stays authored input."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from a13n_harness_ui.cli import CliRequest
from a13n_harness_ui.interactive.shell import CliShell
from prompt_toolkit.application import create_app_session
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput


async def _until(predicate) -> None:
    async with asyncio.timeout(3):
        while not predicate():
            await asyncio.sleep(0.01)


def _notices(shell: CliShell) -> str:
    return "\n".join(block.source for block in shell.renderer.transcript.blocks.values())


@pytest.mark.parametrize("text", ["/ps-more details"])
@pytest.mark.anyio
async def test_enter_sends_unmatched_slash_input_unchanged_with_notice(
    text: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    received = []
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        shell = CliShell(CliRequest())
        shell.ready = True
        shell.backend = SimpleNamespace(thread_id=None, receipt_id=None)
        monkeypatch.setattr(shell, "send_prompt", received.append)
        command = AsyncMock()
        monkeypatch.setattr(shell, "command", command)
        terminal = asyncio.create_task(shell.app.run_async())
        try:
            await _until(lambda: shell.app.is_running)
            pipe.send_text(text)
            await _until(lambda: shell.composer.text == text)
            pipe.send_text("\r")
            await _until(lambda: bool(received))
            assert received == [text]
            assert not command.called
            assert "No matching command; treating the original input as plain text." in _notices(shell)
            assert "Command accepted" not in _notices(shell)
            assert shell.composer.text == ""
        finally:
            if shell.app.is_running:
                shell.app.exit()
            await terminal
            shell.renderer.transcript.close()


@pytest.mark.parametrize("text", ["/mode invalid", '/attach "unclosed'])
@pytest.mark.anyio
async def test_known_command_errors_never_fall_back_to_model(text: str, monkeypatch: pytest.MonkeyPatch) -> None:
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        shell = CliShell(CliRequest())
        shell.ready = True
        command = AsyncMock()
        monkeypatch.setattr(shell, "command", command)
        shell.composer.text = text
        shell._submit_composer(shell.composer.buffer)
        assert shell._input_task is None
        assert not command.called
        assert shell.composer.text == text
        assert "plain text" not in _notices(shell)
        assert "Command accepted" not in _notices(shell)
        shell.renderer.transcript.close()


@pytest.mark.anyio
async def test_unmatched_slash_steers_exact_active_run_with_notice() -> None:
    text = "/ps-like output needs clearer colors"
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        shell = CliShell(CliRequest())
        shell.ready = True
        steer = AsyncMock(return_value="Guidance sent")
        shell.backend = SimpleNamespace(thread_id="thread-one", receipt_id="receipt-one", steer=steer)
        shell.job_kind = "run"
        shell.status.state = "working"
        shell.job = asyncio.create_task(asyncio.Event().wait())
        terminal = asyncio.create_task(shell.app.run_async())
        try:
            await _until(lambda: shell.app.is_running)
            shell.composer.text = text
            pipe.send_text("\r")
            await _until(lambda: steer.called)
            await shell._input_task
            from a13n_harness_ui.thread_files import ComposerInput

            steer.assert_awaited_once_with(ComposerInput((text,)), receipt_id="receipt-one", skill_references=())
            assert "plain text" in _notices(shell)
            assert "Guidance sent" in _notices(shell)
        finally:
            if shell.app.is_running:
                shell.app.exit()
            await terminal
            shell.job.cancel()
            await asyncio.gather(shell.job, return_exceptions=True)
            shell.renderer.transcript.close()


@pytest.mark.anyio
async def test_unknown_slash_does_not_bypass_readiness_or_clear_draft() -> None:
    text = "/unknown please keep this draft"
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        shell = CliShell(CliRequest())
        terminal = asyncio.create_task(shell.app.run_async())
        try:
            await _until(lambda: shell.app.is_running)
            shell.composer.text = text
            pipe.send_text("\r")
            await _until(lambda: bool(shell.renderer.transcript.blocks))
            assert shell.composer.text == text
            assert shell._input_task is None
            assert "draft is preserved" in _notices(shell)
            assert "plain text" not in _notices(shell)
        finally:
            if shell.app.is_running:
                shell.app.exit()
            await terminal
            shell.renderer.transcript.close()


@pytest.mark.anyio
@pytest.mark.parametrize("command", ["fast", "pro"])
async def test_model_control_during_active_work_preserves_draft(command) -> None:
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        shell = CliShell(CliRequest())
        shell.ready = True
        fast = AsyncMock()
        shell.backend = SimpleNamespace(thread_id="thread-one", receipt_id=None, **{command: fast})
        shell.job_kind = "run"
        shell.job = asyncio.create_task(asyncio.Event().wait())
        try:
            shell.composer.text = f"/{command} off"
            shell._submit_composer(shell.composer.buffer)
            assert shell._input_task is None
            fast.assert_not_called()
            assert shell.composer.text == f"/{command} off"
            assert "plain text" not in _notices(shell)
        finally:
            shell.job.cancel()
            await asyncio.gather(shell.job, return_exceptions=True)
            shell.renderer.transcript.close()
