"""Exercise outbound ACP agent authentication, discovery, and session options."""

from __future__ import annotations

import asyncio
import json
import math
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from a13n_harness.acp import (
    AcpEnvironmentClient,
    AcpError,
    AcpSessionRuntime,
    AcpSessionSetup,
    LocalStdioTransport,
)
from a13n_harness_ui.acp_auth import AcpAuthRequest, acp_auth, auth_input_scope
from a13n_harness_ui.acp_sessions import (
    AcpOptionChange,
    AcpOptionPreviewChange,
    AcpOptionSelection,
    AcpSessions,
    AcpSessionState,
    acp_options_scope,
    local_transport,
)
from a13n_harness_ui.configuration import canonical_digest
from a13n_harness_ui.configuration.models import AcpAgentResource
from a13n_harness_ui.errors import HarnessUiError
from a13n_harness_ui.mcp_runtime.inputs import Inputs, McpInputResponse
from acp import RequestError, schema

from .acp_execution_support import _PEER, _resource, _selection, _ui_peer_config
from .acp_test_support import FramePeer, script_local_peer
from .fixtures.acp_model_script import model_peer

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("migrated_databases")]


def test_native_launch_inherits_local_cli_environment(tmp_path: Path) -> None:
    user_bin = tmp_path / ".local" / "bin"
    user_bin.mkdir(parents=True)
    inherited = {
        "PATH": "/bin",
        "HOME": str(tmp_path),
        "DBUS_SESSION_BUS_ADDRESS": "unix:path=/tmp/test-bus",
        "HTTPS_PROXY": "http://localhost:8080",
        "GEMINI_HOME": "/test/profile",
    }
    transport = local_transport(
        _resource(),
        "/workspace",
        environ={**inherited, "A13N_ACP_MCP_URL": "internal", "A13N_ACP_MCP_TOKEN": "internal"},
    )
    assert not transport.inherit_environment
    assert transport.environment == {
        **inherited,
        "PATH": f"/bin{os.pathsep}{user_bin}" if os.name == "posix" else "/bin",
    }


async def test_automatic_acp_probe_never_resolves_npx(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    looked_up: list[str] = []

    def which(command: str, *, path: str) -> str | None:
        looked_up.append(command)
        return str(tmp_path / "npx") if command == "npx" else None

    monkeypatch.setattr("a13n_harness_ui.acp_sessions.shutil.which", which)
    resource = AcpAgentResource(
        schema_version="1", kind="acp_agent", id="acp-claude", name="Claude Code", preset="claude_code"
    )
    result = await acp_auth(resource, tmp_path, AcpAuthRequest(action="probe", installed_only=True), None)
    assert result.state == "executable_missing"
    assert looked_up == ["claude-agent-acp"]


async def test_acp_auth_probe_and_browser_login(tmp_path: Path) -> None:
    resource = _resource().model_copy(update={"args": (str(_PEER), "auth")})
    changed = asyncio.Event()

    async def notify(_: str) -> None:
        changed.set()

    inputs = Inputs(notify)
    missing = resource.model_copy(update={"command": str(tmp_path / "missing")})
    assert (await acp_auth(missing, tmp_path, AcpAuthRequest(action="probe"), inputs)).state == "executable_missing"
    status = await acp_auth(resource, tmp_path, AcpAuthRequest(action="probe"), inputs)
    assert status.state == "ready" and status.logout_supported
    logged_out = resource.model_copy(update={"args": (str(_PEER), "auth-required")})
    auth_required = await acp_auth(logged_out, tmp_path, AcpAuthRequest(action="probe"), inputs)
    assert auth_required.state == "auth_required"
    (browser,) = auth_required.methods
    assert browser.id == "browser" and browser.kind == "agent"
    assert browser.terminal_command is None
    assert "top-secret" not in auth_required.model_dump_json()
    with pytest.raises(HarnessUiError, match="protocol login method"):
        await acp_auth(resource, tmp_path, AcpAuthRequest(action="login", method_id="terminal"), inputs)
    try:
        async with asyncio.TaskGroup() as group:
            login = group.create_task(
                acp_auth(resource, tmp_path, AcpAuthRequest(action="login", method_id="browser"), inputs)
            )
            async with asyncio.timeout(10):
                await changed.wait()
            scope = {auth_input_scope(resource.id)}
            (request,) = inputs.requests(scope)
            assert request.mode == "url" and request.state == "pending"
            assert request.url == "https://example.com/sign-in"
            assert not login.done()
            await inputs.respond(scope, request.request_id, McpInputResponse(action="accept"))
        assert login.result().state == "login_completed"
        assert (await acp_auth(resource, tmp_path, AcpAuthRequest(action="logout"), inputs)).state == "logout_completed"
    finally:
        await inputs.close()


@pytest.mark.parametrize(
    ("peer_name", "version", "auth_state"),
    [
        ("claude-agent-acp", "0.115.0", "unauthenticated"),
        ("codex-acp", "2.13.0", "unknown"),
        ("codex-acp", "2.13.0", "method_not_found"),
    ],
)
async def test_acp_probe_handles_current_adapter_auth_shapes(
    peer_name: str,
    version: str,
    auth_state: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    claude = peer_name == "claude-agent-acp"
    methods = (
        [
            {
                "id": "console-login",
                "name": "Anthropic Console",
                "type": "terminal",
                "args": ["--cli", "auth", "login", "--console"],
            }
        ]
        if claude
        else [{"id": "chat-gpt-device-code", "name": "ChatGPT (device code)"}]
    )
    calls = []

    def reply(request: dict[str, Any]) -> list[dict[str, Any]]:
        method = request["method"]
        calls.append(method)
        if method == "initialize":
            assert request["params"]["clientCapabilities"]["auth"]["terminal"] is True
            result = {
                "protocolVersion": 1,
                "agentInfo": {"name": f"@agentclientprotocol/{peer_name}", "version": version},
                "agentCapabilities": {"auth": {"status": {}, "logout": {}}},
                "authMethods": methods,
            }
            return [
                {"jsonrpc": "2.0", "id": request["id"], "result": result},
                {"jsonrpc": "2.0", "method": "auth/status_update", "params": {"state": "unknown"}},
            ]
        elif method == "auth/status":
            if auth_state == "method_not_found":
                return [
                    {"jsonrpc": "2.0", "id": request["id"], "error": {"code": -32601, "message": "Method not found"}}
                ]
            result = {"state": auth_state}
        elif method == "session/new" and not claude:
            return [
                {"jsonrpc": "2.0", "id": request["id"], "error": {"code": -32000, "message": "Authentication required"}}
            ]
        else:
            raise AssertionError(method)
        return [{"jsonrpc": "2.0", "id": request["id"], "result": result}]

    args = ("fixture-peer-auth",)
    script_local_peer(monkeypatch, args, lambda: FramePeer(reply))
    resource = _resource().model_copy(update={"args": args})
    status = await acp_auth(resource, tmp_path, AcpAuthRequest(action="probe"), None)
    assert "Unhandled error while handling notification" not in caplog.text
    assert status.state == "auth_required" and status.logout_supported
    assert (status.agent_name, status.agent_version) == (f"@agentclientprotocol/{peer_name}", version)
    (method,) = status.methods
    if claude:
        assert calls == ["initialize", "auth/status"]
        assert method.kind == "terminal"
        assert method.argv == (sys.executable, *args, "--cli", "auth", "login", "--console")
        assert method.terminal_command and "--console" in method.terminal_command
    else:
        assert calls == ["initialize", "auth/status", "session/new"]
        assert method.kind == "agent" and method.id == "chat-gpt-device-code"


def test_acp_terminal_auth_command_targets_host_shell() -> None:
    from a13n_harness_ui.acp_auth import _terminal_command

    argv = ("path/O'Brien tools/claude-agent-acp", "--cli", "auth", "login", "--console")
    assert _terminal_command(argv, windows=True) == (
        "& 'path/O''Brien tools/claude-agent-acp' '--cli' 'auth' 'login' '--console'"
    )
    assert _terminal_command(argv, windows=False) == (
        "'path/O'\"'\"'Brien tools/claude-agent-acp' --cli auth login --console"
    )


def _preview_resource(*flags: str) -> AcpAgentResource:
    return _resource().model_copy(update={"args": (str(_PEER), "ui", "null-model", "unique-session", *flags)})


class PreviewRuntime:
    """Scripted SDK runtime for the UI-owned preview residency/selection policy."""

    def __init__(self, client: AcpEnvironmentClient, calls: list[str], flags: set[str], *, model_ready: bool):
        self.client, self.calls, self.flags = client, calls, flags
        self.model_ready = model_ready
        self.connected = True
        self.session_idle = True
        self.pending_context_reset = False
        self.config_options: tuple[schema.SessionConfigOptionSelect, ...] = ()

    async def open_session(self, setup: AcpSessionSetup) -> None:
        self.calls.append("session/new")
        if self.config_options and "reject-reset" in self.flags:
            raise RequestError.method_not_found("session/new")
        self.config_options = tuple(
            schema.SessionConfigOptionSelect(
                type="select",
                id=category,
                name=category,
                category=category,
                current_value=current,
                options=[schema.SessionConfigSelectOption(value=value, name=value) for value in choices],
            )
            for category, current, choices in (
                ("model", "", () if "empty-model" in self.flags and not self.model_ready else ("a", "b")),
                ("mode", "chat", ("chat", "plan")),
            )
            if category != "model" or self.model_ready or "empty-model" in self.flags
        )

    async def wait_for_config_options(self, predicate, timeout: float) -> None:
        pass

    async def close_session(self) -> bool:
        if "close-session" not in self.flags:
            return False
        self.calls.append("session/close")
        if "reject-close" in self.flags:
            raise RequestError.method_not_found("session/close")
        return True

    async def set_config_option(self, key: str, value: str | bool) -> None:
        self.calls.append("session/set_config_option")
        self.config_options = tuple(
            item.model_copy(update={"current_value": value})
            if item.id == key
            else item.model_copy(update={"current_value": "plan"})
            if item.id == "mode" and key == "model" and value == "a" and "sticky-model-mode" in self.flags
            else item
            for item in self.config_options
        )


@pytest.fixture
def scripted_preview(monkeypatch):
    calls: list[str] = []
    runtimes: list[PreviewRuntime] = []
    pending_model = asyncio.Event()

    @asynccontextmanager
    async def open_runtime(transport: LocalStdioTransport, *, client: AcpEnvironmentClient, **_):
        flags = set(transport.arguments[4:])
        runtime = PreviewRuntime(
            client, calls, flags, model_ready="wait-for-model" not in flags or pending_model.is_set()
        )
        calls.append("initialize")
        runtimes.append(runtime)
        try:
            yield runtime
        finally:
            runtime.connected = False

    monkeypatch.setattr(AcpSessionRuntime, "open", staticmethod(open_runtime))
    return calls, runtimes, pending_model


class NotifyingLock(asyncio.Lock):
    def __init__(self):
        super().__init__()
        self.queued = asyncio.Event()

    async def acquire(self) -> bool:
        if self.locked():
            self.queued.set()
        return await super().acquire()


async def test_acp_preview_reopens_when_the_catalog_is_missing(tmp_path, scripted_preview):
    sessions = AcpSessions()
    methods, runtimes, release_model = scripted_preview
    resource = _preview_resource("wait-for-model", "empty-model")
    cwd = str(tmp_path)
    try:
        with pytest.raises(HarnessUiError) as missing:
            await sessions.preview_options(resource, cwd)
        assert missing.value.code == "acp_catalog_unavailable"
        assert methods.count("initialize") == 4
        assert all(not runtime.connected for runtime in runtimes)
        release_model.set()
        result = await sessions.preview_options(resource, cwd)
        assert next(option for option in result.options if option.is_model).choices
    finally:
        await sessions.close()


async def test_catalog_snapshot_singleflight_survives_cancelled_read(tmp_path, monkeypatch, scripted_preview):
    methods, _, _ = scripted_preview
    sessions = AcpSessions()
    resource = _preview_resource()
    cwd = str(tmp_path)
    started, release = asyncio.Event(), asyncio.Event()
    preview = sessions.preview_options

    async def delayed_preview(*args, **kwargs):
        started.set()
        await release.wait()
        return await preview(*args, **kwargs)

    monkeypatch.setattr(sessions, "preview_options", delayed_preview)
    first = asyncio.create_task(sessions.catalog_options(resource, cwd, None))
    try:
        await started.wait()
        second = asyncio.create_task(sessions.catalog_options(resource, cwd, None))
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        release.set()
        assert {item.id: item.value for item in await second} == {"model": "", "mode": ""}
        assert methods.count("initialize") == 1
        assert await sessions.catalog_options(resource, cwd, None)
        assert methods.count("initialize") == 1
    finally:
        await sessions.close()


async def test_catalog_invalidation_replaces_preview_during_cleanup(tmp_path, monkeypatch, scripted_preview):
    methods, runtimes, _ = scripted_preview
    sessions = AcpSessions()
    resource = _preview_resource("close-session")
    cwd = str(tmp_path)
    started = asyncio.Event()
    original_wait = PreviewRuntime.wait_for_config_options

    async def block_reused_preview(runtime, predicate, timeout):
        if runtime is runtimes[0]:
            started.set()
            await asyncio.Future()
        await original_wait(runtime, predicate, timeout)

    try:
        # A selected preview seeds only its model variant. The default catalog still needs discovery.
        await sessions.preview_options(
            resource, cwd, AcpOptionPreviewChange(selection=_selection(acp_options_scope(resource, cwd), model="b"))
        )
        monkeypatch.setattr(PreviewRuntime, "wait_for_config_options", block_reused_preview)
        reader = asyncio.create_task(sessions.catalog_options(resource, cwd, None))
        async with asyncio.timeout(2):
            await started.wait()
        await asyncio.gather(sessions.clear_previews(), sessions.preview_options(resource, cwd))
        with pytest.raises(HarnessUiError) as invalidated:
            await reader
        assert invalidated.value.code == "acp_session_unavailable"
        assert not runtimes[0].connected and runtimes[1].connected
        assert await sessions.catalog_options(resource, cwd, None)
        assert methods.count("initialize") == 2
    finally:
        await sessions.close()


async def test_acp_preview_reset_propagates_auth_required(tmp_path, monkeypatch, scripted_preview):
    methods, _, _ = scripted_preview
    sessions = AcpSessions()
    resource = _preview_resource("close-session")
    cwd = str(tmp_path)
    try:
        await sessions.preview_options(
            resource, cwd, AcpOptionPreviewChange(selection=_selection(acp_options_scope(resource, cwd), model="b"))
        )

        async def require_auth(_runtime, _setup):
            raise AcpError("acp_auth_required", "Sign in again.")

        monkeypatch.setattr(PreviewRuntime, "open_session", require_auth)
        with pytest.raises(HarnessUiError) as rejected:
            await sessions.preview_options(resource, cwd)
        assert rejected.value.code == "acp_auth_required"
        assert methods.count("initialize") == 1
    finally:
        await sessions.close()


async def test_acp_preview_reuses_connection_and_resets_dropped_or_partial_choices(
    tmp_path: Path, scripted_preview
) -> None:
    sessions = AcpSessions()
    methods, _, _ = scripted_preview
    resource = _preview_resource("close-session")
    cwd = str(tmp_path)
    try:
        base = await sessions.preview_options(resource, cwd)
        scope = base.scope
        assert await sessions.preview_options(resource, cwd) == base
        assert {option.id: option.value for option in base.options} == {"model": "", "mode": "chat"}
        model = await sessions.preview_options(
            resource,
            cwd,
            AcpOptionPreviewChange(selection=_selection(scope), change=AcpOptionChange(id="model", value="b")),
        )
        assert model.selections == {"model": "b"}
        edited = await sessions.preview_options(
            resource,
            cwd,
            AcpOptionPreviewChange(
                selection=_selection(scope, model="b"), change=AcpOptionChange(id="mode", value="plan")
            ),
        )
        assert edited.selections == {"model": "b", "mode": "plan"}
        assert methods == [
            "initialize",
            "session/new",
            "session/set_config_option",
            "session/set_config_option",
        ]

        other_draft = await sessions.preview_options(
            resource, cwd, AcpOptionPreviewChange(selection=_selection(scope, mode="plan"))
        )
        assert {option.id: option.value for option in other_draft.options} == {"model": "", "mode": "plan"}
        assert await sessions.preview_options(resource, cwd) == base
        with pytest.raises(HarnessUiError) as invalid:
            await sessions.preview_options(
                resource, cwd, AcpOptionPreviewChange(selection=_selection(scope, model="b", mode="unavailable"))
            )
        assert invalid.value.code == "acp_option_invalid"
        assert await sessions.preview_options(resource, cwd) == base
        assert methods.count("initialize") == 1
        assert methods.count("session/new") == 4
        assert methods.count("session/close") == 3
    finally:
        await sessions.close()


async def test_acp_preview_reconnects_if_peer_rejects_session_reset(tmp_path: Path, scripted_preview) -> None:
    methods, _, _ = scripted_preview
    resource = _preview_resource("close-session", "reject-reset")
    sessions = AcpSessions()
    cwd = str(tmp_path)
    try:
        base = await sessions.preview_options(resource, cwd)
        await sessions.preview_options(
            resource, cwd, AcpOptionPreviewChange(selection=_selection(base.scope, model="b"))
        )
        assert await sessions.preview_options(resource, cwd) == base
        assert methods.count("initialize") == 2
        assert methods.count("session/new") == 3
        assert methods.count("session/close") == 1
    finally:
        await sessions.close()


@pytest.mark.parametrize("same_draft", [True])
async def test_acp_preview_overwrite_replays_from_clean_defaults(
    tmp_path: Path, same_draft: bool, scripted_preview
) -> None:
    methods, _, _ = scripted_preview
    resource = _preview_resource("close-session", "sticky-model-mode")
    sessions = AcpSessions()
    cwd = str(tmp_path)
    try:
        base = await sessions.preview_options(resource, cwd)
        first = await sessions.preview_options(
            resource, cwd, AcpOptionPreviewChange(selection=_selection(base.scope, model="a"))
        )
        assert {option.id: option.value for option in first.options} == {"model": "a", "mode": "plan"}
        selection = _selection(base.scope, **({"model": "a"} if same_draft else {}))
        second = await sessions.preview_options(
            resource, cwd, AcpOptionPreviewChange(selection=selection, change=AcpOptionChange(id="model", value="b"))
        )
        assert second.selections == {"model": "b"}
        assert {option.id: option.value for option in second.options} == {"model": "b", "mode": "chat"}
        assert methods.count("initialize") == 1
        assert methods.count("session/new") == 2
        assert methods.count("session/close") == 1
    finally:
        await sessions.close()


async def test_acp_preview_falls_back_to_fresh_connection(tmp_path: Path, scripted_preview) -> None:
    methods, runtimes, _ = scripted_preview
    cwd = str(tmp_path)
    for failure in ("unsupported", "rejected", "disconnected"):
        methods.clear()
        notifications: list[str | None] = []
        sessions = AcpSessions(on_options_change=notifications.append)
        flags = () if failure == "unsupported" else ("close-session",)
        if failure == "rejected":
            flags += ("reject-close",)
        resource = _preview_resource(*flags)
        try:
            base = await sessions.preview_options(resource, cwd)
            assert (
                await sessions.preview_options(
                    resource, cwd, AcpOptionPreviewChange(selection=_selection(base.scope, model="a"))
                )
            ).selections == {"model": "a"}
            retired = sessions._previews[resource.id, base.scope, canonical_digest({})].resident
            assert retired is not None
            if failure == "disconnected":
                runtimes[-1].connected = False
            assert await sessions.preview_options(resource, cwd) == base
            retired.runtime.client._notify_config_options_change()
            assert notifications == []
            assert methods.count("initialize") == 2
            assert methods.count("session/new") == 2
            assert methods.count("session/close") == (failure == "rejected")
        finally:
            await sessions.close()


async def test_acp_preview_pruning_does_not_wait_on_queued_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, scripted_preview
) -> None:
    sessions = AcpSessions()
    resource = _preview_resource("close-session")
    paths = [tmp_path / name for name in ("a", "b", "c")]
    for path in paths:
        path.mkdir()
    read = sessions._read_preview
    started = [asyncio.Event() for _ in range(4)]
    release = [asyncio.Event() for _ in range(4)]
    gate = iter(range(4))

    async def gated_read(*args: Any) -> Any:
        index = next(gate)
        started[index].set()
        await release[index].wait()
        return await read(*args)

    try:
        a, b = [await sessions.preview_options(resource, str(path)) for path in paths[:2]]
        entry = sessions._previews[resource.id, a.scope, canonical_digest({})]
        lock = entry.lock = NotifyingLock()
        monkeypatch.setattr(sessions, "_read_preview", gated_read)
        async with asyncio.timeout(10), asyncio.TaskGroup() as group:
            reads = []
            for index, path in enumerate(paths):
                reads.append(group.create_task(sessions.preview_options(resource, str(path))))
                await started[index].wait()
            second_a = group.create_task(sessions.preview_options(resource, str(paths[0])))
            await lock.queued.wait()
            release[0].set()
            release[1].set()
            await started[3].wait()
            assert reads[1].done() and reads[1].result() == b
            release[3].set()
            assert await second_a == a
            release[2].set()
        assert sessions._previews[resource.id, a.scope, canonical_digest({})] is entry
    finally:
        await sessions.close()


async def test_acp_late_idle_catalog_refresh_preserves_active_preview_selection(tmp_path: Path) -> None:
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings

    journal = tmp_path / "journal"
    config = _ui_peer_config(
        tmp_path, "close-session", "null-model", "unique-session", "late-catalog", f"steer-journal={journal}"
    )
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    async with open_harness_ui_app(settings, configuration_path=config, instrumentation=None) as app:
        base = await app.acp_agent_options("acp-fixture", None)
        saved = _selection(base.scope, model="a")
        async with app.summary_events() as events, asyncio.timeout(10):
            selected = await app.acp_agent_options("acp-fixture", None, AcpOptionPreviewChange(selection=saved))
            assert [choice.value for option in selected.options if option.is_model for choice in option.choices] == [
                "a",
                "b",
            ]
            while (event := await events.receive()).kind != "acp_options":
                pass
            assert event.thread_id is None
            refreshed = await app.acp_agent_options("acp-fixture", None, AcpOptionPreviewChange(selection=saved))
        assert refreshed.selections == {"model": "a"}
        assert [choice.value for option in refreshed.options if option.is_model for choice in option.choices] == [
            "a",
            "b",
            "c",
        ]
        assert [json.loads(line)["kind"] for line in journal.read_text(encoding="utf-8").splitlines()] == [
            "initialize",
            "session/new",
            "session/set_config_option",
        ]


async def test_acp_auth_and_configuration_changes_clear_preview_residents(tmp_path: Path) -> None:
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings

    config = _ui_peer_config(tmp_path)
    resource = _resource().model_copy(update={"args": (str(_PEER), "auth", "close-session", "null-model")})
    definition = tmp_path / "acp_agents" / "fixture.yaml"
    definition.write_text(resource.model_dump_json(exclude_none=True), encoding="utf-8")
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    async with open_harness_ui_app(settings, configuration_path=config, instrumentation=None) as app:
        await app.acp_agent_options(resource.id, None)
        sessions = app._acp_sessions
        assert len(sessions._previews) == 1
        assert (await app.acp_auth(resource.id, AcpAuthRequest(action="probe"))).state == "ready"
        assert len(sessions._previews) == 1
        async with app.summary_events() as events, asyncio.timeout(10):
            assert (await app.acp_auth(resource.id, AcpAuthRequest(action="logout"))).state == "logout_completed"
            while (event := await events.receive()).kind != "acp_catalog_reset":
                pass
            assert event.thread_id is None
            assert not sessions._previews
        await app.acp_agent_options(resource.id, None)
        assert len(sessions._previews) == 1
        definition.write_text(
            resource.model_copy(update={"name": "Renamed"}).model_dump_json(exclude_none=True), encoding="utf-8"
        )
        await app.reload_configuration()
        assert not sessions._previews


async def test_acp_default_options_only_seed_fresh_sessions_across_configuration_changes(tmp_path, monkeypatch):
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.cli import CliRequest
    from a13n_harness_ui.interactive.backend import SessionBackend
    from a13n_harness_ui.interactive.rendering import Status, StreamRenderer
    from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
    from a13n_harness_ui.surfaces import NewThreadDefaults

    journal = tmp_path / "journal"
    config = _ui_peer_config(
        tmp_path,
        "option-defaults",
        "close-session",
        "unique-session",
        f"steer-journal={journal}",
        default_options={"model": "b", "reasoning_effort": "high", "mode": "plan"},
    )
    projects = tmp_path / "projects"
    projects.mkdir()
    (projects / "main.yaml").write_text(
        f'schema_version: "1"\nkind: project\nid: project-main\nname: Main\nroots:\n  - path: "{tmp_path.as_posix()}"\n',
        encoding="utf-8",
    )
    defaults = NewThreadDefaults(project_id="project-main")
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    async with open_harness_ui_app(settings, configuration_path=config, instrumentation=None) as app:

        async def saved(thread_id: str) -> AcpSessionState:
            return AcpSessionState.model_validate_json(await app._store.threads.acp_state(thread_id) or "{}")

        async def prompt(thread_id: str) -> None:
            receipt = await app.submit_thread(thread_id=thread_id, prompt="hello")
            outcome = await app.wait_root_operation(receipt.receipt_id)
            assert outcome.status == "completed", outcome.failure

        initial = {"model": "b", "reasoning_effort": "high", "mode": "plan"}
        catalog = await app.acp_agent_options("acp-fixture", "project-main")
        warm = await app.create_thread(defaults=defaults)
        assert {opt.id for opt in await app.acp_options(warm.thread_id)} == initial.keys()
        assert await app._store.threads.acp_state(warm.thread_id) is None
        await prompt(warm.thread_id)
        original = await saved(warm.thread_id)
        assert original.prompted and original.options == initial

        unprompted = await app.create_thread(defaults=defaults)
        await app.acp_options(unprompted.thread_id, AcpOptionChange(id="mode", value="plan"))
        assert (await saved(unprompted.thread_id)).options == initial
        await app._acp_sessions.retire(unprompted.thread_id)

        status = Status()
        tui = SessionBackend(app, CliRequest(command="chat"), tmp_path, status)
        assert await tui.initialize()
        await tui.execute(StreamRenderer(status), prompt="hello")
        assert tui.thread_id and (await saved(tui.thread_id)).options == initial

        fork = await app.fork_thread(warm.thread_id)
        promoted = await app.fork_thread(warm.thread_id)
        await app.promote_coordinator(promoted.thread_id)
        pending = await app.create_thread(defaults=defaults, acp_options=_selection(catalog.scope, model="b"))
        await app._acp_sessions.retire(warm.thread_id)
        definition = tmp_path / "acp_agents" / "fixture.yaml"
        updated = json.loads(definition.read_text(encoding="utf-8"))
        updated["default_options"] = {"model": "a", "mode": "chat"}
        async with app.summary_events() as events, asyncio.timeout(10):
            definition.write_text(json.dumps(updated), encoding="utf-8")
            await app.reload_configuration()
            while (event := await events.receive()).kind != "acp_catalog_reset":
                pass
            assert event.thread_id is None
        assert (await app.acp_agent_options("acp-fixture", "project-main")).scope == catalog.scope
        display = (await app.get_thread(warm.thread_id)).model_display
        assert display is not None and (display.model_name, display.model_id, display.thinking_summary) == (
            "Model B",
            "b",
            "High",
        )
        await prompt(warm.thread_id)
        resumed = await saved(warm.thread_id)
        assert (resumed.session_id, resumed.digest, resumed.options) == (original.session_id, original.digest, initial)
        frames = [json.loads(line) for line in journal.read_text(encoding="utf-8").splitlines()]
        assert any(frame["kind"] == "session/resume" and frame["sessionId"] == original.session_id for frame in frames)
        for target in (fork, promoted, unprompted):
            await prompt(target.thread_id)
            state = await saved(target.thread_id)
            assert state.session_id != original.session_id and state.options == initial
        await prompt(pending.thread_id)
        assert (await saved(pending.thread_id)).options == {"model": "b", "reasoning_effort": "medium", "mode": "chat"}
        fresh = await app.create_thread()
        await prompt(fresh.thread_id)
        assert (await saved(fresh.thread_id)).options == {"model": "a", "reasoning_effort": "low", "mode": "chat"}

        changed = Mock()
        monkeypatch.setattr(app._root_runs._executor, "_publish_acp_options", changed)
        await prompt(fresh.thread_id)
        changed.assert_not_called()
        await app.acp_options(fresh.thread_id, AcpOptionChange(id="model", value="b"))
        changed.assert_called_once_with(fresh.thread_id)


async def test_antigravity_recovers_before_first_prompt_and_preserves_state_when_recovery_exhausts(
    tmp_path, monkeypatch
):
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings

    config = _ui_peer_config(tmp_path)
    definition = tmp_path / "acp_agents" / "fixture.yaml"
    resource = AcpAgentResource.model_validate_json(definition.read_text(encoding="utf-8")).model_copy(
        update={"preset": "antigravity"}
    )
    definition.write_text(resource.model_dump_json(exclude_none=True), encoding="utf-8")
    modes = iter(("mode-only", "empty-model", "mode-only", "standard", *("empty-model",) * 4))
    calls: list[str] = []

    def open_peer():
        handler, _ = model_peer(next(modes))

        def record(frame):
            calls.append(frame["method"])
            return handler(frame)

        return FramePeer(record)

    script_local_peer(monkeypatch, resource.args, open_peer)
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    async with open_harness_ui_app(settings, configuration_path=config, instrumentation=None) as app:
        thread = await app.create_thread()
        thread_id = thread.thread_id
        receipt = await app.submit_thread(thread_id=thread_id, prompt="First message")
        assert (await app.wait_root_operation(receipt.receipt_id)).status == "completed"
        assert calls.count("session/new") == 4
        assert calls.count("session/prompt") == 1
        saved = await app._store.threads.acp_state(thread_id)
        assert saved is not None and AcpSessionState.model_validate_json(saved).prompted

        await app._acp_sessions.retire(thread_id)
        receipt = await app.submit_thread(thread_id=thread_id, prompt="Continue")
        result = await app.wait_root_operation(receipt.receipt_id)
        assert result.failure is not None and result.failure.code == "acp_catalog_unavailable"
        assert calls.count("session/resume") == 4
        assert calls.count("session/prompt") == 1
        assert await app._store.threads.acp_state(thread_id) == saved
        assert next(item for item in await app.acp_options(thread_id) if item.is_model).value == "fixture-model"


async def test_disconnect_during_model_discovery_reports_session_unavailable(tmp_path, monkeypatch):
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings

    config = _ui_peer_config(tmp_path)
    handler, _ = model_peer("empty-model")
    calls = []

    def record(frame):
        calls.append(frame["method"])
        return handler(frame)

    peer = FramePeer(record)
    script_local_peer(monkeypatch, (str(_PEER), "ui", "use-http"), lambda: peer)
    wait = AcpSessionRuntime.wait_for_config_options

    async def disconnect(runtime, predicate, timeout):
        asyncio.get_running_loop().call_soon(peer.incoming.put_nowait, None)
        await wait(runtime, predicate, timeout)

    monkeypatch.setattr(AcpSessionRuntime, "wait_for_config_options", disconnect)
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    async with open_harness_ui_app(settings, configuration_path=config, instrumentation=None) as app:
        thread = await app.create_thread()
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="Begin")
        result = await app.wait_root_operation(receipt.receipt_id)
        assert result.status == "failed" and result.failure is not None
        assert result.failure.code == "acp_session_unavailable"
        assert result.failure.message == "The external ACP session disconnected."
        assert "session/prompt" not in calls


@pytest.mark.parametrize("can_resume", [False, True])
async def test_incomplete_prompted_resident_limits_replacement(tmp_path, monkeypatch, can_resume):
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings

    config = _ui_peer_config(tmp_path)
    peers = []
    calls = []

    def open_peer():
        handler, _ = model_peer("empty-model" if peers else "standard")

        def record(frame):
            calls.append(frame["method"])
            replies = handler(frame)
            if frame["method"] == "initialize" and not can_resume:
                replies[0]["result"]["agentCapabilities"] = {}
            return replies

        peer = FramePeer(record)
        peers.append(peer)
        return peer

    script_local_peer(monkeypatch, (str(_PEER), "ui", "use-http"), open_peer)
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    async with open_harness_ui_app(settings, configuration_path=config, instrumentation=None) as app:
        thread_id = (await app.create_thread()).thread_id
        first = await app.submit_thread(thread_id=thread_id, prompt="Begin")
        assert (await app.wait_root_operation(first.receipt_id)).status == "completed"
        saved = await app._store.threads.acp_state(thread_id)
        assert saved and AcpSessionState.model_validate_json(saved).prompted
        _, placeholder = model_peer("empty-model")
        peers[0].incoming.put_nowait(placeholder)
        async with asyncio.timeout(2):
            while app._acp_sessions.options(thread_id)[0].value:
                await asyncio.sleep(0)
        receipt = await app.submit_thread(thread_id=thread_id, prompt="Continue")
        result = await app.wait_root_operation(receipt.receipt_id)
        assert result.status == "failed" and result.failure is not None
        assert result.failure.code == "acp_catalog_unavailable"
        assert len(peers) == 1 + 3 * int(can_resume)
        assert calls.count("session/resume") == 3 * int(can_resume)
        assert calls.count("session/new") == calls.count("session/prompt") == 1
        assert await app._store.threads.acp_state(thread_id) == saved


@pytest.mark.parametrize("case", ["late", "pinned", "restore", "healthy"])
async def test_resident_model_readiness(tmp_path, monkeypatch, case):
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings

    config = _ui_peer_config(tmp_path)
    calls = []
    peers = []

    def open_peer():
        handler, _ = model_peer("standard")

        def record(frame):
            calls.append(frame["method"])
            return handler(frame)

        peer = FramePeer(record)
        peers.append(peer)
        return peer

    script_local_peer(monkeypatch, (str(_PEER), "ui", "use-http"), open_peer)
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    async with open_harness_ui_app(settings, configuration_path=config, instrumentation=None) as app:
        thread_id = (await app.create_thread()).thread_id

        async def prompt():
            receipt = await app.submit_thread(thread_id=thread_id, prompt="Continue")
            result = await app.wait_root_operation(receipt.receipt_id)
            assert result.status == "completed", result.failure

        async def saved():
            return AcpSessionState.model_validate_json(await app._store.threads.acp_state(thread_id))

        await prompt()
        before = await saved()
        if case in {"restore", "healthy"}:
            _, update = model_peer("unselected" if case == "restore" else "standard")
            if case == "healthy":
                update["params"]["update"]["configOptions"][0]["currentValue"] = "other"
            peers[0].incoming.put_nowait(update)
            async with asyncio.timeout(2):
                while app._acp_sessions.options(thread_id)[0].value == "fixture-model":
                    await asyncio.sleep(0)
            await prompt()
            assert calls.count("session/set_config_option") == int(case == "restore")
            assert (await saved()).options["model"] == ("other" if case == "healthy" else "fixture-model")
        else:
            if case == "pinned":
                runtime = app._acp_sessions._threads[thread_id].resident.runtime
                runtime._wire.pending_context_reset = True
            _, update = model_peer("empty-model")
            peers[0].incoming.put_nowait(update)
            async with asyncio.timeout(2):
                while app._acp_sessions.options(thread_id)[0].value:
                    await asyncio.sleep(0)
            # An options read returns the last confirmed model without changing the resident.
            assert (await app.acp_options(thread_id))[0].value == before.options["model"]
            assert await saved() == before
            original_wait = AcpSessionRuntime.wait_for_config_options

            async def release_catalog(runtime, predicate, timeout):
                _, catalog = model_peer("standard")
                peers[0].incoming.put_nowait(catalog)
                await original_wait(runtime, predicate, timeout)

            monkeypatch.setattr(AcpSessionRuntime, "wait_for_config_options", release_catalog)
            await prompt()
        assert calls.count("session/new") == 1
        assert calls.count("session/prompt") == 2


async def test_new_acp_session_waits_for_an_optional_selector_then_its_catalog(tmp_path, monkeypatch):
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings

    config = _ui_peer_config(tmp_path)
    calls: list[str] = []
    waits: list[float] = []
    handler, _ = model_peer("mode-only")

    def record(frame):
        calls.append(frame["method"])
        return handler(frame)

    peer = FramePeer(record)
    script_local_peer(monkeypatch, (str(_PEER), "ui", "use-http"), lambda: peer)
    original_wait = AcpSessionRuntime.wait_for_config_options

    async def announce(runtime, predicate, timeout):
        waits.append(timeout)
        _, options = model_peer("empty-model" if len(waits) == 1 else "standard")
        peer.incoming.put_nowait(options)
        await original_wait(runtime, predicate, timeout)

    monkeypatch.setattr(AcpSessionRuntime, "wait_for_config_options", announce)
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    async with open_harness_ui_app(settings, configuration_path=config, instrumentation=None) as app:
        thread_id = (await app.create_thread()).thread_id
        receipt = await app.submit_thread(thread_id=thread_id, prompt="Hello")
        assert (await app.wait_root_operation(receipt.receipt_id)).status == "completed"
        assert len(waits) == 2 and waits[0] < waits[1]
        assert (await app.get_thread(thread_id)).model_display.model_id == "fixture-model"
        assert calls.count("session/new") == calls.count("session/prompt") == 1


@pytest.mark.parametrize("mode", ["mode-only", "unselected"])
async def test_acp_model_optional_unless_advertised(tmp_path, monkeypatch, mode):
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings

    config = _ui_peer_config(tmp_path)
    calls: list[str] = []

    def open_peer():
        handler, _ = model_peer(mode)

        def record(frame):
            calls.append(frame["method"])
            return handler(frame)

        return FramePeer(record)

    script_local_peer(monkeypatch, (str(_PEER), "ui", "use-http"), open_peer)
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    async with open_harness_ui_app(settings, configuration_path=config, instrumentation=None) as app:
        thread = await app.create_thread()
        if mode == "unselected":
            receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="Choose a model first")
            result = await app.wait_root_operation(receipt.receipt_id)
            assert result.failure is not None and result.failure.code == "acp_model_unavailable"
            assert "session/prompt" not in calls
            options = await app.acp_options(thread.thread_id)
            model = next(option for option in options if option.is_model)
            assert model.value == "" and model.choices[0].value == "fixture-model"
            await app.acp_options(thread.thread_id, AcpOptionChange(id=model.id, value=model.choices[0].value))
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="Ready")
        assert (await app.wait_root_operation(receipt.receipt_id)).status == "completed"
        assert calls.count("session/prompt") == 1


@asynccontextmanager
async def _scripted_acp_webui(tmp_path, monkeypatch, *, peer=None, defaults=None, host_mode=None):
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
    from a13n_harness_ui.webui import create_webui
    from httpx import ASGITransport, AsyncClient

    config = _ui_peer_config(tmp_path, default_options=defaults)
    if peer is not None:
        script_local_peer(monkeypatch, (str(_PEER), "ui", "use-http"), peer)
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    async with open_harness_ui_app(
        settings, configuration_path=config, instrumentation=None, host_mode=host_mode
    ) as app:

        @asynccontextmanager
        async def factory():
            yield app

        server = create_webui(factory, api_key="fixture-key")
        async with (
            server.router.lifespan_context(server),
            AsyncClient(
                transport=ASGITransport(app=server),
                base_url="http://localhost",
                headers={"Authorization": "Bearer fixture-key"},
            ) as client,
        ):
            yield app, client


def _two_model_peer(on_set=None, *, with_mode=False):
    fallback, _ = model_peer("standard")
    model = {
        "id": "model",
        "type": "select",
        "name": "Model",
        "category": "model",
        "currentValue": "a",
        "options": [{"value": model_id, "name": model_id.upper()} for model_id in ("a", "b")],
    }

    mode = {
        "id": "mode",
        "type": "select",
        "name": "Mode",
        "category": "mode",
        "currentValue": "chat",
        "options": [{"value": value, "name": value.title()} for value in ("chat", "plan")],
    }
    options = [model, mode] if with_mode else [model]

    def handle(frame):
        method = frame["method"]
        if method == "session/new":
            return [
                {
                    "jsonrpc": "2.0",
                    "id": frame["id"],
                    "result": {"sessionId": "model-session", "configOptions": options},
                }
            ]
        if method == "session/set_config_option":
            key = frame["params"]["configId"]
            option = next(item for item in options if item["id"] == key)
            selected = dict(option, currentValue=frame["params"]["value"])
            if on_set is not None:
                return on_set(frame, selected, peer)
            updated = [selected if item is option else item for item in options]
            return [{"jsonrpc": "2.0", "id": frame["id"], "result": {"configOptions": updated}}]
        return fallback(frame)

    peer = FramePeer(handle)
    return peer


def _scripted_model_selection(tmp_path: Path, model: str) -> AcpOptionSelection:
    resource = _resource().model_copy(update={"args": (str(_PEER), "ui", "use-http")})
    return _selection(acp_options_scope(resource, None), model=model)


@pytest.mark.parametrize("retired", [False, True], ids=["resident", "saved-only"])
async def test_slow_acp_get_returns_the_model_committed_by_a_concurrent_put(tmp_path, monkeypatch, retired):
    async with _scripted_acp_webui(tmp_path, monkeypatch, peer=_two_model_peer) as (app, client):
        thread = await app.create_thread(acp_options=_scripted_model_selection(tmp_path, "a"))
        path = f"/api/threads/{thread.thread_id}/acp-options"
        preview_read = asyncio.Event()
        release_preview = asyncio.Event()
        discover = app._acp_sessions.catalog_options

        async def delayed(*args):
            options = await discover(*args)
            if not preview_read.is_set():
                assert options[0].value == "a" and options[0].value_known
                preview_read.set()
                await release_preview.wait()
            return options

        monkeypatch.setattr(app._acp_sessions, "catalog_options", delayed)
        async with asyncio.timeout(10), asyncio.TaskGroup() as group:
            read = group.create_task(client.get(path))
            await preview_read.wait()
            put = await client.put(path, json={"id": "model", "value": "b"})
            assert put.status_code == 200, put.text
            assert put.json()[0]["value"] == "b"
            if retired:
                await app._acp_sessions.retire(thread.thread_id)
            release_preview.set()
        assert read.result().status_code == 200, read.result().text
        assert read.result().json()[0]["value"] == "b"
        assert read.result().json()[0]["value_known"]


async def test_acp_get_for_removed_model_omits_the_default_models_dependent_schema(tmp_path, monkeypatch):
    def peer():
        handler, _ = model_peer("standard")
        return FramePeer(handler)

    async with _scripted_acp_webui(tmp_path, monkeypatch, peer=peer) as (app, client):
        preview = await app.acp_agent_options("acp-fixture", None)
        thread = await app.create_thread(
            acp_options=AcpOptionSelection(
                scope=preview.scope,
                values={"model": "removed-model", "mode": "removed-mode"},
                labels={"model": "Retired Model"},
            )
        )
        for _ in range(2):
            response = await client.get(f"/api/threads/{thread.thread_id}/acp-options")
            assert response.status_code == 200, response.text
            (model,) = response.json()
            assert (model["id"], model["value"], model["value_label"]) == ("model", "removed-model", "Retired Model")
            assert [choice["value"] for choice in model["choices"]] == ["fixture-model"]
        # The fallback remains usable for its actual model, including its dependent options.
        default_thread = await app.create_thread()
        response = await client.get(f"/api/threads/{default_thread.thread_id}/acp-options")
        assert [option["id"] for option in response.json()] == ["model", "mode"]


def _set_requires_auth(frame, _model, _peer):
    return [{"jsonrpc": "2.0", "id": frame["id"], "error": {"code": -32000, "message": "Sign-in expired"}}]


@pytest.mark.parametrize("strict", [False, True])
async def test_apply_acp_options_propagates_wire_auth_required(strict):
    from a13n_harness_ui.acp_sessions import apply_acp_options

    async with _two_model_peer(_set_requires_auth).open() as channel, AcpSessionRuntime.open(channel) as runtime:
        await runtime.open_session(AcpSessionSetup(cwd="/workspace"))
        with pytest.raises(AcpError) as failure:
            await apply_acp_options(
                runtime, defaults={}, overrides={"model": "b"}, strict=frozenset({"model"} if strict else ())
            )
        assert failure.value.code == "acp_auth_required"
        assert str(failure.value) == "Sign in to the external ACP Agent."


async def test_acp_put_propagates_wire_auth_required(tmp_path, monkeypatch):
    async with _scripted_acp_webui(tmp_path, monkeypatch, peer=lambda: _two_model_peer(_set_requires_auth)) as (
        app,
        client,
    ):
        thread = await app.create_thread()
        response = await client.put(f"/api/threads/{thread.thread_id}/acp-options", json={"id": "model", "value": "b"})
        assert response.json()["error"]["code"] == "acp_auth_required"


@pytest.mark.parametrize("restore_catalog", [True, False], ids=["late-model", "partial-mode"])
async def test_acp_put_waits_for_the_existing_catalog_without_reopening_or_replaying(
    tmp_path, monkeypatch, restore_catalog
):
    from a13n_harness_ui import acp_sessions

    from .fixtures.acp_model_script import update

    peers = []
    writes = []

    def set_option(frame, selected, peer):
        writes.append(frame["params"])
        if restore_catalog:
            notification = update("config_option_update", configOptions=[selected])
            asyncio.get_running_loop().call_later(0.02, peer.incoming.put_nowait, notification)
        return [
            {
                "jsonrpc": "2.0",
                "id": frame["id"],
                "result": {"configOptions": [] if restore_catalog else [selected]},
            }
        ]

    def peer():
        runtime = _two_model_peer(set_option, with_mode=not restore_catalog)
        peers.append(runtime)
        return runtime

    monkeypatch.setattr(acp_sessions, "PROMPT_MODEL_OPTION_GRACE_SECONDS", 0.1)
    async with _scripted_acp_webui(tmp_path, monkeypatch, peer=peer) as (app, client):
        thread = await app.create_thread()
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="Bind Model A")
        assert (await app.wait_root_operation(receipt.receipt_id)).status == "completed"
        before = await app._store.threads.acp_state(thread.thread_id)
        assert before is not None and AcpSessionState.model_validate_json(before).options["model"] == "a"

        key, value = ("model", "b") if restore_catalog else ("mode", "plan")
        response = await client.put(f"/api/threads/{thread.thread_id}/acp-options", json={"id": key, "value": value})
        after = await app._store.threads.acp_state(thread.thread_id)
        if restore_catalog:
            assert response.status_code == 200, response.text
            assert response.json()[0]["value"] == "b"
            assert after is not None and AcpSessionState.model_validate_json(after).options == {"model": "b"}
        else:
            assert response.json()["error"]["code"] == "acp_catalog_unavailable"
            assert after == before
        assert len(peers) == 1
        assert writes == [{"configId": key, "value": value, "sessionId": "model-session"}]


@pytest.mark.parametrize("surface", ["run", "preview"])
async def test_acp_recovers_when_open_leaves_less_than_the_catalog_grace(tmp_path, monkeypatch, surface):
    from a13n_harness_ui import acp_sessions

    opens = 0
    prompts = 0

    def peer():
        handler, _ = model_peer("empty-model" if opens == 0 else "standard")

        def slow_first_open(frame):
            nonlocal opens, prompts
            replies = handler(frame)
            if frame["method"] == "session/new":
                opens += 1
                if opens == 1:
                    for reply in replies:
                        asyncio.get_running_loop().call_later(0.15, connection.incoming.put_nowait, reply)
                    return []
            if frame["method"] == "session/prompt":
                prompts += 1
            return replies

        connection = FramePeer(slow_first_open)
        return connection

    monkeypatch.setattr(acp_sessions, "_CATALOG_ATTEMPT_SECONDS", 0.30)
    monkeypatch.setattr(acp_sessions, "_CATALOG_RECOVERY_SECONDS", 2.5)
    monkeypatch.setattr(acp_sessions, "_CATALOG_REOPEN_DELAYS", (0, 0, 0, 0))
    monkeypatch.setattr(acp_sessions, "PROMPT_MODEL_OPTION_GRACE_SECONDS", 0.50)
    async with _scripted_acp_webui(tmp_path, monkeypatch, peer=peer) as (app, client), asyncio.timeout(5):
        if surface == "run":
            thread = await app.create_thread()
            receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="Use the recovered model")
            result = await app.wait_root_operation(receipt.receipt_id)
            assert result.status == "completed", result.failure
            assert prompts == 1
        else:
            response = await client.get("/api/acp-agents/acp-fixture/options")
            assert response.status_code == 200, response.text
            assert response.json()["options"][0]["value"] == "fixture-model"
            assert prompts == 0
        assert opens == 2


@pytest.mark.parametrize("blocked_rpc", ["session/new", "session/set_config_option"])
async def test_acp_setup_deadline_applies_before_the_prompt(tmp_path, monkeypatch, blocked_rpc):
    from a13n_harness_ui import acp_sessions

    deadline: asyncio.Timeout | None = None
    blocked_calls = 0

    def track_timeout(delay: float | None) -> asyncio.Timeout:
        nonlocal deadline
        deadline = asyncio.timeout(delay)
        return deadline

    def open_peer():
        handle = _two_model_peer().handle

        def block_rpc(frame):
            nonlocal blocked_calls
            assert frame["method"] != "session/prompt"
            if frame["method"] != blocked_rpc:
                return handle(frame)
            blocked_calls += 1
            # Expire the real setup deadline only after the peer receives the unanswered RPC.
            assert deadline is not None
            when = deadline.when()
            now = asyncio.get_running_loop().time()
            assert when is not None and math.isfinite(when) and when > now, "Expected an active ACP setup deadline"
            deadline.reschedule(now)
            return []

        return FramePeer(block_rpc)

    monkeypatch.setattr(acp_sessions, "asyncio", Mock(wraps=asyncio, timeout=track_timeout))
    async with (
        _scripted_acp_webui(tmp_path, monkeypatch, peer=open_peer, defaults={"model": "b"}) as (app, client),
        asyncio.timeout(10),
    ):
        thread = await app.create_thread()
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="Do not dispatch")
        result = await app.wait_root_operation(receipt.receipt_id)
        assert result.failure is not None and result.failure.code == "acp_session_setup_timeout"
        assert await app._store.threads.acp_state(thread.thread_id) is None
        put = await client.put(f"/api/threads/{thread.thread_id}/acp-options", json={"id": "model", "value": "b"})
        assert put.json()["error"]["code"] == "acp_session_setup_timeout"
        preview = await client.get("/api/acp-agents/acp-fixture/options")
        assert preview.json()["error"]["code"] == "acp_session_setup_timeout"
        assert blocked_calls == 3


@pytest.mark.parametrize("previous_turn", [False, True])
async def test_webui_pending_prompt_survives_acp_setup_timeout_and_replays(tmp_path, monkeypatch, previous_turn):
    from a13n_harness_ui import acp_sessions
    from a13n_harness_ui.shared_drafts import composer_document
    from a13n_harness_ui.surfaces import SkillReference
    from pycrdt import Text

    offered = []
    block_setup = False

    def peer():
        fallback, _ = model_peer("standard")

        def handle(frame):
            if block_setup and frame["method"] in {"session/new", "session/resume"}:
                return []
            if frame["method"] == "session/prompt":
                offered.append(frame["params"]["prompt"])
            return fallback(frame)

        return FramePeer(handle)

    monkeypatch.setattr(acp_sessions, "_CATALOG_ATTEMPT_SECONDS", 0.25)
    monkeypatch.setattr(acp_sessions, "MODEL_OPTION_GRACE_SECONDS", 0.01)
    if previous_turn:
        async with _scripted_acp_webui(tmp_path, monkeypatch, peer=peer, host_mode="webui") as (app, _):
            thread_id = (await app.create_thread()).thread_id
            previous = await app.submit_thread(thread_id=thread_id, prompt="A previous turn")
            assert (await app.wait_root_operation(previous.receipt_id)).status == "completed"
    block_setup = True
    async with _scripted_acp_webui(tmp_path, monkeypatch, peer=peer, host_mode="webui") as (app, client):
        if not previous_turn:
            thread_id = (await app.create_thread()).thread_id
        path = f"/api/threads/{thread_id}"
        uploaded = await client.post(f"{path}/attachments", params={"name": "notes.txt"}, content=b"retained notes")
        assert uploaded.status_code == 200, uploaded.text
        catalog = await app.skill_catalog(thread_id=thread_id)
        skill = next(item for item in catalog.items if item.name == "harness-ui-configuration")
        reference = SkillReference(catalog_id=catalog.catalog_id, item_id=skill.item_id, name=skill.name)
        parts = ["Read this file: ", {"attachment_id": uploaded.json()["attachment_id"]}, " and use the skill."]
        response = await client.post(
            f"{path}/submit", json={"parts": parts, "skill_references": [reference.model_dump(mode="json")]}
        )
        assert response.status_code == 200, response.text
        execution_id = response.json()["receipt_id"]
        row = await app._store.threads.get_pending_prompt(thread_id)
        assert row is not None and row.execution_id == execution_id
        assert row.payload.skill_references == (reference,)
        old_context_id = row.context_id
        failure = (await app.wait_root_operation(execution_id)).failure
        assert failure is not None and failure.code == "acp_session_setup_timeout"
        detail = (await client.get(path)).json()
        row = await app._store.threads.get_pending_prompt(thread_id)
        assert row is not None and row.context_id == detail["continuation_id"]
        if not previous_turn:
            assert row.context_id != old_context_id
        assert len(offered) == int(previous_turn)

    block_setup = False
    async with _scripted_acp_webui(tmp_path, monkeypatch, peer=peer, host_mode="webui") as (app, client):
        detail = (await client.get(path)).json()
        pending = detail["pending_prompt"]
        assert pending["parts"] == parts and pending["can_retry"]
        assert pending["source_id"].startswith("input_")
        generic = await app.get_thread(thread_id)
        assert "pending_prompt" not in generic.model_dump(mode="json")
        assert "pending_prompt" not in generic.thread.model_dump(mode="json")
        draft = await app.shared_draft(thread_id)
        authored = composer_document()
        authored.get("text", type=Text).insert(0, "A newer shared draft")
        draft.document.apply_update(authored.get_update())

        async def retry():
            return await client.post(f"{path}/submit", json={"retry_of": execution_id})

        responses = await asyncio.gather(retry(), retry())
        accepted, rejected = sorted(responses, key=lambda item: item.status_code)
        assert accepted.status_code == 200, accepted.text
        assert rejected.status_code == 409, rejected.text
        replay_id = accepted.json()["receipt_id"]
        result = await app.wait_root_operation(replay_id)
        assert result.status == "completed", result.failure
        assert str(draft.document["text"]) == "A newer shared draft"
        assert await app._store.threads.get_pending_prompt(thread_id) is None
        assert "pending_prompt" not in (await client.get(path)).json()
        assert len(offered) == int(previous_turn) + 1
        wire = json.dumps(offered[-1])
        assert all(text in wire for text in (parts[0], parts[2], "notes.txt", "harness-ui-configuration"))
        assert "Continue completing the previous task" not in wire


@pytest.mark.parametrize("auth_rejected", [False, True])
async def test_webui_pending_prompt_distinguishes_peer_rejection_from_uncertain_dispatch(
    tmp_path, monkeypatch, auth_rejected
):
    from a13n_harness_ui import acp_sessions
    from a13n_harness_ui.share_models import ShareCreate

    from .test_thread_collaboration import controller

    def peer():
        fallback, _ = model_peer("standard")

        def handle(frame):
            if frame["method"] != "session/prompt":
                return fallback(frame)
            if auth_rejected:
                return [
                    {
                        "jsonrpc": "2.0",
                        "id": frame["id"],
                        "error": {"code": -32000, "message": "Authentication required"},
                    }
                ]
            return [None]

        return FramePeer(handle)

    monkeypatch.setattr(acp_sessions, "_CATALOG_ATTEMPT_SECONDS", 0.25)
    async with _scripted_acp_webui(tmp_path, monkeypatch, peer=peer, host_mode="webui") as (app, client):
        thread = await app.create_thread()
        path = f"/api/threads/{thread.thread_id}"
        original = "Keep the original prompt"
        accepted = await client.post(f"{path}/submit", json={"parts": [original]})
        assert accepted.status_code == 200, accepted.text
        receipt = accepted.json()["receipt_id"]
        failure = (await app.wait_root_operation(receipt)).failure
        assert failure is not None
        assert failure.code == ("acp_auth_required" if auth_rejected else "acp_session_unavailable")
        pending = (await client.get(path)).json()["pending_prompt"]
        assert pending["parts"] == [original] and pending["can_retry"] is auth_rejected
        thread = await app._threads.get(thread.thread_id)
        assert thread.continuation is not None
        selected = await app._store.read_continuation(thread.thread_id, thread.continuation)
        assert not selected.harness_state.message_history
        display = await app.get_thread_transcript(thread_id=thread.thread_id)
        assert original not in display.model_dump_json()

        share = await app.sharing.create(ShareCreate(scope="thread", target_id=thread.thread_id, permission="view"))
        view = await client.get(
            f"/api/shared/{share.grant.share_id}/threads/{thread.thread_id}",
            headers={"Authorization": f"Bearer {share.key}"},
        )
        assert view.status_code == 200, view.text
        assert "pending_prompt" not in view.json() and original not in view.text
        listed = await client.get("/api/threads")
        assert listed.status_code == 200 and original not in listed.text
        assert [row["thread_id"] for row in listed.json()["threads"]] == [thread.thread_id]
        searched = await client.get("/api/threads", params={"query": original})
        assert searched.status_code == 200 and searched.json()["total"] == 0
        tool = await controller(app).get_thread(
            source_thread_id=thread.thread_id, thread_id=thread.thread_id, history_cursor=None, history_limit=20
        )
        assert "pending_prompt" not in tool["thread"] and original not in json.dumps(tool)


@pytest.mark.parametrize("prewarm", [False, True])
async def test_acp_waits_for_catalog_after_successful_option_write(tmp_path, monkeypatch, prewarm):
    from .fixtures.acp_model_script import update

    pending: list[tuple[FramePeer, dict]] = []
    original_wait = AcpSessionRuntime.wait_for_config_options

    restored = False

    def empty_then_publish(frame, model, peer):
        if restored:
            return [{"jsonrpc": "2.0", "id": frame["id"], "result": {"configOptions": [model]}}]
        pending.append((peer, update("config_option_update", configOptions=[model])))
        return [{"jsonrpc": "2.0", "id": frame["id"], "result": {"configOptions": []}}]

    async def release_catalog(runtime, predicate, timeout):
        nonlocal restored
        if pending:
            peer, frame = pending.pop()
            peer.incoming.put_nowait(frame)
            restored = True
        await original_wait(runtime, predicate, timeout)

    monkeypatch.setattr(AcpSessionRuntime, "wait_for_config_options", release_catalog)
    async with _scripted_acp_webui(tmp_path, monkeypatch, peer=lambda: _two_model_peer(empty_then_publish)) as (
        app,
        client,
    ):
        thread = await app.create_thread(acp_options=_scripted_model_selection(tmp_path, "b"))
        if prewarm:
            # Use an offered no-op PUT to drive prewarm; B must already be confirmed by prewarm.
            response = await client.put(
                f"/api/threads/{thread.thread_id}/acp-options", json={"id": "model", "value": "b"}
            )
            assert response.status_code == 200, response.text
        else:
            receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="Use Model B")
            assert (await app.wait_root_operation(receipt.receipt_id)).status == "completed"
        assert restored and not pending
        saved = AcpSessionState.model_validate_json(await app._store.threads.acp_state(thread.thread_id) or "{}")
        assert saved.options == {"model": "b"}
        assert saved.prompted is not prewarm


async def test_acp_prewarm_does_not_discard_an_explicit_choice_the_peer_rejects(tmp_path: Path) -> None:
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings

    config = _ui_peer_config(tmp_path, "option-defaults", "reject-mode-option", default_options={"model": "b"})
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    async with open_harness_ui_app(settings, configuration_path=config, instrumentation=None) as app:
        catalog = await app.acp_agent_options("acp-fixture", None)
        thread = await app.create_thread(acp_options=_selection(catalog.scope, mode="plan"))
        assert {option.id: option.value for option in await app.acp_options(thread.thread_id)}["mode"] == "plan"
        prewarmed = AcpSessionState.model_validate_json(await app._store.threads.acp_state(thread.thread_id) or "{}")
        assert prewarmed.options["mode"] == "plan"
        assert "mode" not in prewarmed.option_labels
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="hello")
        result = await app.wait_root_operation(receipt.receipt_id)
        assert result.status == "failed"
        assert result.failure is not None and result.failure.code == "acp_option_invalid"


async def test_acp_preview_isolates_defaults_without_changing_public_scope(tmp_path: Path) -> None:
    sessions = AcpSessions()
    resource = _resource().model_copy(update={"args": (str(_PEER), "ui", "option-defaults")})
    first = resource.model_copy(update={"default_options": {"model": "b"}})
    second = resource.model_copy(update={"default_options": {"model": "a"}})
    try:
        previews = [await sessions.preview_options(item, str(tmp_path)) for item in (first, second, resource)]
        assert len({item.scope for item in previews}) == 1
        assert [next(option.value for option in item.options if option.is_model) for item in previews] == [
            "b",
            "a",
            "a",
        ]
        assert len(sessions._previews) == 2

        for model, value, choices in (("a", "low", ["low"]), ("b", "removed", ["medium", "high"])):
            saved = AcpSessionState(
                digest="saved",
                options={"model": model, "reasoning_effort": value},
                option_labels={"reasoning_effort": "Last confirmed"},
            )
            options = await sessions.catalog_options(resource, str(tmp_path), saved)
            effort = next(option for option in options if option.id == "reasoning_effort")
            assert effort.value_known and effort.value == value and effort.value_label == "Last confirmed"
            assert [choice.value for choice in effort.choices] == choices
    finally:
        await sessions.close()


@pytest.mark.parametrize("peer_flag", ["resident", "never-persisted"])
async def test_acp_prewarm_replays_options_after_host_restart(tmp_path: Path, peer_flag: str) -> None:
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings

    config = tmp_path / "a13n-harness-ui.yaml"
    config.write_text('schema_version: "1"\ndefaults:\n  agent: acp-fixture\n', encoding="utf-8")
    resources = tmp_path / "acp_agents"
    resources.mkdir(exist_ok=True)
    resource = _resource().model_copy(update={"args": (str(_PEER), "ui", peer_flag)})
    (resources / "fixture.yaml").write_text(resource.model_dump_json(exclude_none=True), encoding="utf-8")
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"))
    async with open_harness_ui_app(settings, configuration_path=config) as app:
        from a13n_harness_ui.acp_sessions import AcpOptionPreviewChange, AcpOptionSelection

        catalog = await app.acp_agent_options("acp-fixture", None)
        assert [command.name for command in catalog.commands] == ["plan"]
        chosen = await app.acp_agent_options(
            "acp-fixture",
            None,
            AcpOptionPreviewChange(
                selection=AcpOptionSelection(scope=catalog.scope),
                change=AcpOptionChange(id="mode", value="plan"),
            ),
        )
        thread = await app.create_thread(acp_options=AcpOptionSelection(scope=chosen.scope, values=chosen.selections))
        assert (await app.acp_options(thread.thread_id))[0].value == "plan"
    async with open_harness_ui_app(settings, configuration_path=config) as app:
        assert (await app.acp_options(thread.thread_id))[0].value == "plan"
        assert (await app.get_thread(thread.thread_id)).continuation_id is None


@pytest.mark.parametrize("prompted", [False, True])
async def test_acp_prewarm_preserves_and_restores_a_model_advertised_late(tmp_path: Path, prompted: bool) -> None:
    from a13n_harness_ui.acp_sessions import AcpSessionState
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings

    gate = tmp_path / "model-ready"
    gate.touch()
    config = _ui_peer_config(tmp_path, f"model-gate={gate}", "late-model-on-mode-change")
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"))
    async with open_harness_ui_app(settings, configuration_path=config) as app:
        thread_id = (await app.create_thread()).thread_id
        assert (await app.acp_options(thread_id))[-1].value == ""
        with pytest.raises(HarnessUiError, match="did not offer"):
            await app.acp_options(thread_id, AcpOptionChange(id="model", value=""))
        assert (await app.acp_options(thread_id, AcpOptionChange(id="model", value="b")))[-1].value == "b"
        if prompted:
            receipt = await app.submit_thread(thread_id=thread_id, prompt="verify-restored-model")
            assert (await app.wait_root_operation(receipt.receipt_id)).status == "completed"
    gate.unlink()
    async with open_harness_ui_app(settings, configuration_path=config) as app:
        # Without a selector the preview cannot bind the saved model or show its dependent options.
        assert await app.acp_options(thread_id) == ()
        gate.touch()
        await app.acp_options(thread_id, AcpOptionChange(id="mode", value="plan"))
        stored = await app._store.threads.acp_state(thread_id)
        assert stored is not None
        saved = AcpSessionState.model_validate_json(stored)
        assert saved.options["model"] == "b"
        assert saved.explicit_options == (set() if prompted else {"model", "mode"})
        async with asyncio.timeout(5):
            while not any(option.is_model for option in await app.acp_options(thread_id)):
                await asyncio.sleep(0.01)
        receipt = await app.submit_thread(thread_id=thread_id, prompt="verify-restored-model")
        assert (await app.wait_root_operation(receipt.receipt_id)).status == "completed"
        assert (await app.get_thread(thread_id)).thread.excerpt.latest_reply == "Model B restored"


async def test_acp_does_not_persist_an_unconfirmed_model_change(tmp_path: Path) -> None:
    from a13n_harness_ui.acp_sessions import AcpSessionState
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings

    config = _ui_peer_config(tmp_path, "null-model", "unconfirmed-model-change")
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"))
    async with open_harness_ui_app(settings, configuration_path=config) as app:
        thread_id = (await app.create_thread()).thread_id
        await app.acp_options(thread_id, AcpOptionChange(id="model", value="a"))
        with pytest.raises(HarnessUiError, match="did not confirm"):
            await app.acp_options(thread_id, AcpOptionChange(id="model", value="b"))
        stored = await app._store.threads.acp_state(thread_id)
        assert stored is not None
        saved = AcpSessionState.model_validate_json(stored)
        assert saved.options["model"] == "a"
        assert saved.explicit_options == {"model"}


@pytest.mark.skipif(os.name != "posix", reason="Antigravity browser handoff uses POSIX browser shims")
async def test_agy_oauth_callback_is_forwarded_and_released(tmp_path: Path) -> None:
    from a13n_harness_ui.acp_auth import _agy_browser_login
    from a13n_harness_ui.acp_inputs import AcpInputs

    executable = tmp_path / "agy"
    executable.write_text(
        '#!/bin/sh\n[ "$*" = "acp --login" ] || exit 1\n'
        'printf "%s\\n" "https://accounts.google.com/o/oauth2/auth?state=fixture"\n'
        'IFS= read -r code\n[ "$code" = synthetic-code ]\n',
        encoding="utf-8",
    )
    executable.chmod(0o700)
    changed = asyncio.Event()

    async def notify(_: str) -> None:
        changed.set()

    inputs = Inputs(notify)
    scope = auth_input_scope("acp-fixture")
    interaction = AcpInputs(inputs, scope, "acp-fixture", lambda: None, run_id="login", timeout_seconds=10)
    transport = local_transport(_resource(), str(tmp_path))
    async with asyncio.TaskGroup() as group:
        login = group.create_task(_agy_browser_login(str(executable), transport, interaction))
        await asyncio.wait_for(changed.wait(), 10)
        (request,) = inputs.requests({scope})
        assert request.private_form and request.url and request.url.startswith("https://accounts.google.com/")
        await inputs.respond(
            {scope}, request.request_id, McpInputResponse(action="accept", content={"callback": "synthetic-code"})
        )
    assert login.result()
    assert not inputs.thread_ids()
    await inputs.close()


async def test_idle_acp_retains_selected_prewarm_and_reopens_recoverable_session(tmp_path, monkeypatch):
    from a13n_harness_ui import acp_sessions, root_run

    from .test_sharing_webui import shared_server

    monkeypatch.setattr(root_run, "IDLE_SESSION_LIMIT", 1)
    config = _ui_peer_config(tmp_path, "unique-session")
    async with shared_server(tmp_path, configuration=config) as (_, app, _):
        pinned, first, newest = [(await app.create_thread()).thread_id for _ in range(3)]
        assert await app.acp_options(pinned)
        await app.acp_options(pinned, AcpOptionChange(id="mode", value="plan"))
        receipt = await app.submit_thread(thread_id=first, prompt="Begin")
        assert (await app.wait_root_operation(receipt.receipt_id)).status == "completed"
        original = AcpSessionState.model_validate_json(await app._store.threads.acp_state(first))
        await app.acp_options(newest, AcpOptionChange(id="mode", value="plan"))
        assert not app._acp_sessions.matches(first, original.digest, original.session_id)
        assert app._acp_sessions.options(pinned)[0].value == "plan"
        assert await app.acp_options(first)
        assert app._acp_sessions.live_options(first) is None
        receipt = await app.submit_thread(thread_id=first, prompt="Continue")
        assert (await app.wait_root_operation(receipt.receipt_id)).status == "completed"
        reopened = AcpSessionState.model_validate_json(await app._store.threads.acp_state(first))
        assert reopened.session_id == original.session_id
        assert reopened.prompted
        monkeypatch.setattr(root_run, "IDLE_SESSION_LIMIT", 16)
        entry = app._acp_sessions._threads[first]
        entry.last_used -= acp_sessions._IDLE_SESSION_SECONDS + 1
        read_idle = app._store.threads.idle_acp_state

        async def touch_while_reading(thread_id):
            state = await read_idle(thread_id)
            assert await app.acp_options(thread_id)
            return state

        with monkeypatch.context() as patch:
            patch.setattr(app._store.threads, "idle_acp_state", touch_while_reading)
            await app._root_runs._prune_idle_acp()
        assert app._acp_sessions.matches(first, reopened.digest, reopened.session_id)
        monkeypatch.setattr(acp_sessions, "_IDLE_SESSION_SECONDS", 0)
        async with app._root_runs.require_inactive(first, clear_interaction=False):
            await app._root_runs._prune_idle_acp()
            assert app._acp_sessions.options(first)
        await app._root_runs._prune_idle_acp()
        assert not app._acp_sessions.options(first)
        assert app._acp_sessions.options(pinned)[0].value == "plan"
