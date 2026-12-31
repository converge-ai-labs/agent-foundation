"""Presentation invariants independent of terminal dimensions or provider access."""

from __future__ import annotations

import asyncio
import threading
from contextlib import closing
from io import BytesIO
from pathlib import Path

import pytest
from a13n_harness_ui.cli import CliRequest
from a13n_harness_ui.interactive.attachments import MAX_IMAGE_BYTES, add_images, image_bytes, read_image
from a13n_harness_ui.interactive.rendering import Status, StreamRenderer
from a13n_harness_ui.interactive.shell import CliShell
from a13n_harness_ui.interactive.transcript import Transcript, TranscriptControl
from PIL import Image
from prompt_toolkit.application import create_app_session
from prompt_toolkit.document import Document
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from prompt_toolkit.selection import SelectionState

from .terminal_test_support import start_terminal, stop_terminal


def _png() -> bytes:
    stream = BytesIO()
    Image.new("RGB", (3, 2), "white").save(stream, format="PNG")
    return stream.getvalue()


def test_huge_delta_and_cache_budgets_are_visible_and_bounded() -> None:
    with closing(Transcript(max_bytes=8192, max_blocks=8, block_bytes=4096, max_rows=40)) as transcript:
        transcript.append("a" * 100_000, markdown=True)
        assert "Display truncated" in next(iter(transcript.blocks.values())).source
        for index in range(30):
            transcript.append(f"block {index}\n" + "words " * 100)
            transcript.render(15)
        assert transcript.source_bytes <= 8192
        assert len(transcript.blocks) <= 8
        # Render rows are paged, not cut off: retained source remains scrollable.
        assert len(transcript.rows) > 41
        assert all(not block.rows.pages for block in transcript.blocks.values())
        assert transcript.evicted


def test_interleaved_runs_keep_distinct_markdown_blocks_and_scroll_anchor() -> None:
    renderer = StreamRenderer(Status(mode="detailed"))
    with closing(renderer.transcript) as transcript:
        for run, text in (("root", "root-1"), ("child", "child-1"), ("root", "root-2")):
            renderer.ingest(
                "TEXT_MESSAGE_CONTENT", {"messageId": "same", "delta": text}, run_id=run, child=run == "child"
            )
        sources = [block.source for block in transcript.blocks.values()]
        assert sources == ["root-1root-2", "**Subagent · child**\n\nchild-1"]
        control = TranscriptControl(transcript)
        control.create_content(80, 4)
        control.scroll(-3)
        anchor = control.position
        renderer.append("new output")
        control.create_content(40, 4)
        assert not control.follow and control.position == anchor
        control.latest()
        control.create_content(40, 4)
        assert control.cursor_row == len(transcript.rows) - 1


def test_image_validation_does_not_infer_media_type_from_filename(tmp_path: Path) -> None:
    path = tmp_path / "renamed.jpg"
    path.write_bytes(_png())
    image = read_image(path)
    assert image.media_type == "image/png"
    with pytest.raises(ValueError, match="10 MiB"):
        image_bytes("big.png", b"x" * (MAX_IMAGE_BYTES + 1))
    with pytest.raises(ValueError, match="valid"):
        image_bytes("fake.png", b"not an image")
    with pytest.raises(ValueError, match="eight"):
        add_images((image,) * 8, (image,))


@pytest.mark.anyio
async def test_late_clipboard_result_never_enters_replacement_draft(monkeypatch: pytest.MonkeyPatch) -> None:
    import a13n_harness_ui.interactive.shell as module

    entered, release = threading.Event(), threading.Event()
    image = image_bytes("clipboard.png", _png())

    def clipboard():
        entered.set()
        release.wait(5)
        return (image,)

    monkeypatch.setattr(module, "clipboard_images", clipboard)
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        shell = CliShell(CliRequest())
        task = asyncio.create_task(shell.acquire_images())
        await asyncio.to_thread(entered.wait, 3)
        shell._draft_generation += 1
        shell.composer.buffer.document = Document("new draft")
        release.set()
        await task
        assert shell.images == ()
        assert shell.composer.text == "new draft"
        assert any("discarded" in block.source for block in shell.renderer.transcript.blocks.values())


@pytest.mark.anyio
async def test_failed_admission_preserves_images_and_next_draft_is_not_overwritten() -> None:
    started, fail = asyncio.Event(), asyncio.Event()

    class Backend:
        thread_id = None
        receipt_id = None
        resumed_transcript = None

        def thinking_choices(self):
            return ()

        async def skill_catalog(self):
            return None

        async def execute(self, *args, **kwargs):
            started.set()
            await fail.wait()
            raise ValueError("fixture admission failure")

        async def cancel(self):
            return None

        async def interaction(self):
            return None

    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        shell = CliShell(CliRequest())
        shell.backend = Backend()
        shell.ready = True
        image = image_bytes("one.png", _png())
        shell.insert_attachments((image,))
        shell.composer.buffer.insert_text("inspect", fire_event=False)
        original_draft = shell.composer.buffer.document
        shell._submitted_draft = original_draft
        shell.composer.buffer.reset()
        shell.send_prompt(original_draft.text)
        await started.wait()
        shell.composer.buffer.document = Document("next draft")
        fail.set()
        await shell.job
        assert shell.composer.text == "next draft"
        assert shell._recoverable == original_draft
        await shell.command(shell.registry.parse("/recover"))
        assert shell.composer.buffer.document == original_draft
        assert shell.images == (image,)


@pytest.mark.anyio
async def test_menu_escape_and_multiline_paste_preserve_draft_and_images(terminal_app) -> None:
    initialized = asyncio.Event()

    class Backend:
        app = terminal_app
        thread_id = None
        receipt_id = None
        resumed_transcript = None

        def thinking_choices(self):
            return ()

        async def skill_catalog(self):
            return None

        async def initialize(self):
            initialized.set()
            return True

        async def cancel(self):
            return None

        async def interaction(self):
            return None

        async def choices(self, kind):
            from a13n_harness_ui.interactive.selection import Choice

            return (Choice("model-one", "One"), Choice("model-two", "Two"))

    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        shell = CliShell(CliRequest())
        # A bare Escape otherwise waits 0.5 s for a longer input sequence and 1 s for a key chord.
        shell.app.ttimeoutlen = shell.app.timeoutlen = 0.05
        backend = Backend()
        await backend.initialize()
        task = asyncio.create_task(shell.run(backend))
        try:
            async with asyncio.timeout(3):
                await initialized.wait()
                while not shell.app.is_running:
                    await asyncio.sleep(0.01)
            shell.composer.buffer.document = Document("unsent", 2)
            shell.insert_attachments((image_bytes("draft.png", _png()),))
            draft = shell.composer.buffer.document
            await shell.command(shell.registry.parse("/model"))
            assert shell.images == ()
            pipe.send_text("\x1b")
            async with asyncio.timeout(3):
                while shell.menu_handler is not None:
                    await asyncio.sleep(0.01)
            assert shell.composer.buffer.document == draft
            assert len(shell.images) == 1
            pipe.send_text("\x03\x1b[200~a\nb\x1b[201~")
            async with asyncio.timeout(3):
                while shell.composer.text != "a\nb":
                    await asyncio.sleep(0.01)
            assert shell.composer.text == "a\nb"
            assert not shell.busy
            pipe.send_text("\x03/quit\r")
            await asyncio.wait_for(task, 3)
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)


@pytest.mark.anyio
async def test_failed_send_recovery_fences_next_drafts_pending_clipboard(monkeypatch: pytest.MonkeyPatch) -> None:
    import a13n_harness_ui.interactive.shell as module

    started, fail = asyncio.Event(), asyncio.Event()
    entered, release = threading.Event(), threading.Event()
    original = image_bytes("original.png", _png())
    late = image_bytes("next-draft.png", _png())

    class Backend:
        thread_id = None
        receipt_id = None
        resumed_transcript = None

        def thinking_choices(self):
            return ()

        async def skill_catalog(self):
            return None

        async def execute(self, *args, **kwargs):
            started.set()
            await fail.wait()
            raise ValueError("admission failed")

        async def cancel(self):
            return None

        async def interaction(self):
            return None

    def clipboard():
        entered.set()
        release.wait(5)
        return (late,)

    monkeypatch.setattr(module, "clipboard_images", clipboard)
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        shell = CliShell(CliRequest())
        shell.backend = Backend()
        shell.composer.buffer.document = Document("original prompt", 15)
        shell.insert_attachments((original,))
        original_draft = shell.composer.buffer.document
        shell._submitted_draft = original_draft
        shell.composer.buffer.reset()
        shell.send_prompt(original_draft.text)
        await started.wait()
        paste = asyncio.create_task(shell.acquire_images())
        await asyncio.to_thread(entered.wait, 3)
        fail.set()
        await shell.job
        # A pending paste is a real new draft. Failed input must not overwrite it.
        assert shell._recoverable == original_draft
        await shell.command(shell.registry.parse("/recover"))
        release.set()
        await paste
        assert shell.composer.buffer.document == original_draft
        assert shell.images == (original,)


@pytest.mark.anyio
async def test_first_page_key_scrolls_visible_viewport_and_freezes_new_output(request: pytest.FixtureRequest) -> None:
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        shell = CliShell(CliRequest())
        request.addfinalizer(shell.renderer.transcript.close)
        for index in range(80):
            shell.emit(f"line {index}")
        task = await start_terminal(shell.app)
        try:
            async with asyncio.timeout(3):
                while shell.output_window.render_info is None:
                    await asyncio.sleep(0.01)
            initial = shell.output_window.vertical_scroll
            pipe.send_text("\x1b[5~")
            async with asyncio.timeout(3):
                while shell.output_window.vertical_scroll == initial:
                    await asyncio.sleep(0.01)
            assert shell.output_window.vertical_scroll < initial
            frozen = shell.output_window.vertical_scroll
            rendered = asyncio.Event()

            def after_render(_app):
                rendered.set()

            shell.app.after_render += after_render
            try:
                shell.emit("new output")
                await asyncio.wait_for(rendered.wait(), 3)
            finally:
                shell.app.after_render -= after_render
            assert shell.output_window.vertical_scroll == frozen
            pipe.send_text("\x1b[1;5F")
            async with asyncio.timeout(3):
                while not shell.view.follow or shell.output_window.vertical_scroll == frozen:
                    await asyncio.sleep(0.01)
            assert shell.app.is_running and not shell.app.is_done
        finally:
            await stop_terminal(shell.app, task)


@pytest.mark.anyio
@pytest.mark.parametrize("key", ["\x03", "\x1b"])
async def test_cancel_key_stops_pending_menu_query_without_consuming_next_draft(key: str, terminal_app) -> None:
    initialized, entered = asyncio.Event(), asyncio.Event()

    class Backend:
        app = terminal_app
        thread_id = None
        receipt_id = None
        resumed_transcript = None

        def thinking_choices(self):
            return ()

        async def skill_catalog(self):
            return None

        async def initialize(self):
            initialized.set()
            return True

        async def choices(self, kind):
            entered.set()
            await asyncio.Event().wait()

        async def cancel(self):
            return None

        async def interaction(self):
            return None

    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        shell = CliShell(CliRequest())
        shell.app.ttimeoutlen = shell.app.timeoutlen = 0.05  # Bare Escape, as above.
        backend = Backend()
        await backend.initialize()
        task = asyncio.create_task(shell.run(backend))
        try:
            async with asyncio.timeout(3):
                await initialized.wait()
                while not shell.app.is_running:
                    await asyncio.sleep(0.01)
            pipe.send_text("/model\r")
            await asyncio.wait_for(entered.wait(), 3)
            shell.composer.buffer.document = Document("next draft", 3)
            pipe.send_text(key)
            async with asyncio.timeout(3):
                while not shell._input_task.done():
                    await asyncio.sleep(0.01)
            assert shell.menu_handler is None
            assert shell.composer.buffer.document == Document("next draft", 3)
            pipe.send_text("\x03/quit\r")
            await asyncio.wait_for(task, 3)
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)


@pytest.mark.anyio
@pytest.mark.parametrize("change", ["edit", "remove", "undo"])
async def test_empty_clipboard_cleans_only_its_anchor_after_async_edits(
    monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    import a13n_harness_ui.interactive.shell as module

    entered, release = threading.Event(), threading.Event()

    def clipboard():
        entered.set()
        release.wait(5)
        return ()

    monkeypatch.setattr(module, "clipboard_images", clipboard)
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        shell = CliShell(CliRequest())
        buffer = shell.composer.buffer
        buffer.document = Document("before selected after", 15, SelectionState(7))
        original = buffer.document
        messages = []
        monkeypatch.setattr(shell, "emit", messages.append)
        shell.start_clipboard()
        token = shell.inline.tokens(buffer.text)[0]
        try:
            assert await asyncio.to_thread(entered.wait, 3)
            if change == "edit":
                buffer.save_to_undo_stack()
                buffer.insert_text(" typed later", fire_event=False)
                buffer.document = Document(buffer.text, len(buffer.text), SelectionState(8))
            elif change == "replace":
                shell._draft_generation += 1
                buffer.reset(document=Document("new draft", 4, SelectionState(1)))
            elif change == "save":
                shell._save_draft()
                buffer.document = Document("menu answer", 4, SelectionState(1))
            elif change == "remove":
                buffer.save_to_undo_stack()
                buffer.start_selection()
                buffer.cursor_left()
                shell.clipboard.set_data(buffer.cut_selection())
                assert token in shell.clipboard.texts[0]
            else:
                buffer.undo()
            current = buffer.document
            release.set()
            assert shell._clipboard_task is not None
            await shell._clipboard_task
            assert token not in shell.inline.values
            assert token not in buffer.text
            assert messages == []
            assert not shell.renderer.transcript.blocks
            if change == "edit":
                assert buffer.text == "before selected typed later after"
                assert buffer.cursor_position == len(buffer.text)
                assert buffer.selection_state is not None
                assert buffer.selection_state.original_cursor_position == 15
                buffer.undo()
                assert buffer.text == original.text
                buffer.redo()
                assert buffer.text == "before selected typed later after"
            else:
                assert buffer.document == current
            for stack in (buffer._undo_stack, buffer._redo_stack):
                assert all(token not in text for text, _ in stack)
            if change == "save":
                shell._restore_draft()
                assert buffer.document == original
            if change == "remove":
                assert shell.clipboard.texts == ("selected",)
            if change == "undo":
                buffer.redo()
                assert buffer.text == original.text
        finally:
            release.set()
            if shell._clipboard_task is not None:
                await shell._clipboard_task
            shell.renderer.transcript.close()
