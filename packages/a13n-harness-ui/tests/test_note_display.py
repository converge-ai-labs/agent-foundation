"""Automatic note snapshots stay compact without hiding explicitly requested notes."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from a13n_harness_ui.cli import CliRequest
from a13n_harness_ui.interactive.panels import tool_result
from a13n_harness_ui.interactive.rendering import Status, StreamRenderer
from a13n_harness_ui.interactive.shell import CliShell
from a13n_harness_ui.surfaces import NotePage, NoteView
from prompt_toolkit.application import create_app_session
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput


def _visible(renderer: StreamRenderer, *, detailed: bool = False, width: int = 120) -> str:
    renderer.transcript.detailed = detailed
    renderer.transcript.dirty = True
    renderer.transcript.render(width)
    return "\n".join("".join(part[1] for part in row) for row in renderer.transcript.rows)


def test_explicit_notes_show_values_even_in_concise_mode_and_report_omissions() -> None:
    renderer = StreamRenderer(Status())
    page = NotePage(notes=(NoteView(key="key", value="Literal saved value"),), total=3, omitted=2)
    renderer.restore_notes(page)
    assert "2 omitted" in _visible(renderer)
    renderer.restore_notes(page, force=True)
    visible = _visible(renderer)
    assert "Literal saved value" in visible
    assert "2 notes omitted" in visible
    assert "Saved values are unchanged" in visible
    renderer.transcript.close()


def test_note_result_does_not_invent_success_from_unknown_or_failed_payloads() -> None:
    assert tool_result("note_write", '{"action":"created"}').startswith("returned\n")
    assert tool_result("note_write", '{"ok":false,"action":"created"}').startswith("failed\n")
    assert tool_result("note_write", '{"ok":true,"action":{}}').startswith("completed\n")


@pytest.mark.anyio
async def test_note_snapshot_is_discarded_after_switching_threads() -> None:
    started, release = asyncio.Event(), asyncio.Event()

    async def query(**kwargs):
        started.set()
        await release.wait()
        return NotePage(total=7, omitted=7)

    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        shell = CliShell(CliRequest())
        notes = AsyncMock(side_effect=query)
        shell.backend = SimpleNamespace(thread_id="thread-one", app=SimpleNamespace(thread_notes=notes))
        pending = asyncio.create_task(shell._load_notes())
        try:
            await asyncio.wait_for(started.wait(), 3)
            shell.backend.thread_id = "thread-two"
            release.set()
            await pending
            assert shell.renderer.note_count is None
        finally:
            release.set()
            await asyncio.gather(pending, return_exceptions=True)
            shell.renderer.transcript.close()
