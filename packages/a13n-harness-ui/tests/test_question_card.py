"""Question-specific rendering and real key dispatch, separate from generic selectors."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

import pytest
from a13n_harness_ui.cli import CliRequest
from a13n_harness_ui.interactive.decisions import DecisionInteraction
from a13n_harness_ui.interactive.questions import QuestionCard
from a13n_harness_ui.interactive.shell import CliShell
from a13n_harness_ui.surfaces import DecisionBatchView, QuestionOptionView, QuestionView, StructuredQuestionRequestView
from prompt_toolkit.application import Application, create_app_session
from prompt_toolkit.application.current import set_app
from prompt_toolkit.data_structures import Size
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.layout import Layout
from prompt_toolkit.output import DummyOutput
from prompt_toolkit.utils import get_cwidth


class Output(DummyOutput):
    size = Size(rows=24, columns=80)

    def get_size(self):
        return self.size


def interaction(*, multiple=False, count=1, description="First paragraph\n\nSecond paragraph"):
    return DecisionInteraction(
        DecisionBatchView(
            continuation_id="a" * 64,
            requests=(
                StructuredQuestionRequestView(
                    request_id="question-call",
                    tool_name="ask_user_question",
                    questions=tuple(
                        QuestionView(
                            header=f"Choice {index}",
                            question=f"Which approach {index}?",
                            multi_select=multiple,
                            options=(
                                QuestionOptionView(label="First", description=description),
                                QuestionOptionView(label="Second", description="Other approach"),
                            ),
                        )
                        for index in range(count)
                    ),
                ),
            ),
        )
    )


@asynccontextmanager
async def running_card(*, multiple=False):
    answers = []
    cancelled = []
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=Output()):
        decision = interaction(multiple=multiple)
        card = QuestionCard(
            decision, decision.selection(), submit=answers.append, cancel=lambda: cancelled.append(True)
        )
        app = Application(
            layout=Layout(card.container, focused_element=card.control), key_bindings=card.bindings, full_screen=True
        )
        # A bare Escape otherwise waits 0.5 s for a longer input sequence and 1 s for a key chord.
        app.ttimeoutlen = app.timeoutlen = 0.05
        task = asyncio.create_task(app.run_async())
        try:
            async with asyncio.timeout(3):
                while not app.is_running:
                    await asyncio.sleep(0.01)
            with set_app(app):
                yield card, pipe, answers, cancelled
        finally:
            if app.is_running:
                app.exit()
            await task


async def keys(pipe, text):
    pipe.send_text(text)
    await asyncio.sleep(0.08)


async def until(predicate):
    async with asyncio.timeout(3):
        while not predicate():
            await asyncio.sleep(0.01)


@pytest.mark.anyio
@pytest.mark.parametrize("newline", ["\n", "\x1b\r"], ids=["ctrl-j", "alt-enter"])
async def test_real_keys_require_explicit_confirmation_and_preserve_custom_draft(newline):
    async with running_card() as (card, pipe, answers, cancelled):
        await keys(pipe, "\r")
        assert not answers and card.error
        await keys(pipe, "2")
        assert card.selection.cursor == 1 and not answers
        await keys(pipe, "\tmy draft" + newline + "next line")
        assert card.editing and card.editor.text == "my draft\nnext line"
        await keys(pipe, "\t")
        assert not card.editing
        assert card.editor.text == "my draft\nnext line"
        await keys(pipe, "\x1b[A\r")
        assert answers == ["1"]  # A custom draft does not steal selection confirmation.
        await keys(pipe, "\t\r")
        assert answers[-1] == "my draft\nnext line"
        assert card.editing
        await keys(pipe, "\x1b")
        await until(lambda: not card.editing)
        assert not cancelled
        await keys(pipe, "\x1b")
        await until(lambda: cancelled)
        assert cancelled == [True]


@pytest.mark.anyio
async def test_multiselect_and_custom_action_do_not_submit_on_focus_or_space():
    async with running_card(multiple=True) as (card, pipe, answers, _):
        await keys(pipe, "1 \x1b[B ")
        assert card.selection.checked == {0, 1} and not answers
        await keys(pipe, "\r")
        assert answers == ["1,2"]
        await keys(pipe, "\x1b[B\r")
        assert card.editing and len(answers) == 1
        await keys(pipe, "custom\r")
        assert answers[-1] == "custom"


@pytest.mark.parametrize("size", [Size(rows=6, columns=24)])
def test_every_wrapped_row_reachable_on_short_narrow_and_resized_terminals(size):
    output = Output()
    output.size = size
    decision = interaction(description="超长说明 " * 150 + "\n\nlast detail")
    with create_app_session(output=output):
        card = QuestionCard(decision, decision.selection(), submit=lambda text: None, cancel=lambda: None)
        app = Application(layout=Layout(card.container), output=output)
        with set_app(app):
            all_rows = card.rows(size.columns)
            seen = []
            for top in range(len(all_rows)):
                card.top = top
                card.text()
                seen.extend(row.text for row in card._visible)
            assert all(row.text in seen for row in all_rows)
            assert all(get_cwidth(row.text) <= size.columns for row in all_rows)
            card.selection.cursor = 1
            card._follow_focus = True
            card.text()
            assert any(row.option == 1 for row in card._visible)
            output.size = Size(rows=4, columns=20)
            card.text()
            assert any(row.option == 1 for row in card._visible)


@pytest.mark.anyio
async def test_question_review_blocks_answers_but_keeps_local_commands_available():
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=Output()):
        shell = CliShell(CliRequest())
        shell.interaction = interaction(count=2)
        shell.selection = shell.interaction.selection()
        shell._emit_decision()
        shell.job = asyncio.create_task(asyncio.sleep(60))
        try:
            shell._submit_question("1")
            assert shell.interaction.question_index == 0 and shell._input_task is None
            assert "Wait" in shell.question_card.error
            shell._submit_question("/help")
            await shell._input_task
            assert shell.interaction.question_index == 0
            assert any("Command accepted: /help" in block.source for block in shell.renderer.transcript.blocks.values())
        finally:
            shell.job.cancel()
            await asyncio.gather(shell.job, return_exceptions=True)
            shell.renderer.transcript.close()
