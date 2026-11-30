"""One presentation-only question card with isolated selection and text editing."""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, field

from a13n_harness.toolsets.interaction import UserQuestion
from prompt_toolkit.application import get_app
from prompt_toolkit.document import Document
from prompt_toolkit.filters import Condition
from prompt_toolkit.formatted_text import FormattedText
from prompt_toolkit.key_binding import KeyBindings, KeyPressEvent
from prompt_toolkit.keys import Keys
from prompt_toolkit.layout import ConditionalContainer, HSplit, Window
from prompt_toolkit.layout.controls import FormattedTextControl
from prompt_toolkit.layout.dimension import Dimension
from prompt_toolkit.mouse_events import MouseEvent, MouseEventType
from prompt_toolkit.utils import get_cwidth
from prompt_toolkit.widgets import TextArea

from a13n_harness_ui.surfaces import ExternalQuestionView, StructuredQuestionRequestView, ToolExecutionView

from .decisions import DecisionInteraction
from .rendering import terminal_text
from .selection import Choice, Selection


@dataclass(frozen=True)
class QuestionRow:
    text: str
    style: str
    option: int | None = None


def wrap_question(text: str, width: int, *, indent: str = "") -> list[str]:
    """Wrap display cells without collapsing paragraphs, whitespace, or CJK text."""
    width = max(1, width)
    indent = indent[: max(0, width - 2)]
    rows: list[str] = []
    for line in terminal_text(text).expandtabs(4).split("\n"):
        row = indent
        cells = get_cwidth(row)
        for char in line:
            size = get_cwidth(char)
            if cells + size > width and cells > get_cwidth(indent):
                rows.append(row)
                row, cells = indent, get_cwidth(indent)
            row += char
            cells += size
        rows.append(row)
    return rows


type QuestionAnswer = str | list[str]


@dataclass(slots=True)
class AsyncQuestionDraft:
    request: ToolExecutionView
    question_index: int = 0
    settling: bool = False
    answers: dict[str, QuestionAnswer] = field(default_factory=dict)
    editors: dict[int, Document] = field(default_factory=dict)
    selections: tuple[Selection, ...] = field(init=False)

    def __post_init__(self) -> None:
        self.selections = tuple(
            Selection(
                tuple(Choice(option.label, option.label, option.description) for option in question.options),
                multiple=question.multi_select,
            )
            for question in self.questions
        )

    @property
    def questions(self) -> tuple[UserQuestion, ...]:
        external = self.request.external
        assert isinstance(external, ExternalQuestionView)
        return external.arguments.questions

    @property
    def started(self) -> bool:
        return bool(self.answers or any(selection.checked for selection in self.selections)) or any(
            document.text for document in self.editors.values()
        )

    def title(self, width: int, *, request_position: tuple[int, int] | None = None) -> str:
        questions = self.questions
        question = questions[self.question_index]
        header = question_heading(question.header)
        req_suffix = ""
        if request_position is not None and request_position[1] > 1:
            req_index, req_total = request_position
            req_suffix = f" · Request {req_index}/{req_total}"
        if len(questions) == 1:
            full = header + req_suffix
            if get_cwidth(full) <= width:
                return full
            if request_position is not None and request_position[1] > 1:
                compact = f"{header} · {request_position[0]}/{request_position[1]}"
                if get_cwidth(compact) <= width:
                    return compact
            return header
        progress = f" · {self.question_index + 1}/{len(questions)}"
        tabs = "  ".join(
            f"[{prefix} {label}]" if index == self.question_index else f"{prefix} {label}"
            for index, item in enumerate(questions)
            for prefix, label in (
                ("✓" if item.question in self.answers else str(index + 1), question_heading(item.header)),
            )
        )
        for candidate in (
            tabs + progress + req_suffix,
            tabs + progress,
            header + progress + req_suffix,
            header + progress,
        ):
            if get_cwidth(candidate) <= width:
                return candidate
        return header + progress


def question_heading(header: str) -> str:
    return " ".join(terminal_text(header).split()) or "Question"


class QuestionCard:
    def __init__(
        self,
        interaction: DecisionInteraction | AsyncQuestionDraft,
        selection: Selection | None = None,
        *,
        submit: Callable[[str], None] | None = None,
        editor_command: Callable[[str], bool] | None = None,
        cancel: Callable[[], None],
        send: Callable[[dict[str, QuestionAnswer]], None] | None = None,
        dismiss: Callable[[], None] | None = None,
        switch_request: Callable[[int], None] | None = None,
        request_position: Callable[[], tuple[int, int]] = lambda: (1, 1),
    ) -> None:
        self.interaction = interaction
        self.review_hint = ""
        if isinstance(interaction, DecisionInteraction):
            request = interaction.request
            assert isinstance(request, StructuredQuestionRequestView) and selection is not None
            if request.metadata_omitted:
                self.review_hint = f"Source preview incomplete; /review {request.request_id} reads retained details"
            self.question = request.questions[interaction.question_index]
            self.selection = selection
        else:
            self.question = interaction.questions[interaction.question_index]
            self.selection = interaction.selections[interaction.question_index]
        self.submit = submit
        self.editor_command = editor_command
        self.cancel = cancel
        self.send = send
        self.dismiss = dismiss
        self.switch_request = switch_request
        self.request_position = request_position
        self.editing = False
        self.top = 0
        self.error = ""
        self._follow_focus = False
        self._geometry = (0, 0)
        self._visible: list[QuestionRow] = []
        self.editor = TextArea(multiline=True, wrap_lines=True, height=self._editor_height, style="class:input-area")
        if isinstance(interaction, AsyncQuestionDraft):
            self.editor.buffer.document = interaction.editors.get(interaction.question_index, Document())
        else:
            self.editor.buffer.on_text_changed += lambda _: interaction.extend()
        self.control = FormattedTextControl(self.text, focusable=True, show_cursor=False)
        self.window = Window(self.control, height=self.height, wrap_lines=False, style="class:task-pane")
        self.container = HSplit(
            [
                self.window,
                ConditionalContainer(self.editor, filter=Condition(lambda: self.editing)),
                ConditionalContainer(
                    Window(FormattedTextControl(self.hint), height=1, wrap_lines=False, style="class:selection.hint"),
                    filter=Condition(lambda: get_app().output.get_size().rows >= 4),
                ),
            ]
        )
        self.bindings = self._bindings()

    @property
    def settling(self) -> bool:
        return isinstance(self.interaction, AsyncQuestionDraft) and self.interaction.settling

    def _editor_height(self) -> Dimension:
        height = min(4, max(1, get_app().output.get_size().rows // 4))
        return Dimension.exact(height)

    def height(self) -> Dimension:
        size = get_app().output.get_size()
        budget = max(1, size.rows * 2 // 3)
        if self.editing:
            budget = max(1, budget - self._editor_height().max)
        height = min(budget, len(self.rows(max(1, size.columns))))
        return Dimension.exact(max(1, height))

    def rows(self, width: int) -> list[QuestionRow]:
        rows: list[QuestionRow] = []

        def add(text: str, style: str, option: int | None = None, indent: str = "") -> None:
            rows.extend(QuestionRow(line, style, option) for line in wrap_question(text, width, indent=indent))

        source = self.interaction
        add(
            source.title(width, request_position=self.request_position())
            if isinstance(source, AsyncQuestionDraft)
            else source.title(),
            "class:session-selector.title",
        )
        add(self.question.question, "")
        if isinstance(source, AsyncQuestionDraft) and self.question.multi_select:
            add("Select multiple", "class:selection.description")
        for index, option in enumerate(self.question.options):
            focused = self.selection.cursor == index
            marker = (
                "[x]"
                if index in self.selection.checked
                else "[ ]"
                if self.selection.multiple
                else ">"
                if focused
                else " "
            )
            style = "class:selection.focus" if focused else "class:selection"
            add(f"{marker} {index + 1}. {option.label}", style, index)
            add(option.description, "class:selection.description", index, "   ")
        custom = len(self.selection.choices)
        if isinstance(source, AsyncQuestionDraft):
            custom_label = "Type another answer…"
            draft_text = " ".join(terminal_text(self.editor.text).split())
            if draft_text and not self.editing:
                snippet = draft_text[:35] + "…" if len(draft_text) > 36 else draft_text
                custom_label = f"{custom_label} ({snippet})"
        else:
            custom_label = "Write your own answer…"
        add(
            ("> " if self.selection.cursor == custom else "  ") + custom_label,
            "class:selection.focus" if self.selection.cursor == custom else "class:selection",
            custom,
        )
        if self.review_hint:
            add(self.review_hint, "class:warning")
        if self.error:
            add(self.error, "class:warning")
        return rows

    def text(self) -> FormattedText:
        width = max(1, get_app().output.get_size().columns)
        rows = self.rows(width)
        height = self.height().max
        if self._follow_focus or self._geometry != (width, height):
            targets = [index for index, row in enumerate(rows) if row.option == self.selection.cursor]
            if targets:
                first, last = targets[0], targets[-1]
                if first < self.top or first >= self.top + height:
                    self.top = first
                elif last >= self.top + height and last - first < height:
                    self.top = last - height + 1
            self._follow_focus = False
        self._geometry = (width, height)
        self.top = min(max(0, self.top), max(0, len(rows) - height))
        self._visible = rows[self.top : self.top + height]
        fragments = []
        for index, row in enumerate(self._visible):
            if index:
                fragments.append(("", "\n", self.mouse))
            fragments.append((row.style, row.text, self.mouse))
        return FormattedText(fragments)

    def hint(self) -> str:
        if isinstance(self.interaction, AsyncQuestionDraft):
            return self._async_hint()
        remaining = math.ceil(self.interaction.remaining)
        extend = " · F6 extend" if self.interaction.can_extend else ""
        total = len(self.rows(max(1, get_app().output.get_size().columns)))
        position = f"{self.top + 1}-{min(total, self.top + self.height().max)}/{total}"
        keys = (
            "Enter submit · Tab/Esc choices · Ctrl+J newline"
            if self.editing
            else "↑↓/1-4 choose · Enter confirm · Tab text · Esc cancel"
        )
        if self.selection.multiple and not self.editing:
            keys += " · Space toggle"
        full = f"{remaining}s{extend} · {position} · {keys} · PgUp/PgDn scroll"
        width = get_app().output.get_size().columns
        if get_cwidth(full) <= width:
            return full
        compact = f"{remaining}s{extend} · Enter confirm · Tab {'choices' if self.editing else 'text'}"
        if get_cwidth(compact) <= width:
            return compact
        return f"{remaining}s{' F6' if extend else ''} ↵ Tab Esc"

    def _async_enter_label(self, source: AsyncQuestionDraft) -> str:
        will_send = all(
            item.question in source.answers or index == source.question_index
            for index, item in enumerate(source.questions)
        )
        return "Enter send" if will_send else "Enter next"

    def _async_hint(self) -> str:
        source = self.interaction
        assert isinstance(source, AsyncQuestionDraft)
        if self.settling:
            return "Sending answer… · Esc close"
        enter_label = self._async_enter_label(source)
        width = get_app().output.get_size().columns
        if self.editing:
            ordered = [enter_label, "Esc choices", "Ctrl+J newline", "Ctrl+X dismiss"]
            compact = f"{enter_label} · Esc choices"
        else:
            ordered = self._async_selection_hints(source, enter_label)
            compact = f"{enter_label} · Ctrl+X dismiss · Esc close"
        full = " · ".join(ordered)
        if get_cwidth(full) <= width:
            return full
        line = ""
        # Keep the essential action + dismiss + close controls visible on narrow terminals.
        priority = (
            [enter_label, "Esc choices", "Ctrl+X dismiss", "Ctrl+J newline"]
            if self.editing
            else [
                enter_label,
                "Ctrl+X dismiss",
                "Esc close",
                *[item for item in ordered if item not in {enter_label, "Ctrl+X dismiss", "Esc close"}],
            ]
        )
        for item in priority:
            candidate = f"{line} · {item}" if line else item
            if get_cwidth(candidate) <= width:
                line = candidate
        return line or compact

    def _async_selection_hints(self, source: AsyncQuestionDraft, enter_label: str) -> list[str]:
        keys = ["↑↓/1-4 choose"]
        if self.selection.multiple:
            keys.append("Space toggle")
        if len(source.questions) > 1:
            keys.append("←→ steps")
        keys.extend([enter_label, "Tab type"])
        if self.request_position()[1] > 1:
            keys.append("Ctrl+P/N switch")
        keys.extend(["Ctrl+X dismiss", "Esc close"])
        return keys

    def remember(self) -> None:
        source = self.interaction
        if isinstance(source, AsyncQuestionDraft):
            source.editors[source.question_index] = self.editor.buffer.document

    def _select_question(self, index: int) -> None:
        source = self.interaction
        assert isinstance(source, AsyncQuestionDraft)
        self.remember()
        source.question_index = index
        self.question = source.questions[index]
        self.selection = source.selections[index]
        self.editor.buffer.reset(document=source.editors.get(index, Document()))
        self.top = 0
        self._geometry = (0, 0)
        self.edit(False)

    def focus(self) -> None:
        get_app().layout.focus(self.editor if self.editing else self.control)

    def edit(self, editing: bool) -> None:
        self.editing = editing
        self.error = ""
        self.focus()

    def _activity(self) -> None:
        if isinstance(self.interaction, DecisionInteraction):
            self.interaction.extend()

    def move(self, offset: int) -> None:
        count = len(self.selection.choices) + 1
        if self.selection.cursor < 0:
            self.selection.cursor = 0 if offset > 0 else count - 1
        else:
            self.selection.cursor = (self.selection.cursor + offset) % count
        self._follow_focus = True
        self.error = ""
        self._activity()

    def scroll(self, amount: int) -> None:
        self.top += amount
        self._follow_focus = False
        get_app().invalidate()

    def mouse(self, event: MouseEvent) -> None:
        if event.event_type == MouseEventType.SCROLL_UP:
            self.scroll(-3)
        elif event.event_type == MouseEventType.SCROLL_DOWN:
            self.scroll(3)
        elif event.event_type == MouseEventType.MOUSE_UP and 0 <= event.position.y < len(self._visible):
            target = self._visible[event.position.y].option
            if target is not None:
                if self.selection.cursor != target:
                    self._activity()
                self.selection.cursor = target
                self.edit(False)
        get_app().invalidate()

    def confirm(self) -> None:
        if self.settling:
            return
        if not self.editing and self.selection.cursor == len(self.selection.choices):
            self.edit(True)
            return
        try:
            answer = self.editor.text if self.editing else self.selection.answer()
            if not answer.strip():
                raise ValueError("An answer is required.")
        except ValueError as exc:
            self.error = str(exc)
            self.top = len(self.rows(max(1, get_app().output.get_size().columns)))
            return
        source = self.interaction
        if isinstance(source, DecisionInteraction):
            assert self.submit is not None
            self.submit(answer)
            return
        if self.editing:
            if self.editor_command is not None and self.editor_command(answer):
                return
            source.answers[self.question.question] = answer.strip()
        else:
            values = [self.selection.choices[int(index) - 1].value for index in answer.split(",")]
            source.answers[self.question.question] = values if self.selection.multiple else values[0]
        self.remember()
        for offset in range(1, len(source.questions)):
            index = (source.question_index + offset) % len(source.questions)
            if source.questions[index].question not in source.answers:
                self._select_question(index)
                return
        assert self.send is not None
        self.send(dict(source.answers))

    def _bindings(self) -> KeyBindings:
        keys = KeyBindings()
        selecting = Condition(lambda: not self.editing)

        if isinstance(self.interaction, DecisionInteraction):

            @keys.add("f6")
            def extend(event: KeyPressEvent) -> None:
                self._activity()

        @keys.add("enter")
        def confirm(event: KeyPressEvent) -> None:
            self.confirm()

        @keys.add("up")
        @keys.add("down")
        def arrows(event: KeyPressEvent) -> None:
            offset = -1 if event.key_sequence[-1].key == "up" else 1
            if not self.editing:
                self.move(offset)
            elif offset < 0:
                self.editor.buffer.cursor_up()
            else:
                self.editor.buffer.cursor_down()

        @keys.add("tab")
        @keys.add("c-space")
        def toggle_editor(event: KeyPressEvent) -> None:
            self.edit(not self.editing)
            self._activity()

        @keys.add("escape")
        def escape(event: KeyPressEvent) -> None:
            if self.editing:
                self.edit(False)
            else:
                self.cancel()

        @keys.add("c-c")
        def cancel(event: KeyPressEvent) -> None:
            self.cancel()

        if isinstance(self.interaction, AsyncQuestionDraft):
            source = self.interaction

            @keys.add("left", filter=selecting)
            @keys.add("right", filter=selecting)
            def step(event: KeyPressEvent) -> None:
                if not self.settling and len(source.questions) > 1:
                    offset = -1 if event.key_sequence[-1].key == "left" else 1
                    self._select_question((source.question_index + offset) % len(source.questions))

            @keys.add("c-p", filter=selecting)
            @keys.add("c-n", filter=selecting)
            def switch(event: KeyPressEvent) -> None:
                if not self.settling and self.switch_request is not None:
                    self.switch_request(-1 if event.key_sequence[-1].key == "c-p" else 1)

            @keys.add("c-x")
            def dismiss(event: KeyPressEvent) -> None:
                if not self.settling and self.dismiss is not None:
                    self.dismiss()

        @keys.add("c-j")
        @keys.add("escape", "enter")
        def newline(event: KeyPressEvent) -> None:
            self.edit(True)
            self.editor.buffer.insert_text("\n")

        @keys.add("pageup")
        @keys.add("pagedown")
        def page(event: KeyPressEvent) -> None:
            amount = max(1, self.height().max - 1)
            self.scroll(-amount if event.key_sequence[-1].key == "pageup" else amount)

        @keys.add(" ", filter=selecting)
        def space(event: KeyPressEvent) -> None:
            if self.selection.multiple and 0 <= self.selection.cursor < len(self.selection.choices):
                self.selection.toggle()
                self._activity()

        for number in "1234":

            @keys.add(number, filter=selecting)
            def locate(event: KeyPressEvent) -> None:
                previous = self.selection.cursor
                self.selection.cursor = int(event.data) - 1
                if self.selection.cursor >= len(self.selection.choices):
                    self.selection.cursor = -1
                self._follow_focus = True
                if self.selection.cursor != previous:
                    self._activity()

        @keys.add(Keys.Any, filter=selecting)
        def type_answer(event: KeyPressEvent) -> None:
            if event.data and event.data.isprintable():
                self.edit(True)
                self.editor.buffer.insert_text(event.data)

        @keys.add(Keys.BracketedPaste)
        def paste(event: KeyPressEvent) -> None:
            self.edit(True)
            self.editor.buffer.insert_text(event.data.replace("\r\n", "\n").replace("\r", "\n"))

        return keys
