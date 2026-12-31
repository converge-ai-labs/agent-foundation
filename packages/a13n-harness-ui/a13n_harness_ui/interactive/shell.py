"""One native full-terminal Application; HarnessUiApp retains all authority."""

from __future__ import annotations

import asyncio
import time
from collections import Counter
from collections.abc import Awaitable, Callable, Coroutine, Generator
from contextlib import aclosing, suppress
from dataclasses import dataclass
from math import ceil
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal
from uuid import uuid4

from anyio import CancelScope
from prompt_toolkit.application import Application, in_terminal
from prompt_toolkit.buffer import Buffer
from prompt_toolkit.clipboard import ClipboardData
from prompt_toolkit.completion import CompleteEvent, Completer, Completion
from prompt_toolkit.document import Document
from prompt_toolkit.filters import Condition
from prompt_toolkit.formatted_text import FormattedText
from prompt_toolkit.key_binding import ConditionalKeyBindings, KeyBindings, KeyPressEvent, merge_key_bindings
from prompt_toolkit.key_binding.key_bindings import DynamicKeyBindings, KeyBindingsBase
from prompt_toolkit.keys import Keys
from prompt_toolkit.layout import Layout
from prompt_toolkit.layout.containers import (
    ConditionalContainer,
    DynamicContainer,
    Float,
    FloatContainer,
    HSplit,
    Window,
)
from prompt_toolkit.layout.controls import FormattedTextControl
from prompt_toolkit.layout.dimension import Dimension
from prompt_toolkit.layout.menus import CompletionsMenu
from prompt_toolkit.layout.processors import Processor
from prompt_toolkit.mouse_events import MouseEvent, MouseEventType
from prompt_toolkit.patch_stdout import patch_stdout
from prompt_toolkit.styles import Style
from prompt_toolkit.utils import get_cwidth
from prompt_toolkit.widgets import TextArea
from pydantic import JsonValue

from a13n_harness_ui.environment_profiles import WINDOWS_EXECUTION_NOTICE, local_sandbox_supported
from a13n_harness_ui.side import SideFrame, apply_side_event
from a13n_harness_ui.surfaces import ApprovalRequestView, ExternalQuestionView, ToolExecutionResponse, ToolExecutionView
from a13n_harness_ui.thread_files import AttachmentUpload

from .attachments import add_images, clipboard_images, read_attachment
from .commands import CommandRegistry, Invocation
from .composer import ComposerWindow, wrapped_height
from .diagnostics import exception_report, pending_task_warning
from .external_editor import edit_prompt, save_editor_draft
from .history import HistoryBrowser
from .inline_attachments import (
    AttachmentBuffer,
    AttachmentClipboard,
    AttachmentInsertion,
    AttachmentProcessor,
    InlineAttachments,
    replace_document_token,
)
from .local_shell import run_local_shell, validate_local_shell_support
from .mcp_inputs import McpInteraction
from .pastes import PendingPastes
from .questions import AsyncQuestionDraft, QuestionAnswer, QuestionCard, question_heading
from .rendering import Status, StreamRenderer, terminal_text
from .resume import ResumeBrowser
from .selection import Choice, Selection, resolve_choice
from .side_view import SideViewport
from .skill_references import SkillProcessor, preview_skill_ranges
from .theme import prompt_toolkit_style_rules, resolve_theme
from .transcript import TranscriptControl

if TYPE_CHECKING:
    from a13n_harness_ui.cli import CliRequest
    from a13n_harness_ui.model_accounts.usage import ResetRequest
    from a13n_harness_ui.surfaces import ThreadDeferredResponse

    from .backend import SessionBackend
    from .decisions import DecisionInteraction


_LOCAL_COMMANDS = frozenset({"help", "mode", "status", "quit", "cancel", "theme", "mouse"})


@dataclass(frozen=True, slots=True, eq=False)
class _InputTarget:
    backend: SessionBackend | None
    thread_id: str | None
    receipt: str | None
    interaction: McpInteraction | DecisionInteraction | None
    request_id: str | None
    step: tuple[int | str | None, ...]
    selection: Selection | None
    menu: Callable[[str | tuple[str, ...]], Awaitable[None]] | None
    card: QuestionCard | None
    busy: bool

    def matches(self, other: _InputTarget) -> bool:
        return (
            self.backend is other.backend
            and self.thread_id == other.thread_id
            and self.receipt == other.receipt
            and self.interaction is other.interaction
            and self.request_id == other.request_id
            and self.step == other.step
            and self.selection is other.selection
            and self.menu is other.menu
            and self.card is other.card
            and self.busy == other.busy
        )


@dataclass(frozen=True, slots=True)
class _Submission:
    kind: Literal["shell", "command", "steer", "mcp", "decision", "menu", "prompt"]
    target: _InputTarget
    draft: Document
    text: str
    invocation: Invocation | None = None
    unmatched_slash: bool = False


class SlashCompleter(Completer):
    def __init__(self, registry: CommandRegistry) -> None:
        self.registry = registry

    def get_completions(self, document: Document, complete_event: CompleteEvent) -> Generator[Completion]:
        text = document.text_before_cursor
        prefix = text.split()[-1] if text and not text[-1].isspace() else ""
        for value, help_text in self.registry.completions(text):
            yield Completion(
                value + " " if value.startswith("$") else value,
                start_position=-len(prefix),
                display=value,
                display_meta=help_text,
            )


class CliShell:
    def __init__(
        self,
        request: CliRequest,
        *,
        directory: Path | None = None,
        status: Status | None = None,
    ) -> None:
        self.request = request
        self.directory = directory or Path.cwd()
        self.registry = CommandRegistry()
        self.status = status or Status(mode=request.display or "concise", mode_explicit=request.display is not None)
        self.status.directory = self.directory.absolute()
        self.renderer = StreamRenderer(self.status)
        self.side_view = SideViewport(self.status, self._side_footer, self._side_bindings())
        self._side_watch: asyncio.Task[None] | None = None
        self._side_parent_watch: asyncio.Task[None] | None = None
        self._side_parent_continuation: str | None = None
        self._side_parent_running = False
        self._side_action: asyncio.Task[None] | None = None
        self._side_thread: str | None = None
        self._side_focus: Window | None = None
        self.backend: SessionBackend | None = None
        self._activity_thread: str | None = None
        self._notes_thread: str | None = None
        self._subagent_total: int | None = 0
        self.pending_codex_reset: ResetRequest | None = None
        self.pending_codex_account: str = "acct-codex-default"
        self.history_browser: HistoryBrowser | None = None
        self.resume_browser: ResumeBrowser | None = None
        self.ready = False
        self.closing = False
        self.job: asyncio.Task[None] | None = None
        self.job_kind: str | None = None
        self._input_task: asyncio.Task[None] | None = None
        self.interaction: DecisionInteraction | None = None
        self.mcp_input: McpInteraction | None = None
        self.selection: Selection | None = None
        self.async_questions: tuple[ToolExecutionView, ...] = ()
        self._seen_async_questions: set[str] = set()
        self._async_question_drafts: dict[str, AsyncQuestionDraft] = {}
        self._async_question_thread: str | None = None
        self._async_question_refresh = asyncio.Lock()
        self._async_question_settlement: asyncio.Task[None] | None = None
        self._async_question_picker = False
        self._question_draft_attachments: set[str] = set()
        self.question_card: QuestionCard | None = None
        self.selector_focused = True
        self.menu_title = ""
        self.menu_handler: Callable[[str | tuple[str, ...]], Awaitable[None]] | None = None
        self._saved_draft: Document | None = None
        self.pastes = PendingPastes()
        self.mouse = True
        self.inline = InlineAttachments()
        self.clipboard = AttachmentClipboard()
        self._draft_generation = 0
        self._editor_task: asyncio.Task[None] | None = None
        self._recoverable: Document | None = None
        self._submitted_draft: Document | None = None
        self._sending_draft: Document | None = None
        self._clipboard_task: asyncio.Task[None] | None = None
        self._pending_attachments: dict[str, AttachmentInsertion] = {}
        self._last_interrupt = float("-inf")
        self.view = TranscriptControl(self.renderer.transcript)
        self.composer = TextArea(
            multiline=True,
            completer=SlashCompleter(self.registry),
            complete_while_typing=True,
        )
        self.composer.buffer = AttachmentBuffer(self.inline, SlashCompleter(self.registry))
        self.composer.control.buffer = self.composer.buffer
        processors: list[Processor] = [SkillProcessor(self.registry, self.inline), AttachmentProcessor(self.inline)]
        self.composer.control.input_processors = processors
        self.composer.window = ComposerWindow(
            self.composer.control,
            style="class:text-area class:input-area",
            get_line_prefix=lambda line, wrap: FormattedText(
                [("class:input-area.prompt", " > ")]
                if line == 0 and wrap == 0
                else [("class:input-area.continuation", "   " if wrap else " · ")]
            ),
            wrap_lines=True,
            height=self._composer_height,
        )
        self.composer.buffer.on_text_changed += self._draft_changed
        self.composer.buffer.on_cursor_position_changed += self._paste_cursor_changed
        original_mouse_handler = self.composer.control.mouse_handler

        def composer_mouse(mouse_event: MouseEvent):
            if mouse_event.event_type in {MouseEventType.MOUSE_DOWN, MouseEventType.MOUSE_UP}:
                self.selector_focused = False
            return original_mouse_handler(mouse_event)

        self.composer.control.mouse_handler = composer_mouse
        self.output_window = Window(
            self.view, wrap_lines=False, always_hide_cursor=True, get_vertical_scroll=lambda window: self.view.top
        )
        panel = ConditionalContainer(
            Window(
                FormattedTextControl(self._panel), height=self._panel_height, wrap_lines=True, style="class:task-pane"
            ),
            filter=Condition(
                lambda: (
                    self.app.output.get_size().rows >= 3
                    and self.question_card is None
                    and (self.interaction is not None or self.selection is not None)
                )
            ),
        )
        layout = FloatContainer(
            HSplit(
                [
                    self.output_window,
                    ConditionalContainer(
                        HSplit(
                            [
                                Window(height=1, char="─", style="class:input-area.border"),
                                Window(
                                    FormattedTextControl(self._task_text),
                                    height=lambda: min(7, len(self.renderer.tasks.lines())),
                                    wrap_lines=False,
                                    style="class:task-pane",
                                ),
                            ]
                        ),
                        filter=Condition(
                            lambda: (
                                self.question_card is None
                                and bool(self.renderer.tasks.lines())
                                and self.app.output.get_size().rows >= 16
                            )
                        ),
                    ),
                    ConditionalContainer(
                        HSplit(
                            [
                                Window(height=1, char="─", style="class:frame.border"),
                                Window(FormattedTextControl(self._activity_text), height=1, style="class:status-bar"),
                            ]
                        ),
                        filter=Condition(
                            lambda: (
                                self.question_card is None
                                and bool(self._activity_hint())
                                and self.app.output.get_size().rows >= 12
                            )
                        ),
                    ),
                    panel,
                    ConditionalContainer(
                        DynamicContainer(lambda: self.question_card.container if self.question_card else Window()),
                        filter=Condition(lambda: self.question_card is not None),
                    ),
                    ConditionalContainer(
                        Window(FormattedTextControl(self._toolbar), height=1, style="class:status-bar"),
                        filter=Condition(
                            lambda: (
                                (self.question_card is None or self.status.goal is not None)
                                and self.status.show_status
                                and self.app.output.get_size().rows >= 8
                            )
                        ),
                    ),
                    ConditionalContainer(
                        Window(FormattedTextControl(self._composer_header), height=1, style="class:input-area.border"),
                        filter=Condition(lambda: self.question_card is None and self.app.output.get_size().rows >= 8),
                    ),
                    ConditionalContainer(self.composer, filter=Condition(lambda: self.question_card is None)),
                    ConditionalContainer(
                        Window(
                            FormattedTextControl(self._hints),
                            height=lambda: len(self._hints().splitlines()),
                            style="class:session-selector.hint",
                        ),
                        filter=Condition(lambda: self.question_card is None and self.app.output.get_size().rows >= 12),
                    ),
                ]
            ),
            floats=[Float(xcursor=True, ycursor=True, content=CompletionsMenu(max_height=8, scroll_offset=1))],
        )
        self.history_window = Window(
            FormattedTextControl(""),
            always_hide_cursor=True,
            get_vertical_scroll=lambda window: self.history_browser.view.top if self.history_browser else 0,
        )
        layout = HSplit(
            [
                ConditionalContainer(
                    layout,
                    filter=Condition(
                        lambda: self.history_browser is None and self.resume_browser is None and not self._show_side()
                    ),
                ),
                ConditionalContainer(
                    HSplit(
                        [
                            DynamicContainer(
                                lambda: self.resume_browser.container if self.resume_browser else Window()
                            ),
                            Window(
                                FormattedTextControl(self._hints),
                                height=lambda: len(self._hints().splitlines()),
                                style="class:session-selector.hint",
                            ),
                        ]
                    ),
                    filter=Condition(lambda: self.resume_browser is not None and self.history_browser is None),
                ),
                ConditionalContainer(
                    HSplit(
                        [
                            Window(
                                FormattedTextControl(
                                    lambda: self.history_browser.title() if self.history_browser else ""
                                ),
                                height=1,
                                style="class:session-selector.title",
                            ),
                            self.history_window,
                            Window(
                                FormattedTextControl(self._hints),
                                height=lambda: len(self._hints().splitlines()),
                                style="class:session-selector.hint",
                            ),
                        ]
                    ),
                    filter=Condition(lambda: self.history_browser is not None),
                ),
            ]
        )
        layout.children.append(
            ConditionalContainer(
                DynamicContainer(lambda: self.side_view.container),
                filter=Condition(self._show_side),
            )
        )
        layout.children.append(
            ConditionalContainer(
                Window(FormattedTextControl(self._side_footer), height=1, style="class:session-selector.hint"),
                filter=Condition(lambda: self.side_view.side is not None and self._side_modal_active()),
            )
        )
        self.app: Application[None] = Application(
            clipboard=self.clipboard,
            layout=Layout(layout, focused_element=self.composer),
            key_bindings=self._bindings(),
            full_screen=True,
            mouse_support=Condition(lambda: self.mouse),
            style=self._style(),
            min_redraw_interval=1 / 15,
            before_render=lambda app: self._sync_side_focus(),
        )

    def _side_modal_active(self) -> bool:
        return (
            self._async_question_picker
            or self.menu_handler is not None
            or self.history_browser is not None
            or self.resume_browser is not None
            or (self._editor_task is not None and not self._editor_task.done())
        )

    def _side_entry_blocked(self) -> bool:
        return (
            self._side_modal_active()
            or self.interaction is not None
            or self.mcp_input is not None
            or self.question_card is not None
        )

    def _show_side(self) -> bool:
        return self.side_view.side is not None and not self._side_modal_active()

    def _side_footer(self) -> str:
        if self.mcp_input is not None and self.mcp_input.request.mode == "permission":
            parent = "needs approval"
        elif self.interaction is not None and isinstance(self.interaction.request, ApprovalRequestView):
            parent = "needs approval"
        elif self.question_card is not None or self.mcp_input is not None or self.interaction is not None:
            parent = "needs input"
        elif self.busy or self._side_parent_running:
            parent = "running"
        elif (
            side := self.side_view.side
        ) is not None and self._side_parent_continuation != side.forked_continuation_id:
            parent = "updated"
        else:
            parent = "finished"
        if self._side_modal_active():
            return f" Side · Main {parent} · Main controls active"
        side = self.side_view.side
        action = "stop" if side and side.turn_id else "close · /new fresh"
        return f" Side · Main {parent} · Esc {action}"

    def _sync_side_focus(self) -> None:
        layout = self.app.layout
        if self._show_side():
            if not layout.has_focus(self.side_view.composer):
                layout.focus(self.side_view.composer)
        elif layout.has_focus(self.side_view.composer):
            layout.focus(self.question_card.control if self.question_card else self.composer)

    async def _open_side(self, question: str) -> None:
        backend = self.backend
        if backend is None or backend.thread_id is None or not self.ready:
            raise ValueError("Open a saved chat before asking a side question.")
        if self._side_entry_blocked():
            raise ValueError("Finish the active interaction before opening a side question.")
        thread_id = backend.thread_id
        initial = await backend.app.open_side(thread_id, question or None, fresh=bool(question))
        if initial.side is None:
            raise ValueError("The side conversation closed. Try again.")
        self._detach_side()
        self._side_focus = self.app.layout.current_window
        self._side_thread = thread_id
        self._side_parent_continuation = initial.side.forked_continuation_id
        self._render_side(initial)
        self._side_watch = self.app.create_background_task(self._observe_side(backend, thread_id))
        self._side_parent_watch = self.app.create_background_task(self._watch_side_parent(backend, thread_id))

    def _render_side(self, frame: SideFrame) -> None:
        if self.side_view.side and frame.side and self.side_view.side.side_id != frame.side.side_id:
            self.side_view.renderer.transcript.close()
            self.side_view = SideViewport(self.status, self._side_footer, self._side_bindings())
        self.side_view.renderer.transcript.theme = self.renderer.transcript.theme
        self.side_view.render(frame)
        self._sync_side_focus()
        self.app.invalidate()

    async def _watch_side_parent(self, backend: SessionBackend, thread_id: str) -> None:
        async def refresh() -> None:
            from a13n_harness_ui.errors import HarnessUiError

            with suppress(HarnessUiError):
                detail = await backend.app.get_thread(thread_id)
                self._side_parent_continuation = detail.continuation_id
                self._side_parent_running = detail.thread.root_activity.state != "inactive"
                self.app.invalidate()

        async with backend.app.summary_events() as events:
            await refresh()
            async for event in events:
                if event.thread_id == thread_id or event.root_thread_id == thread_id:
                    await refresh()

    async def _observe_side(self, backend: SessionBackend, thread_id: str) -> None:
        async with aclosing(backend.app.side_events(thread_id)) as events:
            async for event in events:
                frame = apply_side_event(self.side_view.frame, event)
                if frame is None:
                    continue
                if frame.side is None:
                    self._detach_side()
                    return
                self._render_side(frame)

    def _detach_side(self) -> None:
        if self._side_watch is not None and self._side_watch is not asyncio.current_task():
            self._side_watch.cancel()
        self._side_watch = None
        if self._side_parent_watch is not None:
            self._side_parent_watch.cancel()
        self._side_parent_watch = None
        self._side_parent_continuation = None
        self._side_parent_running = False
        self._side_thread = None
        if self.app.layout.has_focus(self.side_view.composer):
            self.app.layout.focus(
                self.question_card.control if self.question_card else self._side_focus or self.composer
            )
        self._side_focus = None
        self.side_view.renderer.transcript.close()
        self.side_view = SideViewport(self.status, self._side_footer, self._side_bindings())
        self.app.invalidate()

    async def _act_on_side(self, action: str, question: str = "") -> None:
        backend, thread_id, side = self.backend, self._side_thread, self.side_view.side
        if backend is None or thread_id is None or side is None:
            return
        try:
            if action == "close":
                await backend.app.close_side(thread_id, side.side_id)
                if self.side_view.side and self.side_view.side.side_id == side.side_id:
                    self._detach_side()
            elif action == "cancel" and side.turn_id is not None:
                await backend.app.cancel_side(thread_id, side.side_id, side.turn_id)
            elif action == "fresh":
                frame = await backend.app.open_side(thread_id, question or None, fresh=True)
                if self._side_thread == thread_id and (current := apply_side_event(self.side_view.frame, frame)):
                    self._render_side(current)
            elif action == "send":
                await backend.app.send_side(thread_id, side.side_id, question.strip())
                if self.side_view.side and self.side_view.side.side_id == side.side_id:
                    if self.side_view.composer.text == question:
                        self.side_view.composer.buffer.reset()
                    self.side_view.view.latest()
        except Exception as exc:
            if self.side_view.side and self.side_view.side.side_id == side.side_id:
                self.side_view.notice(str(exc))
                self.app.invalidate()

    def _schedule_side_action(self, action: str, question: str = "") -> None:
        if self._side_action is None or self._side_action.done():
            self._side_action = self.app.create_background_task(self._act_on_side(action, question))

    def _draft_changed(self, buffer: object) -> None:
        self._last_interrupt = float("-inf")
        self._interaction_activity()

    def _interaction_activity(self, *, manual: bool = False) -> None:
        if self.interaction is not None:
            self.interaction.extend()
            return
        interaction, backend = self.mcp_input, self.backend
        if interaction is None or backend is None or backend.thread_id is None:
            return
        if not interaction.begin_extend(manual=manual):
            return
        self.app.create_background_task(self._extend_mcp_input(interaction, backend.thread_id, manual=manual))

    async def _extend_mcp_input(self, interaction: McpInteraction, thread_id: str, *, manual: bool) -> None:
        from a13n_harness_ui.errors import HarnessUiError

        assert self.backend is not None
        try:
            view = await self.backend.app.extend_mcp_input(thread_id, interaction.request.request_id)
            if self.mcp_input is interaction:
                interaction.update_deadline(view)
        except HarnessUiError as exc:
            if self.mcp_input is interaction:
                if manual:
                    self.emit(f"Could not extend MCP input: {exc}")
                await self._activate_mcp_inputs()
        finally:
            interaction.extending = False
            self.app.invalidate()

    def _paste_cursor_changed(self, buffer: Buffer) -> None:
        expanded = self.pastes.edit(buffer.text, buffer.cursor_position)
        if expanded is not None:
            text, position = expanded
            buffer.document = Document(text, position)

    async def _edit_prompt(self) -> None:
        buffer = self.composer.buffer
        original = buffer.document
        generation = self._draft_generation
        expanded = self.pastes.expand(original.text)
        try:
            async with in_terminal():
                edited = await edit_prompt(expanded, self.inline)
            # Background admission recovery or attachment acquisition can change the
            # draft while terminal input belongs to the editor. Never overwrite it.
            if buffer.text != original.text or self._draft_generation != generation:
                recovery = save_editor_draft(self.inline.display(edited))
                self.emit(f"The draft changed while the editor was open. Editor text saved to {recovery}")
                return
            if edited != expanded:
                buffer.save_to_undo_stack()
                buffer.document = Document(edited, len(edited))
        except (OSError, ValueError) as error:
            self.emit(f"Could not edit prompt: {error}")
        finally:
            self.app.invalidate()

    def _style(self) -> Style:
        rules = prompt_toolkit_style_rules(self.renderer.transcript.theme)
        rules.update(
            {
                "selection.focus": rules["session-selector.selection"],
                "selection.description": rules["session-selector.hint"],
                "selection.hint": rules["session-selector.key"],
                "warning": rules["status-bar.warning"],
                "input-area.attachment": rules["session-selector.key"],
                "input-area.skill": "bold underline",
            }
        )
        return Style.from_dict(rules)

    def _composer_height(self) -> Dimension:
        size = self.app.output.get_size()
        # Match BufferControl's trailing cursor cell and the window's wrapping.
        rows = sum(
            wrapped_height(line + " ", size.columns) for line in self.inline.display(self.composer.text).split("\n")
        )
        minimum = 3 if size.rows >= 16 else 1
        height = min(max(1, size.rows // 3), max(minimum, min(7, rows)))
        return Dimension(min=1, preferred=height, max=height)

    def _panel_height(self) -> Dimension:
        available = max(1, self.app.output.get_size().rows // 2)
        choices = min(8, len(self.selection.choices)) + 1 if self.selection else 0
        height = min(available, choices + 1 if self.selection else 4)
        return Dimension(min=1, preferred=height, max=height)

    def _panel(self) -> FormattedText:
        prompt = self.interaction.prompt() if self.interaction else self.menu_title or "Choose an option"
        # Full context remains scrollable above. Keep the decision and composer
        # usable on short terminals rather than allowing a panel to own the screen.
        title = self.interaction.title() if self.interaction else prompt.split("\n")[0]
        fragments = [("class:session-selector.title", terminal_text(title) + "\n")]
        if self.selection is not None:
            available = max(1, self._panel_height().max - 2)
            fragments.extend(
                self.selection.lines(
                    max_choices=min(8, available), descriptions=self.app.output.get_size().columns >= 80
                )
            )
        else:
            fragments.append(("", terminal_text(prompt) + "\n"))
        # One physical row per choice: long descriptions must not hide the
        # focused approval or push the composer out of a short terminal.
        width = max(1, self.app.output.get_size().columns - 1)
        clipped = []
        used = 0
        for style, text in fragments:
            for char in terminal_text(text):
                if char == "\n":
                    clipped.append((style, char))
                    used = 0
                elif used + get_cwidth(char) <= width:
                    clipped.append((style, char))
                    used += get_cwidth(char)
        return FormattedText([(style, text, self._panel_mouse) for style, text in clipped])

    def _panel_mouse(self, event: MouseEvent) -> None:
        if self.selection is None:
            return
        count = min(8, max(1, self._panel_height().max - 2))
        if event.event_type == MouseEventType.SCROLL_UP:
            self.selection.scroll(-3, count)
        elif event.event_type == MouseEventType.SCROLL_DOWN:
            self.selection.scroll(3, count)
        elif event.event_type == MouseEventType.MOUSE_UP:
            row = event.position.y - 1
            index = self.selection.start(count) + row
            if 0 <= row < count and 0 <= index < len(self.selection.choices):
                if self.selection.cursor != index:
                    self._interaction_activity()
                self.selection.cursor = index
                self.selector_focused = True
        self.app.invalidate()

    def _task_text(self) -> FormattedText:
        width = max(1, self.app.output.get_size().columns)
        fragments = []
        states = {"active": "running", "blocked": "waiting", "pending": "muted", "done": "completed"}
        for index, line in enumerate(self.renderer.tasks.lines(width)):
            line = terminal_text(line).expandtabs(4)
            row = []
            if index == 0:
                heading, separator, hint = line.partition(" · F2")
                row.append(("class:task-pane.heading", heading))
                if separator:
                    row.append(("class:activity.muted", " · F2" + hint))
            elif line.startswith("["):
                state, _, body = line[1:].partition("] ")
                row.append((f"class:activity.{states.get(state, 'muted')} bold", f"[{state}] "))
                identifier, separator, subject = body.partition(" · ")
                row.append(("class:activity.muted", identifier + separator))
                subject, separator, waits = subject.partition(" · waits ")
                style = "bold" if state == "active" else "class:activity.muted" if state == "done" else ""
                row.append((style, subject))
                if separator:
                    row.append(("class:activity.waiting", separator + waits))
            else:
                row.append(("class:activity.muted", line))
            # One physical row per task; signal truncation without splitting wide
            # characters or letting a long subject hide the next task's state.
            clipped = get_cwidth(line) > width
            remaining = width - int(clipped)
            for style, text in row:
                for char in text:
                    cells = get_cwidth(char)
                    if cells > remaining:
                        remaining = 0
                        break
                    fragments.append((style, char))
                    remaining -= cells
                if remaining <= 0:
                    break
            if clipped:
                fragments.append(("class:activity.muted", "…"))
            fragments.append(("", "\n"))
        return FormattedText(fragments)

    def _activity_hint(self, *, compact: bool = False) -> str:
        hints = []
        thread_id = self.backend.thread_id if self.backend is not None else None
        count = self.renderer.note_count
        if thread_id is not None and self._notes_thread == thread_id and count is not None:
            hints.append(f"Notes {count} · /notes")
        if thread_id is not None and self._activity_thread == thread_id:
            if self._subagent_total is None:
                hints.append("Subagents unavailable · /subagents")
            elif self._subagent_total:
                hints.append(f"Subagents {self._subagent_total} total · /subagents")
        if self.renderer.background_hint:
            hints.append(self.renderer.background_hint)
        if compact:
            hints = [hint.partition(" · ")[0] for hint in hints]
        return " · ".join(hints)

    def _activity_text(self) -> FormattedText:
        width = max(1, self.app.output.get_size().columns)
        text = terminal_text(self._activity_hint())
        if get_cwidth(text) > width:
            text = terminal_text(self._activity_hint(compact=True))
        if get_cwidth(text) > width:
            text = text[: max(0, width - 1)] + "…"
        return FormattedText([("", text)])

    async def _refresh_activities(self) -> None:
        backend = self.backend
        thread_id = backend.thread_id if backend is not None else None
        total: int | None = 0
        if backend is not None and thread_id is not None:
            try:
                page = await backend.app.query_child_executions(parent_thread_id=thread_id, limit=1)
                total = page.total
            except Exception:
                # Failed inspection must not take down an active conversation.
                total = None
            try:
                await backend.refresh_goal()
            except Exception:
                # Independent inspections must not erase each other's results.
                pass
            if not self.busy:
                try:
                    usage = await backend.app.thread_usage(thread_id=thread_id)
                    if backend is self.backend and backend.thread_id == thread_id and not self.busy:
                        self.status.restore_usage(usage.combined)
                except Exception:
                    # Async children can finish while idle; retain the last known
                    # subtotal if the durable projection is temporarily unavailable.
                    pass
        if backend is self.backend and (backend is None or backend.thread_id == thread_id):
            self._activity_thread = thread_id
            self._subagent_total = total
            self.app.invalidate()

    async def _activity_refresher(self) -> None:
        while not self.closing:
            await self._refresh_activities()
            await asyncio.sleep(2)

    def _toolbar(self) -> FormattedText:
        return FormattedText(self.status.fragments(self.app.output.get_size().columns))

    def _composer_header(self) -> FormattedText:
        label = "Answer required" if self.interaction or self.mcp_input else "Message"
        hint = "Enter to add guidance" if self.can_steer else "draft only · working" if self.busy else "Enter to send"
        if not self.ready:
            hint = "draft only · preparing"
        if self.selection or self.interaction:
            hint = "Enter to confirm · Esc to go back"
        width = max(1, self.app.output.get_size().columns)
        title = f" {label} "
        suffix = f" {hint} " if width >= 60 else ""
        interaction = self.interaction or self.mcp_input
        if interaction is not None:
            timer = f" {ceil(interaction.remaining)}s"
            if interaction.can_extend:
                timer += " · F6 extend"
            if get_cwidth(title + timer + suffix) > width:
                suffix = ""
            suffix = (timer + " " + suffix.lstrip()).rstrip() + " "
            if get_cwidth(title + suffix) > width:
                suffix = ""
        elif not self.selection and self.async_questions:
            count = len(self.async_questions)
            question_hint = f"Questions ({count}) · F3"
            if width >= 60:
                if count == 1:
                    external = self.async_questions[0].external
                    assert isinstance(external, ExternalQuestionView)
                    header = external.arguments.questions[0].header
                    question_hint = (
                        f"Question: {question_heading(header)} · F3" if header.strip() else "1 question · F3"
                    )
                suffix = f" {question_hint} · {hint} "
            if width < 60 or get_cwidth(title + suffix) > width:
                suffix = ""
                for text in (question_hint, f"Q({count}) F3"):
                    if get_cwidth(f"{title} {text} ") <= width:
                        suffix = f" {text} "
                        break
        elif width < 60 and not (self.selection or self.interaction):
            mode = "Scroll" if self.mouse else "Select"
            if get_cwidth(title) + len(mode) + 2 <= width:
                suffix = f" {mode} "
        return FormattedText(
            [
                ("class:input-area.label", title),
                ("class:input-area.border", "─" * max(0, width - get_cwidth(title + suffix))),
                ("class:input-area.hint", suffix),
            ]
        )

    def _hints(self) -> str:
        size = self.app.output.get_size()
        if self.history_browser is not None:
            hints = ["Ctrl+T/q close", "↑↓/PgUp/PgDn scroll", "Home page top", "End latest", "Ctrl+O details"]
        elif self.resume_browser is not None:
            hints = (
                ["Enter save name", "Esc cancel name", "Empty name uses first input"]
                if self.resume_browser.renaming
                else [
                    "Enter resume",
                    "Esc back",
                    "Ctrl+A current directory" if self.resume_browser.all_directories else "Ctrl+A all directories",
                    "↑↓ select",
                    "Ctrl+T history",
                    "F2 rename",
                    "PgUp/PgDn pages",
                    "F5 refresh",
                ]
            )
        elif self.composer.buffer.complete_state is not None:
            hints = [
                "Enter complete",
                "Esc back" if self.interaction or self.menu_handler else "Esc dismiss",
                "↑↓ choose",
            ]
        elif self.selection or self.interaction:
            hints = ["Enter confirm", "Esc back"]
            if self.selection is not None:
                hints += ["Ctrl+Space focus", "Menu" if self.selector_focused else "Composer"]
                hints.append("↑↓ choose" if self.selector_focused and not self.composer.text else "↑↓ edit")
        else:
            # Submission semantics already live in the composer header. Keep history
            # first so it remains discoverable when secondary shortcuts cannot fit.
            action = "Ctrl+C cancel" if self.busy else "Ctrl+C twice exit"
            hints = [
                "Ctrl+T history",
                "Ctrl+O details",
                "Ctrl+G editor",
                "F2 tasks",
                "/notes",
                "Esc select" if self.mouse else "Esc scroll",
            ]
            hints += ["Ctrl+J newline", action, "PgUp/PgDn scroll" if self.view.follow else "Ctrl+End latest"]
            if size.columns < 60:
                hints = [
                    "Ctrl+T history",
                    "/notes",
                    "Esc select" if self.mouse else "Esc scroll",
                    "/help",
                    "Ctrl+J newline",
                    action,
                ]

            if self.async_questions:
                hints.insert(1, "F3 questions")

        # Wrap between whole shortcuts, not inside key names. Recompute both text
        # and Window height on every layout pass, including after a resize.
        rows = [""]
        max_rows = 2 if size.rows >= 12 else 1
        for hint in hints:
            if get_cwidth(" " + hint) > size.columns:
                continue
            candidate = rows[-1] + " · " + hint if rows[-1] else " " + hint
            if get_cwidth(candidate) <= size.columns:
                rows[-1] = candidate
            elif len(rows) < max_rows:
                rows.append(" " + hint)
            else:
                break
        return "\n".join(rows)

    def _save_draft(self) -> None:
        self.selector_focused = True
        if self._saved_draft is None:
            self._saved_draft = self.composer.buffer.document
            self._draft_generation += 1
        self.composer.buffer.reset()

    def _restore_draft(self) -> None:
        self.question_card = None
        self.selection = None
        if self.history_browser is None and self.resume_browser is None and not self._show_side():
            self.app.layout.focus(self.composer)
        if self._saved_draft is not None:
            self.composer.buffer.document = self._saved_draft
            self._saved_draft = None
            self._draft_generation += 1
        if not self.busy and self.interaction is None:
            self.status.state = self.status.idle_state
        self.app.invalidate()

    async def _show_notes(self) -> None:
        if self.backend is None or self.backend.thread_id is None:
            self.emit("No saved notes in this session.")
            return
        await self._load_notes(force=True)

    async def _load_notes(self, *, force: bool = False) -> None:
        backend = self.backend
        if backend is None or backend.thread_id is None:
            self._notes_thread = None
            return
        thread_id = backend.thread_id
        page = await backend.app.thread_notes(thread_id=thread_id)
        if self.backend is backend and backend.thread_id == thread_id:
            self.renderer.restore_notes(page, force=force)
            self._notes_thread = thread_id

    async def _activate_decisions(self) -> None:
        backend = self.backend
        if (
            backend is None
            or self.closing
            or (self.menu_handler is not None and not self._async_question_picker)
            or self.mcp_input is not None
        ):
            return
        thread_id, previous = backend.thread_id, self.interaction
        pending = await backend.interaction()
        if (
            self.backend is not backend
            or backend.thread_id != thread_id
            or self.interaction is not previous
            or self.closing
            or (self.menu_handler is not None and not self._async_question_picker)
            or self.mcp_input is not None
        ):
            return
        if pending is None:
            if self.interaction is not None:
                self.interaction = None
                self._restore_draft()
            return
        if self.interaction is not None and self.interaction.batch == pending.batch:
            return
        self._close_async_questions()
        self._save_draft()
        self.interaction = pending
        self.selection = pending.selection()
        self.status.state = "waiting for you"
        self._emit_decision()
        self.bell()

    async def _watch_background_runs(self) -> None:
        """Observe App-admitted continuations; the terminal never resubmits their input."""
        assert self.backend is not None
        backend = self.backend
        from a13n_harness_ui.errors import LivePresentationError

        noticed: dict[str, None] = {}
        pending: dict[str, str] = {}
        changed = asyncio.Event()

        async def observe() -> None:
            while not self.closing:
                await changed.wait()
                changed.clear()
                thread_id = backend.thread_id
                # Drain the foreground reader without blocking summary delivery.
                if self.busy and self.job is not None:
                    await asyncio.shield(asyncio.gather(self.job, return_exceptions=True))
                if self.closing or thread_id is None or backend.thread_id != thread_id:
                    continue
                records = await backend.app.tool_executions(thread_id, limit=100)
                if backend.thread_id != thread_id:
                    continue
                completed = [
                    record
                    for record in records
                    if record.foreground_released
                    and not (isinstance(record, ToolExecutionView) and record.external_kind is not None)
                    and record.completed_at is not None
                    and record.execution_id not in noticed
                ]
                noticed.update((record.execution_id, None) for record in completed)
                unread = [record for record in completed if not record.delivery_acknowledged]
                if len(unread) == 1:
                    record = unread[0]
                    self.emit(f"Tool execution {record.status} · {record.tool_name} · {record.execution_id}")
                elif unread:
                    counts = Counter(record.status for record in unread)
                    summary = ", ".join(f"{count} {status}" for status, count in sorted(counts.items()))
                    self.emit(f"Tool executions · {summary}. Use /executions for details.")
                while len(noticed) > 256:
                    noticed.pop(next(iter(noticed)))
                operation = await backend.app.active_root_operation(thread_id)
                if operation is not None:
                    pending.setdefault(operation.receipt.receipt_id, thread_id)
                while pending and not self.busy and backend.thread_id == thread_id:
                    receipt_id = next(iter(pending))
                    owner = pending.pop(receipt_id)
                    if owner != thread_id or receipt_id in backend.observed_receipts:
                        continue
                    self.launch(backend.observe_operation(self.renderer, receipt_id, flush=self.flush), kind="run")
                    # Another queued completion must be observed even if no more
                    # summary events arrive after this reader finishes.
                    changed.set()
                if pending:
                    changed.set()

        async with asyncio.TaskGroup() as tasks:
            observer = tasks.create_task(observe())
            try:
                first = True
                while not self.closing:
                    try:
                        async with backend.app.summary_events() as events:
                            if first:
                                # Existing terminal records are history, not new alerts.
                                if backend.thread_id is not None:
                                    records = await backend.app.tool_executions(backend.thread_id, limit=100)
                                    noticed.update(
                                        (record.execution_id, None)
                                        for record in records
                                        if record.completed_at is not None
                                    )
                                first = False
                            await self._refresh_async_questions()
                            async for event in events:
                                if (
                                    not self.closing
                                    and backend.thread_id is not None
                                    and event.thread_id == backend.thread_id
                                    and event.kind in {"thread", "root_operation", "tool_execution"}
                                ):
                                    await self._refresh_async_questions()
                                    if event.notice is not None:
                                        pending[event.notice.receipt_id] = backend.thread_id
                                        while len(pending) > 128:
                                            pending.pop(next(iter(pending)))
                                    changed.set()
                            return
                    except LivePresentationError:
                        self.emit("Background updates skipped. Refreshing active work; /history shows retained output.")
                        changed.set()
            finally:
                observer.cancel()

    async def _watch_mcp_inputs(self) -> None:
        assert self.backend is not None
        async with self.backend.app.summary_events() as events:
            await self._activate_mcp_inputs()
            async for event in events:
                if event.kind in {"thread", "root_operation", "child_execution"}:
                    await self._activate_mcp_inputs()

    async def _activate_mcp_inputs(self) -> None:
        backend = self.backend
        if backend is None or backend.thread_id is None or self.closing:
            return
        thread_id = backend.thread_id
        requests = await backend.app.mcp_input_requests(thread_id)
        if self.backend is not backend or backend.thread_id != thread_id or self.closing:
            return
        pending = next((item for item in requests if item.state == "pending"), None)
        if self.mcp_input is not None:
            current = next((item for item in requests if item.request_id == self.mcp_input.request.request_id), None)
            if current is not None and current.state == "pending":
                self.mcp_input.update_deadline(current)
                self.app.invalidate()
                return
            self.mcp_input = None
            self._restore_draft()
        if (
            pending is None
            or (self.menu_handler is not None and not self._async_question_picker)
            or self.interaction is not None
        ):
            return
        self._close_async_questions()
        self._save_draft()
        self.mcp_input = McpInteraction(pending)
        self.selector_focused = False
        self.status.state = "waiting for you"
        self.emit(
            f"MCP input · {pending.server_id} · {pending.thread_id}\n{pending.message}\nDo not enter passwords or access tokens here."
        )
        self.emit(self.mcp_input.prompt())
        if not self._show_side():
            self.app.layout.focus(self.composer)
        self.bell()

    async def _answer_mcp_input(self, text: str, *, draft: Document | None = None) -> None:
        interaction, backend = self.mcp_input, self.backend
        if interaction is None or backend is None or backend.thread_id is None:
            return
        thread_id, request_id = backend.thread_id, interaction.request.request_id
        generation = self._draft_generation
        try:
            response = interaction.answer(text)
        except ValueError as exc:
            self.emit(f"MCP answer not submitted: {exc}")
            self._restore_rejected_command(text, generation, draft=draft)
            return
        if response is None:
            self._interaction_activity()
            self.emit(interaction.prompt())
            return
        try:
            await backend.app.respond_mcp_input(thread_id, request_id, response)
        except Exception as exc:
            self.emit(f"MCP response failed: {exc}. Check the pending request before explicitly retrying.")
            if self.mcp_input is interaction and self.backend is backend and backend.thread_id == thread_id:
                self._restore_rejected_command(text, generation, draft=draft)
        else:
            if self.mcp_input is interaction and self.backend is backend and backend.thread_id == thread_id:
                self.mcp_input = None
                self._restore_draft()
            self.emit("MCP response accepted. The active operation remains owned by the App.")
        await self._activate_mcp_inputs()

    def _emit_decision(self) -> None:
        from a13n_harness_ui.surfaces import StructuredQuestionRequestView

        assert self.interaction is not None
        self.selector_focused = self.selection is not None
        if isinstance(self.interaction.request, StructuredQuestionRequestView):
            self.renderer.register_questions(self.interaction.request)
            assert self.selection is not None
            self.question_card = QuestionCard(
                self.interaction,
                self.selection,
                submit=self._submit_question,
                cancel=self._cancel_question,
            )
            if not self._show_side():
                self.app.layout.focus(self.question_card.control)
            self.app.invalidate()
            return
        self.question_card = None
        if not self._show_side():
            self.app.layout.focus(self.composer)
        self.renderer.finish()
        self.renderer.transcript.append(
            terminal_text(self.interaction.display_prompt()), kind=self.interaction.prompt_kind
        )
        self.renderer.append(self.interaction.prompt() + "\n", display=False)
        self.app.invalidate()

    async def _refresh_async_questions(self) -> None:
        from .backend import SessionBackend

        backend = self.backend
        if not isinstance(backend, SessionBackend) or self.closing:
            return
        async with self._async_question_refresh:
            thread_id = backend.thread_id
            if thread_id != self._async_question_thread:
                self._close_async_questions()
                self._async_question_drafts.clear()
                self.async_questions = ()
                self._async_question_thread = thread_id
            records = await backend.open_questions()
            if self.backend is not backend or backend.thread_id != thread_id or self.closing:
                return
            self.async_questions = records
            open_ids = {record.execution_id for record in records}
            new_ids = open_ids - self._seen_async_questions
            self._seen_async_questions.update(new_ids)
            for _ in new_ids:
                self.bell()
            for execution_id in self._async_question_drafts.keys() - open_ids:
                if not self._async_question_drafts[execution_id].settling:
                    del self._async_question_drafts[execution_id]
            card = self.question_card
            if card is not None and isinstance(card.interaction, AsyncQuestionDraft) and not card.settling:
                if card.interaction.request.execution_id not in open_ids:
                    self._close_async_questions()
                    self.emit("That question is no longer open.")
            elif self._async_question_picker and not records:
                self._close_async_questions()
            self.app.invalidate()

    def _can_open_async_questions(self) -> bool:
        return not (
            self.closing
            or (self.busy and self.job_kind != "run")
            or self.question_card is not None
            or self.interaction is not None
            or self.selection is not None
            or self.menu_handler is not None
            or self.mcp_input is not None
            or self.history_browser is not None
            or self.resume_browser is not None
        )

    def _open_async_questions(self, *, notice_if_empty: bool = False) -> None:
        if not self._can_open_async_questions():
            return
        if not self.async_questions:
            if notice_if_empty:
                self.emit("No open questions.")
            return
        if len(self.async_questions) == 1:
            self._show_async_question(self.async_questions[0])
            return
        self._question_draft_attachments.update(
            set(self.inline.tokens(self.composer.text)) & self._pending_attachments.keys()
        )
        choices: list[Choice] = []
        requests: list[tuple[ToolExecutionView, str, str]] = []
        for record in self.async_questions:
            external = record.external
            assert isinstance(external, ExternalQuestionView)
            question = external.arguments.questions[0]
            preview = " ".join(terminal_text(question.question).split())
            requests.append((record, question_heading(question.header), preview))
        headers = Counter(header for _, header, _ in requests)
        positions: Counter[str] = Counter()
        for record, header, preview in requests:
            positions[header] += 1
            title = f"{header} ({positions[header]})" if headers[header] > 1 else header
            draft = self._async_question_drafts.get(record.execution_id)
            if draft is not None and draft.started:
                title += " [draft]"
            choices.append(Choice(record.execution_id, title, preview[:71] + "…" if len(preview) > 72 else preview))

        async def choose(value: str | tuple[str, ...]) -> None:
            self._async_question_picker = False
            record = next((item for item in self.async_questions if item.execution_id == value), None)
            if record is None:
                self.emit("That question is no longer open.")
                return
            self._show_async_question(record)

        self.open_menu("Open questions", tuple(choices), choose, announce=False)
        self._async_question_picker = True
        self.app.layout.focus(self.composer)
        self.app.invalidate()

    def _show_async_question(self, record: ToolExecutionView) -> None:
        self._question_draft_attachments.update(
            set(self.inline.tokens(self.composer.text)) & self._pending_attachments.keys()
        )
        self._save_draft()
        draft = self._async_question_drafts.get(record.execution_id)
        if draft is None:
            draft = self._async_question_drafts[record.execution_id] = AsyncQuestionDraft(record)
        self.question_card = QuestionCard(
            draft,
            cancel=self._close_async_questions,
            editor_command=self._submit_async_question_command,
            send=self._settle_async_question,
            dismiss=lambda: self._settle_async_question(None),
            switch_request=self._switch_async_question,
            request_position=lambda execution_id=record.execution_id: self._async_request_position(execution_id),
        )
        self.question_card.focus()
        self.app.invalidate()

    def _async_request_position(self, execution_id: str) -> tuple[int, int]:
        total = len(self.async_questions)
        if total <= 1:
            return (1, max(1, total))
        index = next((i + 1 for i, item in enumerate(self.async_questions) if item.execution_id == execution_id), 1)
        return (index, total)

    def _switch_async_question(self, offset: int) -> None:
        card = self.question_card
        if card is None or not isinstance(card.interaction, AsyncQuestionDraft) or len(self.async_questions) < 2:
            return
        card.remember()
        execution_id = card.interaction.request.execution_id
        index = next((i for i, record in enumerate(self.async_questions) if record.execution_id == execution_id), 0)
        self._show_async_question(self.async_questions[(index + offset) % len(self.async_questions)])

    def _close_async_questions(self) -> None:
        card = self.question_card
        if card is not None and isinstance(card.interaction, AsyncQuestionDraft):
            card.remember()
        elif not self._async_question_picker:
            return
        if self._async_question_picker:
            self.menu_handler = None
            self._async_question_picker = False
        self._restore_draft()

    def _settle_async_question(self, answers: dict[str, QuestionAnswer] | None) -> None:
        from a13n_harness_ui.errors import HarnessUiError

        card = self.question_card
        backend = self.backend
        if card is None or not isinstance(card.interaction, AsyncQuestionDraft) or backend is None:
            return
        if self._async_question_settlement is not None and not self._async_question_settlement.done():
            card.error = "Finishing the previous question."
            return
        draft = card.interaction
        request = draft.request
        if request.thread_id != backend.thread_id:
            return
        draft.settling = True

        async def settle() -> None:
            try:
                try:
                    if answers is None:
                        await backend.app.cancel_tool_execution(request.thread_id, request.execution_id)
                        notice = "Question dismissed."
                    else:
                        payload: dict[str, JsonValue] = {
                            key: answer if isinstance(answer, str) else list[JsonValue](answer)
                            for key, answer in answers.items()
                        }
                        await backend.app.respond_tool_execution(
                            request.thread_id,
                            request.execution_id,
                            ToolExecutionResponse(status="succeeded", value={"answers": payload}),
                        )
                        notice = "Answer sent."
                except HarnessUiError as exc:
                    if exc.code not in {"external_execution_conflict", "tool_execution_unavailable", "thread_missing"}:
                        card.error = f"Question not settled: {exc}"
                        return
                    notice = "That question is no longer open."
                self.emit(notice)
                await self._refresh_async_questions()
                self._async_question_drafts.pop(request.execution_id, None)
                current = self.question_card
                if current is not None and current.interaction is draft:
                    self._close_async_questions()
                    self._open_async_questions()
            finally:
                draft.settling = False
                self.app.invalidate()

        self._async_question_settlement = self.app.create_background_task(settle())

    def _cancel_question(self) -> None:
        self.app.create_background_task(self.cancel())

    def _submit_async_question_command(self, text: str) -> bool:
        command = self.registry.lookup(text) if text.startswith("/") else None
        if command is None and not text.startswith("!"):
            return False
        self._submit_question(text)
        return True

    def _submit_question(self, text: str) -> None:
        card = self.question_card
        if card is None:
            return
        try:
            submission = self._prepare_submission(Document(text), card=True)
        except ValueError as exc:
            card.error = str(exc)
            return
        if submission is not None:
            self._input_task = asyncio.create_task(self._dispatch_submission(submission, preserve_card=True))

    def bell(self) -> None:
        with suppress(OSError):
            self.app.output.bell()
            self.app.output.flush()

    @property
    def busy(self) -> bool:
        return self.job is not None and not self.job.done()

    @property
    def can_steer(self) -> bool:
        return (
            self.busy
            and self.job_kind == "run"
            and self.status.state != "cancelling"
            and self.backend is not None
            and self.backend.receipt_id is not None
        )

    def emit(self, text: str, *, kind: str = "notice") -> None:
        self.renderer.finish()
        self.renderer.append(text + "\n", kind=kind)
        self.app.invalidate()

    async def flush(self) -> None:
        self.renderer.transcript.detailed = self.status.mode == "detailed"
        self.renderer.drain()
        self.app.invalidate()

    async def _flusher(self) -> None:
        last_second = -1
        while not self.closing:
            size = max((block.size for block in self.renderer.transcript.blocks.values()), default=0)
            await asyncio.sleep(0.2 if size > 128 * 1024 else 0.1 if size > 32 * 1024 else 1 / 15)
            if (
                self.ready
                and not self.closing
                and not self.busy
                and (self._input_task is None or self._input_task.done())
                and self.interaction is not None
                and self.interaction.expired
            ):
                self.emit(f"Timed out: {self.interaction.request.tool_name}. No answer or approval was supplied.")
                self._finish_decision(self.interaction.expire())
            if self.renderer.transcript.dirty:
                await self.flush()
            interaction = self.interaction or self.mcp_input
            second = (
                ceil(interaction.remaining)
                if interaction is not None
                else int(time.monotonic() - self.status.started)
                if self.status.started is not None
                else -1
            )
            if second != last_second:
                last_second = second
                self.app.invalidate()

    def _input_target(self) -> _InputTarget:
        interaction = self.mcp_input or self.interaction
        card = self.question_card
        step: tuple[int | str | None, ...] = ()
        request_id = None
        if interaction is not None:
            request_id = interaction.request.request_id
            if isinstance(interaction, McpInteraction):
                step = (interaction.position,)
            else:
                step = (interaction.index, interaction.question_index, interaction.editor)
        elif card is not None and isinstance(card.interaction, AsyncQuestionDraft):
            request_id = card.interaction.request.execution_id
            step = (card.interaction.question_index,)
        backend = self.backend
        return _InputTarget(
            backend,
            backend.thread_id if backend is not None else None,
            backend.receipt_id if backend is not None else None,
            interaction,
            request_id,
            step,
            self.selection,
            self.menu_handler,
            card,
            self.busy,
        )

    def _prepare_submission(self, draft: Document, *, card: bool = False) -> _Submission | None:
        target = self._input_target()
        raw = draft.text
        # Only the visible document can select shell or slash syntax. Expansion
        # supplies command arguments or literal input, never a command prefix.
        bang = raw.startswith("!")
        slash = raw.startswith("/")
        command = self.registry.lookup(raw) if slash else None
        text = raw if card else self.pastes.expand(raw)
        pending_task = self._input_task is not None and not self._input_task.done()
        if bang:
            self._validate_local_shell(text)
        if not card and self.inline.tokens(text):
            self.inline.compile(text)
            if bang or (command is not None and command.name != "steer"):
                raise ValueError("Attachments belong to prompts, not commands. Your draft is preserved.")
        if bang:
            return _Submission("shell", target, draft, text)
        if command is not None:
            name = command.name
            if name == "btw" and self._side_entry_blocked():
                raise ValueError(
                    "Finish the active interaction before opening a side question. Your draft is preserved."
                )
            goal_inspection = name == "goal" and text.strip() == "/goal"
            suspended_goal_command = target.interaction is not None and (goal_inspection or name == "goal-edit")
            if (
                (card or target.interaction or target.menu)
                and name not in _LOCAL_COMMANDS | {"review"}
                and not suspended_goal_command
            ):
                raise ValueError("Finish this interaction or /cancel first. Your input is preserved.")
            if not self.ready and name not in _LOCAL_COMMANDS:
                raise ValueError("Still preparing. Your draft is preserved; /help is available.")
            if pending_task and (card or name not in _LOCAL_COMMANDS | {"btw"}):
                raise ValueError("Finishing the previous action. Your input is preserved.")
            invocation = self.registry.parse(text, busy=target.busy)
            if name == "steer":
                if not self.can_steer:
                    raise ValueError("No running receipt accepts steering. Your draft is preserved.")
                return _Submission("steer", target, draft, invocation.arguments[0])
            return _Submission("command", target, draft, text, invocation=invocation)
        if card and target.busy:
            raise ValueError("Wait for the current action to finish before confirming an answer.")
        if pending_task or not self.ready:
            raise ValueError("Finishing the previous action. Your draft is preserved.")
        if not card and target.selection is not None and self.selector_focused and not raw.strip():
            text = target.selection.answer()
        if isinstance(target.interaction, McpInteraction):
            kind = "mcp"
        elif target.menu is not None:
            kind = "menu"
        elif target.interaction is not None:
            if target.busy:
                raise ValueError("Wait for the current action to finish before confirming an answer.")
            kind = "decision"
        elif not text.strip():
            return None
        elif target.busy:
            if not self.can_steer:
                raise ValueError("Still preparing or working. Your draft is preserved; /cancel stops active work.")
            kind = "steer"
        else:
            kind = "prompt"
        return _Submission(kind, target, draft, text, unmatched_slash=slash)

    def _submit_composer(self, buffer: Buffer) -> None:
        try:
            submission = self._prepare_submission(buffer.document)
        except ValueError as exc:
            self.emit(str(exc))
            return
        if submission is None:
            return
        if submission.invocation is not None and submission.invocation.command.name == "btw":
            if self._side_action is None or self._side_action.done():
                self._side_action = self.app.create_background_task(
                    self._dispatch_submission(submission, side_buffer=buffer)
                )
            return
        if submission.target.interaction is None and submission.target.menu is None:
            # Plain history recalls labels as text, never resurrects attachments.
            buffer.text = self.inline.display(submission.text)
            buffer.append_to_history()
        buffer.reset()
        if self._input_task is not None and not self._input_task.done():
            self.app.create_background_task(self._dispatch_submission(submission))
        else:
            self._input_task = asyncio.create_task(self._dispatch_submission(submission))

    def _bindings(self) -> KeyBindingsBase:
        keys = KeyBindings()

        @keys.add("enter")
        def submit(event: KeyPressEvent) -> None:
            if event.current_buffer.complete_state is not None:
                state = event.current_buffer.complete_state
                selected = state.current_completion
                token = event.current_buffer.document.text_before_cursor.rsplit(" ", 1)[-1]
                exact = any(item.text == token for item in state.completions)
                if selected is not None or not exact:
                    if selected is None:
                        event.current_buffer.complete_next()
                    event.current_buffer.complete_state = None
                    return
                event.current_buffer.complete_state = None
            self._submit_composer(event.current_buffer)

        selecting = Condition(lambda: self.selection is not None and self.selector_focused and not self.composer.text)

        @keys.add("up", filter=selecting)
        def select_previous(event: KeyPressEvent) -> None:
            assert self.selection is not None
            self.selection.move(-1)
            self._interaction_activity()

        @keys.add("down", filter=selecting)
        def select_next(event: KeyPressEvent) -> None:
            assert self.selection is not None
            self.selection.move(1)
            self._interaction_activity()

        @keys.add(" ", filter=selecting & Condition(lambda: self.selection is not None and self.selection.multiple))
        def select_multiple(event: KeyPressEvent) -> None:
            assert self.selection is not None
            self.selection.toggle()
            self._interaction_activity()

        @keys.add("c-space")
        def focus_region(event: KeyPressEvent) -> None:
            if self.selection is not None:
                self.selector_focused = not self.selector_focused

        @keys.add(
            "escape",
            filter=Condition(
                lambda: (
                    self.interaction is None
                    and self.menu_handler is None
                    and (self._input_task is None or self._input_task.done())
                )
            ),
        )
        def mouse_mode(event: KeyPressEvent) -> None:
            if event.current_buffer.complete_state is not None:
                event.current_buffer.cancel_completion()
            else:
                self.mouse = not self.mouse

        @keys.add(
            "escape",
            filter=Condition(
                lambda: (
                    self.interaction is not None
                    or self.menu_handler is not None
                    or (self._input_task is not None and not self._input_task.done())
                )
            ),
        )
        def back(event: KeyPressEvent) -> None:
            if self._async_question_picker:
                self._close_async_questions()
                return
            if self.busy or (self._input_task is not None and not self._input_task.done()):
                event.app.create_background_task(self.cancel())
                return
            event.app.create_background_task(self.cancel())

        @keys.add(
            "c-g", filter=Condition(lambda: self.ready and self.interaction is None and self.menu_handler is None)
        )
        def external_editor(event: KeyPressEvent) -> None:
            if self._editor_task is not None and not self._editor_task.done():
                return
            editor = self._editor_task = event.app.create_background_task(self._edit_prompt())
            application_done = event.app.future
            assert application_done is not None

            def cancel_editor(future: asyncio.Future[Any]) -> None:
                # Application.run_async waits for in_terminal() before cancelling
                # background tasks. Cancel at its completion signal instead, so
                # editor cleanup can release that handoff and shutdown can finish.
                editor.cancel()

            application_done.add_done_callback(cancel_editor)
            editor.add_done_callback(lambda task: application_done.remove_done_callback(cancel_editor))

        @keys.add("c-j")
        @keys.add("escape", "enter")
        def newline(event: KeyPressEvent) -> None:
            event.current_buffer.insert_text("\n")

        @keys.add("c-c")
        def interrupt(event: KeyPressEvent) -> None:
            if self._async_question_picker:
                self._close_async_questions()
                return
            if (
                self.busy
                or self.interaction is not None
                or self.menu_handler is not None
                or (self._input_task is not None and not self._input_task.done())
            ):
                self._last_interrupt = float("-inf")
                event.app.create_background_task(self.cancel())
            else:
                now = time.monotonic()
                if now - self._last_interrupt <= 2:
                    self.status.state = "closing"
                    event.app.exit()
                    return
                event.current_buffer.reset()
                self._draft_generation += 1
                self._last_interrupt = now
                self.emit("Press Ctrl+C again within 2 seconds to exit. Draft cleared.")

        @keys.add("c-d")
        def eof(event: KeyPressEvent) -> None:
            if event.current_buffer.text:
                event.current_buffer.delete()
            elif self.images:
                self.emit("Files are still attached. /quit exits; Ctrl+C clears this draft.")
            else:
                event.app.exit()

        @keys.add(
            "f6",
            filter=Condition(
                lambda: (self.interaction is not None or self.mcp_input is not None) and self.question_card is None
            ),
        )
        def extend_interaction(event: KeyPressEvent) -> None:
            self._interaction_activity(manual=True)

        @keys.add("f2")
        def toggle_tasks(event: KeyPressEvent) -> None:
            self.renderer.tasks.expanded = not self.renderer.tasks.expanded
            event.app.invalidate()

        @keys.add(Keys.BracketedPaste)
        def paste_text(event: KeyPressEvent) -> None:
            pasted = self.inline.external_text(event.data)
            if self.interaction is None and self.menu_handler is None:
                pasted = self.pastes.insert(pasted)
            else:
                pasted = pasted.replace("\r\n", "\n").replace("\r", "\n")
            if event.current_buffer.selection_state is not None:
                event.current_buffer.cut_selection()
            event.current_buffer.insert_text(pasted)
            if len(event.data) > 1000:
                self.emit("Long paste folded. Alt+E expands it for editing; Backspace removes the block.")

        @keys.add("escape", "e")
        def expand_pastes(event: KeyPressEvent) -> None:
            text = self.pastes.expand(event.current_buffer.text)
            event.current_buffer.document = Document(text, len(text))

        @keys.add("backspace")
        def delete_before(event: KeyPressEvent) -> None:
            buffer = event.current_buffer
            if buffer.selection_state is not None:
                buffer.cut_selection()
                return
            buffer.delete_before_cursor(self.pastes.deletion(buffer.text, buffer.cursor_position, backward=True))

        @keys.add("delete")
        def delete_after(event: KeyPressEvent) -> None:
            buffer = event.current_buffer
            if buffer.selection_state is not None:
                buffer.cut_selection()
                return
            buffer.delete(self.pastes.deletion(buffer.text, buffer.cursor_position, backward=False))

        @keys.add("c-v", save_before=lambda event: False)
        @keys.add("escape", "v", save_before=lambda event: False)
        def paste_image(event: KeyPressEvent) -> None:
            self.start_clipboard()

        @keys.add("c-o")
        def toggle(event: KeyPressEvent) -> None:
            self.status.mode_explicit = True
            self.status.mode = "detailed" if self.status.mode == "concise" else "concise"
            self.renderer.transcript.detailed = self.status.mode == "detailed"
            self.renderer.transcript.dirty = True

        @keys.add("pageup")
        def page_up(event: KeyPressEvent) -> None:
            self.view.scroll(-max(1, self.view.height - 2))

        @keys.add("pagedown")
        def page_down(event: KeyPressEvent) -> None:
            self.view.scroll(max(1, self.view.height - 2))

        @keys.add("c-end")
        def latest(event: KeyPressEvent) -> None:
            self.view.latest()

        @keys.add("c-t")
        def history(event: KeyPressEvent) -> None:
            self.open_history()

        question_inspection_keys = KeyBindings()
        question_inspection_keys.add("c-t")(history)
        question_inspection_keys.add("c-o")(toggle)
        browser_keys = KeyBindings()

        @browser_keys.add("c-t")
        @browser_keys.add("q")
        @browser_keys.add("escape")
        @browser_keys.add("c-c")
        def close_history(event: KeyPressEvent) -> None:
            self.close_history()

        @browser_keys.add("up")
        @browser_keys.add("pageup")
        @browser_keys.add("down")
        @browser_keys.add("pagedown")
        def history_scroll(event: KeyPressEvent) -> None:
            browser = self.history_browser
            if browser is not None:
                key = event.key_sequence[-1].key
                amount = max(1, browser.view.height - 2) if key in {"pageup", "pagedown"} else 1
                event.app.create_background_task(browser.scroll(-amount if key in {"up", "pageup"} else amount))

        @browser_keys.add("home")
        def history_top(event: KeyPressEvent) -> None:
            if self.history_browser is not None:
                self.history_browser.view.scroll(-len(self.history_browser.view.transcript.rows))

        @browser_keys.add("end")
        def history_latest(event: KeyPressEvent) -> None:
            if self.history_browser is not None:
                event.app.create_background_task(self.history_browser.navigate())

        @browser_keys.add("c-o")
        def history_detail(event: KeyPressEvent) -> None:
            if self.history_browser is not None:
                transcript = self.history_browser.view.transcript
                transcript.detailed = not transcript.detailed
                transcript.dirty = True

        question_shortcuts = KeyBindings()

        # Bind the full Alt chord in every view so its Escape cannot cancel a
        # blocking card or close history/resume when the shortcut is unavailable.
        @question_shortcuts.add("f3", save_before=lambda event: False)
        @question_shortcuts.add("escape", "q", save_before=lambda event: False)
        def open_questions(event: KeyPressEvent) -> None:
            if self._input_task is not None and not self._input_task.done():
                return
            if self.history_browser is not None or self.resume_browser is not None:
                return
            card = self.question_card
            if self._async_question_picker or (
                card is not None and isinstance(card.interaction, AsyncQuestionDraft) and not card.settling
            ):
                self._close_async_questions()
                return
            self._open_async_questions()

        return merge_key_bindings(
            [
                ConditionalKeyBindings(
                    keys,
                    filter=Condition(
                        lambda: (
                            self.question_card is None
                            and self.history_browser is None
                            and self.resume_browser is None
                            and not self._show_side()
                        )
                    ),
                ),
                ConditionalKeyBindings(browser_keys, filter=Condition(lambda: self.history_browser is not None)),
                ConditionalKeyBindings(
                    question_inspection_keys,
                    filter=Condition(
                        lambda: (
                            self.question_card is not None and self.history_browser is None and not self._show_side()
                        )
                    ),
                ),
                ConditionalKeyBindings(
                    DynamicKeyBindings(lambda: self.question_card.bindings if self.question_card else KeyBindings()),
                    filter=Condition(
                        lambda: (
                            self.question_card is not None and self.history_browser is None and not self._show_side()
                        )
                    ),
                ),
                question_shortcuts,
            ]
        )

    def _side_bindings(self) -> KeyBindings:
        side_keys = KeyBindings()

        @side_keys.add("enter")
        def submit_side(event: KeyPressEvent) -> None:
            buffer = event.current_buffer
            if buffer.complete_state is not None:
                if buffer.complete_state.current_completion is None:
                    buffer.complete_next()
                buffer.complete_state = None
                return
            text = buffer.text
            command = text.strip()
            parts = command.split(maxsplit=1)
            if command == "/back":
                self._schedule_side_action("close")
            elif command == "/help":
                self.side_view.notice(self.side_view.help())
                buffer.reset()
            elif command == "/copy":
                side = self.side_view.side
                answer = (
                    next(
                        (
                            message.text
                            for message in reversed(side.messages)
                            if message.role == "assistant" and message.text
                        ),
                        "",
                    )
                    if side
                    else ""
                )
                if answer:
                    event.app.clipboard.set_data(ClipboardData(answer))
                self.side_view.notice("Answer copied." if answer else "No answer to copy yet.")
                buffer.reset()
            elif parts and parts[0] in {"/new", "/btw"}:
                if self.side_view.side and self.side_view.side.turn_id:
                    self.side_view.notice("Stop the current side answer first with Esc or Ctrl+C.")
                else:
                    self._schedule_side_action("fresh", parts[1] if len(parts) > 1 else "")
            elif command:
                self._schedule_side_action("send", text)

        @side_keys.add("escape")
        def side_escape(event: KeyPressEvent) -> None:
            if event.current_buffer.complete_state is not None:
                event.current_buffer.cancel_completion()
            elif self.side_view.side and self.side_view.side.turn_id:
                self._schedule_side_action("cancel")
            else:
                self._schedule_side_action("close")

        @side_keys.add("c-d")
        def side_eof(event: KeyPressEvent) -> None:
            if event.current_buffer.text:
                event.current_buffer.delete()
            else:
                self._schedule_side_action("close")

        @side_keys.add("c-c")
        def stop_side(event: KeyPressEvent) -> None:
            self._schedule_side_action("cancel")

        @side_keys.add("c-j")
        @side_keys.add("escape", "enter")
        def side_newline(event: KeyPressEvent) -> None:
            event.current_buffer.insert_text("\n")

        @side_keys.add("pageup")
        @side_keys.add("pagedown")
        def side_scroll(event: KeyPressEvent) -> None:
            direction = -1 if event.key_sequence[-1].key == "pageup" else 1
            self.side_view.view.scroll(direction * max(1, self.side_view.view.height - 2))

        return side_keys

    def open_resume(self) -> None:
        if self.backend is None or self.resume_browser is not None:
            return
        if self.busy or self.interaction is not None or self.menu_handler is not None:
            raise ValueError("Finish active work or /cancel before browsing sessions.")

        async def resume(thread_id: str) -> None:
            async def switch() -> str:
                result = await self._resume(thread_id)
                self.close_resume()
                return result

            def failed(exc: Exception) -> None:
                browser.message = f"{exc} · F5 refreshes"

            self.launch(switch(), discard_images=True, on_error=failed)
            if self.job is not None:
                await self.job

        browser = ResumeBrowser(self.backend, self.app, resume, self.close_resume, self.open_history)
        self.resume_browser = browser
        self.app.layout.update_parents_relations()
        self.app.layout.focus(browser.search)
        self.app.create_background_task(browser.initialize())
        self.app.invalidate()

    def close_resume(self) -> None:
        if self.resume_browser is not None:
            self.resume_browser.shutdown()
            self.resume_browser = None
            self.app.layout.focus(self.composer)
            self.app.invalidate()

    def open_history(self, thread_id: str | None = None) -> None:
        if self.history_browser is not None:
            return
        if self.backend is None:
            return
        thread_id = thread_id or self.backend.thread_id
        if thread_id is None:
            self.emit("No saved messages yet.")
            return
        backend = self.backend

        async def load(cursor: str | None, continuation_id: str | None):
            return await backend.app.get_thread_transcript(
                thread_id=thread_id,
                cursor=cursor,
                expected_continuation_id=continuation_id,
                limit=50,
            )

        browser = HistoryBrowser(self.status, load, self.app.invalidate)
        browser.renderer.transcript.theme = self.renderer.transcript.theme
        self.history_browser = browser
        self.history_window.content = browser.view
        self.app.layout.focus(browser.view)
        self.app.create_background_task(browser.navigate())
        self.app.invalidate()

    def close_history(self) -> None:
        if self.history_browser is not None:
            self.history_browser.close()
            self.history_browser = None
            if self.question_card is not None:
                self.app.layout.focus(
                    self.question_card.editor if self.question_card.editing else self.question_card.control
                )
            else:
                self.app.layout.focus(self.resume_browser.search if self.resume_browser else self.composer)
            self.app.invalidate()

    def _restore_resumed_history(self) -> None:
        assert self.backend is not None
        page = self.backend.resumed_transcript
        if page is None:
            return
        from .history import restore_transcript

        renderer = StreamRenderer(self.status)
        renderer.transcript.theme = resolve_theme(self.status.theme)
        renderer.transcript.detailed = self.status.mode == "detailed"
        try:
            restore_transcript(renderer, page)
        except BaseException:
            renderer.transcript.close()
            raise
        self.renderer.transcript.close()
        self.renderer = renderer
        self.view.transcript = renderer.transcript
        self.view.latest()
        self.backend.resumed_transcript = None

    async def _resume(self, selected: str) -> str:
        assert self.backend is not None
        result = await self.backend.resume(selected)
        self._restore_resumed_history()
        await self._refresh_async_questions()
        for notice in self.status.notices:
            self.emit(notice)
        self.status.notices.clear()
        return result

    async def run(self, backend: SessionBackend, *, terminal_task: asyncio.Task[None] | None = None) -> None:
        self.backend = backend
        self._restore_resumed_history()
        self.renderer.transcript.theme = resolve_theme(self.status.theme)
        self.renderer.transcript.dirty = True
        self.app.style = self._style()
        self.status.state = "preparing"
        self.emit(
            f"Harness UI · {self.directory}\n{self.status.agent} · /agent to switch · /help for commands\nEnter sends a message or guides active work. !command runs on this host."
        )
        if not local_sandbox_supported():
            self.emit(WINDOWS_EXECUTION_NOTICE)
        for notice in self.status.notices:
            self.emit(notice)
        self.status.notices.clear()
        await self._activate_decisions()
        await self._refresh_async_questions()
        from a13n_harness_ui.errors import ThreadError

        try:
            self.registry.set_skills(await backend.skill_catalog())
        except ThreadError as exc:
            if exc.code != "skill_catalog_preparing":
                raise
            self.registry.set_skills(None)
            self.emit("Skills are preparing; completion is temporarily unavailable.")
        self.registry.thinking_choices = tuple((item.value, item.description) for item in backend.thinking_choices())
        if backend.thread_id is not None:
            self.renderer.tasks.restore(await backend.app.thread_tasks(thread_id=backend.thread_id))
            await self._load_notes()
        self.ready = True
        self.status.state = "waiting for you" if self.interaction is not None else self.status.idle_state
        self.app.invalidate()
        flusher = self.app.create_background_task(self._flusher())
        activity_refresher = self.app.create_background_task(self._activity_refresher())
        mcp_watcher = self.app.create_background_task(self._watch_mcp_inputs())
        background_watcher = self.app.create_background_task(self._watch_background_runs())
        loop = asyncio.get_running_loop()
        previous_handler = loop.get_exception_handler()

        def terminal_failure(loop: asyncio.AbstractEventLoop, context: dict[str, Any]) -> None:
            lost_task = (
                context.get("message") == "Task was destroyed but it is pending!"
                and context.get("exception") is None
                and isinstance(context.get("task"), asyncio.Task)
            )
            error = context.get("exception")
            if not isinstance(error, BaseException):
                error = RuntimeError(str(context.get("message", "Terminal background task failed")))
            if lost_task:
                message = pending_task_warning(error, session_id=self.status.session_id, context=context)
            else:
                message = exception_report(
                    error,
                    session_id=self.status.session_id,
                    phase="terminal event loop",
                    request=self.request,
                    directory=self.directory,
                    loop_context=context,
                )

            def present() -> None:
                if self.closing or not self.app.is_running or self.app.is_done:
                    return
                if lost_task:
                    self.emit(message)
                else:
                    self.app.exit(exception=RuntimeError(message))

            # GC may report a lost task from another thread, or during rendering.
            # Capture its locations now, but never re-enter the terminal renderer.
            loop.call_soon_threadsafe(present)

        loop.set_exception_handler(terminal_failure)
        try:
            with patch_stdout():
                if terminal_task is None:
                    terminal_task = asyncio.create_task(self.app.run_async(set_exception_handler=False))
                try:
                    await asyncio.shield(terminal_task)
                except asyncio.CancelledError:
                    # Application teardown is cancellable. Start shutdown once,
                    # then let its editor finish before terminal input detaches.
                    if not self.app.is_done:
                        terminal_task.cancel()
                    with CancelScope(shield=True):
                        while not terminal_task.done():
                            try:
                                await asyncio.shield(terminal_task)
                            except asyncio.CancelledError:
                                pass
                    with suppress(asyncio.CancelledError):
                        terminal_task.result()
                    raise
        except BaseException:
            # An App failure may leave its receipt unsettled. Stop the UI waiter
            # so cleanup can reach the App, which still owns the actual Run.
            if self.job is not None:
                self.job.cancel()
            raise
        finally:
            loop.set_exception_handler(previous_handler)
            self.closing = True
            self.close_history()
            self.close_resume()
            self._detach_side()
            with CancelScope(shield=True):
                await self.cancel()
                if self._input_task is not None and not self._input_task.done():
                    self._input_task.cancel()
                    await asyncio.gather(self._input_task, return_exceptions=True)
                if self.job is not None:
                    with suppress(asyncio.CancelledError):
                        await self.job
                if self._clipboard_task is not None:
                    self._clipboard_task.cancel()
                    await asyncio.gather(self._clipboard_task, return_exceptions=True)
                flusher.cancel()
                activity_refresher.cancel()
                mcp_watcher.cancel()
                background_watcher.cancel()
                await asyncio.gather(
                    flusher, activity_refresher, mcp_watcher, background_watcher, return_exceptions=True
                )
                self.renderer.finish()
                self.renderer.transcript.close()
                self.backend = None

    async def cancel(self) -> None:
        if not self.closing and (
            self._async_question_picker
            or (self.question_card is not None and isinstance(self.question_card.interaction, AsyncQuestionDraft))
        ):
            self._close_async_questions()
            return
        if self.mcp_input is not None and not self.closing:
            await self._answer_mcp_input("cancel")
            return
        if self.interaction is not None and not self.busy and self.interaction.back():
            if self.interaction.expired:
                self._finish_decision(self.interaction.expire())
            else:
                self._finish_decision(None)
            return
        if (
            self._input_task is not None
            and self._input_task is not asyncio.current_task()
            and not self._input_task.done()
        ):
            self._input_task.cancel()
            await asyncio.gather(self._input_task, return_exceptions=True)
            self.emit("Action cancelled. Completed writes are not rolled back; preview current state before retry.")
        if self.backend is not None and not self.busy:
            await self.backend.cancel()
        if (self.interaction is not None or self.menu_handler is not None) and not self.busy:
            self.interaction = None
            self.menu_handler = None
            self._restore_draft()
            self.status.state = self.status.idle_state
            self.emit(
                "Interaction cancelled. Completed writes are retained; pending decisions remain unapproved. /status reopens decisions."
            )
            return
        if not self.busy:
            return
        self.status.state = "cancelling"
        self.app.invalidate()
        if self.job_kind == "run" and self.backend is not None:
            await self.backend.cancel()
        elif self.job is not None:
            self.job.cancel()

    def launch(
        self,
        operation: Coroutine[Any, Any, str],
        *,
        kind: str = "command",
        failure_input: str | None = None,
        discard_images: bool = False,
        on_error: Callable[[Exception], None] | None = None,
    ) -> None:
        if self.busy:
            operation.close()
            self.emit("Still working. Use /cancel first.")
            return
        generation = self._draft_generation
        failure_draft = self.composer.buffer.document if self.inline.tokens(self.composer.text) else None
        self.job_kind = kind
        self.status.state = "working" if kind == "run" else kind
        self.status.started = time.monotonic()
        if kind == "run":
            self.renderer.assistant_seen = False
            self.renderer.gap = False

        async def execute() -> None:
            try:
                result = await operation
                if discard_images and self._draft_generation == generation:
                    buffer = self.composer.buffer
                    assert isinstance(buffer, AttachmentBuffer)
                    for token in self.inline.tokens(buffer.text):
                        buffer.replace_token(token, "")
                    # A confirmed conversation switch cannot undo attachments into
                    # a different Thread. Preserve any unrelated authored text.
                    buffer.reset(document=buffer.document)
                    self._draft_generation += 1
                if result:
                    self.emit(result)
            except asyncio.CancelledError:
                if kind != "local shell":
                    self.emit("Cancelled. Deferred requests remain unapproved.")
            except Exception as exc:
                from a13n_harness_ui.errors import HarnessUiError

                self.emit(
                    f"Error: {exc}"
                    if isinstance(exc, (ValueError, HarnessUiError))
                    else exception_report(
                        exc,
                        session_id=self.status.session_id,
                        phase=kind,
                        request=self.request,
                        directory=self.directory,
                    )
                )
                if on_error is not None:
                    on_error(exc)
                if failure_input is not None:
                    self._restore_rejected_command(failure_input, generation, draft=failure_draft)
            finally:
                self.renderer.finish()
                if self.status.started is not None:
                    self.status.elapsed = time.monotonic() - self.status.started
                self.status.started = None
                self.status.state = self.status.idle_state
                try:
                    await self._activate_decisions()
                    await self._refresh_async_questions()
                    if self.backend is not None and not self.closing:
                        self.registry.set_skills(await self.backend.skill_catalog())
                        self.registry.thinking_choices = tuple(
                            (item.value, item.description) for item in self.backend.thinking_choices()
                        )
                        if self.backend.thread_id is not None:
                            self.renderer.tasks.restore(
                                await self.backend.app.thread_tasks(thread_id=self.backend.thread_id)
                            )
                            await self._load_notes()
                        else:
                            self.renderer.tasks.tasks.clear()
                except Exception as exc:
                    self.emit(f"Could not load pending decisions: {exc}. /status retries.")
                await self.flush()
                if kind == "run" and self.interaction is None and not self.closing:
                    self.bell()

        self.job = asyncio.create_task(execute())

    def _restore_rejected_command(self, text: str, generation: int, *, draft: Document | None = None) -> None:
        draft = draft or Document(text, len(text))
        if not self.composer.text and self._draft_generation == generation:
            self.composer.buffer.document = draft
        else:
            self._recoverable = draft
            self.emit("Input was not confirmed. /recover restores its draft; no automatic retry occurred.")

    def _validate_local_shell(self, text: str) -> None:
        validate_local_shell_support()
        if not text[1:].strip():
            raise ValueError("Usage: !command — run a command on this host, outside the model Sandbox.")
        if (
            self.busy
            or not self.ready
            or any(
                value is not None for value in (self.interaction, self.mcp_input, self.menu_handler, self.question_card)
            )
        ):
            raise ValueError(
                "Finish active work or /cancel before running a local shell command. Your draft is preserved."
            )
        if (
            self._input_task is not None
            and self._input_task is not asyncio.current_task()
            and not self._input_task.done()
        ):
            raise ValueError("Finishing the previous action. Your draft is preserved.")

    async def _local_shell(self, command: str) -> str:
        await run_local_shell(command, self.directory, self.renderer.local_shell)
        return ""

    async def _dispatch_submission(
        self, submission: _Submission, *, preserve_card: bool = False, side_buffer: Buffer | None = None
    ) -> None:
        target, draft, text = submission.target, submission.draft, submission.text
        if (
            self.closing
            or self.history_browser is not None
            or self.resume_browser is not None
            or not target.matches(self._input_target())
            or (side_buffer is not None and self._side_entry_blocked())
        ):
            if not preserve_card and side_buffer is None and draft.text:
                self._recoverable = draft
                self.emit("The input target changed. Nothing was sent. /recover restores your draft.")
            else:
                self.emit("The input target changed. Nothing was sent.")
            return
        generation = self._draft_generation
        if submission.unmatched_slash:
            self.emit("No matching command; treating the original input as plain text.")
        if submission.kind == "steer":
            assert target.backend is not None and target.receipt is not None
            self._sending_draft = draft
            self._draft_generation += 1
            generation = self._draft_generation
            try:
                if not self.can_steer:
                    raise ValueError("No running receipt accepts steering. Your guidance was not sent.")
                prompt = self.inline.compile(text)
                result = await target.backend.steer(
                    prompt,
                    receipt_id=target.receipt,
                    skill_references=self.registry.skill_references(prompt),
                )
                self.emit(result)
            except asyncio.CancelledError:
                self._restore_rejected_command(text, generation, draft=draft)
                raise
            except Exception as exc:
                self.emit(str(exc))
                self._restore_rejected_command(text, generation, draft=draft)
            finally:
                self._sending_draft = None
        elif submission.kind == "shell":
            try:
                self._validate_local_shell(text)
            except ValueError as exc:
                self.emit(str(exc))
                self._restore_rejected_command(text, generation, draft=draft)
                return
            self.launch(self._local_shell(text[1:]), kind="local shell", failure_input=text)
        elif submission.kind == "command":
            invocation = submission.invocation
            assert invocation is not None
            if invocation.command.name == "goal":
                self._submitted_draft = draft
            try:
                self.emit(f"Command accepted: /{invocation.command.name}")
                await self.command(invocation)
                if side_buffer is not None and side_buffer.document == draft:
                    side_buffer.reset()
            except Exception as exc:
                if preserve_card and self.question_card is target.card and target.card is not None:
                    target.card.error = str(exc)
                else:
                    self.emit(str(exc))
                    if side_buffer is None:
                        self._restore_rejected_command(text, generation, draft=draft)
            finally:
                if self._submitted_draft is draft:
                    self._submitted_draft = None
        elif submission.kind == "mcp":
            await self._answer_mcp_input(text, draft=draft)
        elif submission.kind == "menu":
            await self.menu_answer(text, draft=draft)
        elif submission.kind == "decision":
            await self.decision_answer(text, draft=draft if not preserve_card else None)
        elif target.backend is None:
            self.emit("Still preparing. No prompt was sent.")
            self._restore_rejected_command(text, generation, draft=draft)
        else:
            self._submitted_draft = draft
            try:
                self.send_prompt(text)
            finally:
                self._submitted_draft = None
        self._retain_draft_tokens()

    def _retain_draft_tokens(self) -> None:
        retained = tuple(
            document.text
            for document in (self._saved_draft, self._recoverable, self._submitted_draft, self._sending_draft)
            if document is not None
        ) + tuple(
            text
            for insertion in self._pending_attachments.values()
            for text in (insertion.before.text, insertion.after.text)
        )
        self.pastes.retain((self.composer.text, *retained))
        self.inline.retain((self.composer.text, *self.clipboard.texts, *retained))

    @property
    def images(self) -> tuple[AttachmentUpload, ...]:
        return self.inline.uploads(self.composer.text)

    def insert_attachments(self, incoming: tuple[AttachmentUpload, ...]) -> None:
        add_images(self.images, incoming)
        buffer = self.composer.buffer
        assert isinstance(buffer, AttachmentBuffer)
        tokens = ""
        for upload in incoming:
            token = self.inline.reserve()
            self.inline.values[token].upload = upload
            tokens += token
        buffer.insert_attachment(tokens)

    def _begin_attachment(self) -> tuple[AttachmentInsertion, int] | None:
        if self.interaction is not None or self.selection is not None or self.question_card is not None:
            self.emit("Attachments belong to conversation drafts. Finish or cancel this interaction first.")
            return None
        buffer = self.composer.buffer
        assert isinstance(buffer, AttachmentBuffer)
        try:
            token = self.inline.reserve()
            insertion = buffer.insert_attachment(token)
            self._pending_attachments[token] = insertion
            return insertion, self._draft_generation
        except ValueError as exc:
            self.emit(str(exc))
            return None

    async def acquire_images(
        self, path: str | None = None, *, anchor: tuple[AttachmentInsertion, int] | None = None
    ) -> None:
        anchor = anchor or self._begin_attachment()
        if anchor is None:
            return
        insertion, generation = anchor
        token = insertion.token
        entry = self.inline.values[token]
        try:
            incoming = await asyncio.to_thread(
                lambda: (
                    (read_attachment((self.directory / Path(path).expanduser()).resolve()),)
                    if path
                    else clipboard_images()
                )
            )
            if not incoming:
                buffer = self.composer.buffer
                assert isinstance(buffer, AttachmentBuffer)
                buffer.discard_insertion(insertion)
                self.clipboard.discard_insertion(insertion)
                if self._saved_draft is not None:
                    self._saved_draft = insertion.revert(self._saved_draft)
                if self._recoverable is not None:
                    self._recoverable = insertion.revert(self._recoverable)
                if self._submitted_draft is not None:
                    self._submitted_draft = insertion.revert(self._submitted_draft)
                if self._sending_draft is not None:
                    self._sending_draft = insertion.revert(self._sending_draft)
                self.inline.values.pop(token, None)
                return
            saved = self._saved_draft
            saved_anchor = saved is not None and token in saved.text and token in self._question_draft_attachments
            active_anchor = token in self.composer.text and (
                generation == self._draft_generation or token in self._question_draft_attachments
            )
            if self.closing or not (saved_anchor or active_anchor):
                raise ValueError("Image paste discarded because its draft changed. Paste again to attach here.")
            draft_text = saved.text if saved_anchor and saved is not None else self.composer.text
            add_images(self.inline.uploads(draft_text), incoming)
            entry.upload = incoming[0]
            replacement = token
            for upload in incoming[1:]:
                extra = self.inline.reserve()
                self.inline.values[extra].upload = upload
                replacement += extra
            if saved_anchor and saved is not None:
                self._saved_draft = replace_document_token(saved, token, replacement)
            else:
                buffer = self.composer.buffer
                assert isinstance(buffer, AttachmentBuffer)
                buffer.replace_token(token, replacement)
        except asyncio.CancelledError:
            entry.error = "Image paste cancelled."
            raise
        except Exception as exc:
            entry.error = str(exc)
            self.emit(f"File not attached: {exc}")
        finally:
            self._pending_attachments.pop(token, None)
            self._question_draft_attachments.discard(token)
            self.app.invalidate()

    def start_clipboard(self) -> None:
        if self._clipboard_task is not None and not self._clipboard_task.done():
            self.emit("Still reading the clipboard.")
            return
        anchor = self._begin_attachment()
        if anchor is not None:
            self._clipboard_task = asyncio.create_task(self.acquire_images(anchor=anchor))

    def send_prompt(self, text: str, *, goal: bool = False) -> None:
        assert self.backend is not None
        if self.busy:
            draft = self._submitted_draft or Document(text, len(text))
            if not self.composer.text:
                self.composer.buffer.document = draft
            else:
                self._recoverable = draft
            self.emit("The active operation changed. Draft restored or available through /recover; send explicitly.")
            return
        source_id = f"input_{uuid4().hex}"
        try:
            prompt = self.inline.compile(text, source_id)
        except ValueError as exc:
            self.emit(str(exc))
            if not self.composer.text:
                self.composer.buffer.document = self._submitted_draft or Document(text, len(text))
            return
        draft = self._submitted_draft or Document(text, len(text))
        self._submitted_draft = None
        self._sending_draft = draft
        self._draft_generation += 1
        accepted = False

        def admitted() -> None:
            nonlocal accepted
            accepted = True
            self._sending_draft = None
            self._recoverable = None

        self.renderer.local_input(source_id, prompt.display_text, preview_skill_ranges(prompt, self.registry))
        self.app.invalidate()
        execution = self.backend.execute(
            self.renderer,
            prompt=prompt,
            flush=self.flush,
            admitted=admitted,
            skill_references=self.registry.skill_references(prompt),
            mode="goal" if goal else "normal",
        )

        async def send() -> str:
            try:
                return await execution
            finally:
                if not accepted:
                    self.emit("Input was not admitted; draft restored or available through /recover.")
                    if not self.composer.text and not self.images and self._saved_draft is None:
                        self.composer.buffer.document = draft
                        self._draft_generation += 1
                    else:
                        self._recoverable = draft
                        self.emit("Prompt was not admitted. /recover restores it; no automatic retry occurred.")
                if self._sending_draft is draft:
                    self._sending_draft = None

        self.view.latest()
        self.launch(send(), kind="run")

    def open_menu(
        self,
        title: str,
        choices: tuple[Choice, ...],
        handler: Callable[[str | tuple[str, ...]], Awaitable[None]],
        *,
        multiple: bool = False,
        explicit: bool = False,
        announce: bool = True,
    ) -> None:
        self._save_draft()
        self.menu_title = title
        self.menu_handler = handler
        self.selection = Selection(choices, multiple=multiple, cursor=-1 if explicit else 0)
        if announce:
            self.status.state = "selecting"
            self.emit(title)

    async def menu_answer(self, text: str, *, draft: Document | None = None) -> None:
        selection, handler = self.selection, self.menu_handler
        assert selection is not None and handler is not None
        generation = self._draft_generation
        try:
            value = resolve_choice(
                text, tuple(choice.value for choice in selection.choices), multiple=selection.multiple
            )
            values = (value,) if isinstance(value, str) else value
            if any(item not in {choice.value for choice in selection.choices} for item in values):
                raise ValueError("Choose one of the listed options, or /cancel.")
        except ValueError as exc:
            self.emit(str(exc))
            self._restore_rejected_command(text, generation, draft=draft)
            return
        backend = self.backend
        self.menu_handler = None
        self.selection = None

        def still_owns_draft() -> bool:
            # A valid menu handler may launch work. That does not transfer the
            # saved draft; a replacement interaction or restoration does.
            return (
                self.backend is backend
                and self._draft_generation == generation
                and all(
                    owner is None for owner in (self.menu_handler, self.interaction, self.mcp_input, self.question_card)
                )
            )

        try:
            await handler(value)
        except asyncio.CancelledError:
            if still_owns_draft():
                self._restore_draft()
            raise
        except Exception as exc:
            self.emit(f"Action failed: {exc}. Retry explicitly or /cancel; completed publications are not rolled back.")
            if still_owns_draft():
                self.menu_handler, self.selection = handler, selection
                self._restore_rejected_command(text, generation, draft=draft)
        else:
            if still_owns_draft():
                self._restore_draft()

    def offer_import(self) -> None:
        async def product(value: str | tuple[str, ...]) -> None:
            if value == "skip":
                self.emit("Import skipped. /import can migrate subagents later.")
                return
            assert isinstance(value, str)

            async def scope(selected: str | tuple[str, ...]) -> None:
                assert isinstance(selected, str) and self.backend is not None
                choices, preview = await self.backend.import_choices(value, selected)
                self.emit(preview)
                if not choices:
                    self.emit(
                        "No importable definitions in this scope. Existing files were not changed. /import tries another source."
                    )
                    return

                async def candidates(names: str | tuple[str, ...]) -> None:
                    chosen = (names,) if isinstance(names, str) else names

                    async def confirm(answer: str | tuple[str, ...]) -> None:
                        if answer == "yes":
                            assert self.backend is not None
                            self.emit(await self.backend.import_and_enroll(chosen))
                        else:
                            self.emit("Import skipped. Previously published configuration remains saved.")

                    self.open_menu(
                        "Import and enable "
                        + ", ".join(chosen)
                        + "? Model/tools inherit; definitions and Agent roster are separate no-clobber publications.",
                        (Choice("no", "Do not import"), Choice("yes", "Import and enable on the selected Agent")),
                        confirm,
                        explicit=True,
                    )

                self.open_menu(
                    "Select subagents to import (preview and diagnostics above)", choices, candidates, multiple=True
                )

            self.open_menu(
                f"Scan {value} definitions in which scope? Account stores are not imported.",
                (
                    Choice("project", "This project", str(self.directory)),
                    Choice("user", "User definitions", "Selected product's agents only"),
                ),
                scope,
            )

        self.open_menu(
            "Optional subagent migration",
            (
                Choice("skip", "Skip", "No external files scanned"),
                Choice("codex", "Codex", "Import definitions; inherit parent model and tools"),
                Choice("claude-code", "Claude Code", "Import definitions; inherit parent model and tools"),
            ),
            product,
        )

    async def decision_answer(self, text: str, *, draft: Document | None = None) -> None:
        if self.backend is None or self.interaction is None:
            return
        generation = self._draft_generation
        try:
            response = self.interaction.accept(text)
            if response == "review":
                self.launch(self.backend.review(self.interaction.request.request_id), kind="review")
            else:
                assert not isinstance(response, str)
                self._finish_decision(response)
        except (ValueError, TypeError) as exc:
            if self.question_card is not None:
                self.question_card.error = f"Answer not submitted: {exc}"
                self.question_card.top = len(self.question_card.rows(self.app.output.get_size().columns))
            else:
                self.emit(f"Answer not submitted: {exc}")
                self._restore_rejected_command(text, generation, draft=draft)

    def _finish_decision(self, response: ThreadDeferredResponse | None) -> None:
        assert self.backend is not None and self.interaction is not None
        if response is None:
            self.selection = self.interaction.selection()
            self.composer.buffer.reset()
            self._emit_decision()
        else:
            self.interaction = None
            self._restore_draft()
            self.launch(self.backend.execute(self.renderer, response=response, flush=self.flush), kind="run")

    async def _goal_command(self, name: str, *, save_only: bool) -> None:
        backend = self.backend
        thread_id = backend.thread_id if backend is not None else None
        if backend is None or thread_id is None:
            self.emit("No Goal. Use /goal <task description> to start one.")
            return
        detail = await backend.app.get_thread(thread_id)
        operation = await backend.app.active_root_operation(thread_id)
        goal = operation.goal if operation is not None else detail.thread.goal
        if save_only and (goal is None or goal.status != "waiting"):
            raise ValueError("Use --save-only only for a waiting Goal.")
        if goal is None:
            self.emit("No Goal. Use /goal <task description> to start one.")
        elif name == "goal":
            delivery = f" · Agent received rev {goal.delivered_revision}" if goal.delivered_revision > 0 else ""
            self.emit(
                f"Goal {goal.status.replace('_', ' ')} · rev {goal.revision}{delivery}\n{goal.objective}", kind="goal"
            )
        elif name == "goal-cancel":
            if goal.status != "waiting" or detail.continuation_id is None:
                raise ValueError("Only a waiting Goal can be ended with /goal-cancel.")
            await backend.app.cancel_thread_goal(thread_id=thread_id, expected_continuation_id=detail.continuation_id)
            await backend.refresh_goal()
            self.emit("Goal ended.")
        elif not goal.active:
            raise ValueError("This Goal has ended. Use /goal <task description> to start a new one.")
        else:
            async with in_terminal():
                objective = await edit_prompt(goal.objective, InlineAttachments())
            if objective == goal.objective:
                return
            try:
                updated = await backend.app.edit_thread_goal(
                    thread_id=thread_id,
                    objective=objective,
                    expected_revision=goal.revision,
                    expected_goal_id=goal.goal_id,
                    expected_continuation_id=detail.continuation_id if operation is None else None,
                    notify=goal.status == "waiting" and not save_only,
                )
            except (Exception, asyncio.CancelledError):
                if self._recoverable is None:
                    self._recoverable = Document(objective)
                    self.emit(
                        "Objective save not confirmed. Use /recover to restore the edited text without sending it."
                    )
                else:
                    self.emit(f"Objective save not confirmed. Copy the edited text below:\n{objective}")
                raise
            await backend.refresh_goal()
            self.emit(
                f"Goal objective saved (rev {updated.thread.goal.revision if updated.thread.goal else goal.revision + 1})."
            )

    async def command(self, invocation: Invocation) -> None:
        name = invocation.command.name
        argument = invocation.arguments[0] if invocation.arguments else None
        if name == "goal" and argument is not None:
            if self.backend is None:
                self.emit("Goal is unavailable while preparing.")
            else:
                self.send_prompt(argument, goal=True)
        elif name in {"goal", "goal-edit", "goal-cancel"}:
            await self._goal_command(name, save_only=argument == "--save-only")
        elif name == "questions":
            if self.backend is None:
                self.emit("Questions are unavailable while preparing.")
            elif not invocation.arguments:
                if self._can_open_async_questions():
                    await self._refresh_async_questions()
                    self._open_async_questions(notice_if_empty=True)
            else:
                self.emit(await self.backend.questions(invocation.arguments), kind="questions")
                await self._refresh_async_questions()
        elif name == "executions":
            if self.backend is None:
                self.emit("Tool execution inspection is unavailable while preparing.")
            else:
                self.emit(await self.backend.tool_executions(invocation.arguments), kind="tool executions")
        elif name == "ps":
            self.emit(self.renderer.process_details(), kind="processes")
        elif name == "subagents":
            if self.backend is None:
                self.emit("Subagent inspection is unavailable while preparing.")
            else:
                self.emit(await self.backend.subagents(argument), kind="subagents")
                await self._refresh_activities()
        elif name == "btw":
            await self._open_side(argument or "")
        elif name == "help":
            self.renderer.append(self.registry.help(argument) + "\n", markdown=True, kind="notice")
        elif name == "quit":
            self.closing = True
            if self.app.is_running:
                self.app.exit()
        elif name == "mode":
            self.status.mode_explicit = True
            self.renderer.finish()
            self.status.mode = argument or ("detailed" if self.status.mode == "concise" else "concise")
            self.emit(f"Display · {self.status.mode}")
            self.renderer.transcript.detailed = self.status.mode == "detailed"
            self.renderer.transcript.dirty = True
        elif name == "theme":
            if argument not in {None, "auto", "dark", "light"}:
                raise ValueError("Choose auto, dark, or light.")
            self.status.theme_explicit = True
            self.status.theme = "light" if argument == "light" else "dark" if argument == "dark" else "auto"
            self.renderer.transcript.theme = resolve_theme(self.status.theme)
            self.renderer.transcript.dirty = True
            self.app.style = self._style()
            self.emit(f"Theme · {self.status.theme}.")
        elif name == "mouse":
            self.mouse = argument == "on" if argument else not self.mouse
            self.emit(
                "Mouse wheel capture on; /mouse off restores native selection."
                if self.mouse
                else "Mouse capture off; select and copy text with your terminal."
            )
        elif name == "attach":
            await self.acquire_images(argument)
        elif name == "paste-image":
            self.start_clipboard()
        elif name == "recover":
            if self._recoverable is None:
                raise ValueError("No unsubmitted prompt to recover.")
            self.composer.buffer.document = self._recoverable
            self._recoverable = None
            self._draft_generation += 1
        elif name == "cancel":
            await self.cancel()
        elif name == "status":
            tokens = f"{self.status.context_tokens:,}" if self.status.context_tokens is not None else "unknown"
            window = f"{self.status.context_window:,}" if self.status.context_window else "unknown"
            directories = "not selected" if self.backend is None else await self.backend.working_directories_status()
            self.emit(
                "Status · "
                + self.status.state.capitalize()
                + "\n"
                + f"Agent        {self.status.agent}\nModel        {self.status.model}\n"
                + (
                    f"MAIN account {self.status.main_account.account_name} · {self.status.main_account.group_id} · {self.status.main_account.reason}\n"
                    if self.status.main_account
                    else ""
                )
                + f"Reasoning    {self.status.thinking}\nFast         {self.status.fast_description} (requested)\n"
                + f"Mode         {self.status.reasoning_mode_description} (requested)\n"
                + f"Service tier {self.status.service_tier_text} (requested)\n"
                + f"Context      {tokens} / {window} tokens\n"
                + (f"Peer-reported session cost: {self.status.peer_cost_text}\n" if self.status.peer_cost_text else "")
                + (f"Peer tier    {self.status.peer_tier}\n" if self.status.peer_tier else "")
                + f"Cache rate   {self.status.cache_rate_text}\n"
                + f"Cache read   {self.status.cache_read_text}\nCache write  {self.status.cache_write_text}\n"
                + f"Environment  {self.status.environment}\nWorking dirs {directories}\nInvoked from {self.directory}\n"
                + f"Session      {self.status.session_id or '(new)'}\nDisplay      {self.status.mode}",
                kind="info",
            )
            if self.backend is not None and not self.busy:
                if self.status.model.startswith(("openai-codex:", "openai-chatgpt:")) and self.interaction is None:
                    from .usage import show_subscription_usage

                    self.launch(show_subscription_usage(self), kind="usage")
                else:
                    self.launch(self.backend.pending())
            elif self.status.model.startswith(("openai-codex:", "openai-chatgpt:")):
                self.emit("/usage subscription · available while idle.")
        elif self.backend is None:
            raise ValueError("The App is not ready. No operation was started.")
        elif self.interaction is not None and name != "review":
            raise ValueError(
                "Answer the selectable prompt or use /cancel before another command. Pending requests stay unapproved."
            )
        elif name == "usage":
            from .usage import (
                choose_codex_reset,
                choose_subscription_account,
                show_subscription_usage,
                thread_usage_text,
            )

            if argument in {None, "all", "root", "subagents", "details"}:
                if self.backend.thread_id is None:
                    self.emit("No session selected. Send a message or /resume.")
                    return
                view = await self.backend.app.thread_usage(thread_id=self.backend.thread_id)
                self.renderer.finish()
                self.renderer.append(
                    thread_usage_text(
                        view,
                        scope="root" if argument == "root" else "subagents" if argument == "subagents" else "all",
                        details=argument == "details",
                        peer_cost_text=self.status.peer_cost_text or None,
                    )
                    + "\n",
                    markdown=True,
                    kind="info",
                )
            else:
                if self.busy:
                    raise ValueError("Wait for active work before inspecting subscription limits or resetting.")
                self.launch(
                    choose_codex_reset(self)
                    if argument == "reset"
                    else choose_subscription_account(self)
                    if argument == "accounts"
                    else show_subscription_usage(self),
                    kind="usage",
                )
        elif name == "resume" and argument is None:
            self.open_resume()
        elif name in {"agent", "model", "thinking", "environment"} and argument is None:
            choices = await self.backend.choices(name)
            if not choices:
                self.emit("No choices available.")
                return

            async def selected(value: str | tuple[str, ...]) -> None:
                assert isinstance(value, str)
                await self.command(self.registry.parse(f"/{name} {value}"))

            self.open_menu(f"Select {name}", choices, selected)
        elif name == "import":
            self.offer_import()
        elif name == "agent":
            self.launch(self.backend.agents(argument), failure_input=invocation.source)
        elif name == "model" and argument == "defaults":
            backend = self.backend

            async def purpose_selected(kind: str | tuple[str, ...]) -> None:
                assert isinstance(kind, str)
                choices = await backend.media_default_choices(kind)

                async def model_selected(value: str | tuple[str, ...]) -> None:
                    assert isinstance(value, str)
                    label = next(choice.label for choice in choices if choice.value == value)

                    async def confirmed(action: str | tuple[str, ...]) -> None:
                        if action == "save":
                            self.launch(backend.set_media_default(kind, value), failure_input=invocation.source)

                    self.open_menu(
                        f"{kind.capitalize()} understanding · {label} · save globally?",
                        (Choice("save", "Save", "Future Runs"), Choice("cancel", "Cancel")),
                        confirmed,
                    )

                self.open_menu(f"{kind.capitalize()} understanding", choices, model_selected)

            self.open_menu("Media understanding defaults", await backend.media_default_choices(), purpose_selected)
        elif name == "model":
            assert argument is not None
            self.launch(self.backend.models(argument), failure_input=invocation.source)
        elif name == "thinking":
            self.launch(self.backend.thinking(argument), failure_input=invocation.source)
        elif name == "fast":
            self.launch(self.backend.fast(argument), failure_input=invocation.source)
        elif name == "pro":
            self.launch(self.backend.pro(argument), failure_input=invocation.source)
        elif name == "environment":
            if argument in {"envd", "desktop"}:
                self.emit(
                    "Preparing envd · downloads the matching version if needed; current selection stays until ready."
                )
                if argument == "desktop":
                    self.emit(
                        "Approve screen and input permissions on the Harness Host. Waiting can take up to two minutes."
                    )
            self.launch(self.backend.set_environment(argument), failure_input=invocation.source)
        elif name == "new":
            self.renderer.clear_process_observations()
            self.launch(self.backend.new(), failure_input=invocation.source, discard_images=True)
        elif name == "resume":
            assert argument is not None
            self.launch(self._resume(argument), failure_input=invocation.source, discard_images=True)
        elif name == "review":
            assert argument is not None
            self.launch(self.backend.review(argument), failure_input=invocation.source)
        elif name == "notes":
            await self._show_notes()
        elif name == "history":
            self.open_history()
        elif name == "config":
            self.emit(
                f"Configuration: {self.request.config_path or Path.home() / '.a13n-harness-ui/a13n-harness-ui.yaml'}\n/agent selects an agent; /model selects and remembers a model for this project (/model default clears it); /thinking adjusts reasoning for subsequent turns; /fast temporarily selects priority service (/fast reset restores Model configuration); /pro selects Pro reasoning mode (/pro off selects Standard, /pro reset restores the Model default).\nLaunch flags override file defaults; no slash command silently rewrites model files.\nUse `a13n-harness-ui config show --format json` for accepted values and `a13n-harness-ui config validate` after editing."
            )
