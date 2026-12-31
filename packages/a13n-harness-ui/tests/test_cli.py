from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import a13n_harness_ui.cli as cli_module
import a13n_harness_ui.cli_runtime as runtime_module
import pytest
from a13n_harness.providers.model.oauth import CodexLoginResult, GrokCredentials
from a13n_harness_ui.app import open_harness_ui_app
from a13n_harness_ui.cli import CliRequest, cli
from a13n_harness_ui.errors import ConfigurationError
from a13n_harness_ui.extensions import LOCAL_ENVD_ADAPTER_KEY
from a13n_harness_ui.model_accounts import DEFAULT_GROK_OAUTH_SCOPE, GrokLoginRequest
from click.testing import CliRunner
from pydantic_ai.providers.openai_codex import OpenAICodexCredentials

from .app_test_support import _settings, _write_configuration
from .test_subscription_accounts import _external


def _config(root: Path, data: Path, action: str, *, exit_code: int = 0) -> dict:
    result = CliRunner().invoke(
        cli,
        ["--config", str(root), "--data-root", str(data), "config", action, "--format", "json"],
        catch_exceptions=False,
    )
    assert result.exit_code == exit_code, result.output
    return json.loads(result.stdout)


def test_config_checks_do_not_bootstrap_the_app(tmp_path: Path) -> None:
    _external(tmp_path / "isolated-home")
    data = tmp_path / "state"
    root = tmp_path / "a13n-harness-ui.yaml"
    root.write_text("not: [valid\n")
    assert _config(root, data, "path") == {"configuration_path": str(root.resolve()), "data_root": str(data.resolve())}
    assert _config(root, data, "validate", exit_code=1)["valid"] is False
    _write_configuration(tmp_path)
    result = _config(root, data, "validate")
    assert result["valid"] and result["candidate_generation_digest"]
    assert result["accepted_generation_digest"] is None
    assert not data.exists()

    async def start() -> None:
        async with open_harness_ui_app(_settings(data), configuration_path=root) as app:
            assert (await app.status()).accepted_generation_digest == result["candidate_generation_digest"]
            assert (await app.subscription_accounts.get("acct-codex-default")).upstream_account_id == "upstream-codex"

    asyncio.run(start())


@pytest.mark.anyio
async def test_validate_preserves_the_accepted_generation_until_startup_with_another_yaml(tmp_path: Path) -> None:
    root = _write_configuration(tmp_path)
    data = tmp_path / "state"
    other = tmp_path / "other"
    other.mkdir()
    candidate = _write_configuration(other, instructions="Other Agent").rename(other / "other.yaml")
    async with open_harness_ui_app(_settings(data), configuration_path=root) as app:
        original = await app.current_configuration()
        assert original is not None
        result = await asyncio.to_thread(_config, candidate, data, "validate")
        assert result["candidate_generation_digest"] != original.source_digest
        assert await app.current_configuration() == original
        profile = candidate.parent / "extensions" / "custom.yaml"
        profile.parent.mkdir()
        profile.write_text(
            'schema_version: "1"\nkind: environment_profile\nid: environment-custom\nname: Custom\n'
            f"provider_key: absent_provider\nadapter_key: {LOCAL_ENVD_ADAPTER_KEY}\n"
        )
        invalid = await asyncio.to_thread(_config, candidate, data, "validate", exit_code=1)
        assert invalid["error"]["code"] == "environment_provider_missing"
        assert await app.current_configuration() == original

    profile.unlink()
    async with open_harness_ui_app(_settings(data), configuration_path=candidate) as restarted:
        assert (await restarted.status()).accepted_generation_digest == result["candidate_generation_digest"]


def test_click_reports_invalid_and_conflicting_options_as_usage_errors() -> None:
    runner = CliRunner()

    invalid_provider = runner.invoke(cli, ["login", "unsupported"])
    conflicting_environment = runner.invoke(
        cli,
        ["run", "inspect", "--environment-mode", "sandbox", "--environment-profile", "custom"],
    )
    removed = runner.invoke(cli, ["thread", "list"])

    assert invalid_provider.exit_code == 2
    assert "Invalid value" in invalid_provider.output
    assert "unsupported" in invalid_provider.output
    assert conflicting_environment.exit_code == 2
    assert "cannot be combined" in conflicting_environment.output
    assert removed.exit_code == 2
    assert "No such command" in removed.output


def test_harness_ui_errors_have_stable_text_and_json_envelopes(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fail(request: CliRequest) -> int:
        del request
        raise ConfigurationError("Configuration is unavailable.", code="configuration_unavailable")

    monkeypatch.setattr(runtime_module, "_run", fail)
    runner = CliRunner()

    text = runner.invoke(cli, ["run", "inspect"])
    structured = runner.invoke(cli, ["run", "inspect", "--format", "json"])

    assert text.exit_code == structured.exit_code == 1
    assert text.stdout == ""
    assert text.stderr == "Error [configuration_unavailable]: Configuration is unavailable.\n"
    assert json.loads(structured.stdout) == {
        "error": {"code": "configuration_unavailable", "message": "Configuration is unavailable."}
    }
    assert structured.stderr == ""


def test_auth_login_interruption_exits_130(monkeypatch: pytest.MonkeyPatch) -> None:
    async def run(request: CliRequest) -> int:
        del request
        raise KeyboardInterrupt

    monkeypatch.setattr(runtime_module, "_run", run)

    result = CliRunner().invoke(cli, ["login", "grok"])

    assert result.exit_code == 130
    assert result.output == ""


@pytest.mark.anyio
async def test_codex_cli_login_uses_harness_oauth_flow(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    credentials = CodexLoginResult(
        credentials=OpenAICodexCredentials(
            account_id="account-1",
            access_token="access-secret",
            refresh_token="refresh-secret",
        ),
        id_token="access-secret",
    )

    class Flow:
        def authorization_url(self) -> str:
            return "https://auth.example/authorize"

        async def exchange_login_from_callback(self) -> CodexLoginResult:
            return credentials

    monkeypatch.setattr("a13n_harness.providers.model.oauth.CodexLoginFlow", Flow)

    from a13n_harness_ui.model_accounts.codex import CodexLoginRequest

    result = await runtime_module._codex_cli_login(CodexLoginRequest(replacing_shared_account=False), device_code=False)

    assert result is credentials
    assert "https://auth.example/authorize" in capsys.readouterr().err


@pytest.mark.anyio
async def test_grok_cli_login_uses_native_browser_oauth_flow(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    credentials = GrokCredentials(
        account_id="account-1",
        auth_mode="oidc",
        create_time=datetime.now(UTC),
        expires_at=datetime.now(UTC) + timedelta(hours=1),
        issuer="https://auth.x.ai",
        client_id="b1a00492-073a-47ea-816f-4c329264a828",
        access_token="access-secret",
        refresh_token="refresh-secret",
    )
    discovered: list[dict[str, object]] = []

    class Flow:
        @classmethod
        async def discover(cls, **kwargs: object) -> Flow:
            discovered.append(kwargs)
            return cls()

        def authorization_url(self) -> str:
            return "https://auth.example/authorize"

        async def exchange_code_from_callback(self, *, timeout_seconds: float) -> GrokCredentials:
            assert timeout_seconds == 900
            return credentials

    monkeypatch.setattr("a13n_harness_ui.model_accounts.login.GrokOAuthFlow", Flow)

    result = await runtime_module._grok_cli_login(
        GrokLoginRequest(scope=DEFAULT_GROK_OAUTH_SCOPE, replacing_shared_account=False),
        device_code=False,
    )

    assert result is credentials
    assert discovered[0]["issuer"] == "https://auth.x.ai"
    assert "grok-cli:access" in discovered[0]["scopes"]
    captured = capsys.readouterr()
    assert "https://auth.example/authorize" in captured.err
    assert "access-secret" not in captured.err
    assert captured.out == ""


@pytest.mark.anyio
async def test_grok_cli_login_uses_device_authorization_when_requested(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    credentials = GrokCredentials(
        account_id="account-1",
        auth_mode="oidc",
        create_time=datetime.now(UTC),
        expires_at=datetime.now(UTC) + timedelta(hours=1),
        issuer="https://issuer.example",
        client_id="client-id",
        access_token="access-secret",
        refresh_token="refresh-secret",
    )

    class Authorization:
        verification_uri = "https://issuer.example/device"
        verification_uri_complete = None
        user_code = "ABCD-1234"
        expires_in = 600

        async def wait_for_credentials(self) -> GrokCredentials:
            return credentials

    class DeviceFlow:
        @classmethod
        async def start(cls, **kwargs: object) -> Authorization:
            assert kwargs["issuer"] == "https://issuer.example"
            assert kwargs["client_id"] == "client-id"
            return Authorization()

    monkeypatch.setattr("a13n_harness_ui.model_accounts.login.GrokDeviceAuthorizationFlow", DeviceFlow)

    result = await runtime_module._grok_cli_login(
        GrokLoginRequest(
            scope="https://issuer.example::client-id",
            replacing_shared_account=False,
        ),
        device_code=True,
    )

    assert result is credentials
    captured = capsys.readouterr()
    assert "https://issuer.example/device" in captured.err
    assert "ABCD-1234" in captured.err
    assert "access-secret" not in captured.err
    assert captured.out == ""


def test_cli_key_input_is_hidden_and_login_defaults_to_device(monkeypatch: pytest.MonkeyPatch) -> None:
    from click.testing import CliRunner

    requests = []
    monkeypatch.setattr(cli_module, "_execute", requests.append)
    runner = CliRunner()
    response = runner.invoke(cli_module.cli, ["auth", "key", "set", "key-test"], input="secret-command-key\n")
    assert response.exit_code == 0, response.output
    assert "secret-command-key" not in response.output
    assert "secret-command-key" not in repr(requests[0])
    assert requests[0].credential_key.get_secret_value() == "secret-command-key"
    assert runner.invoke(cli_module.cli, ["login", "codex"]).exit_code == 0
    assert requests[-1].device_code is True
    assert runner.invoke(cli_module.cli, ["login", "grok", "--browser"]).exit_code == 0
    assert requests[-1].device_code is False


@pytest.mark.parametrize(
    ("browser_args", "browser_env", "no_sandbox"),
    [([], None, False), (["--browser-no-sandbox"], None, True), ([], "1", True), (["--browser-sandbox"], "1", False)],
)
def test_webui_dispatches_to_one_web_host_app(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, browser_args, browser_env, no_sandbox
) -> None:
    from contextlib import asynccontextmanager

    import a13n_harness_ui.webui as webui_module

    factory_calls = []
    listeners = []
    monkeypatch.delenv("A13N_HARNESS_UI_BROWSER_NO_SANDBOX", raising=False)
    if browser_env is not None:
        monkeypatch.setenv("A13N_HARNESS_UI_BROWSER_NO_SANDBOX", browser_env)

    @asynccontextmanager
    async def open_app(settings, **kwargs):
        factory_calls.append(kwargs)
        yield object()

    async def serve(factory, **kwargs):
        listeners.append(kwargs)
        async with factory():
            assert len(factory_calls) == 1

    monkeypatch.setattr(runtime_module, "open_harness_ui_app", open_app)
    monkeypatch.setattr(webui_module, "run", serve)
    result = CliRunner().invoke(
        cli,
        [
            "--config",
            str(tmp_path / "a13n-harness-ui.yaml"),
            "--data-root",
            str(tmp_path / "data"),
            "webui",
            "--port",
            "9001",
            "--api-key",
            "listener-secret",
            *browser_args,
        ],
    )
    assert result.exit_code == 0, result.output
    assert listeners == [
        {
            "host": "127.0.0.1",
            "port": 9001,
            "api_key": "listener-secret",
            "dangerously_bypass_permission": False,
            "no_update_check": False,
        }
    ]
    assert factory_calls[0]["host_mode"] == "webui"
    assert factory_calls[0]["browser_no_sandbox"] is no_sandbox
    assert factory_calls[0]["codex_login"] is None
    assert factory_calls[0]["grok_login"] is None
    assert "listener-secret" not in repr(CliRequest(web_api_key="listener-secret"))


@pytest.mark.parametrize(
    "platform,libc,configured,expected",
    [("linux", "glibc", None, 1), ("linux", None, None, 0), ("darwin", "glibc", None, 0), ("linux", "glibc", "8", 0)],
)
def test_malloc_arena_default_is_process_local(monkeypatch, platform, libc, configured, expected):
    import ctypes
    import os
    from types import SimpleNamespace
    from unittest.mock import Mock

    mallopt = Mock()
    monkeypatch.setattr(cli_module.sys, "platform", platform)
    monkeypatch.setattr(os, "confstr", lambda _: libc, raising=False)
    monkeypatch.setattr(ctypes, "CDLL", lambda _: SimpleNamespace(mallopt=mallopt))
    if configured is None:
        monkeypatch.delenv("MALLOC_ARENA_MAX", raising=False)
    else:
        monkeypatch.setenv("MALLOC_ARENA_MAX", configured)
    cli_module._limit_malloc_arenas.cache_clear()
    try:
        cli_module._limit_malloc_arenas()
        cli_module._limit_malloc_arenas()
    finally:
        cli_module._limit_malloc_arenas.cache_clear()
    assert mallopt.call_count == expected
    if expected:
        mallopt.assert_called_once_with(-8, 2)
    assert os.environ.get("MALLOC_ARENA_MAX") == configured


def test_malloc_arena_bootstrap_tolerates_missing_ctypes(monkeypatch):
    import builtins
    import os

    original_import = builtins.__import__

    def missing_ctypes(name, *args, **kwargs):
        if name == "ctypes":
            raise ModuleNotFoundError("No module named '_ctypes'", name="_ctypes")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(cli_module.sys, "platform", "linux")
    monkeypatch.setattr(os, "confstr", lambda _: "glibc", raising=False)
    monkeypatch.delenv("MALLOC_ARENA_MAX", raising=False)
    monkeypatch.setattr(builtins, "__import__", missing_ctypes)
    cli_module._limit_malloc_arenas.cache_clear()
    try:
        cli_module._limit_malloc_arenas()
    finally:
        cli_module._limit_malloc_arenas.cache_clear()
    assert "MALLOC_ARENA_MAX" not in os.environ
