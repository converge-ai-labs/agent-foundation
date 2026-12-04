"""A separate temporary transcript and input buffer in the terminal application."""

from collections.abc import Callable, Generator

from prompt_toolkit.completion import CompleteEvent, Completer, Completion
from prompt_toolkit.document import Document
from prompt_toolkit.key_binding import KeyBindingsBase
from prompt_toolkit.layout import Float, FloatContainer, HSplit, Window
from prompt_toolkit.layout.controls import FormattedTextControl
from prompt_toolkit.layout.dimension import Dimension
from prompt_toolkit.layout.menus import CompletionsMenu
from prompt_toolkit.widgets import TextArea

from a13n_harness_ui.side import SideFrame

from .rendering import Status, StreamRenderer, terminal_text
from .transcript import TranscriptControl

_SIDE_HELP = {
    "/new": "Start a fresh side conversation; optionally ask a question",
    "/btw": "Start a fresh side conversation; optionally ask a question",
    "/copy": "Copy the latest answer",
    "/back": "Close the side conversation",
    "/help": "Show side commands",
}


class SideCompleter(Completer):
    def get_completions(self, document: Document, complete_event: CompleteEvent) -> Generator[Completion]:
        token = document.text_before_cursor
        if token.startswith("/"):
            for command, help_text in _SIDE_HELP.items():
                if command.startswith(token) and command != token:
                    yield Completion(command, start_position=-len(token), display_meta=help_text)


class SideViewport:
    def __init__(self, status: Status, footer: Callable[[], str], bindings: KeyBindingsBase) -> None:
        self.renderer = StreamRenderer(status)
        self.view = TranscriptControl(self.renderer.transcript)
        self.composer = TextArea(
            multiline=True,
            prompt=" Side > ",
            completer=SideCompleter(),
            complete_while_typing=True,
            height=Dimension(min=1, max=6),
        )
        self.composer.control.key_bindings = bindings
        self.frame: SideFrame | None = None
        self._blocks: list[int] = []
        self.container = FloatContainer(
            HSplit(
                [
                    Window(FormattedTextControl(" Side conversation · Temporary"), height=1, style="class:status-bar"),
                    Window(
                        self.view,
                        wrap_lines=False,
                        always_hide_cursor=True,
                        get_vertical_scroll=lambda _: self.view.top,
                    ),
                    Window(height=1, char="─", style="class:input-area.border"),
                    self.composer,
                    Window(FormattedTextControl(footer), height=1, style="class:status-bar"),
                ]
            ),
            floats=[Float(xcursor=True, ycursor=True, content=CompletionsMenu(max_height=6))],
        )

    @property
    def side(self):
        return self.frame.side if self.frame is not None else None

    def render(self, frame: SideFrame) -> None:
        previous = self.side
        self.frame = frame
        side = frame.side
        if side is None:
            return
        transcript = self.renderer.transcript
        for index, message in enumerate(side.messages):
            assistant = message.role == "assistant"
            source = ("" if assistant else "> ") + terminal_text(message.text)
            if assistant and not source:
                source = "Answering…" if side.turn_id else ""
            if index < len(self._blocks):
                if (
                    previous is not None
                    and index < len(previous.messages)
                    and previous.messages[index] == message
                    and (message.text or previous.turn_id == side.turn_id)
                ):
                    continue
                transcript.replace(self._blocks[index], source)
            else:
                self._blocks.append(transcript.append(source, markdown=assistant, kind=message.role))
        if side.error and (previous is None or previous.error != side.error):
            self.notice(side.error)

    def notice(self, text: str) -> None:
        self.renderer.append(text, kind="notice")

    def help(self) -> str:
        return "\n".join(f"{command} · {description}" for command, description in _SIDE_HELP.items())
