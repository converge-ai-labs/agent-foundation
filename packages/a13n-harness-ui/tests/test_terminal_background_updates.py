import asyncio
import subprocess
import sys
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from a13n_harness_ui.cli import CliRequest
from a13n_harness_ui.interactive import onboarding, shell, startup, updates


def test_terminal_landing_stays_light_until_runtime_loading():
    script = """
import asyncio
import sys

from prompt_toolkit.application import create_app_session
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput

from a13n_harness_ui.cli import CliRequest
from a13n_harness_ui.interactive.startup import run_terminal

class StopAfterLanding(Exception):
    pass

def load_runtime():
    for name in (
        "a13n_harness_ui.app",
        "a13n_harness_ui.interactive.rendering",
        "a13n_harness_ui.interactive.setup",
        "a13n_harness_ui.question_receipts",
        "pydantic",
        "markdown_it",
    ):
        assert name not in sys.modules, name
    raise StopAfterLanding

with create_pipe_input() as reader, create_app_session(input=reader, output=DummyOutput()):
    try:
        asyncio.run(run_terminal(CliRequest(no_update_check=True), runtime_loader=load_runtime))
    except StopAfterLanding:
        pass
    else:
        raise AssertionError("expected the runtime loader after the landing was mounted")
"""
    result = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stderr


@pytest.mark.anyio
async def test_terminal_remains_usable_during_update_and_joins_check_on_exit(monkeypatch):
    checking = asyncio.Event()
    cancelled = asyncio.Event()

    async def check(root):
        checking.set()
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    landing = AsyncMock()
    landing.emit = Mock()
    landing.cancel_requested = False

    async def chat(*args):
        await checking.wait()
        assert not cancelled.is_set()

    landing.run_chat.side_effect = chat
    backend = SimpleNamespace(
        app=SimpleNamespace(current_configuration=AsyncMock(return_value=None)),
        initialize=AsyncMock(return_value=True),
    )

    @asynccontextmanager
    async def factory(*args):
        yield backend

    monkeypatch.setattr(onboarding, "LandingScreen", lambda: landing)
    monkeypatch.setattr(shell, "CliShell", Mock())
    monkeypatch.setattr(updates, "check_update", check)
    await asyncio.wait_for(startup.run_terminal(CliRequest(), runtime_loader=lambda: factory), 3)
    landing.run_chat.assert_awaited_once()
    assert cancelled.is_set()
