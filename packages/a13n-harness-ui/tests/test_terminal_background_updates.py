import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from a13n_harness_ui.cli import CliRequest
from a13n_harness_ui.interactive import onboarding, shell, startup, updates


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
