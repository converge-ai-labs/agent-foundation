from __future__ import annotations

from contextlib import nullcontext
from pathlib import Path

import pytest
from pydantic_ai import prices


@pytest.fixture(autouse=True)
def isolated_user_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "isolated-home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("CODEX_HOME", str(home / ".codex"))
    monkeypatch.setenv("GROK_HOME", str(home / ".grok"))
    monkeypatch.delenv("GROK_AUTH_PATH", raising=False)
    monkeypatch.setenv("COPILOT_HOME", str(home / ".copilot"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(home / ".local/share"))


@pytest.fixture(autouse=True)
def no_background_price_downloads(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(prices, "update_in_background", nullcontext)
    monkeypatch.setenv("A13N_OFFICIAL_MODELS_AUTO_UPDATE", "0")


@pytest.fixture(autouse=True)
def no_model_directory_network(monkeypatch: pytest.MonkeyPatch) -> None:
    from a13n_harness_ui import model_catalog

    async def bundled():
        return model_catalog.bundled_models()

    monkeypatch.setattr(model_catalog, "fetch_directory", bundled)


@pytest.fixture(autouse=True)
def no_background_subscription_requests(monkeypatch: pytest.MonkeyPatch) -> None:
    from a13n_harness_ui.model_accounts.usage_cache import SubscriptionUsage
    from anyio import sleep_forever

    async def idle(self) -> None:
        await sleep_forever()

    async def unavailable(self, account):
        raise ValueError("Subscription usage network is disabled in unit tests")

    monkeypatch.setattr(SubscriptionUsage, "poll", idle)
    monkeypatch.setattr(SubscriptionUsage, "_read_provider", unavailable)


@pytest.fixture(autouse=True)
def no_automatic_host_browser(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """Native browser scenarios opt in themselves; ordinary App tests never launch Host programs."""
    if request.node.path.stem in {"test_host_browser_linux", "test_host_browser_macos"}:
        return
    from unittest.mock import AsyncMock

    from a13n_harness.capabilities.browser import BrowserError
    from a13n_harness_ui import browser

    monkeypatch.setattr(
        browser, "require_browser", AsyncMock(side_effect=BrowserError("Host components are unavailable in unit tests"))
    )


@pytest.fixture(autouse=True)
def no_automatic_bot_introduction(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """Startup scenarios use scripted Models; ordinary App tests control their own first input."""
    if request.node.path.stem == "test_bot_onboarding":
        return
    from unittest.mock import AsyncMock

    from a13n_harness_ui.bot import BotController

    monkeypatch.setattr(BotController, "introduce_workspace", AsyncMock())


@pytest.fixture(scope="session")
def migrated_database_template(tmp_path_factory: pytest.TempPathFactory) -> bytes:
    """Migrate one empty database per worker; snapshots contain no application data."""
    from a13n_harness_ui.storage.migration import DatabaseMigrator

    path = tmp_path_factory.mktemp("database-template") / "metadata.sqlite3"
    migrator = DatabaseMigrator(path)
    migrator.upgrade()
    migrator.verify_current()
    # The migrator disposes every connection, checkpointing SQLite's WAL before this read.
    return path.read_bytes()


@pytest.fixture
def migrated_databases(monkeypatch: pytest.MonkeyPatch, migrated_database_template: bytes) -> None:
    """Opt-in App tests start from independent migrated files, then use the real storage lifecycle.

    Migration and database-construction tests do not request this fixture. Existing databases,
    including damaged or old schemas, still go through the original upgrade and verification.
    """
    from a13n_harness_ui.settings import DEFAULT_SQLITE_BUSY_TIMEOUT_SECONDS
    from a13n_harness_ui.storage import database
    from a13n_harness_ui.storage.migration import DatabaseMigrator

    class FreshTemplate(DatabaseMigrator):
        def upgrade(self) -> None:
            """The byte-for-byte copy has already completed this upgrade."""

    def migrator(path: Path | str, *, busy_timeout_seconds: float = DEFAULT_SQLITE_BUSY_TIMEOUT_SECONDS):
        target = Path(path).resolve()
        if not target.exists():
            target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with target.open("xb") as stream:
                stream.write(migrated_database_template)
            return FreshTemplate(target, busy_timeout_seconds=busy_timeout_seconds)
        return DatabaseMigrator(target, busy_timeout_seconds=busy_timeout_seconds)

    monkeypatch.setattr(database, "DatabaseMigrator", migrator)


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def terminal_app():
    """App contract for terminal-only tests, including the live input subscription."""
    from unittest.mock import Mock

    from a13n_harness_ui.app import HarnessUiApp
    from a13n_harness_ui.live import HarnessUiSummaryHub

    app = Mock(spec=HarnessUiApp)
    app.summary_events = HarnessUiSummaryHub(epoch="terminal-test").subscribe
    return app
