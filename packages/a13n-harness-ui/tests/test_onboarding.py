from __future__ import annotations

import base64
import json
import os
from collections import deque
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from a13n_harness_ui.app import open_harness_ui_app
from a13n_harness_ui.configuration import load_harness_ui_configuration
from a13n_harness_ui.interactive.onboarding import SetupBack, SetupCancelled, run_setup
from a13n_harness_ui.interactive.setup import SetupWizard
from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings

pytestmark = pytest.mark.usefixtures("migrated_databases")


@pytest.fixture(autouse=True)
def isolate_acp_discovery(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("a13n_harness_ui.acp_sessions.acp_presets", lambda: ())


def _codex_login_file(expiry: datetime) -> Path:
    home = Path(os.environ["CODEX_HOME"])
    home.mkdir(parents=True, exist_ok=True)
    claims = base64.urlsafe_b64encode(json.dumps({"exp": int(expiry.timestamp())}).encode()).decode().rstrip("=")
    path = home / "auth.json"
    path.write_text(
        json.dumps(
            {
                "auth_mode": "chatgpt",
                "tokens": {
                    "access_token": f"e30.{claims}.fixture",
                    "id_token": f"e30.{claims}.fixture",
                    "refresh_token": "fixture-refresh",
                    "account_id": "fixture-account",
                },
            }
        )
    )
    return path


@pytest.mark.anyio
@pytest.mark.parametrize(("expired", "fast"), [(False, "on"), (True, "off")])
async def test_setup_reuses_existing_codex_login_without_login_or_refresh(
    tmp_path: Path, expired: bool, fast: str
) -> None:
    account = _codex_login_file(datetime.now(UTC) + timedelta(hours=-1 if expired else 1))
    original = account.read_bytes()
    path = tmp_path / "config" / "a13n-harness-ui.yaml"
    answers = deque(["subscription", "codex", "gpt-6-sol", fast, "", "full-control"])
    asked, output = [], []

    async def ask(question, selection):
        asked.append(question.key)
        return answers.popleft()

    async def unexpected(*args, **kwargs):
        pytest.fail("Setup discovery must not authenticate, refresh, or prepare a runtime")

    async with open_harness_ui_app(
        HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data")),
        configuration_path=path,
        codex_login=unexpected,
    ) as app:
        assert await run_setup(app, tmp_path, ask_user=ask, emit=output.append)
    assert asked == ["track", "provider", "model", "fast", "tools", "environment"]
    assert not answers
    assert "Using existing Codex login" in "\n".join(output)
    assert account.read_bytes() == original
    assert "fixture-refresh" not in "\n".join(output)
    configuration = await load_harness_ui_configuration(path)
    model = configuration.models["model-codex"]
    assert model.settings["thinking"] == "high"
    assert model.settings["openai_service_tier"] == ("default" if fast == "off" else "priority")
    assert "service_tier" not in model.settings
    assert model.model_characteristics.context_window_tokens == 350000
    assert configuration.document.defaults.environment_profile == "environment-native"


@pytest.mark.anyio
async def test_setup_reuses_an_existing_multi_root_project_without_publishing_a_duplicate(
    tmp_path: Path,
) -> None:
    _codex_login_file(datetime.now(UTC) + timedelta(hours=1))
    directory, notes = tmp_path / "code", tmp_path / "notes"
    directory.mkdir()
    notes.mkdir()
    path = tmp_path / "config" / "a13n-harness-ui.yaml"
    path.parent.mkdir()
    path.write_text('schema_version: "1"\n')
    project = path.parent / "projects" / "custom.yaml"
    project.parent.mkdir()
    project.write_text(
        json.dumps(
            {
                "schema_version": "1",
                "kind": "project",
                "id": "project-custom",
                "name": "Code and notes",
                "roots": [{"path": str(directory)}, {"path": str(notes)}],
            }
        )
    )
    original = project.read_bytes()
    output = []
    answers = deque(["subscription", "codex", "gpt-6-sol", "", "", "full-control"])

    async def ask(question, selection):
        return answers.popleft()

    async with open_harness_ui_app(
        HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data")),
        configuration_path=path,
    ) as app:
        assert await run_setup(app, directory, ask_user=ask, emit=output.append)
        configuration = await app.current_configuration()
        assert set(configuration.projects) == {"project-custom"}
        assert configuration.document.defaults.project is None
        assert await app.ensure_cwd_project(directory) == "project-custom"
    assert project.read_bytes() == original
    assert not (project.parent / "project-local.yaml").exists()


@pytest.mark.anyio
async def test_setup_available_grok_is_default_even_with_broken_codex(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    codex = Path(os.environ["CODEX_HOME"])
    codex.mkdir(parents=True)
    (codex / "auth.json").write_text("broken json")
    grok = tmp_path / "grok-auth.json"
    monkeypatch.setenv("GROK_AUTH_PATH", str(grok))
    grok.write_text(
        json.dumps(
            {
                "https://issuer.example::client": {
                    "key": "fixture-access",
                    "auth_mode": "oidc",
                    "create_time": datetime.now(UTC).isoformat(),
                    "user_id": "fixture-user",
                    "refresh_token": "fixture-refresh",
                    "expires_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
                    "oidc_issuer": "https://issuer.example",
                    "oidc_client_id": "client",
                }
            }
        )
    )
    original = grok.read_bytes()
    answers = deque(["subscription", "grok", "", "", "full-control"])
    output = []

    async def ask(question, selection):
        if question.key == "provider":
            assert question.default == "codex"
            assert "existing login" in selection.choices[1].description
        if question.key == "model":
            assert question.default == "grok-4.7"
        return answers.popleft()

    async with open_harness_ui_app(
        HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data")),
        configuration_path=tmp_path / "config.yaml",
    ) as app:
        assert await run_setup(app, tmp_path, ask_user=ask, emit=output.append)
    assert "Using existing Grok login" in "\n".join(output)
    assert grok.read_bytes() == original
    assert "fixture-access" not in "\n".join(output)


@pytest.mark.anyio
async def test_cancel_setup_does_not_publish_configuration(tmp_path: Path) -> None:
    path = tmp_path / "config" / "a13n-harness-ui.yaml"
    account = _codex_login_file(datetime.now(UTC) + timedelta(hours=1))
    original = account.read_bytes()

    async with open_harness_ui_app(
        HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data")),
        configuration_path=path,
    ) as app:
        for step in ("provider", "model", "fast", "tools", "environment"):
            cancelled = False

            async def ask(question, selection, *, cancel_at=step):
                nonlocal cancelled
                if question.key == cancel_at:
                    cancelled = True
                    raise SetupCancelled()
                return question.default

            assert not await run_setup(app, tmp_path, ask_user=ask, emit=lambda text: None)
            assert cancelled, step
            assert not path.exists(), step
            assert not (path.parent / "models").exists(), step
            assert account.read_bytes() == original, step


@pytest.mark.anyio
async def test_missing_account_offers_explicit_login_and_allows_configuring_later(tmp_path: Path) -> None:
    Path(os.environ["CODEX_HOME"]).mkdir(parents=True)
    answers = deque(["subscription", "codex", "later", "gpt-6-sol", "", "", "full-control"])
    asked = []

    async def ask(question, selection):
        asked.append(question.text)
        if question.text == "Connect Codex":
            assert [choice.value for choice in selection.choices] == ["device", "browser", "retry", "later"]
        return answers.popleft()

    async def unexpected(request):
        pytest.fail("Login requires an explicit selection")

    async with open_harness_ui_app(
        HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data")),
        configuration_path=tmp_path / "config.yaml",
        codex_login=unexpected,
    ) as app:
        assert await run_setup(app, tmp_path, ask_user=ask, emit=lambda text: None)
    assert "Connect Codex" in asked


@pytest.mark.anyio
async def test_back_from_login_can_choose_another_connection(tmp_path: Path) -> None:
    answers = deque(
        [
            "subscription",
            "codex",
            SetupBack(),
            SetupBack(),
            "api",
            "openai-responses",
            "https://api.openai.com/v1",
            "new",
            "env:TEST_KEY",
            "gpt-test",
            "default",
            "",
            "",
            "skip",
            "full-control",
        ]
    )

    async def ask(question, selection):
        value = answers.popleft()
        if isinstance(value, Exception):
            raise value
        return value

    async with open_harness_ui_app(
        HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data")),
        configuration_path=tmp_path / "config.yaml",
    ) as app:
        assert await run_setup(app, tmp_path, ask_user=ask, emit=lambda text: None)
    assert not answers


def test_custom_settings_are_optional_and_connection_change_clears_stale_values() -> None:
    wizard = SetupWizard(advanced=True)
    wizard.accept("subscription")
    wizard.accept("codex")
    wizard.accept("gpt-6-astra")
    for value in ("on", "all", "extended", "low", "", "no", "be concise", "full-control"):
        wizard.accept(value)
    assert wizard.question is None
    assert wizard.selection("/tmp")["model"]["model_characteristics"]["context_window_tokens"] == 872000
    while wizard.history:
        assert wizard.back()
    wizard.accept("api")
    assert wizard.values == {"track": "api", "provider": "api"}
    assert wizard.advanced


@pytest.mark.anyio
async def test_landing_reuses_one_application_and_replaces_question_content() -> None:
    import asyncio

    from a13n_harness_ui.interactive.onboarding import LandingScreen
    from a13n_harness_ui.interactive.setup import Question
    from prompt_toolkit.application import create_app_session
    from prompt_toolkit.input import create_pipe_input
    from prompt_toolkit.output import DummyOutput

    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        async with LandingScreen() as screen:
            application = screen.application
            assert application.full_screen
            # A bare Escape otherwise waits 0.5 s for a longer input sequence and 1 s for a key chord.
            application.ttimeoutlen = application.timeoutlen = 0.05
            focused = asyncio.Event()
            question = Question("first", "First question", "first value", ())

            def observe_focus(app):
                if screen.question is question and app.layout.has_focus(screen.field):
                    focused.set()

            application.after_render.add_handler(observe_focus)
            async with asyncio.timeout(10), asyncio.TaskGroup() as tasks:
                screen.emit("First step status")
                first = tasks.create_task(screen.ask(question))
                await focused.wait()
                pipe.send_text("answer one\r")
                assert await first == "answer one"

                focused.clear()
                question = Question("second", "Second question", "second value", ())
                screen.emit("Second step status")

                async def go_back():
                    with pytest.raises(SetupBack):
                        await screen.ask(question)

                second = tasks.create_task(go_back())
                await focused.wait()
                assert screen.application is application
                assert screen.notice == "Second step status"
                assert screen.field.text == ""
                assert "first value" not in str(screen._choices())
                pipe.send_text("\x1b")
                await second
        assert not application.is_running


@pytest.mark.anyio
async def test_landing_choices_use_available_rows_and_reflow_on_resize(monkeypatch) -> None:
    from a13n_harness_ui.interactive.onboarding import LandingScreen
    from a13n_harness_ui.interactive.selection import Choice, Selection
    from a13n_harness_ui.interactive.setup import Question
    from prompt_toolkit.application import create_app_session
    from prompt_toolkit.data_structures import Size
    from prompt_toolkit.input import create_pipe_input
    from prompt_toolkit.output import DummyOutput
    from prompt_toolkit.utils import get_cwidth

    output = DummyOutput()
    size = Size(rows=40, columns=120)
    monkeypatch.setattr(output, "get_size", lambda: size)
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=output):
        screen = LandingScreen()
        screen.notice = "Choose a provider"
        screen.question = Question("provider", "Available providers", "0")
        screen.selection = Selection(
            tuple(Choice(str(i), f"Provider {i}", "Wide description " * 2) for i in range(30)), cursor=0
        )

        def visible():
            return "".join(text for _, text in screen._choices())

        assert visible().count("Provider ") == 30  # Not capped at four or eight.
        size = Size(rows=15, columns=120)
        assert visible().count("Provider ") == 7
        screen.selection.move(29)
        assert "Provider 29" in visible()
        size = Size(rows=22, columns=35)
        screen.notice = "A long wrapped notice " * 3
        text = visible()
        rows = sum(max(1, (get_cwidth(line) + size.columns - 1) // size.columns) for line in text.splitlines())
        header_rows = (get_cwidth("  " + screen.notice) + size.columns - 1) // size.columns + 1
        assert rows <= size.rows - 6 - header_rows
        assert "Provider 29" in text
        assert text.count("Provider ") < 7


@pytest.mark.anyio
async def test_landing_chat_keeps_terminal_and_enables_composer_only_when_ready(terminal_app) -> None:
    import asyncio
    from types import SimpleNamespace

    from a13n_harness_ui.cli import CliRequest
    from a13n_harness_ui.interactive.onboarding import LandingScreen
    from a13n_harness_ui.interactive.shell import CliShell
    from prompt_toolkit.application import create_app_session
    from prompt_toolkit.input import create_pipe_input
    from prompt_toolkit.output import DummyOutput

    preparing, release = asyncio.Event(), asyncio.Event()

    async def skill_catalog():
        preparing.set()
        await release.wait()
        return None

    async def empty():
        return None

    backend = SimpleNamespace(
        app=terminal_app,
        thinking_choices=lambda: (),
        thread_id=None,
        resumed_transcript=None,
        interaction=empty,
        skill_catalog=skill_catalog,
        cancel=empty,
    )
    loop = asyncio.get_running_loop()
    previous_handler = loop.get_exception_handler()
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        async with LandingScreen() as screen:
            application = screen.application
            shell = CliShell(CliRequest())
            draft, ready = asyncio.Event(), asyncio.Event()

            def observe_draft(buffer):
                if buffer.text == "draft":
                    draft.set()

            def observe_ready(_app):
                if shell.ready:
                    ready.set()

            shell.composer.buffer.on_text_changed.add_handler(observe_draft)
            application.after_render.add_handler(observe_ready)
            async with asyncio.timeout(10), asyncio.TaskGroup() as tasks:
                chat = tasks.create_task(screen.run_chat(shell, backend))
                await preparing.wait()
                assert shell.app is application and application.is_running
                assert not shell.ready
                assert application.renderer.mouse_support()
                shell.mouse = False
                assert not application.renderer.mouse_support()
                pipe.send_text("draft\r")
                await draft.wait()
                assert shell.composer.text == "draft"
                release.set()
                await ready.wait()
                shell.composer.text = ""
                pipe.send_text("/quit\r")
                await chat
        assert not application.is_running
    assert loop.get_exception_handler() is previous_handler


@pytest.mark.anyio
@pytest.mark.parametrize("owner", ["root", "child"])
@pytest.mark.parametrize("active_run", [False, True])
async def test_chat_task_failure_preserves_error_after_terminal_cleanup(
    tmp_path: Path, owner: str, active_run: bool, terminal_app
) -> None:
    import asyncio
    from types import SimpleNamespace

    from a13n_harness_ui.cli import CliRequest
    from a13n_harness_ui.interactive.onboarding import LandingScreen
    from a13n_harness_ui.interactive.shell import CliShell
    from prompt_toolkit.application import create_app_session
    from prompt_toolkit.input import create_pipe_input
    from prompt_toolkit.output import DummyOutput

    async def empty():
        return None

    backend = SimpleNamespace(
        thinking_choices=lambda: (),
        thread_id=None,
        resumed_transcript=None,
        interaction=empty,
        skill_catalog=empty,
        cancel=empty,
        receipt_id=None,
        app=terminal_app,
    )
    loop = asyncio.get_running_loop()
    previous_handler = loop.get_exception_handler()
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        screen = LandingScreen()
        waiting = asyncio.Event()

        async def wait_for_receipt() -> str:
            waiting.set()
            # An internal failure can prevent the terminal receipt being settled.
            await asyncio.Future()
            return "unreachable"

        async with asyncio.timeout(3) as deadline:
            with pytest.raises(ExceptionGroup) as caught:
                async with (
                    screen,
                    open_harness_ui_app(HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"))) as app,
                ):
                    shell = CliShell(CliRequest())

                    async def fail() -> None:
                        while not shell.ready:
                            await asyncio.sleep(0)
                        if active_run:
                            shell.launch(wait_for_receipt(), kind="run")
                            await waiting.wait()
                        raise RuntimeError("owned chat task failed")

                    coordinator = app._root_runs if owner == "root" else app._subagent_operator
                    assert coordinator._task_group is not None
                    coordinator._task_group.start_soon(fail)
                    await screen.run_chat(shell, backend)
        assert not deadline.expired()
        expected, unexpected = caught.value.split(
            lambda exc: isinstance(exc, RuntimeError) and str(exc) == "owned chat task failed"
        )
        assert expected is not None and unexpected is None
        assert shell.job is None or shell.job.done()
        assert not screen.application.is_running
        assert screen._task is None
        assert shell.backend is None
        assert app._root_runs._task_group is None
        assert app._subagent_operator._task_group is None
    assert loop.get_exception_handler() is previous_handler


@pytest.mark.anyio
async def test_landing_busy_cancellation_releases_terminal() -> None:
    import asyncio

    from a13n_harness_ui.interactive.onboarding import LandingScreen
    from prompt_toolkit.application import create_app_session
    from prompt_toolkit.input import create_pipe_input
    from prompt_toolkit.output import DummyOutput

    ready = asyncio.Event()

    async def prepare():
        async with screen:
            ready.set()
            await asyncio.sleep(60)

    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        screen = LandingScreen()
        task = asyncio.create_task(prepare())
        await ready.wait()
        pipe.send_text("\x03")
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, 2)
    assert screen.cancel_requested
    assert not screen.application.is_running


@pytest.mark.anyio
async def test_add_agent_wizard_has_no_publication_confirmation_and_keeps_defaults(tmp_path: Path) -> None:
    _codex_login_file(datetime.now(UTC) + timedelta(hours=1))
    path = tmp_path / "config.yaml"
    answers = deque(["subscription", "codex", "gpt-6-sol", "", "", "full-control"])
    asked = []

    async def ask(question, selection):
        asked.append(question.key)
        return answers.popleft()

    async with open_harness_ui_app(
        HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data")),
        configuration_path=path,
    ) as app:
        assert await run_setup(app, tmp_path, ask_user=ask, emit=lambda text: None)
        root = path.read_bytes()
        asked.clear()
        answers.extend(["new", "subscription", "codex", "gpt-6-astra", "", "", "Astra coding"])
        assert await run_setup(app, tmp_path, ask_user=ask, emit=lambda text: None, add_agent=True)
        assert asked == ["model_source", "track", "provider", "model", "fast", "tools", "name"]
        assert path.read_bytes() == root
        source = await app.current_configuration()
        assert source.models[source.agents["agent-astra-coding"].model].route == "openai-codex:gpt-6-astra"
        assert source.document.defaults.agent == "agent-codex"


@pytest.mark.anyio
@pytest.mark.parametrize("api", [False, True])
async def test_add_model_only_then_add_agent_reuses_exact_model(tmp_path: Path, api: bool) -> None:
    _codex_login_file(datetime.now(UTC) + timedelta(hours=1))
    path = tmp_path / "config.yaml"
    answers = deque(["subscription", "codex", "gpt-6-sol", "", "", "full-control"])
    asked = []

    async def ask(question, selection):
        asked.append(question.key)
        assert answers, question
        return answers.popleft()

    async with open_harness_ui_app(
        HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data")),
        configuration_path=path,
    ) as app:
        assert await run_setup(app, tmp_path, ask_user=ask, emit=lambda text: None)
        baseline = {p: p.read_bytes() for p in tmp_path.rglob("*.yaml")}
        for _ in range(2):
            asked.clear()
            answers.extend(
                [
                    "api",
                    "anthropic",
                    "https://api.anthropic.com",
                    "new",
                    "env:TEST_KEY",
                    "claude-sonnet-4-6",
                    "adaptive",
                    "",
                    "Shared model",
                    "later",
                ]
                if api
                else ["subscription", "codex", "gpt-6-astra", "", "Shared model", "later"]
            )
            assert await run_setup(app, tmp_path, ask_user=ask, emit=lambda text: None, add_model=True)
            assert asked == (
                [
                    "track",
                    "api_provider",
                    "base_url",
                    "credential_source",
                    "credential",
                    "model",
                    "preset",
                    "context",
                    "name",
                    "action",
                ]
                if api
                else ["track", "provider", "model", "fast", "name", "action"]
            )
        source = await app.current_configuration()
        assert set(source.agents) == {"agent-codex"}
        assert {"model-shared-model", "model-shared-model-2"} <= source.models.keys()
        assert all(p.read_bytes() == content for p, content in baseline.items())
        models = {p: p.read_bytes() for p in (tmp_path / "models").glob("*.yaml")}
        for name in ("First agent", "Second agent"):
            asked.clear()
            answers.extend(["model-shared-model", "", name])
            assert await run_setup(app, tmp_path, ask_user=ask, emit=lambda text: None, add_agent=True)
            assert asked == ["model_source", "tools", "name"]
        source = await app.current_configuration()
        assert source.agents["agent-first-agent"].model == "model-shared-model"
        assert source.agents["agent-second-agent"].model == "model-shared-model"
        review = next(
            (c for c in source.agents["agent-first-agent"].capabilities if c.capability == "ToolPermissionsCapability"),
            None,
        )
        assert review is None  # Both connection types use the shared root shortcut.
        assert source.document.security.shell_review.enable
        assert source.document.security.shell_review.model == "model-codex-review"
        assert source.document.security.shell_review.risk_threshold == "extra_high"
        assert set((tmp_path / "models").glob("*.yaml")) == set(models)
        assert all(p.read_bytes() == content for p, content in {**baseline, **models}.items())


@pytest.mark.anyio
async def test_add_agent_can_back_out_of_existing_model_and_create_new(tmp_path: Path) -> None:
    _codex_login_file(datetime.now(UTC) + timedelta(hours=1))
    answers = deque(["subscription", "codex", "gpt-6-sol", "", "", "full-control"])

    async def ask(question, selection):
        value = answers.popleft()
        if isinstance(value, Exception):
            raise value
        return value

    async with open_harness_ui_app(
        HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data")),
        configuration_path=tmp_path / "config.yaml",
    ) as app:
        assert await run_setup(app, tmp_path, ask_user=ask, emit=lambda text: None)
        answers.extend(
            ["model-codex", SetupBack(), "new", "subscription", "codex", "gpt-6-astra", "", "", "Independent"]
        )
        assert await run_setup(app, tmp_path, ask_user=ask, emit=lambda text: None, add_agent=True)
        source = await app.current_configuration()
        assert source.agents["agent-independent"].model == "model-agent-independent"
        assert source.models["model-agent-independent"].route == "openai-codex:gpt-6-astra"


@pytest.mark.anyio
@pytest.mark.parametrize("method", ["device", "browser"])
async def test_inline_login_uses_shared_sessions_and_survives_setup_cancellation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, method: str
) -> None:
    from a13n_harness.providers.model.oauth import CodexLoginResult
    from anyio import Event, fail_after
    from pydantic_ai.providers.openai_codex import OpenAICodexCredentials

    from .test_model_accounts import _jwt

    home = Path(os.environ["CODEX_HOME"])
    home.mkdir(parents=True)
    presented = Event()
    messages = []

    async def authorize(request, selected_method, present):
        assert selected_method == method
        present(verification_url="https://example.test/login", user_code="TEST-CODE")
        await presented.wait()
        expiry = datetime.now(UTC) + timedelta(hours=1)
        token = _jwt(expires_at=expiry, account_id="test-account")
        return CodexLoginResult(
            credentials=OpenAICodexCredentials(
                account_id="test-account", access_token=token, refresh_token="secret-refresh"
            ),
            id_token=token,
        )

    def emit(message):
        messages.append(message)
        if "TEST-CODE" in message:
            presented.set()

    async def ask(question, selection):
        if question.key == "track":
            return "subscription"
        if question.key == "provider":
            return "codex"
        if question.key == "action":
            return method
        raise SetupCancelled()

    monkeypatch.setattr("a13n_harness_ui.model_accounts.login.authorize_codex", authorize)
    configuration = tmp_path / "config.yaml"
    with fail_after(5):
        async with open_harness_ui_app(
            HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data")), configuration_path=configuration
        ) as app:
            assert not await run_setup(app, tmp_path, ask_user=ask, emit=emit)
            assert await app.active_login() is None
            assert (await app.setup_status()).providers[0].available
    assert (tmp_path / "data/oauth/accounts/acct-codex-default.json").exists()
    assert not (home / "auth.json").exists()
    assert not configuration.exists()
    assert "secret-refresh" not in "\n".join(messages)


@pytest.mark.anyio
async def test_cancelling_inline_login_stops_the_shared_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    from a13n_harness_ui.interactive.onboarding import _ensure_account
    from a13n_harness_ui.model_authoring import SUBSCRIPTION_CONNECTIONS
    from anyio import Event, fail_after

    Path(os.environ["CODEX_HOME"]).mkdir(parents=True)
    waiting = Event()

    async def authorize(request, method, present):
        present(verification_url="https://example.test/login", user_code="TEST-CODE")
        waiting.set()
        await Event().wait()

    async def ask(question, selection):
        return "device"

    monkeypatch.setattr("a13n_harness_ui.model_accounts.login.authorize_codex", authorize)
    async with open_harness_ui_app(
        HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data")),
        configuration_path=tmp_path / "config.yaml",
    ) as app:
        with fail_after(5):
            codex = SUBSCRIPTION_CONNECTIONS[0].account
            assert codex is not None
            task = asyncio.create_task(_ensure_account(app, codex, ask, lambda message: None))
            started = asyncio.create_task(waiting.wait())
            try:
                done, _ = await asyncio.wait((task, started), return_when=asyncio.FIRST_COMPLETED)
                if task in done:
                    task.result()
                    pytest.fail("Setup returned before starting account authorization")
            finally:
                started.cancel()
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            assert await app.active_login() is None
    assert not (Path(os.environ["CODEX_HOME"]) / "auth.json").exists()


@pytest.mark.anyio
@pytest.mark.parametrize("reentry", [False, True])
async def test_cli_acp_authentication_and_optional_import(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reentry: bool
) -> None:
    from a13n_harness_ui.acp_auth import AcpAuthMethod, AcpAuthStatus
    from a13n_harness_ui.acp_sessions import AcpPresetView
    from a13n_harness_ui.app import HarnessUiApp
    from a13n_harness_ui.configuration.setup import SetupSelection

    path = tmp_path / "config.yaml"
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"))
    presets = (
        AcpPresetView(id="codex", name="Codex", detected_path="/usr/bin/codex"),
        AcpPresetView(id="claude_code", name="Claude Code", detected_path="/usr/bin/claude"),
    )
    monkeypatch.setattr("a13n_harness_ui.acp_sessions.acp_presets", lambda: presets)
    auth_calls: list[tuple[str, str | None]] = []
    method = AcpAuthMethod(id="browser", name="Browser login", kind="agent")

    async def auth(self, request):
        assert request.preset == "codex"
        assert not (tmp_path / "acp_agents").exists()
        auth_calls.append((request.action, request.method_id))
        if request.action == "login":
            return AcpAuthStatus(state="login_completed")
        return (
            AcpAuthStatus(state="auth_required", methods=(method,))
            if len(auth_calls) == 1
            else AcpAuthStatus(state="ready")
        )

    monkeypatch.setattr(HarnessUiApp, "acp_preset_auth", auth)
    asked = []
    messages = []

    async def ask(question, selection):
        asked.append(question.key)
        if question.key == "track":
            assert "Claude Code" in selection.choices[0].description
            return "subscription"
        if question.key == "provider":
            assert selection.choices[0].value == "codex"
            assert "Recommended" in selection.choices[0].label
            assert "acp:codex" not in question.choices
            return "more"
        if question.key == "subscription_more":
            assert "Live Voice" in next(item.description for item in selection.choices if item.value == "chatgpt")
            return "acp:codex"
        if question.key == "action":
            if question.text == "Next action":
                assert any("Choose local CLI numbers or IDs" in message for message in messages)
                return "retry"
            assert "later" in question.choices
            return "login:0"
        if question.key == "additional_acp":
            assert question.choices == ("claude_code",)
            assert selection.multiple
            return "not-a-cli" if asked.count("additional_acp") == 1 else "claude_code"
        if question.key == "set_default":
            assert "Default Agent" in question.text
            assert question.default == "no"
            assert [choice.label for choice in selection.choices] == ["Keep current default", "Set as default"]
        if question.key == "save":
            assert selection.choices[0].label == "Save connection"
        return question.default

    async with open_harness_ui_app(settings, configuration_path=path, mcp_input_enabled=True) as app:
        if reentry:
            assert (await app.apply_setup(SetupSelection(environment_profile="environment-native"))).completed
            original = path.read_bytes()
        assert await run_setup(app, tmp_path, ask_user=ask, emit=messages.append)
        assert ("set_default" in asked) == reentry
        assert auth_calls == [("probe", None), ("login", "browser"), ("probe", None)]
        assert "Ready · Signed in" in messages
        assert any("Choose local CLI numbers or IDs" in message for message in messages)
        configuration = await load_harness_ui_configuration(path)
        assert set(configuration.acp_agents) == {"acp-codex", "acp-claude-code"}
        if reentry:
            assert path.read_bytes() == original
        else:
            assert configuration.document.defaults.agent == "acp-codex"
