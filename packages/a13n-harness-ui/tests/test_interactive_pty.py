"""Exercise the real prompt-toolkit UI without starting a cold interpreter or PTY."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from contextlib import asynccontextmanager, contextmanager, suppress
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest
from a13n_harness_ui import acp_sessions, updater
from a13n_harness_ui.cli import CliRequest
from a13n_harness_ui.interactive import external_editor, updates
from a13n_harness_ui.interactive.backend import SessionBackend
from a13n_harness_ui.interactive.shell import CliShell
from a13n_harness_ui.interactive.startup import run_terminal
from a13n_harness_ui.live import HarnessUiSummaryHub
from prompt_toolkit.application import create_app_session
from prompt_toolkit.data_structures import Size
from prompt_toolkit.input import PipeInput, create_pipe_input
from prompt_toolkit.output import DummyOutput

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("migrated_databases")]


class RecordedOutput(DummyOutput):
    def __init__(self) -> None:
        self.changes = asyncio.Event()
        self.fragments: list[str] = []
        self.cursor = 0
        self.alternate_entries = 0
        self.alternate_exits = 0

    @property
    def text(self) -> str:
        return "".join(self.fragments)

    def write(self, data: str) -> None:
        self.fragments.append(data)
        self.changes.set()

    def get_size(self) -> Size:
        return Size(rows=24, columns=100)

    def enter_alternate_screen(self) -> None:
        self.alternate_entries += 1

    def quit_alternate_screen(self) -> None:
        self.alternate_exits += 1

    async def until(self, marker: str) -> None:
        try:
            async with asyncio.timeout(15):
                while (end := self.text.find(marker, self.cursor)) < 0:
                    self.changes.clear()
                    await self.changes.wait()
                self.cursor = end + len(marker)
        except TimeoutError as exc:
            raise AssertionError(f"Terminal did not render {marker!r}: {self.text[-2500:]!r}") from exc


@contextmanager
def terminal() -> Iterator[tuple[PipeInput, RecordedOutput]]:
    output = RecordedOutput()
    with create_pipe_input() as input_pipe, create_app_session(input=input_pipe, output=output):
        yield input_pipe, output


@asynccontextmanager
async def running(coroutine):
    task = asyncio.create_task(coroutine)
    try:
        yield task
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await asyncio.wait_for(task, 15)


def _request(tmp_path: Path, **kwargs) -> CliRequest:
    directory = tmp_path / "config"
    directory.mkdir()
    configuration = directory / "a13n-harness-ui.yaml"
    configuration.write_text('schema_version: "1"\nprocess:\n  pricing_auto_update: false\n', encoding="utf-8")
    return CliRequest(config_path=configuration, data_root=tmp_path / "data", **kwargs)


async def test_setup_redraws_one_alternate_screen_and_only_launch_enters_chat(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(acp_sessions, "acp_presets", lambda **_: ())
    request = _request(tmp_path, no_update_check=True)
    with terminal() as (keys, output):
        async with running(run_terminal(request, directory=tmp_path)) as task:
            await output.until("Choose how to start")
            assert output.alternate_entries == 1
            for entry, next_prompt in (
                ("api\r", "OpenAI · Responses"),
                ("\r", "Base URL"),
                ("\r", "Choose API authentication"),
                ("\r", "API key (hidden)"),
                ("fixture-hidden-api-key\r", "Model ID"),
                ("gpt-5.6-sol\r", "High thinking"),
                ("\r", "Working context budget"),
                ("\r", "Choose native Agent tools"),
                ("\r", "Shell review model (optional"),
                ("\r", "Execution permissions"),
                ("\r", "Enter sends a message"),
            ):
                keys.send_text(entry)
                await output.until(next_prompt)
            assert output.alternate_entries == 1 and output.alternate_exits == 0
            keys.send_text("/quit\r")
            assert await asyncio.wait_for(task, 15) is None
        assert output.alternate_entries == output.alternate_exits == 1
    configuration = tmp_path / "config"
    assert (configuration / "models").exists()
    assert "fixture-hidden-api-key" not in output.text
    assert all(b"fixture-hidden-api-key" not in path.read_bytes() for path in configuration.rglob("*.yaml"))


async def test_setup_never_waits_for_or_displays_background_updates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    started, cancelled = asyncio.Event(), asyncio.Event()

    async def check(root):
        started.set()
        try:
            await asyncio.Future()
        finally:
            cancelled.set()

    def install(*args, **kwargs):
        raise AssertionError("Setup must not start an installer")

    monkeypatch.setattr(updates, "check_update", check)
    monkeypatch.setattr(updater, "run_update", install)
    with terminal() as (keys, output):
        async with running(run_terminal(_request(tmp_path, command="setup"), directory=tmp_path)) as task:
            async with asyncio.timeout(15):
                await started.wait()
            await output.until("Choose how to start")
            assert output.alternate_entries == 1 and output.alternate_exits == 0
            keys.send_text("\x03")
            assert await asyncio.wait_for(task, 15) is None
        assert cancelled.is_set()
        assert "Setup cancelled" in output.text
        assert "Update available" not in output.text
        assert "Install this update?" not in output.text


async def test_chat_paste_enter_steering_mode_switch_and_cancel_use_one_terminal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pasted = "long pasted text\n" * 100
    submitted: list[str] = []
    guides: list[tuple[str, str]] = []
    steered, cancelled, stop = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def check(root):
        await steered.wait()
        return updates.AvailableUpdate("1.0", "2.0")

    monkeypatch.setattr(updates, "check_update", check)
    monkeypatch.setattr(updates, "update_command", lambda: updater.UpdateCommand("fixture-uv", tmp_path))

    async def current_configuration():
        return None

    class Backend:
        app = SimpleNamespace(
            summary_events=HarnessUiSummaryHub(epoch="pty-test").subscribe,
            current_configuration=current_configuration,
        )
        thread_id = None
        resumed_transcript = None
        receipt_id = None

        def thinking_choices(self):
            return ()

        async def skill_catalog(self):
            return None

        def __init__(self, status):
            self.status = status

        async def initialize(self):
            self.status.model = "fixture-model"
            return True

        async def execute(self, renderer, *, prompt, admitted=None, **kwargs):
            submitted.append(prompt.text)
            if admitted is not None:
                admitted()
            self.receipt_id = "receipt-fixture"
            renderer.ingest("TEXT_MESSAGE_CONTENT", {"delta": "fixture-stream\n"})
            await steered.wait()
            renderer.ingest("TOOL_CALL_START", {"tool_call_id": "edit", "tool_call_name": "view"})
            renderer.ingest("TOOL_CALL_ARGS", {"tool_call_id": "edit", "delta": '{"file_path":"fixture.py"}'})
            renderer.ingest("TOOL_CALL_END", {"tool_call_id": "edit"})
            await stop.wait()
            cancelled.set()
            return "fixture-cancelled"

        async def steer(self, text, *, receipt_id, skill_references=()):
            guides.append((text.text, receipt_id))
            steered.set()
            return "Guidance sent"

        async def interaction(self):
            return None

        async def cancel(self):
            stop.set()

    @asynccontextmanager
    async def factory(request, directory, status, emit):
        yield cast(SessionBackend, Backend(status))

    with terminal() as (keys, output):
        coroutine = run_terminal(CliRequest(), directory=tmp_path, runtime_loader=lambda: factory)
        async with running(coroutine) as task:
            await output.until("Enter sends a message")
            assert output.alternate_entries == 1 and output.alternate_exits == 0
            keys.send_text("draft\nsecond\x1b\rthird")
            await output.until("third")
            assert not submitted
            keys.send_text("\x1b[200~" + pasted + "\x1b[201~")
            await output.until("[Pasted text #1: 1700 chars]")
            assert not submitted
            assert "Update available" not in output.text
            keys.send_text("\r")
            await output.until("fixture-stream")
            assert submitted == ["draft\nsecond\nthird" + pasted]
            keys.send_text("/mode detailed\r")
            await output.until("Display · detailed")
            keys.send_text("change direction\r")
            await output.until("a13n-harness-ui update")
            assert "fixture.py" in output.text
            assert "Update available" in output.text
            assert "Install this update?" not in output.text
            assert guides == [("change direction", "receipt-fixture")]
            keys.send_text("\x03")
            await output.until("Enter to send")
            assert cancelled.is_set()
            keys.send_text("/quit\r")
            assert await asyncio.wait_for(task, 15) is None
        assert output.alternate_entries == output.alternate_exits == 1


async def test_external_editor_suspends_ui_and_returns_without_submitting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entered, release = asyncio.Event(), asyncio.Event()

    async def edit(command, path):
        assert path.read_text(encoding="utf-8") == "draft: "
        entered.set()
        await release.wait()
        path.write_text("draft: edited", encoding="utf-8")

    monkeypatch.setenv("VISUAL", "fixture-editor")
    monkeypatch.setattr(external_editor, "_run_editor", edit)
    with terminal() as (keys, output):
        shell = CliShell(CliRequest())
        shell.ready = True
        shell.composer.text = "draft: "
        shell.composer.buffer.cursor_position = len(shell.composer.text)
        typed = asyncio.Event()

        def changed(buffer):
            if buffer.text == "draft: edited!":
                typed.set()

        shell.composer.buffer.on_text_changed += changed
        try:
            async with running(shell.app.run_async(set_exception_handler=False, handle_sigint=False)) as task:
                await output.until("draft:")
                keys.send_text("\x07")
                async with asyncio.timeout(15):
                    await entered.wait()
                    assert output.alternate_entries == output.alternate_exits == 1
                    assert shell.composer.text == "draft: "
                    release.set()
                    assert shell._editor_task is not None
                    await shell._editor_task
                    assert shell.composer.text == "draft: edited"
                    keys.send_text("!")
                    await typed.wait()
                assert shell.job is None
                shell.app.exit()
                await asyncio.wait_for(task, 15)
        finally:
            shell.renderer.transcript.close()
