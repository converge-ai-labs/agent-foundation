"""Exercise outbound ACP through the normal Harness middleware and state boundary."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest
from a13n_harness import HarnessBuilder
from a13n_harness.acp import (
    AcpEnvironmentClient,
    AcpError,
    AcpSessionRuntime,
    AcpSessionSetup,
    LocalStdioTransport,
    acp_host_tool_turn_id,
)
from a13n_harness.context import AgentContext
from a13n_harness.pricing import (
    ModelPriceRule,
    ModelPricingEntry,
    PriceComponent,
    PriceTier,
    PricingCatalog,
    PricingConstraint,
)
from a13n_harness.usage import BoundedRequestUsage, ModelUsageRecord
from a13n_harness_ui import acp_execution
from a13n_harness_ui.acp_auth import AcpAuthRequest, acp_auth, auth_input_scope
from a13n_harness_ui.acp_execution import AcpTurn, _host_framing, _prior_conversation
from a13n_harness_ui.acp_sessions import (
    AcpOptionChange,
    AcpOptionPreviewChange,
    AcpOptionSelection,
    AcpSessions,
    AcpSessionState,
    acp_options_scope,
    local_transport,
)
from a13n_harness_ui.acp_usage import estimate_acp_usage
from a13n_harness_ui.configuration import canonical_digest
from a13n_harness_ui.configuration.models import AcpAgentResource
from a13n_harness_ui.errors import HarnessUiError
from a13n_harness_ui.mcp_runtime.inputs import Inputs, McpInputResponse
from a13n_harness_ui.surfaces import ThreadRole
from acp import RequestError, schema
from pydantic_ai import RunContext
from pydantic_ai.agent.spec import AgentSpec
from pydantic_ai.messages import ModelRequest, TextContent, UserPromptPart
from pydantic_ai.toolsets import FunctionToolset

from .acp_test_support import FramePeer, script_local_peer
from .fixtures.acp_model_script import model_peer

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("migrated_databases")]

_PEER = Path(__file__).resolve().parents[2] / "a13n-harness/tests/fixtures/acp_peer.py"
_PRICE_START = datetime(2026, 6, 1, tzinfo=UTC)


def _pricing_catalog() -> PricingCatalog:
    def entry(
        provider: str, model: str, rate: int, *, bounded: bool = False, extra: tuple[PriceComponent, ...] = ()
    ) -> ModelPricingEntry:
        base = ModelPriceRule(
            rule_id=f"{provider}-base",
            max_input_tokens=100_000 if bounded else None,
            prices=(
                PriceComponent(
                    price_key="input_mtok",
                    price=Decimal(rate),
                    tiers=(PriceTier(start=100_000, price=Decimal(50)),) if bounded else (),
                ),
                PriceComponent(price_key="output_mtok", price=Decimal(8 if rate else 0)),
                PriceComponent(price_key="cache_read_mtok", price=Decimal(1 if rate else 0)),
                PriceComponent(price_key="cache_write_mtok", price=Decimal(3 if rate else 0)),
                *extra,
            ),
        )
        rules = (base,)
        if bounded:
            rules += (
                base.model_copy(
                    update={
                        "rule_id": "new-base",
                        "constraint": PricingConstraint(kind="start_date", start_date=date(2026, 6, 1)),
                        "prices": (base.prices[0].model_copy(update={"price": Decimal(4)}), *base.prices[1:]),
                    }
                ),
            )
        return ModelPricingEntry(provider=provider, model=model, source="test", source_revision="1", rules=rules)

    entries = (
        entry("openai", "fixture", 2, bounded=True),
        entry("anthropic", "fixture", 6),
        entry("google", "gemini-4-neon", 5),
        entry("anthropic", "claude-opus-5-5", 6),
        entry("google", "claude-opus-5-5", 99),
        entry("openai", "zero", 0),
        entry(
            "openai",
            "reasoning-fee",
            2,
            extra=(
                PriceComponent(price_key="output_reasoning_mtok", price=Decimal(3)),
                PriceComponent(price_key="requests_kcount", price=Decimal(12)),
            ),
        ),
    )

    # Catalog provider inference is delegated to its matching snapshot; fix these matches for the test.
    def find_model(model: str, _api, provider, _url):
        models = {
            "gemini-4-neon": ("google", "gemini-4-neon"),
            "claude-opus-5-5": ("anthropic", "claude-opus-5-5"),
            "a": ("openai", "fixture"),
        }
        match = models.get(model)
        if match is None or provider not in (None, match[0]):
            raise LookupError(model)
        return SimpleNamespace(id=match[0]), SimpleNamespace(id=match[1])

    return PricingCatalog(
        {item.key: item for item in entries}, source_snapshot=SimpleNamespace(find_provider_model=find_model)
    )


def _resource(*peer_flags: str) -> AcpAgentResource:
    return AcpAgentResource(
        schema_version="1",
        kind="acp_agent",
        id="acp-fixture",
        name="Fixture",
        command=sys.executable,
        args=(str(_PEER), "http", *peer_flags),
    )


def _ui_peer_config(tmp_path: Path, *flags: str, default_options: dict[str, str | bool] | None = None) -> Path:
    config = tmp_path / "a13n-harness-ui.yaml"
    config.write_text('schema_version: "1"\ndefaults:\n  agent: acp-fixture\n')
    resources = tmp_path / "acp_agents"
    resources.mkdir(exist_ok=True)
    resource = _resource().model_copy(
        update={
            "args": (str(_PEER), "ui", "use-http", *flags),
            "default_options": default_options or {},
        }
    )
    (resources / "fixture.yaml").write_text(resource.model_dump_json(exclude_none=True))
    return config


def _acp_mcp_config(tmp_path: Path, *, startup: str | None = None) -> Path:
    config = _ui_peer_config(tmp_path)
    agent = tmp_path / "acp_agents/fixture.yaml"
    resource = AcpAgentResource.model_validate_json(agent.read_text())
    args = (str(Path(__file__).parent / "fixtures/acp_mcp_peer.py"),)
    agent.write_text(resource.model_copy(update={"args": args}).model_dump_json(exclude_none=True))
    if startup is not None:
        fixture = Path(__file__).parent / "mcp_apps_server.py"
        mcp = tmp_path / "mcp"
        mcp.mkdir()
        (mcp / "counter.json").write_text(
            json.dumps(
                {
                    "schema_version": "1",
                    "kind": "mcp_server",
                    "id": "mcp-counter",
                    "name": "Counter",
                    "tool_prefix": "upstream",
                    "on_error": "skip",
                    "transport": {
                        "command": sys.executable,
                        "arguments": [
                            "-c",
                            startup + f"\nimport runpy; runpy.run_path({str(fixture)!r}, run_name='__main__')",
                        ],
                    },
                }
            )
        )
    return config


async def _acp_mcp_turn(app, thread_id: str, prompt: str) -> dict:
    receipt = await app.submit_thread(thread_id=thread_id, prompt=prompt)
    settled = await app.wait_root_operation(receipt.receipt_id, timeout_seconds=20)
    assert settled.status == "completed", settled
    return json.loads(await _latest_reply_text(app, thread_id))


def _acp_counter_result(reply: dict) -> dict:
    result = reply["tool_result"]
    assert not result["isError"], result
    (block,) = result["content"]
    return json.loads(block["text"])


async def test_acp_configured_stdio_mcp_startup_has_its_own_budget(tmp_path, monkeypatch):
    from a13n_harness_ui import acp_sessions
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.thread_service import RootThreadDefaults

    from .test_app import _settings

    monkeypatch.setattr(acp_sessions, "_CATALOG_ATTEMPT_SECONDS", 1.0)
    config = _acp_mcp_config(tmp_path, startup="from time import sleep; sleep(1.25)")
    config.write_text(
        config.read_text()
        + "webui: {mcp_apps: {enabled: true, servers: [mcp-counter]}}\n"
        + "mcp: {host_owned_servers: [mcp-counter]}\n"
    )
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=config, host_mode="webui") as app:
        thread = await app.create_thread(defaults=RootThreadDefaults(mcp_server_ids=("mcp-counter",)))
        reply = await _acp_mcp_turn(app, thread.thread_id, "upstream_counter")
        assert reply["setup"] == "session/new"
        assert "upstream_counter" in reply["tools"] and "counter" not in reply["tools"]
        counter = _acp_counter_result(reply)
        assert counter["count"] == 1
        assert "io.modelcontextprotocol/ui" not in counter["capabilities"].get("extensions", {})
        with pytest.raises(HarnessUiError, match="unavailable in outbound ACP"):
            await app._mcp_app_owners.resolve(thread.thread_id)

        # A configuration reload preserves the explicitly selected generic binding,
        # even when the same server still supplies Apps to native Threads.
        server_file = tmp_path / "mcp/counter.json"
        server_file.write_text(server_file.read_text().replace('"name": "Counter"', '"name": "Renamed Counter"'))
        await app.reload_configuration()
        after = _acp_counter_result(await _acp_mcp_turn(app, thread.thread_id, "upstream_counter"))
        assert after["pid"] == counter["pid"] and after["count"] == 2


async def test_acp_stalled_run_local_mcp_tool_listing_retires_the_peer(tmp_path, monkeypatch):
    from a13n_harness.acp.transport import StreamChannel
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.mcp_runtime import connections
    from a13n_harness_ui.thread_service import RootThreadDefaults

    from .test_app import _settings

    config = _acp_mcp_config(tmp_path)
    config.write_text(config.read_text() + "mcp: {protocol_overrides: {mcp-stalled: legacy}}\n")
    stalled_server = tmp_path / "stalled_mcp.py"
    list_requested = tmp_path / "list-requested"
    stalled_server.write_text(
        """\
import json
import sys
from pathlib import Path

for line in sys.stdin:
    frame = json.loads(line)
    if frame["method"] == "initialize":
        print(json.dumps({"jsonrpc": "2.0", "id": frame["id"], "result": {
            "protocolVersion": frame["params"]["protocolVersion"],
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "stalled-server", "version": "1"},
        }}), flush=True)
    elif frame["method"] == "tools/list":
        Path(sys.argv[1]).touch()
        # Keep the connection open without answering tools/list.
"""
    )
    mcp = tmp_path / "mcp"
    mcp.mkdir()
    (mcp / "stalled.json").write_text(
        json.dumps(
            {
                "schema_version": "1",
                "kind": "mcp_server",
                "id": "mcp-stalled",
                "name": "Stalled server",
                "expose_roots": False,
                "on_error": "raise",
                "transport": {"command": sys.executable, "arguments": [str(stalled_server), str(list_requested)]},
            }
        )
    )

    rpc_methods = []
    send = StreamChannel.send

    async def record_send(self, frame):
        rpc_methods.append(frame.get("method"))
        await send(self, frame)

    processes = []
    peer_script = Path(__file__).parent / "fixtures/acp_mcp_peer.py"
    scripts = {str(stalled_server), str(peer_script)}
    loop = asyncio.get_running_loop()
    subprocess_exec = loop.subprocess_exec

    async def record_subprocess(protocol_factory, program, *args, **kwargs):
        transport, protocol = await subprocess_exec(protocol_factory, program, *args, **kwargs)
        if args and args[0] in scripts:
            processes.append((args[0], transport))
        return transport, protocol

    monkeypatch.setattr(connections, "DEFAULT_REQUEST_TIMEOUT_SECONDS", 0.5)
    monkeypatch.setattr(StreamChannel, "send", record_send)
    monkeypatch.setattr(loop, "subprocess_exec", record_subprocess)
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=config, host_mode="local") as app:
        assert app._mcp_inputs is None
        thread = await app.create_thread(defaults=RootThreadDefaults(mcp_server_ids=("mcp-stalled",)))
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="Do not dispatch")
        settled = await app.wait_root_operation(receipt.receipt_id, timeout_seconds=8)
        assert list_requested.exists()
        assert settled.status == "failed", settled
        assert settled.failure is not None and settled.failure.code == "root_operation_failed"
        assert settled.failure.message.startswith(("Unexpected RequestTimeoutError.", "Unexpected MCPError.")), (
            settled.failure
        )
        assert "initialize" in rpc_methods and "session/prompt" not in rpc_methods
        assert await app._store.threads.acp_state(thread.thread_id) is None
        entry = app._acp_sessions._threads[thread.thread_id]
        assert entry.resident is None and not entry.lock.locked()
        assert {script for script, _ in processes} == scripts
        assert all(transport.get_returncode() is not None for _, transport in processes)


async def test_acp_reopens_to_advertise_a_recovered_configured_mcp_server(tmp_path):
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.thread_service import RootThreadDefaults

    from .test_app import _settings

    gate = tmp_path / "ready"
    config = _acp_mcp_config(
        tmp_path, startup=f"from pathlib import Path; assert Path({str(gate)!r}).exists(), 'not ready'"
    )
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=config) as app:
        thread = await app.create_thread(defaults=RootThreadDefaults(mcp_server_ids=("mcp-counter",)))
        before = await _acp_mcp_turn(app, thread.thread_id, "upstream_counter")
        assert before["setup"] == "session/new" and "upstream_counter" not in before["tools"]
        assert "tool_result" not in before

        gate.touch()
        after = await _acp_mcp_turn(app, thread.thread_id, "upstream_counter")
        assert after["setup"] == "session/resume" and after["session"] == before["session"]
        assert "upstream_counter" in after["tools"]
        assert after["peer_pid"] != before["peer_pid"]
        assert _acp_counter_result(after)["count"] == 1

        continued = await _acp_mcp_turn(app, thread.thread_id, "upstream_counter")
        assert continued["peer_pid"] == after["peer_pid"]
        # The upstream connection is scoped to a Run, even when the ACP session is reused.
        assert _acp_counter_result(continued)["count"] == 1


async def test_acp_keeps_confirmed_prewarm_options_when_mcp_recovers(tmp_path):
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.thread_service import RootThreadDefaults

    from .test_app import _settings

    mcp_gate, model_gate = tmp_path / "mcp-ready", tmp_path / "model-ready"
    _acp_mcp_config(tmp_path, startup=f"from pathlib import Path; assert Path({str(mcp_gate)!r}).exists()")
    # The standard peer only offers model B in new sessions while the gate exists.
    config = _ui_peer_config(tmp_path, f"model-gate={model_gate}")
    model_gate.touch()
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=config) as app:
        thread = await app.create_thread(defaults=RootThreadDefaults(mcp_server_ids=("mcp-counter",)))
        options = await app.acp_options(thread.thread_id, AcpOptionChange(id="model", value="b"))
        assert any(option.id == "model" and option.value == "b" for option in options)
        model_gate.unlink()
        mcp_gate.touch()
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="verify-restored-model")
        settled = await app.wait_root_operation(receipt.receipt_id, timeout_seconds=20)
        assert settled.status == "completed", settled
        assert await _latest_reply_text(app, thread.thread_id) == "Model B restored"


async def test_acp_reopens_to_advertise_newly_authorized_connector_tools(tmp_path, monkeypatch):
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.configuration.models import McpRemoteTransport
    from a13n_harness_ui.connectors.github import GitHubController

    from .mcp_apps_server import create_server
    from .test_app import _settings
    from .test_connectors import save_github
    from .test_tool_search_integration import _http_mcp

    config = _acp_mcp_config(tmp_path)
    connector_tools = {"discover_connector_tools", "call_connector_tool"}
    connection = GitHubController.connection

    async with _http_mcp(create_server()) as url:

        def fixture_connection(self, configuration):
            recipe = connection(self, configuration)
            return recipe.model_copy(update={"transport": McpRemoteTransport(url=url)}) if recipe else None

        monkeypatch.setattr(GitHubController, "connection", fixture_connection)
        async with open_harness_ui_app(
            _settings(tmp_path / "data"), configuration_path=config, host_mode="webui"
        ) as app:
            thread = await app.create_thread()
            before = await _acp_mcp_turn(app, thread.thread_id, "catalog")
            assert before["setup"] == "session/new" and connector_tools.isdisjoint(before["tools"])

            await save_github(app)
            after = await _acp_mcp_turn(app, thread.thread_id, "catalog")
            assert after["setup"] == "session/resume" and after["session"] == before["session"]
            assert connector_tools.issubset(after["tools"])


def test_new_acp_session_prior_conversation_omits_retained_text_preview():
    metadata = {
        "preview": "Authored content belongs to the file",
        "harness_ui": {"long_text": True, "attachment": {"name": "input-text-2.txt"}},
    }
    request = ModelRequest(parts=[UserPromptPart([TextContent("Retained file reference", metadata=metadata)])])
    (context,) = _prior_conversation((request,), AcpSessionState(digest="new-session"))
    assert "input-text-2.txt" in context
    assert "Authored content" not in context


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


def _selection(scope: str, **values: str) -> AcpOptionSelection:
    return AcpOptionSelection(scope=scope, values=values)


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
        assert [json.loads(line)["kind"] for line in journal.read_text().splitlines()] == [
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
    definition.write_text(resource.model_dump_json(exclude_none=True))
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
        definition.write_text(resource.model_copy(update={"name": "Renamed"}).model_dump_json(exclude_none=True))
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
        f'schema_version: "1"\nkind: project\nid: project-main\nname: Main\nroots:\n  - path: "{tmp_path.as_posix()}"\n'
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
        updated = json.loads(definition.read_text())
        updated["default_options"] = {"model": "a", "mode": "chat"}
        async with app.summary_events() as events, asyncio.timeout(10):
            definition.write_text(json.dumps(updated))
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
        frames = [json.loads(line) for line in journal.read_text().splitlines()]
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
    resource = AcpAgentResource.model_validate_json(definition.read_text()).model_copy(update={"preset": "antigravity"})
    definition.write_text(resource.model_dump_json(exclude_none=True))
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

    def open_peer():
        handle = _two_model_peer().handle

        def block_rpc(frame):
            assert frame["method"] != "session/prompt"
            return [] if frame["method"] == blocked_rpc else handle(frame)

        return FramePeer(block_rpc)

    monkeypatch.setattr(acp_sessions, "_CATALOG_ATTEMPT_SECONDS", 0.2)
    monkeypatch.setattr(acp_sessions, "MODEL_OPTION_GRACE_SECONDS", 0.01)
    async with (
        _scripted_acp_webui(tmp_path, monkeypatch, peer=open_peer, defaults={"model": "b"}) as (app, client),
        asyncio.timeout(5),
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


@pytest.mark.parametrize(
    ("role", "devices", "quiet_marker"),
    [("ordinary", False, False), ("coordinator", False, True), ("worker", False, True), ("ordinary", True, True)],
)
def test_acp_host_framing_scopes_quiet_completion(role: ThreadRole, devices: bool, quiet_marker: bool) -> None:
    framing = _host_framing(frozenset(), role=role, devices=devices)

    assert "Always give a concise user-facing reply to a direct user message" in framing
    assert "create_worker, send_thread_message, or post_to_inbox" in framing
    assert "give a brief status line and report the final result" in framing
    assert ("[FINISH_SILENTLY]" in framing) is quiet_marker
    if quiet_marker:
        assert "only for an automatic or non-user wake" in framing
        assert "Never use the marker for a direct user message or as a placeholder" in framing
        assert "own background commands, timers, or subagents" in framing


@pytest.mark.real_acp_transport
async def test_acp_turn_runs_in_harness_and_reuses_session(tmp_path: Path) -> None:
    sessions = AcpSessions()
    toolset: FunctionToolset[AgentContext] = FunctionToolset()
    seen: list[tuple[str, str]] = []

    @toolset.tool
    async def identify(ctx: RunContext[AgentContext]) -> str:
        assert ctx.tool_call_id is not None
        seen.append((ctx.deps.run_id, ctx.tool_call_id))
        return ctx.tool_call_id

    events: list[dict[str, Any]] = []
    changed = asyncio.Event()

    async def notify(_: str) -> None:
        changed.set()

    inputs = Inputs(notify)

    def turn() -> AcpTurn:
        return AcpTurn(
            sessions,
            _resource("questions", "host-framing"),
            "digest",
            AcpSessionSetup(cwd=str(tmp_path), instructions=("guide",)),
            events.append,
            toolsets=(toolset,),
            inputs=inputs,
            ask_user_question_mode="sync",
        )

    def executable(plugin: AcpTurn):
        return HarnessBuilder().build(AgentSpec(), output_type=str, plugins=(plugin,))

    try:
        first = await executable(turn()).run("hello")
        assert first.status == "completed"
        assert first.output is not None and first.output.endswith("done:hello")
        assert first.state is not None
        assert first.state.agent_context_state.get("a13n.acp") is not None
        assert len(first.new_messages()) == 2
        assert "HIDDEN ECHO" not in str(first.all_messages())
        assert [call for _, call in seen[:2]] == ["one", "exact"]
        fallback_ids = {call for _, call in seen[2:]}
        assert len(seen) == 4 and len(fallback_ids) == 2
        assert {acp_host_tool_turn_id(call) for call in fallback_ids} == {first.run_id}
        assert len([event for event in events if event["type"] == "TOOL_CALL_START"]) == 3

        plugin = turn()
        async with asyncio.TaskGroup() as group:
            running = group.create_task(executable(plugin).run("wait", previous_state=first.state))
            async with asyncio.timeout(10):
                await changed.wait()
            (request,) = inputs.requests({first.thread_id})
            assert request.run_id is not None and request.run_id != first.run_id
            assert request.tool_call_id == "permission"
            assert request.mode == "permission"
            assert request.source == "acp"
            assert request.server_name == "Fixture"
            assert request.permission is not None
            assert [option.option_id for option in request.permission.options] == ["allow"]
            assert request.state == "pending"
            assert await plugin.steer("Keep going") == "accepted"
            await inputs.respond(
                {first.thread_id}, request.request_id, McpInputResponse(action="accept", content={"option": "allow"})
            )
        second = running.result()
        assert second.status == "completed" and second.output == "allowed"
        assert len(second.all_messages()) == 5
        assert "Keep going" in str(second.all_messages()[-2])

        for prompt, anchor in (("questions", "question"), ("questions fallback", None)):
            changed.clear()
            async with asyncio.TaskGroup() as group:
                running = group.create_task(executable(turn()).run(prompt, previous_state=second.state))
                async with asyncio.timeout(10):
                    await changed.wait()
                (request,) = [view for view in inputs.requests({first.thread_id}) if view.state == "pending"]
                assert request.mode == "question" and request.tool_call_id == anchor
                assert request.questions[0].options[0].label == "JSON"
                with pytest.raises(HarnessUiError, match="does not answer"):
                    await inputs.respond(
                        {first.thread_id},
                        request.request_id,
                        McpInputResponse(action="accept", content={"answers": {"unknown": "JSON"}}),
                    )
                await inputs.respond(
                    {first.thread_id},
                    request.request_id,
                    McpInputResponse(action="accept", content={"answers": {"Which format?": "JSON"}}),
                )
            assert running.result().output == "JSON"
        assert [event["toolCallId"] for event in events if event["type"] == "TOOL_CALL_START"].count("question") == 1
    finally:
        await inputs.close()
        await sessions.close()


@pytest.mark.parametrize("compacted", [False, True])
async def test_acp_goal_audit_and_first_turn_stop(tmp_path: Path, monkeypatch, compacted: bool) -> None:
    from a13n_harness_ui.goal import GoalCapability, GoalView, saved_goal

    sessions = AcpSessions()
    resource = _resource().model_copy(update={"args": (str(_PEER), "ui")})
    setup = AcpSessionSetup(cwd=str(tmp_path))
    contexts = []
    real_prompt = AcpSessionRuntime.prompt
    clock = datetime(2026, 5, 31, 23, 59, tzinfo=UTC)
    selected = "openai:fixture"
    catalog = _pricing_catalog()

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock.astimezone(tz)

    async def track_prompt(self, content, *, binding, context=(), epilogue=()):
        nonlocal clock, selected
        contexts.append("\n".join(context))
        if len(contexts) == 1:
            # The first prompt starts before the date boundary and returns after it.
            clock = _PRICE_START
        elif len(contexts) == 2:
            selected = "anthropic:fixture"
        response = await real_prompt(self, content, binding=binding, context=context, epilogue=epilogue)
        if len(contexts) <= 2:
            return response.model_copy(
                update={"usage": schema.Usage(input_tokens=1_000_000, output_tokens=0, total_tokens=1_000_000)}
            )
        return response

    monkeypatch.setattr(AcpSessionRuntime, "prompt", track_prompt)
    monkeypatch.setattr(acp_execution, "datetime", Clock)
    monkeypatch.setattr(acp_execution, "acp_current_model_id", lambda _runtime: selected)
    ready = asyncio.Event()

    def observe(event: dict[str, Any]) -> None:
        if event.get("delta") == "partial reply":
            ready.set()

    def turn(**kwargs: Any) -> AcpTurn:
        return AcpTurn(sessions, resource, "digest", setup, observe, pricing_catalog=catalog, **kwargs)

    def executable(plugin: AcpTurn):
        return HarnessBuilder().build(AgentSpec(), output_type=str | None, plugins=(plugin,))

    try:
        result = await executable(turn(goal=GoalCapability(GoalView(objective="Verify the work")))).run(
            "goal" if compacted else "goal-no-marker"
        )
        assert result.status == "completed"
        assert result.output == "Audit complete.\n[GOAL_COMPLETE]"
        assert result.state is not None
        goal = saved_goal(result.state)
        assert goal is not None and goal.status == "verified" and goal.iteration == 1
        assert "acp_compaction" not in str(result.all_messages())
        assert len(contexts) == 2
        assert "Goal mode is active" in contexts[0]
        assert ("Goal mode is active" in contexts[1]) is compacted
        records = [record for record in result.usage_records if isinstance(record, ModelUsageRecord)]
        assert [(r.model_name, r.request_started_at, r.pricing_rule_id, r.request_usage.cost) for r in records] == [
            ("openai:fixture", datetime(2026, 5, 31, 23, 59, tzinfo=UTC), "openai-base", Decimal(2)),
            ("openai:fixture", _PRICE_START, "new-base", Decimal(4)),
        ]
        assert records[0].response_timestamp == _PRICE_START

        plugin = turn()
        async with asyncio.TaskGroup() as group:
            pending = group.create_task(executable(plugin).run("cancel-me"))
            async with asyncio.timeout(10):
                await ready.wait()
            assert await plugin.stop()
        stopped = pending.result()
        assert stopped.status == "cancelled"
        assert stopped.state is not None and stopped.state.agent_context_state.get("a13n.acp") is not None
        assert "partial reply" in str(stopped.state.message_history)
        assert stopped.usage_records == ()
        followup = await executable(turn()).run("again", previous_state=stopped.state)
        assert followup.output == "done:again"
    finally:
        await sessions.close()


@pytest.mark.parametrize(
    ("current_value", "model_name", "input_tokens", "output_tokens"),
    [(" model-a ", "model-a", 8, 2), (" model-a ", "model-a", 13, 5), (True, None, 8, 2)],
)
async def test_acp_usage_includes_cache_and_thinking_without_double_counting(
    input_tokens, output_tokens, current_value, model_name
):
    ledger = SimpleNamespace(
        run_id="run-test",
        instance=SimpleNamespace(agent_instance_id="agent-test", parent_agent_instance_id=None, delegation_id=None),
        next_model_ordinal=lambda: 1,
        finish=Mock(return_value=None),
        _flush=AsyncMock(),
    )
    turn = AcpTurn(
        resource=_resource(), sessions=AcpSessions(), setup=AcpSessionSetup(cwd="/workspace"), digest="fixture"
    )
    await turn._record_usage(
        SimpleNamespace(usage_attribution=ledger),
        SimpleNamespace(config_options=(SimpleNamespace(id="model", category=None, current_value=current_value),)),
        schema.PromptResponse(
            stop_reason="end_turn",
            usage=schema.Usage(
                total_tokens=18,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                cached_read_tokens=5,
                cached_write_tokens=3,
                thought_tokens=3,
            ),
        ),
        request_started_at=_PRICE_START,
        selected_model=None,
    )
    record = ledger.finish.call_args.args[1]
    assert record.model_name == model_name
    assert record.request_started_at == _PRICE_START
    assert record.pricing_status == "not_reached"
    usage = record.request_usage
    assert (usage.input_tokens, usage.output_tokens, usage.cache_read_tokens) == (13, 5, 5)
    assert usage.cache_write_tokens == 3
    assert usage.details == {"thoughts_tokens": 3, "cached_read_tokens": 5, "cached_write_tokens": 3}
    ledger._flush.assert_awaited_once()


@pytest.mark.parametrize(
    ("preset", "model", "read", "write", "reason", "rule", "amount"),
    [
        ("codex", "fixture", 0, 0, "end_turn", "new-base", "5.6"),
        ("claude_code", "fixture", None, None, "end_turn", "anthropic-base", "7.6"),
        ("codex", " anthropic:fixture ", 2_000_000, 500_000, "cancelled", "anthropic-base", "2.6"),
        ("custom", "openai:fixture", 750_000, 750_000, "end_turn", "new-base", "3.1"),
        ("antigravity", "gemini-4-neon", 0, 0, "end_turn", "google-base", "6.6"),
        ("antigravity", "claude-opus-5-5", 0, 0, "end_turn", "anthropic-base", "7.6"),
        ("codex", "claude-opus-5-5", 0, 0, "end_turn", "anthropic-base", "7.6"),
        ("codex", "zero", 0, 0, "end_turn", "openai-base", "0"),
        ("claude_code", "sonnet", None, None, "end_turn", None, None),
    ],
)
async def test_acp_pricing_persists_base_rate_and_raw_usage(preset, model, read, write, reason, rule, amount):
    ledger = SimpleNamespace(
        run_id="run-test",
        instance=SimpleNamespace(agent_instance_id="agent-test", parent_agent_instance_id=None, delegation_id=None),
        next_model_ordinal=lambda: 1,
        finish=Mock(return_value=None),
        _flush=AsyncMock(),
    )
    catalog = _pricing_catalog()
    resource = _resource().model_copy(update={"preset": preset})
    turn = AcpTurn(AcpSessions(), resource, "fixture", AcpSessionSetup(cwd="/workspace"), pricing_catalog=catalog)
    await turn._record_usage(
        SimpleNamespace(usage_attribution=ledger),
        SimpleNamespace(config_options=(SimpleNamespace(id="model", category=None, current_value="unpriced-after"),)),
        schema.PromptResponse(
            stop_reason=reason,
            usage=schema.Usage(
                total_tokens=1_200_000,
                input_tokens=1_000_000,
                output_tokens=200_000,
                cached_read_tokens=read,
                cached_write_tokens=write,
            ),
        ),
        request_started_at=_PRICE_START,
        selected_model=model,
    )
    record_id, record = ledger.finish.call_args.args
    assert (record.model_name, record.provider_name, record.source) == (model, resource.name, "acp")
    assert record.outcome == ("cancelled" if reason == "cancelled" else "completed")
    assert record.pricing_revision == catalog.revision
    assert record.pricing_rule_id == rule
    assert record.pricing_status == ("applied" if rule else "declined")
    assert record.cost_source == ("catalog" if rule else "unknown")
    assert record.request_usage == BoundedRequestUsage(
        input_tokens=1_000_000,
        output_tokens=200_000,
        cache_read_tokens=read or 0,
        cache_write_tokens=write or 0,
        details={
            key: value
            for key, value in {"cached_read_tokens": read, "cached_write_tokens": write}.items()
            if value is not None
        },
        cost=Decimal(amount) if amount is not None else None,
    )
    base_rule = catalog["openai:fixture"].rules[0]
    assert base_rule.max_input_tokens == 100_000 and base_rule.prices[0].tiers
    ledger._flush.assert_awaited_once_with(reason="model_request", trigger_record_id=record_id)


@pytest.mark.parametrize("failure", ["resolve", "quote", "decline"])
async def test_acp_pricing_failure_does_not_skip_ledger_flush(monkeypatch, failure):
    ledger = SimpleNamespace(
        run_id="run-test",
        instance=SimpleNamespace(agent_instance_id="agent-test", parent_agent_instance_id=None, delegation_id=None),
        next_model_ordinal=lambda: 1,
        finish=Mock(return_value=None),
        _flush=AsyncMock(),
    )
    catalog = _pricing_catalog()
    if failure == "resolve":
        monkeypatch.setattr(catalog, "resolve", Mock(side_effect=ValueError("invalid catalog")))
    else:
        monkeypatch.setattr(
            ModelPricingEntry,
            "quote",
            Mock(side_effect=ValueError("invalid quote")) if failure == "quote" else Mock(return_value=None),
        )
    turn = AcpTurn(AcpSessions(), _resource(), "fixture", AcpSessionSetup(cwd="/workspace"), pricing_catalog=catalog)
    await turn._record_usage(
        SimpleNamespace(usage_attribution=ledger),
        SimpleNamespace(),
        schema.PromptResponse(
            stop_reason="end_turn", usage=schema.Usage(total_tokens=100, input_tokens=100, output_tokens=0)
        ),
        request_started_at=_PRICE_START,
        selected_model="openai:fixture",
    )
    record_id, record = ledger.finish.call_args.args
    assert record.pricing_status == ("declined" if failure == "decline" else "failed")
    assert record.pricing_revision == catalog.revision
    assert record.pricing_rule_id is None and record.request_usage.cost is None and record.cost_source == "unknown"
    ledger._flush.assert_awaited_once_with(reason="model_request", trigger_record_id=record_id)


@pytest.mark.parametrize(
    ("model", "usage_status", "input_tokens"),
    [(None, "complete", 1), ("openai:fixture", "unavailable", 1), ("openai:fixture", "complete", 0)],
)
def test_acp_pricing_is_not_reached_without_attributable_usage(model, usage_status, input_tokens):
    record = ModelUsageRecord(
        record_id="model-test",
        run_id="run-test",
        response_ordinal=1,
        agent_instance_id="agent-test",
        response_state="complete",
        response_timestamp=_PRICE_START,
        model_name=model,
        usage_status=usage_status,
        request_usage=BoundedRequestUsage(input_tokens=input_tokens, details={"cached_read_tokens": 0}),
    )
    assert estimate_acp_usage(record, catalog=_pricing_catalog(), preset="custom") == record


@pytest.mark.parametrize("model", ["openai:zero", "openai:reasoning-fee"])
def test_acp_pricing_skips_cache_only_usage_clamped_to_zero(model):
    record = ModelUsageRecord(
        record_id="model-test",
        run_id="run-test",
        response_ordinal=1,
        agent_instance_id="agent-test",
        response_state="complete",
        response_timestamp=_PRICE_START,
        model_name=model,
        request_usage=BoundedRequestUsage(cache_read_tokens=1, details={"cached_read_tokens": 1}),
    )
    estimate = estimate_acp_usage(record, catalog=_pricing_catalog(), preset="custom")
    assert estimate == record
    assert estimate.pricing_status == "not_reached" and estimate.request_usage.cost is None


@pytest.mark.parametrize(("thought_tokens", "cost"), [(900, "0.0175"), (1500, "0.017")])
def test_acp_pricing_clamps_reasoning_to_output_and_includes_one_request_fee(thought_tokens, cost):
    usage = BoundedRequestUsage(input_tokens=1000, output_tokens=1000, details={"thoughts_tokens": thought_tokens})
    record = ModelUsageRecord(
        record_id="model-test",
        run_id="run-test",
        response_ordinal=1,
        agent_instance_id="agent-test",
        response_state="complete",
        response_timestamp=_PRICE_START,
        model_name="openai:reasoning-fee",
        request_usage=usage,
    )
    estimate = estimate_acp_usage(record, catalog=_pricing_catalog(), preset="custom")
    assert estimate.pricing_status == "applied"
    assert estimate.request_usage == usage.model_copy(update={"cost": Decimal(cost)})


@pytest.mark.parametrize("flow", ["files", "inbox"])
async def test_acp_host_inputs_and_inbox_links(tmp_path: Path, flow: str, monkeypatch: pytest.MonkeyPatch) -> None:
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.browser import HostBrowsers
    from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
    from a13n_harness_ui.surfaces import RootOperationStatus
    from a13n_harness_ui.thread_files import AttachmentUpload
    from a13n_harness_ui.webui import create_webui
    from httpx import ASGITransport, AsyncClient

    root = tmp_path / "a13n-harness-ui.yaml"
    root.write_text('schema_version: "1"\ndefaults:\n  agent: acp-fixture\ninput:\n  long_text_threshold_chars: 512\n')
    directory = tmp_path / "acp_agents"
    directory.mkdir()
    peer_flags = (flow,)
    if flow == "inbox":
        # Advertise a ready binding without launching Chromium; the stdio peer
        # checks the real Browser capabilities via MCP tools/list on turn one.
        async def admit_browser(_self: HostBrowsers, _thread_id: str) -> str:
            return "fixture-browser"

        monkeypatch.setattr(HostBrowsers, "admit", admit_browser)
        peer_flags += ("browser",)
    resource = _resource().model_copy(update={"args": (str(_PEER), "ui", *peer_flags)})
    (directory / "fixture.yaml").write_text(resource.model_dump_json(exclude_none=True))
    async with open_harness_ui_app(
        HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data")),
        configuration_path=root,
        host_mode="webui",
    ) as app:
        thread = await app.create_thread()
        if flow == "files":
            attachment = await app.stage_thread_attachment(
                thread_id=thread.thread_id,
                upload=AttachmentUpload("sample.csv", b"name,value\nexample,42\n", "text/csv"),
            )
            async with app.live_events(root_thread_id=thread.thread_id) as live:
                receipt = await app.submit_thread(
                    thread_id=thread.thread_id, prompt="initial line\n" * 80, attachment_ids=(attachment.attachment_id,)
                )

                async def peer_read_files() -> None:
                    while "Files read" not in str((await live.receive()).payload):
                        pass

                async with asyncio.timeout(15), asyncio.TaskGroup() as tasks:
                    ready = tasks.create_task(peer_read_files())
                    settled = tasks.create_task(app.wait_root_operation(receipt.receipt_id))
                    done, _ = await asyncio.wait((ready, settled), return_when=asyncio.FIRST_COMPLETED)
                    assert settled not in done, settled.result() if settled in done else None
                    await ready
                    steer = await app.steer_root_operation(receipt_id=receipt.receipt_id, message="steered line\n" * 80)
                    assert steer.accepted
                    outcome = await settled
                    assert outcome.status is RootOperationStatus.completed, outcome.failure
            assert (await app.get_thread(thread.thread_id)).thread.excerpt.latest_reply == "Steering file read"
            transcript = await app.get_thread_transcript(thread_id=thread.thread_id)
            replies = [part.text for entry in transcript.entries for part in entry.parts if part.kind == "assistant"]
            assert replies == ["Files read", "Steering file read"]
            assert transcript.turns[0].preview.startswith("initial line initial line")
            assert "retained input file" not in transcript.turns[0].preview
            converted = [
                part.metadata.preview
                for entry in transcript.entries
                for part in entry.parts
                if (part.metadata.model_extra or {}).get("harness_ui", {}).get("long_text")
            ]
            assert len(converted) == 2
            assert [preview.splitlines()[0] for preview in converted if preview] == ["initial line", "steered line"]
        else:
            options = await app.acp_options(thread.thread_id)
            assert [(item.id, item.value) for item in options] == [("mode", "")]
            assert await app._store.threads.acp_state(thread.thread_id) is None
            assert (await app.get_thread(thread.thread_id)).continuation_id is None
            changed = await app.acp_options(thread.thread_id, AcpOptionChange(id="mode", value="plan"))
            assert changed[0].value == "plan"
            prewarmed = await app._store.threads.acp_state(thread.thread_id)
            assert prewarmed is not None
            post = app.inbox().post
            posted = asyncio.Queue()

            async def pause_after_post(**kwargs):
                item = await post(**kwargs)
                posted.put_nowait(item)
                await resume.acquire()
                return item

            monkeypatch.setattr(app.inbox(), "post", pause_after_post)
            for prompt, post_count in (("inbox exact", 1), ("inbox fallback", 2)):
                resume = asyncio.Semaphore(0)
                receipt = await app.submit_thread(thread_id=thread.thread_id, prompt=prompt)
                try:
                    for _ in range(post_count):
                        async with asyncio.timeout(10):
                            item = await posted.get()
                        operation = await app.get_root_operation(receipt.receipt_id)
                        assert operation.status is RootOperationStatus.running and operation.run_id is not None
                        if prompt == "inbox exact":
                            assert item.tool_call_id == "inbox-exact"
                            expected_turn = None
                        else:
                            assert acp_host_tool_turn_id(item.tool_call_id) == operation.run_id
                            expected_turn = operation.run_id
                        location = await app.inbox().location(item.item_id)
                        assert location.active_run_id == operation.run_id
                        assert location.continuation_id is None and location.turn_id == expected_turn
                        resume.release()
                finally:
                    for _ in range(post_count):
                        resume.release()
                outcome = await app.wait_root_operation(receipt.receipt_id)
                assert outcome.status is RootOperationStatus.completed, outcome.failure
            options = await app.acp_options(thread.thread_id)
            assert [(item.id, item.value) for item in options] == [("mode", "plan")]
            assert app._acp_sessions.matches(
                thread.thread_id, json.loads(prewarmed)["digest"], json.loads(prewarmed)["session_id"]
            )
            history = await app.get_thread_transcript(thread_id=thread.thread_id)
            items = (await app.inbox().page(state="open", before=None, limit=10)).items
            exact_turn, fallback_turn = history.turns
            assert len(items) == 3
            by_title = {item.title: item for item in items}
            exact = by_title["Review checkpoint"]
            milestone = by_title["Review started"]
            result = by_title["Review finished"]
            assert exact.tool_call_id == "inbox-exact"
            assert len({item.item_id for item in items}) == len({item.tool_call_id for item in items}) == 3
            fallback_entries = [entry for entry in history.entries if entry.position >= fallback_turn.input_position]
            assert not any(
                part.kind in {"assistant", "tool_result"} for entry in fallback_entries for part in entry.parts
            )

            legacy = await app.inbox().post(
                thread_id=thread.thread_id,
                tool_call_id=fallback_turn.turn_id,
                kind="result",
                title="Legacy item",
                message="Older Run ID anchor.",
            )

            @asynccontextmanager
            async def factory():
                yield app

            key = "fixture-key"
            server = create_webui(factory, api_key=key)
            async with (
                server.router.lifespan_context(server),
                AsyncClient(
                    transport=ASGITransport(app=server),
                    base_url="http://localhost",
                    headers={"Authorization": f"Bearer {key}"},
                ) as client,
            ):
                for item, turn in (
                    (exact, exact_turn),
                    (milestone, fallback_turn),
                    (result, fallback_turn),
                    (legacy, fallback_turn),
                ):
                    response = await client.get(f"/api/inbox/{item.item_id}/location")
                    assert response.status_code == 200
                    location = response.json()
                    assert (location["continuation_id"], location["turn_id"]) == (history.continuation_id, turn.turn_id)
                    assert location["active_run_id"] is None
                response = await client.get(f"/api/inbox/threads/{thread.thread_id}")
                assert response.status_code == 200
                posts = {post["item_id"]: post for post in response.json()}
                for item in (milestone, result):
                    post = posts[item.item_id]
                    assert post["has_transcript"] and post["turn_id"] == fallback_turn.turn_id
                assert posts[exact.item_id]["turn_id"] is None


@pytest.mark.parametrize("peer_flag", ["resident", "never-persisted"])
async def test_acp_prewarm_replays_options_after_host_restart(tmp_path: Path, peer_flag: str) -> None:
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings

    config = tmp_path / "a13n-harness-ui.yaml"
    config.write_text('schema_version: "1"\ndefaults:\n  agent: acp-fixture\n')
    resources = tmp_path / "acp_agents"
    resources.mkdir(exist_ok=True)
    resource = _resource().model_copy(update={"args": (str(_PEER), "ui", peer_flag)})
    (resources / "fixture.yaml").write_text(resource.model_dump_json(exclude_none=True))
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


@pytest.mark.real_acp_transport
async def test_acp_tool_completion_wake_gets_prompt_local_quiet_guidance(tmp_path: Path) -> None:
    from a13n_harness_ui.background_input import background_input

    sessions = AcpSessions()
    resource = _resource().model_copy(update={"args": (str(_PEER), "ui")})

    def executable(turn: AcpTurn):
        return HarnessBuilder().build(AgentSpec(), output_type=str | None, plugins=(turn,))

    try:
        setup = AcpSessionSetup(cwd=str(tmp_path))
        wake = AcpTurn(sessions, resource, "digest", setup)
        result = await executable(wake).run(
            background_input("quiet-host-tool-wake", ("execution-1",), source="tool_execution")
        )
        assert result.status == "completed" and result.output is None and wake.silent_exit
        assert result.state is not None

        human = AcpTurn(sessions, resource, "digest", setup)
        reply = await executable(human).run("echo-prompt", previous_state=result.state)
        assert reply.status == "completed" and reply.output is not None
        assert "[FINISH_SILENTLY]" not in reply.output
    finally:
        await sessions.close()


@pytest.mark.parametrize("fence_fails", [True, False], ids=["before-dispatch", "after-dispatch"])
async def test_acp_failed_completion_offer_settles_once_without_resending(tmp_path: Path, fence_fails: bool) -> None:
    import json

    from a13n_harness.acp import AcpError
    from a13n_harness_ui.background_input import background_input

    journal = tmp_path / "wire.jsonl"
    resource = _resource().model_copy(update={"args": (str(_PEER), "ui", f"steer-journal={journal}")})
    sessions = AcpSessions()
    events: list[dict[str, Any]] = []
    states: list[AcpSessionState] = []
    fenced: list[tuple[str, ...]] = []
    restored: list[tuple[str, ...]] = []
    ids = ("execution-fixture",)

    async def persist(state: AcpSessionState) -> None:
        states.append(state)

    async def mark_uncertain(execution_ids: tuple[str, ...]) -> None:
        fenced.append(execution_ids)
        if fence_fails:
            raise AcpError("fixture_fence_failed", "Could not fence completion before dispatch.")

    async def restore_unoffered(execution_ids: tuple[str, ...]) -> None:
        restored.append(execution_ids)

    turn = AcpTurn(
        sessions,
        resource,
        "digest",
        AcpSessionSetup(cwd=str(tmp_path)),
        events.append,
        persist=persist,
        mark_completion_uncertain=mark_uncertain,
        restore_completion_unoffered=restore_unoffered,
    )
    executable = HarnessBuilder().build(AgentSpec(), output_type=str, plugins=(turn,))
    try:
        expected_error = AcpError if fence_fails else ConnectionError
        with pytest.raises(expected_error):
            await executable.run(background_input("disconnect-prompt", ids, source="tool_execution"))
        assert states[-1].prompted is not fence_fails
        assert fenced == [ids]
        assert restored == ([ids] if fence_fails else [])
        assert (turn.failed_state is None) is fence_fails
        frames = [json.loads(line) for line in journal.read_text().splitlines()]
        assert sum(frame["kind"] == "session/prompt" for frame in frames) == (0 if fence_fails else 1)
        assert [event["type"] for event in events if event["type"] in {"RUN_FINISHED", "RUN_ERROR"}] == ["RUN_ERROR"]
    finally:
        await sessions.close()


async def test_acp_first_prompt_recovery_distinguishes_rejection_from_progress_or_unknown_outcome(
    tmp_path: Path,
) -> None:
    from a13n_harness_ui.acp_sessions import AcpSessionState
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
    from a13n_harness_ui.surfaces import RootOperationStatus

    config = _ui_peer_config(tmp_path, "unique-session", "null-model")
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"))
    async with open_harness_ui_app(settings, configuration_path=config) as app:
        for message, resumable in (
            ("reject-prompt", False),
            ("fail-after-progress", True),
            ("fail-after-accept", True),
            ("fail-after-tool", True),
            ("disconnect-prompt", True),
        ):
            thread_id = (await app.create_thread()).thread_id
            changed = await app.acp_options(thread_id, AcpOptionChange(id="model", value="b"))
            assert changed[-1].value == "b"
            receipt = await app.submit_thread(thread_id=thread_id, prompt=message)
            assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.failed
            stored = await app._store.threads.acp_state(thread_id)
            assert stored is not None
            failed = AcpSessionState.model_validate_json(stored)
            assert failed.prompted is resumable
            assert failed.explicit_options == (set() if resumable else {"model"})
            assert failed.options["model"] == "b"

            assert (await app.acp_options(thread_id))[-1].value == "b"
            stored = await app._store.threads.acp_state(thread_id)
            assert stored is not None
            assert AcpSessionState.model_validate_json(stored) == failed
            receipt = await app.submit_thread(thread_id=thread_id, prompt="try again")
            assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.completed
            recovered = AcpSessionState.model_validate_json(await app._store.threads.acp_state(thread_id))
            assert (recovered.session_id == failed.session_id) is resumable


async def test_acp_shell_review_on_app_callbacks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import json

    from a13n_harness.capabilities.tool_review import (
        AgentToolReviewer,
        ToolReviewAssessment,
        ToolReviewRequest,
        ToolReviewResult,
    )
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.model_runtime import HarnessUiModelResolver
    from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
    from a13n_harness_ui.surfaces import RootOperationStatus
    from pydantic_ai.models.test import TestModel

    reviewed: list[ToolReviewRequest] = []

    async def review(self, request: ToolReviewRequest, **_: Any) -> ToolReviewResult:
        reviewed.append(request)
        risk = "high" if request.arguments["command"] == ["denied"] else "low"
        return ToolReviewResult(assessment=ToolReviewAssessment(risk=risk, reason="Fixture assessment"))

    async def resolve(self, model_id: str, **_: Any) -> TestModel:
        return TestModel()

    monkeypatch.setattr(AgentToolReviewer, "review", review)
    monkeypatch.setattr(HarnessUiModelResolver, "resolve", resolve)
    root = tmp_path / "a13n-harness-ui.yaml"
    root.write_text(
        'schema_version: "1"\ndefaults:\n  agent: acp-fixture\nsecurity:\n  shell_review:\n'
        "    enable: true\n    model: model-review\n    risk_threshold: high\n    on_flagged: deny\n"
    )
    directory = tmp_path / "acp_agents"
    directory.mkdir()
    resource = _resource().model_copy(update={"args": (str(_PEER), "ui")})
    (directory / "fixture.yaml").write_text(json.dumps(resource.model_dump(mode="json", exclude_none=True)))
    models = tmp_path / "models"
    models.mkdir()
    (models / "review.yaml").write_text(
        'schema_version: "1"\nkind: model\nid: model-review\nname: Review\nroute: openai:gpt-5\n'
        "authentication: {kind: api_key, env: FIXTURE_REVIEW_KEY}\n"
    )
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"))
    async with open_harness_ui_app(settings, configuration_path=root) as app:
        thread = await app.create_thread()
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="review callbacks")
        async with asyncio.timeout(15):
            outcome = await app.wait_root_operation(receipt.receipt_id)
        assert outcome.status is RootOperationStatus.completed, outcome.failure
        assert len(reviewed) == 3
        assert reviewed[0].tool_call_id == "review-execute"
        assert len({request.tool_call_id for request in reviewed}) == 3
        assert all(request.source is None for request in reviewed)
        assert reviewed[2].arguments["command"] == [sys.executable, "-c", "print('reviewed')"]


async def test_acp_receives_only_unsynced_visible_history(tmp_path: Path) -> None:
    from a13n_harness import HarnessState
    from pydantic_ai.messages import ModelRequest, ModelResponse, SystemPromptPart, TextPart, UserPromptPart

    sessions = AcpSessions()
    resource = _resource().model_copy(update={"args": (str(_PEER), "ui", "resident")})

    def executable():
        turn = AcpTurn(sessions, resource, "digest", AcpSessionSetup(cwd=str(tmp_path)), lambda _: None)
        return HarnessBuilder().build(AgentSpec(), output_type=str, plugins=(turn,))

    original = HarnessState.new(
        message_history=(
            ModelRequest(
                parts=[SystemPromptPart(content="private system text"), UserPromptPart(content="native-visible")]
            ),
            ModelResponse(parts=[TextPart(content="native answer")]),
        )
    )
    try:
        outcome = await executable().run("handoff-check", previous_state=original)
        assert outcome.output == "verified handoff"
        assert outcome.state.message_history[-1].parts[0].content == "verified handoff"
        resumed = await executable().run("handoff-next", previous_state=outcome.state)
        assert resumed.output == "verified handoff"
    finally:
        await sessions.close()


@pytest.mark.skipif(os.name != "posix", reason="Antigravity browser handoff uses POSIX browser shims")
async def test_agy_oauth_callback_is_forwarded_and_released(tmp_path: Path) -> None:
    from a13n_harness_ui.acp_auth import _agy_browser_login
    from a13n_harness_ui.acp_inputs import AcpInputs

    executable = tmp_path / "agy"
    executable.write_text(
        '#!/bin/sh\n[ "$*" = "acp --login" ] || exit 1\n'
        'printf "%s\\n" "https://accounts.google.com/o/oauth2/auth?state=fixture"\n'
        'IFS= read -r code\n[ "$code" = synthetic-code ]\n'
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


@pytest.mark.parametrize("edit_active", [False, True], ids=["idle-edit", "active-edit"])
async def test_acp_thread_fork_branch_and_bidirectional_agent_switching(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, edit_active: bool
) -> None:
    import json

    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.model_runtime import HarnessUiModelResolver
    from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
    from a13n_harness_ui.storage import ThreadConfigurationMutation, ThreadConfigurationPatch
    from a13n_harness_ui.storage.contracts import AcpAgentSource, AgentResourceSource
    from a13n_harness_ui.surfaces import BranchRequest, MessageEditSelection, RootOperationStatus
    from a13n_harness_ui.thread_files import AttachmentUpload, ComposerInput
    from pydantic_ai.messages import ModelMessagesTypeAdapter
    from pydantic_ai.models.function import FunctionModel

    from .test_app import _write_configuration

    native_seen: list[str] = []

    async def resolve_native(_self: HarnessUiModelResolver, _context: object, _model_id: str) -> FunctionModel:
        async def stream(messages: list[object], _info: object):
            native_seen.append(ModelMessagesTypeAdapter.dump_json(messages).decode())
            yield "native reply on fork"

        return FunctionModel(stream_function=stream)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve_native)

    root = _write_configuration(tmp_path)
    root.write_text('schema_version: "1"\ndefaults:\n  project: project-main\n  agent: acp-fixture\n')
    acp_dir = tmp_path / "acp_agents"
    acp_dir.mkdir()
    (acp_dir / "fixture.yaml").write_text(
        json.dumps(
            _resource()
            .model_copy(
                update={
                    "args": (str(_PEER), "ui", "unique-session", "null-model"),
                    "default_options": {"model": "a"},
                }
            )
            .model_dump(mode="json", exclude_none=True)
        )
    )

    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    async with open_harness_ui_app(settings, configuration_path=root, instrumentation=None) as app:
        source = await app.create_thread(title="ACP chat")
        changed = await app.acp_options(source.thread_id, AcpOptionChange(id="mode", value="plan"))
        assert changed[0].value == "plan"

        uploaded = await app.stage_thread_attachment(
            thread_id=source.thread_id,
            upload=AttachmentUpload("context.txt", b"turn-one-attachment", "text/plain"),
        )
        first = await app.submit_thread(
            thread_id=source.thread_id,
            prompt="echo-prior:turn-one",
            attachment_ids=(uploaded.attachment_id,),
        )
        assert (await app.wait_root_operation(first.receipt_id)).status is RootOperationStatus.completed
        source_reply_one = (await app.get_thread(source.thread_id)).thread.excerpt.latest_reply
        assert source_reply_one is not None and ";mode=plan;prior=none" in source_reply_one
        source_session = source_reply_one.split(";", 1)[0].removeprefix("session=")

        second = await app.submit_thread(thread_id=source.thread_id, prompt="echo-prior:turn-two")
        assert (await app.wait_root_operation(second.receipt_id)).status is RootOperationStatus.completed

        # 1. Full fork retains ACP options/commands, opens a distinct ACP session, and injects prior turns once.
        forked = await app.fork_thread(source.thread_id)
        assert forked.title == "ACP chat (2)"
        assert [cmd.name for cmd in await app.acp_commands(forked.thread_id)] == ["plan"]
        assert (await app.acp_options(forked.thread_id))[0].value == "plan"

        fork_run = await app.submit_thread(thread_id=forked.thread_id, prompt="echo-prior:fork-turn")
        assert (await app.wait_root_operation(fork_run.receipt_id)).status is RootOperationStatus.completed
        fork_reply = (await app.get_thread(forked.thread_id)).thread.excerpt.latest_reply
        assert fork_reply is not None
        fork_session = fork_reply.split(";", 1)[0].removeprefix("session=")
        assert fork_session != source_session
        assert ";mode=plan;" in fork_reply
        assert "echo-prior:turn-one" in fork_reply and "echo-prior:turn-two" in fork_reply

        fork_next = await app.submit_thread(thread_id=forked.thread_id, prompt="echo-prior:fork-next")
        assert (await app.wait_root_operation(fork_next.receipt_id)).status is RootOperationStatus.completed
        assert (
            f"session={fork_session};mode=plan;prior=none"
            == (await app.get_thread(forked.thread_id)).thread.excerpt.latest_reply
        )

        # Source Thread continues on its own original session without interference from the fork.
        source_next = await app.submit_thread(thread_id=source.thread_id, prompt="echo-prior:source-next")
        assert (await app.wait_root_operation(source_next.receipt_id)).status is RootOperationStatus.completed
        assert (
            f"session={source_session};mode=plan;prior=none"
            == (await app.get_thread(source.thread_id)).thread.excerpt.latest_reply
        )

        # 2. Reply branching and in-place editing crop the native history independently.
        transcript = await app.get_thread_transcript(thread_id=source.thread_id)
        points = await app.branch_points(source.thread_id)
        turn_one_id = transcript.turns[0].turn_id
        turn_two_id = transcript.turns[1].turn_id
        assert points.points[turn_one_id].branch and points.points[turn_one_id].edit
        assert points.points[turn_two_id].branch and points.points[turn_two_id].edit

        branched = await app.branch_thread(
            source.thread_id,
            BranchRequest(turn_key=turn_one_id, expected_continuation_id=points.source, side="after"),
        )
        assert (await app._thread_files.read(branched.thread_id, uploaded.attachment_id))[1] == b"turn-one-attachment"
        branch_run = await app.submit_thread(thread_id=branched.thread_id, prompt="echo-prior:after-turn-one")
        assert (await app.wait_root_operation(branch_run.receipt_id)).status is RootOperationStatus.completed
        branch_reply = (await app.get_thread(branched.thread_id)).thread.excerpt.latest_reply
        assert branch_reply is not None
        assert ";mode=plan;" in branch_reply
        assert "echo-prior:turn-one" in branch_reply and "echo-prior:turn-two" not in branch_reply

        active_run = None
        if edit_active:
            active_run = await app.submit_thread(thread_id=source.thread_id, prompt="cancel-me")
            async with asyncio.timeout(5):
                while (await app.get_root_operation(active_run.receipt_id)).status is RootOperationStatus.preparing:
                    await asyncio.sleep(0.01)
            points = await app.branch_points(source.thread_id)
            assert points.edit_source == active_run.receipt_id
        edit_run = await app.edit_thread_message(
            thread_id=source.thread_id,
            selection=MessageEditSelection(turn_key=turn_two_id, expected_source=points.edit_source),
            prompt=ComposerInput(parts=("echo-prior:edited-turn-two",)),
        )
        assert edit_run.receipt.thread_id == source.thread_id
        if active_run is not None:
            assert (await app.wait_root_operation(active_run.receipt_id)).status is RootOperationStatus.cancelled
        assert (await app.wait_root_operation(edit_run.receipt.receipt_id)).status is RootOperationStatus.completed
        edited = await app.get_thread(source.thread_id)
        edit_reply = edited.thread.excerpt.latest_reply
        assert edit_reply is not None and edited.thread.title == "ACP chat"
        assert not edit_reply.startswith(f"session={source_session};") and ";mode=plan;" in edit_reply
        assert "echo-prior:turn-one" in edit_reply and "echo-prior:turn-two" not in edit_reply
        assert "cancel-me" not in edit_reply
        assert [cmd.name for cmd in await app.acp_commands(source.thread_id)] == ["plan"]

        # 3. Bidirectional Agent switching across forks (ACP -> fork -> Native -> fork -> ACP).
        acp_to_native = await app.fork_thread(forked.thread_id)
        switched_native = await app.update_thread_configuration(
            thread_id=acp_to_native.thread_id,
            mutation=ThreadConfigurationMutation(
                expected_version=acp_to_native.configuration.version,
                patch=ThreadConfigurationPatch(
                    agent_source=AgentResourceSource(id="agent-assistant"),
                    default_model_id="model-primary",
                ),
            ),
        )
        assert switched_native.configuration.agent_source.kind == "agent"
        native_run = await app.submit_thread(thread_id=acp_to_native.thread_id, prompt="continue natively")
        assert (await app.wait_root_operation(native_run.receipt_id)).status is RootOperationStatus.completed
        assert "echo-prior:fork-turn" in native_seen[-1]

        native_to_acp = await app.fork_thread(acp_to_native.thread_id)
        switched_acp = await app.update_thread_configuration(
            thread_id=native_to_acp.thread_id,
            mutation=ThreadConfigurationMutation(
                expected_version=native_to_acp.configuration.version,
                patch=ThreadConfigurationPatch(agent_source=AcpAgentSource(id="acp-fixture")),
            ),
        )
        assert switched_acp.configuration.agent_source.kind == "acp_agent"
        back_to_acp = await app.submit_thread(thread_id=native_to_acp.thread_id, prompt="echo-prior:back-on-acp")
        assert (await app.wait_root_operation(back_to_acp.receipt_id)).status is RootOperationStatus.completed
        back_reply = (await app.get_thread(native_to_acp.thread_id)).thread.excerpt.latest_reply
        assert back_reply is not None and "native reply on fork" in back_reply


async def test_acp_peer_updates_preserve_order_when_title_save_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
    from a13n_harness_ui.surfaces import RootOperationStatus
    from acp import schema

    # Optional title persistence may fail without losing ordered remote updates.
    root = tmp_path / "a13n-harness-ui.yaml"
    root.write_text('schema_version: "1"\ndefaults:\n  project: project-main\n  agent: acp-fixture\n')
    projects = tmp_path / "projects"
    projects.mkdir()
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (projects / "main.yaml").write_text(
        f'schema_version: "1"\nkind: project\nid: project-main\nname: Main\nroots:\n  - path: {workspace}\n'
    )
    acp_dir = tmp_path / "acp_agents"
    acp_dir.mkdir()
    (acp_dir / "fixture.yaml").write_text(
        json.dumps(
            _resource()
            .model_copy(
                update={
                    "args": (str(_PEER), "ui", "unique-session", "null-model"),
                    "default_options": {"model": "a"},
                }
            )
            .model_dump(mode="json", exclude_none=True)
        )
    )
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    async with open_harness_ui_app(settings, configuration_path=root, instrumentation=None) as app:
        ordered_thread = await app.create_thread()
        title_entered = asyncio.Event()
        release_title = asyncio.Event()

        async def unavailable_title(tid: str, title: str) -> bool:
            assert tid == ordered_thread.thread_id and title == "Peer title"
            title_entered.set()
            await release_title.wait()
            raise OSError("title update unavailable")

        async def two_chunk_prompt(self, prompt, *, binding, context=(), epilogue=()):
            self.client.available_commands = [schema.AvailableCommand(name="cmd-slow", description="slow")]
            await binding.on_update(
                schema.AvailableCommandsUpdate(
                    session_update="available_commands_update",
                    available_commands=self.client.available_commands,
                )
            )
            assert [command.name for command in await app.acp_commands(ordered_thread.thread_id)] == ["cmd-slow"]
            self.client.session_title = "Peer title"
            t0 = asyncio.create_task(
                binding.on_update(schema.SessionInfoUpdate(session_update="session_info_update", title="Peer title"))
            )
            t1 = asyncio.create_task(
                binding.on_update(
                    schema.AgentMessageChunk(
                        session_update="agent_message_chunk", content=schema.TextContentBlock(text="A")
                    )
                )
            )
            await title_entered.wait()
            t2 = asyncio.create_task(
                binding.on_update(
                    schema.AgentMessageChunk(
                        session_update="agent_message_chunk", content=schema.TextContentBlock(text="B")
                    )
                )
            )
            await asyncio.sleep(0)
            release_title.set()
            await asyncio.gather(t0, t1, t2)
            return schema.PromptResponse(stop_reason="end_turn")

        monkeypatch.setattr(app._store.threads, "set_acp_title", unavailable_title)
        monkeypatch.setattr(AcpSessionRuntime, "prompt", two_chunk_prompt)
        ordered = await app.submit_thread(thread_id=ordered_thread.thread_id, prompt="order check")
        assert (await app.wait_root_operation(ordered.receipt_id)).status is RootOperationStatus.completed
        assert (await app.get_thread(ordered_thread.thread_id)).thread.excerpt.latest_reply == "AB"

        saved = await app._store.threads.acp_state(ordered_thread.thread_id)
        assert saved is not None and '"cmd-slow"' in saved


async def test_acp_compaction_negotiation_projection_goal_semantics_and_context_invalidation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.display_projection import original_window_text
    from a13n_harness_ui.goal import GoalCapability, GoalView, saved_goal
    from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
    from a13n_harness_ui.storage.display import read_display_windows
    from a13n_harness_ui.surfaces import RootOperationStatus

    # Non-completed compaction statuses must NOT trigger Goal restore audit.
    sessions = AcpSessions()
    try:
        turn = AcpTurn(
            sessions,
            _resource().model_copy(update={"args": (str(_PEER), "ui", "require-compaction-cap")}),
            "digest",
            AcpSessionSetup(cwd=str(tmp_path)),
            lambda _: None,
            goal=GoalCapability(GoalView(objective="Verify the work")),
        )
        executable = HarnessBuilder().build(AgentSpec(), output_type=str | None, plugins=(turn,))
        goal_result = await executable.run("goal-failed-compaction")
        assert goal_result.status == "completed"
        assert goal_result.output == "\n[GOAL_COMPLETE]"
        goal = saved_goal(goal_result.state)
        assert goal is not None and goal.status == "verified" and goal.iteration == 0
    finally:
        await sessions.close()

    # Full App flow: capability negotiation, transcript projection, live resident invalidation,
    # summary-less completed compaction, cancelled compaction, and persistence on failed turn.
    config = _ui_peer_config(tmp_path, "require-compaction-cap", "option-defaults")
    catalog = _pricing_catalog()
    monkeypatch.setattr("a13n_harness_ui.root_execution.get_current_pricing_catalog", lambda: catalog)
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    async with open_harness_ui_app(settings, configuration_path=config, instrumentation=None) as app:
        thread = await app.create_thread()

        # Seed prior occupancy first.
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="observe")
        assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.completed
        usage = await app.context_usage(thread.thread_id)
        assert (usage.latest_request_tokens, usage.context_window) == (24, 1000)
        assert usage.peer_reported_session_cost is None
        ledger_before = (await app.thread_usage(thread_id=thread.thread_id)).combined
        assert ledger_before.model_requests == 1 and ledger_before.unknown_model_costs == 0
        assert ledger_before.model_cost_usd > 0

        # Completed compaction without a newer usage_update invalidates stale occupancy and projects cleanly.
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="compact-live")
        assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.completed
        usage = await app.context_usage(thread.thread_id)
        assert (usage.latest_request_tokens, usage.context_window) == (None, None)

        transcript = await app.get_thread_transcript(thread_id=thread.thread_id)
        assert transcript.turns[-1].output_preview == "Done after compact."
        previews = await app.get_thread_input_previews(thread_id=thread.thread_id)
        assert previews.turns[-1].turn_id == transcript.turns[-1].turn_id
        assert previews.turns[-1].output_preview == "Done after compact."
        assert usage.peer_reported_session_cost is not None
        assert usage.peer_reported_session_cost.model_dump() == {"amount": 2.5, "currency": "credits"}
        assert (await app.thread_usage(thread_id=thread.thread_id)).combined == ledger_before
        compaction_entry, compaction_index, compaction_part = next(
            (entry, idx, part)
            for entry in transcript.entries
            for idx, part in enumerate(entry.parts)
            if (part.metadata.model_extra or {}).get("operation_id") == "c-1"
        )
        extra = compaction_part.metadata.model_extra or {}
        assert compaction_part.text == "Part 1. Part 2."
        assert extra["a13n.context"] == "compaction"
        assert extra["a13n.context.state"] == "completed"
        assert extra["a13n.acp.observation"] == "a13n.acp.compaction"
        # original_window_text must not expose compaction summary as an ordinary assistant reply.
        stored_thread = await app._store.threads.get(thread.thread_id)
        assert stored_thread is not None and stored_thread.continuation is not None
        continuation = await app._store.read_continuation(
            thread.thread_id, stored_thread.continuation, include_display=True
        )
        assert continuation.display is not None
        windows = await read_display_windows(app._store.objects, continuation.display)
        assert original_window_text(windows, compaction_entry.position, compaction_index) is None

        # Summary-less completed compaction followed by newer usage_update refreshes occupancy.
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="compact-then-usage")
        assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.completed
        usage = await app.context_usage(thread.thread_id)
        assert (usage.latest_request_tokens, usage.context_window) == (150, 1000)
        transcript = await app.get_thread_transcript(thread_id=thread.thread_id)
        c2 = next(
            part
            for entry in transcript.entries
            for part in entry.parts
            if (part.metadata.model_extra or {}).get("operation_id") == "c-2"
        )
        assert c2.text == ""
        assert (c2.metadata.model_extra or {})["a13n.context.state"] == "completed"

        # Cancelled compaction preserves existing context occupancy and projects cancelled state.
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="compact-cancelled")
        assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.completed
        usage = await app.context_usage(thread.thread_id)
        assert (usage.latest_request_tokens, usage.context_window) == (150, 1000)
        transcript = await app.get_thread_transcript(thread_id=thread.thread_id)
        c_cancel = next(
            part
            for entry in transcript.entries
            for part in entry.parts
            if (part.metadata.model_extra or {}).get("operation_id") == "c-cancel"
        )
        assert (c_cancel.metadata.model_extra or {})["a13n.context.state"] == "cancelled"

        # Failed turn retains latest observed occupancy in DB via shielded finally persistence.
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="usage-then-fail")
        assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.failed
        # Session was retired on failure, so context_usage reads persisted DB state.
        usage = await app.context_usage(thread.thread_id)
        assert (usage.latest_request_tokens, usage.context_window) == (420, 1000)
        assert usage.peer_reported_session_cost is not None and usage.peer_reported_session_cost.amount == 3.5

        detail = await app.get_thread(thread.thread_id)
        await app.clear_thread_context(thread_id=thread.thread_id, expected_continuation_id=detail.continuation_id)
        assert (await app.context_usage(thread.thread_id)).peer_reported_session_cost is None


@pytest.mark.parametrize("refresh_on_model_change", [False, True])
async def test_acp_prewarm_and_model_switch_context_window_authority(
    tmp_path: Path, refresh_on_model_change: bool
) -> None:
    from a13n_harness_ui.acp_sessions import AcpSessionState
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings

    flags = ("null-model", "usage-on-open") + (("usage-on-model-change",) if refresh_on_model_change else ())
    config = _ui_peer_config(tmp_path, *flags)
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    async with open_harness_ui_app(settings, configuration_path=config, instrumentation=None) as app:
        thread = await app.create_thread()
        await app.acp_options(thread.thread_id)
        assert (await app.get_thread(thread.thread_id)).continuation_id is None
        # Read-only discovery neither binds a Thread session nor publishes its usage.
        usage = await app.context_usage(thread.thread_id)
        assert (usage.latest_request_tokens, usage.context_window) == (None, None)

        await app.acp_options(thread.thread_id, AcpOptionChange(id="model", value="a"))
        expected = (5, 2000) if refresh_on_model_change else (None, None)
        usage = await app.context_usage(thread.thread_id)
        assert (usage.latest_request_tokens, usage.context_window) == expected
        raw = await app._store.threads.acp_state(thread.thread_id)
        assert raw is not None
        assert AcpSessionState.model_validate_json(raw).context_window == (
            expected if refresh_on_model_change else None
        )


def test_acp_workspace_agents_md_policy_by_preset(tmp_path: Path) -> None:
    from a13n_harness_ui.acp_execution import workspace_agents_instructions
    from acp import schema

    primary = tmp_path / "primary"
    extra = tmp_path / "extra"
    primary.mkdir()
    extra.mkdir()
    (primary / "AGENTS.md").write_text("Primary workspace rules.\n", encoding="utf-8")
    (extra / "AGENTS.md").write_text("Extra root rules.\n", encoding="utf-8")

    native_sections = (f"Additional project root AGENTS.md files: {extra / 'AGENTS.md'}.",)
    for native_preset in ("antigravity", "codex", "opencode", "github_copilot", "goose", "kimi_cli"):
        assert workspace_agents_instructions(native_preset, str(primary), (str(extra),)) == native_sections

    # The current adapter owns instruction discovery; older peers still receive the file contents.
    current = schema.Implementation(name="@agentclientprotocol/claude-agent-acp", version="0.115.0")
    assert (
        workspace_agents_instructions("claude_code", str(primary), (str(extra),), agent_info=current) == native_sections
    )
    for info in (None, current.model_copy(update={"version": "0.114.0"}), current.model_copy(update={"name": "old"})):
        sections = workspace_agents_instructions("claude_code", str(primary), (str(extra),), agent_info=info)
        assert "Primary workspace rules." in sections[0]
        assert sections[1:] == native_sections

    sections = workspace_agents_instructions("gemini_cli", str(primary), (str(extra),))
    assert len(sections) == 2
    assert "Primary workspace rules." in sections[0]
    assert str(extra / "AGENTS.md") in sections[1]

    custom_sections = workspace_agents_instructions("custom", str(primary), (str(extra),))
    assert len(custom_sections) == 2
    assert str(primary / "AGENTS.md") in custom_sections[0]
    assert "Primary workspace rules." not in custom_sections[0]
    assert str(extra / "AGENTS.md") in custom_sections[1]

    # Oversized AGENTS.md is bounded at 32 KiB for injected presets.
    (primary / "AGENTS.md").write_text("x" * (40 * 1024), encoding="utf-8")
    bounded = workspace_agents_instructions("gemini_cli", str(primary), ())
    assert len(bounded) == 1
    assert "[Truncated at 32 KiB;" in bounded[0]
    assert len(bounded[0].encode("utf-8")) < 34 * 1024


async def _latest_reply_text(app: Any, thread_id: str) -> str:
    transcript = await app.get_thread_transcript(thread_id=thread_id)
    turn = transcript.turns[-1]
    assert turn.output_position is not None
    entry = next(item for item in transcript.entries if item.position == turn.output_position)
    return "".join(part.text or "" for part in entry.parts if part.kind == "assistant")


async def test_acp_file_memory_cursors_persist_and_reset_on_compaction_and_fork(tmp_path: Path, monkeypatch) -> None:
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
    from a13n_harness_ui.surfaces import RootOperationStatus

    config = _ui_peer_config(tmp_path)
    memory = tmp_path / "memory" / "global"
    (memory / "topics").mkdir(parents=True)
    (memory / "MEMORY.md").write_text("Fixture memory for ACP.\n")
    new_topic = memory / "topics" / "example.md"
    new_topic.write_text("A file in the memory index.\n")
    contexts = []
    real_prompt = AcpSessionRuntime.prompt

    async def track_prompt(self, content, *, binding, context=(), epilogue=()):
        contexts.append(tuple(text for text in context if text.startswith("<memory-context")))
        return await real_prompt(self, content, binding=binding, context=context, epilogue=epilogue)

    monkeypatch.setattr(AcpSessionRuntime, "prompt", track_prompt)
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    async with open_harness_ui_app(settings, configuration_path=config, host_mode="webui") as app:
        thread = await app.create_thread()
        await app.acp_options(thread.thread_id)
        assert not contexts

        async def prompt(thread_id, text="hello"):
            receipt = await app.submit_thread(thread_id=thread_id, prompt=text)
            outcome = await app.wait_root_operation(receipt.receipt_id)
            assert outcome.status is RootOperationStatus.completed, outcome.failure
            stored = await app._store.threads.get(thread_id)
            assert stored is not None and stored.continuation is not None
            continuation = await app._store.read_continuation(thread_id, stored.continuation)
            return continuation.memory_cursors

        first_cursor = await prompt(thread.thread_id)
        assert first_cursor["global"] is not None
        (full,) = contexts[-1]
        assert 'kind="full"' in full
        assert "Fixture memory for ACP" in full and "topics/example.md" in full
        assert await prompt(thread.thread_id) == first_cursor
        assert contexts[-1] == ()

        new_topic.write_text("Updated file in the memory index.\n")
        assert await prompt(thread.thread_id) != first_cursor
        (changed,) = contexts[-1]
        # The local directory store uses full resync after a change; journaled stores can return a delta.
        assert 'kind="full"' in changed and "topics/example.md: Updated file" in changed

        restored_cursor = await prompt(thread.thread_id, "compact-and-echo")
        assert restored_cursor == {"global": None}
        assert contexts[-1] == ()
        assert (await prompt(thread.thread_id))["global"] is not None
        assert 'kind="full"' in contexts[-1][0]

        fork = await app.fork_thread(thread.thread_id)
        await app.acp_options(fork.thread_id)
        assert (await prompt(fork.thread_id))["global"] is not None
        assert 'kind="full"' in contexts[-1][0]
        assert "Fixture memory for ACP" in contexts[-1][0]


async def test_file_memory_is_reprojected_when_switching_between_native_and_the_same_acp_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.model_runtime import HarnessUiModelResolver
    from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
    from a13n_harness_ui.storage import ThreadConfigurationMutation, ThreadConfigurationPatch
    from a13n_harness_ui.storage.contracts import AcpAgentSource, AgentResourceSource
    from a13n_harness_ui.surfaces import RootOperationStatus
    from pydantic_ai.messages import ModelMessagesTypeAdapter
    from pydantic_ai.models.function import FunctionModel

    from .test_app import _write_configuration

    native_seen = []

    async def resolve_native(_self, _context, _model_id):
        async def stream(messages, _info):
            native_seen.append(ModelMessagesTypeAdapter.dump_json(messages).decode())
            yield "native reply"

        return FunctionModel(stream_function=stream)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve_native)
    _write_configuration(tmp_path)
    config = _ui_peer_config(tmp_path, "unique-session", "null-model", default_options={"model": "a"})
    memory = tmp_path / "memory" / "global"
    memory.mkdir(parents=True)
    (memory / "MEMORY.md").write_text("First file memory edition.\n")
    seen = []
    sessions = []
    real_prompt = AcpSessionRuntime.prompt

    async def track_prompt(self, content, *, binding, context=(), epilogue=()):
        sessions.append(self.session_id)
        seen.append(tuple(text for text in context if text.startswith("<memory-context")))
        return await real_prompt(self, content, binding=binding, context=context, epilogue=epilogue)

    monkeypatch.setattr(AcpSessionRuntime, "prompt", track_prompt)
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    async with open_harness_ui_app(settings, configuration_path=config, host_mode="webui") as app:
        thread = await app.create_thread()

        async def prompt(text):
            receipt = await app.submit_thread(thread_id=thread.thread_id, prompt=text)
            outcome = await app.wait_root_operation(receipt.receipt_id)
            assert outcome.status is RootOperationStatus.completed, outcome.failure
            return (await app.get_thread(thread.thread_id)).thread.excerpt.latest_reply

        async def switch(patch):
            current = (await app.get_thread(thread.thread_id)).thread
            await app.update_thread_configuration(
                thread_id=thread.thread_id,
                mutation=ThreadConfigurationMutation(expected_version=current.configuration.version, patch=patch),
            )

        await prompt("first ACP")
        assert sessions[-1] is not None
        assert len(seen[-1]) == 1 and "First file memory edition." in seen[-1][0]
        await switch(
            ThreadConfigurationPatch(
                agent_source=AgentResourceSource(id="agent-assistant"), default_model_id="model-primary"
            )
        )
        assert await prompt("native, unchanged memory") == "native reply"
        assert "First file memory edition." in native_seen[-1]
        (memory / "MEMORY.md").write_text("Second file memory edition.\n")
        assert await prompt("native, changed memory") == "native reply"
        assert "Second file memory edition." in native_seen[-1]
        await switch(ThreadConfigurationPatch(agent_source=AcpAgentSource(id="acp-fixture")))
        await prompt("resumed ACP")
        assert sessions == [sessions[0], sessions[0]]
        assert len(seen[-1]) == 1 and 'kind="full"' in seen[-1][0]
        assert "Second file memory edition." in seen[-1][0]


async def test_acp_unconfirmed_prompt_replays_context_and_idle_compaction_invalidates_it(tmp_path, monkeypatch):
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
    from a13n_harness_ui.surfaces import RootOperationStatus

    config = _ui_peer_config(tmp_path)
    resource_file = tmp_path / "acp_agents" / "fixture.yaml"
    resource = AcpAgentResource.model_validate_json(resource_file.read_text())
    args = ("context-boundary-peer",)
    resource_file.write_text(resource.model_copy(update={"args": args}).model_dump_json())
    memory = tmp_path / "memory" / "global"
    memory.mkdir(parents=True)
    (memory / "MEMORY.md").write_text("Validate prompt evidence.\n")
    offered, idle_compacted = asyncio.Event(), asyncio.Event()
    prompts = []
    server_id = first_prompt_id = None

    def handle(frame):
        nonlocal server_id, first_prompt_id
        method = frame.get("method")
        ident = frame.get("id")
        if method == "initialize":
            answer = {"protocolVersion": 1, "agentCapabilities": {"mcpCapabilities": {"acp": True}}}
        elif method == "session/new":
            answer = {"sessionId": "session-context"}
            (server,) = frame["params"]["mcpServers"]
            server_id = server["serverId"]
        elif method == "session/prompt":
            prompts.append("\n".join(block["text"] for block in frame["params"]["prompt"]))
            if len(prompts) == 1:
                assert server_id is not None
                first_prompt_id = ident
                return [
                    {
                        "jsonrpc": "2.0",
                        "id": 700,
                        "method": "mcp/message",
                        "params": {"serverId": server_id, "requestId": "list", "method": "tools/list", "params": {}},
                    }
                ]
            answer = {"stopReason": "end_turn"}
        elif ident == 700 and method is None:
            assert "tools" in frame["result"]["result"]
            offered.set()
            return []
        elif method == "session/cancel":
            assert first_prompt_id is not None
            return [
                {
                    "jsonrpc": "2.0",
                    "id": first_prompt_id,
                    "error": {"code": RequestError.request_cancelled().code, "message": "Cancelled before inference"},
                }
            ]
        else:
            return []
        return [{"jsonrpc": "2.0", "id": ident, "result": answer}]

    peer = FramePeer(handle)
    script_local_peer(monkeypatch, args, lambda: peer)
    open_runtime = AcpSessionRuntime.open

    @asynccontextmanager
    async def open_over_acp(_cls, transport, **kwargs):
        async with open_runtime(transport, **(kwargs | {"same_network": False})) as runtime:
            yield runtime

    monkeypatch.setattr(AcpSessionRuntime, "open", classmethod(open_over_acp))
    observe = AcpEnvironmentClient.session_update

    async def observe_idle(self, session_id, update, **kwargs):
        await observe(self, session_id, update, **kwargs)
        if isinstance(update, schema.SessionUpdateCompactionUpdate) and self.binding is None:
            idle_compacted.set()

    monkeypatch.setattr(AcpEnvironmentClient, "session_update", observe_idle)
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    async with asyncio.timeout(15), open_harness_ui_app(settings, configuration_path=config, host_mode="webui") as app:
        thread = await app.create_thread()
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="start")
        outcome_task = asyncio.create_task(app.wait_root_operation(receipt.receipt_id))
        offered_task = asyncio.create_task(offered.wait())
        try:
            await asyncio.wait((outcome_task, offered_task), return_when=asyncio.FIRST_COMPLETED)
            assert offered.is_set(), outcome_task.result().failure
            assert (await app.steer_root_operation(receipt_id=receipt.receipt_id, message="replace")).accepted
            assert (await outcome_task).status is RootOperationStatus.completed
        finally:
            offered_task.cancel()
            outcome_task.cancel()
            await asyncio.gather(offered_task, outcome_task, return_exceptions=True)
        assert len(prompts) == 2
        # Discovery did not confirm the first (cancelled) prompt's context.
        for content in prompts:
            assert "Harness UI Host" in content and "<agent-context" in content
            assert "Validate prompt evidence." in content

        peer.incoming.put_nowait(
            {
                "jsonrpc": "2.0",
                "method": "session/update",
                "params": {
                    "sessionId": "session-context",
                    "update": {
                        "sessionUpdate": "compaction_update",
                        "compactionId": "idle",
                        "status": "completed",
                    },
                },
            }
        )
        await idle_compacted.wait()
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="after idle compact")
        assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.completed
        assert "Validate prompt evidence." in prompts[-1]
        assert "<agent-context" in prompts[-1] and "<inbox-reminder>" in prompts[-1]


@pytest.mark.parametrize("during_run", [False, True], ids=["setup-catalog", "active-list"])
async def test_resident_acp_notices_withheld_tools_and_restores_them_only_on_change(
    tmp_path: Path, during_run: bool
) -> None:
    sessions = AcpSessions()
    toolset: FunctionToolset[AgentContext] = FunctionToolset()

    @toolset.tool_plain
    def lookup() -> str:
        return "found"

    journal = tmp_path / "wire.jsonl"
    resource = _resource().model_copy(
        update={"args": (str(_PEER), "ui", "use-http", "resident", f"steer-journal={journal}")}
    )
    state = None
    notices = []
    prompts = [(available, "echo-prompt") for available in (True, False, False, True, True)]
    if during_run:
        prompts = [(False, "echo-prompt"), (True, "echo-tools"), *prompts[1:]]
    try:
        for available, prompt in prompts:
            turn = AcpTurn(
                sessions,
                resource,
                "digest",
                AcpSessionSetup(cwd=str(tmp_path)),
                lambda _: None,
                toolsets=(toolset,) if available else (),
            )
            executable = HarnessBuilder().build(AgentSpec(), output_type=str, plugins=(turn,))
            result = await executable.run(prompt, previous_state=state)
            assert result.status == "completed" and result.output is not None, result.failure
            state = result.state
            payload = json.loads(result.output)
            if prompt == "echo-tools":
                assert "lookup" in payload["tools"]
                continue
            texts = [block["text"] for block in payload if block["type"] == "text"]
            notices.append(
                [
                    text
                    for text in texts
                    if "Host tools unavailable" in text or "host tools advertised on the current connection" in text
                ]
            )
    finally:
        await sessions.close()

    assert sum(json.loads(line)["kind"] == "initialize" for line in journal.read_text().splitlines()) == 1
    initial, withheld, still_withheld, restored, still_available = notices
    assert not initial and not still_withheld and not still_available
    assert len(withheld) == 1 and "lookup" in withheld[0] and "Do not call" in withheld[0]
    assert len(restored) == 1 and "available again" in restored[0]


@pytest.mark.parametrize("recoverable", [True, False], ids=["recoverable", "resident-only"])
async def test_acp_bot_policy_changes_refresh_or_fence_resident_tools(tmp_path: Path, recoverable: bool) -> None:
    from a13n_harness_ui.app import open_harness_ui_app

    from .test_app import _settings
    from .test_bot import ready
    from .test_bot_inbox import policy

    journal = tmp_path / "wire.jsonl"
    config = _ui_peer_config(
        tmp_path, "null-model", f"steer-journal={journal}", *(("resident",) if not recoverable else ())
    )
    note_tools = {"read_bot_note", "write_bot_note", "clear_bot_note"}
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=config, host_mode="webui") as app:
        bot = await ready(app)
        thread = await app.create_thread()

        async def reply(prompt: str):
            receipt = await app.submit_thread(thread_id=thread.thread_id, prompt=prompt, input_surface="webui")
            outcome = await app.wait_root_operation(receipt.receipt_id)
            assert outcome.status == "completed", outcome.failure
            return json.loads(await _latest_reply_text(app, thread.thread_id))

        await app.acp_options(thread.thread_id, AcpOptionChange(id="model", value="a"))
        off = await reply("echo-tools")
        assert note_tools.isdisjoint(off["tools"])
        await policy(app, config, enabled=True)
        on = await reply("echo-tools")
        assert note_tools <= set(on["tools"]) and on["session"] == off["session"]
        note = await bot.notes.write(caller=thread.thread_id, thread_id=thread.thread_id, content="ACP handoff")
        enabled_prompt = await reply("echo-prompt")
        assert any("ACP handoff" in block["text"] for block in enabled_prompt if block["type"] == "text")

        await policy(app, config, enabled=False)
        disabled_prompt = await reply("echo-prompt")
        texts = "\n".join(block["text"] for block in disabled_prompt if block["type"] == "text")
        assert '<bot-collaboration enabled="false"' in texts
        assert "Use write_bot_note" not in texts and "offline" not in texts
        assert "<bot-note" not in texts and "ACP handoff" not in texts
        assert ("Host tools unavailable" in texts) is not recoverable
        still_off_prompt = await reply("echo-prompt")
        still_off_texts = "\n".join(block["text"] for block in still_off_prompt if block["type"] == "text")
        assert "<bot-collaboration" not in still_off_texts and "<bot-note" not in still_off_texts
        off_again = await reply("echo-tools")
        assert note_tools.isdisjoint(off_again["tools"]) and off_again["session"] == off["session"]
        assert await bot.notes.read(caller=thread.thread_id, thread_id=thread.thread_id) == note
        await policy(app, config, enabled=True)
        reenabled_prompt = await reply("echo-prompt")
        reenabled_texts = "\n".join(block["text"] for block in reenabled_prompt if block["type"] == "text")
        assert '<bot-collaboration enabled="true"' in reenabled_texts and "Use write_bot_note early" in reenabled_texts
        back_on = await reply("echo-tools")
        assert note_tools <= set(back_on["tools"]) and back_on["session"] == off["session"]

    frames = [json.loads(line) for line in journal.read_text().splitlines()]
    assert sum(frame["kind"] == "initialize" for frame in frames) == (4 if recoverable else 1)
    assert sum(frame["kind"] == "session/resume" for frame in frames) == (3 if recoverable else 0)


async def test_acp_prompt_context_deduplication_pruning_and_compaction_reset(tmp_path: Path) -> None:
    from a13n_harness_ui.acp_sessions import AcpSessionState
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
    from a13n_harness_ui.surfaces import RootOperationStatus

    from .test_bot import ready
    from .test_bot_inbox import policy

    config = _ui_peer_config(tmp_path, "null-model")
    (tmp_path / "AGENTS.md").write_text("Global Harness UI guidance.\n", encoding="utf-8")
    config.write_text(
        'schema_version: "1"\ndefaults:\n  agent: acp-fixture\ntools:\n  enable_ask_user_question: false\n'
    )
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    async with open_harness_ui_app(settings, configuration_path=config, host_mode="webui") as app:
        bot = await ready(app)
        thread = await app.create_thread()

        async def reply(prompt: str) -> str:
            receipt = await app.submit_thread(thread_id=thread.thread_id, prompt=prompt, input_surface="webui")
            outcome = await app.wait_root_operation(receipt.receipt_id)
            assert outcome.status is RootOperationStatus.completed, outcome.failure
            return await _latest_reply_text(app, thread.thread_id)

        async def echoed_prompt(prompt: str = "echo-prompt") -> str:
            blocks = json.loads(await reply(prompt))
            assert blocks[-2] == {"type": "text", "text": prompt + "\n\n"}
            reminder = blocks[-1]["text"]
            assert reminder.startswith("<inbox-reminder>Before ending a turn")
            assert "call the harness-host MCP server's post_to_inbox tool once" in reminder
            assert reminder.endswith("</inbox-reminder>")
            text = "".join(item["text"] for item in blocks if item.get("type") == "text")
            assert text.count("<inbox-reminder>") == 1
            return text

        await app.acp_options(thread.thread_id, AcpOptionChange(id="model", value="a"))
        first_text = await echoed_prompt()
        assert "<thread-links" not in first_text
        assert "<bot-collaboration" not in first_text
        assert "<bot-note" not in first_text
        assert first_text.index('<agent-context source="a13n-harness-ui">') < first_text.index("echo-prompt")
        assert "automatic runtime metadata" not in first_text
        assert "Current Model: a\nUse the current Model name when attributing work to a model.\n" in first_text

        unchanged_text = await echoed_prompt()
        assert "Current Environment mounts" not in unchanged_text
        assert "This input was submitted through Harness UI WebUI." not in unchanged_text
        assert "<agent-context" not in unchanged_text
        assert "<surface-context" not in unchanged_text
        assert "<thread-links" not in unchanged_text
        stored = await app._store.threads.acp_state(thread.thread_id)
        assert stored is not None
        delivered = AcpSessionState.model_validate_json(stored).delivered_context
        assert delivered
        assert all(source != "a13n-harness-ui.inbox-reminder" for source, _, _ in delivered)

        await bot.pause(True)
        await policy(app, config, enabled=True)
        enabled_text = await echoed_prompt()
        assert '<bot-collaboration enabled="true"' in enabled_text
        assert "Use write_bot_note early" in enabled_text
        assert "No Bot Note." in enabled_text
        assert "<bot-collaboration" not in await echoed_prompt()
        await policy(app, config, enabled=False)
        disabled_text = await echoed_prompt()
        assert '<bot-collaboration enabled="false"' in disabled_text
        assert "write_bot_note" not in disabled_text and "offline" not in disabled_text
        assert "<bot-note" not in disabled_text
        still_disabled = await echoed_prompt()
        assert "<bot-collaboration" not in still_disabled and "<bot-note" not in still_disabled

        assert await reply("register thread link") == "Registered ACP link"
        await app.acp_options(thread.thread_id, AcpOptionChange(id="model", value="b"))
        changed_text = await echoed_prompt()
        assert '<url url="https://example.com/acp" label="ACP Artifact" />' in changed_text
        assert '<agent-context source="a13n-harness-ui">' in changed_text
        assert "Current Model: b\n" in changed_text
        assert "Current Model: a\n" not in changed_text
        assert "<surface-context" not in changed_text

        await echoed_prompt("compact-and-echo")
        stored = await app._store.threads.acp_state(thread.thread_id)
        assert stored is not None
        assert AcpSessionState.model_validate_json(stored).delivered_context == ()

        refreshed_text = await echoed_prompt()
        assert '<agent-context source="a13n-harness-ui">' in refreshed_text
        assert "Current Model: b\n" in refreshed_text
        assert "<surface-context" in refreshed_text
        assert '<url url="https://example.com/acp" label="ACP Artifact" />' in refreshed_text
        assert "Current Environment mounts" not in refreshed_text
        assert "This input was submitted through Harness UI WebUI." not in refreshed_text

        system_prompt = json.loads(await reply("echo-instructions"))
        joined_instructions = "\n".join(block["text"] for block in system_prompt["content"])
        assert joined_instructions.startswith("## Harness UI Host\n")
        assert joined_instructions.index("refer to harness-host MCP tools") < joined_instructions.index(
            "Global Harness UI guidance."
        )
        assert "Use harness-host post_to_inbox for cross-chat alerts" in joined_instructions
        assert "\n\n<inbox>\nBefore ending a turn" in joined_instructions
        assert "call the harness-host MCP server's post_to_inbox tool once" in joined_instructions
        assert "\n</inbox>" in joined_instructions
        assert "Bot Notes are Agent-managed" not in joined_instructions
        assert "ask_user_question" not in joined_instructions


async def test_acp_skills_discovery_index_direct_slash_and_host_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.environment_paths import (
        BUILTIN_COORDINATOR_SKILLS_ROOT,
        BUILTIN_SKILLS_ROOT,
        acp_skill_host_path,
    )
    from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
    from a13n_harness_ui.surfaces import NewThreadDefaults, RootOperationStatus, SkillReference

    assert acp_skill_host_path("builtin-coordinator-skills", "/coordinate-worktree-pr") == str(
        (BUILTIN_COORDINATOR_SKILLS_ROOT.resolve() / "coordinate-worktree-pr").as_posix()
    )

    workspace = tmp_path / "workspace"
    project_skill = workspace / ".agents" / "skills" / "proj-workflow"
    project_skill.mkdir(parents=True)
    (project_skill / "SKILL.md").write_text(
        "---\nname: proj-workflow\ndescription: Project workflow guide.\n---\nFollow project steps.\n",
        encoding="utf-8",
    )
    user_skills = tmp_path / "user-skills"
    personal_skill = user_skills / "personal-note"
    personal_skill.mkdir(parents=True)
    (personal_skill / "SKILL.md").write_text(
        "---\nname: personal-note\ndescription: Personal note helper.\n---\nUse personal notes.\n",
        encoding="utf-8",
    )

    config = _ui_peer_config(tmp_path)
    config.write_text('schema_version: "1"\ndefaults:\n  project: project-main\n  agent: acp-fixture\n')
    projects = tmp_path / "projects"
    projects.mkdir()
    (projects / "main.yaml").write_text(
        json.dumps(
            {
                "schema_version": "1",
                "kind": "project",
                "id": "project-main",
                "name": "Main",
                "roots": [{"path": str(workspace)}],
            }
        )
    )
    settings = HarnessUiSettings(
        storage=StorageSettings(data_root=tmp_path / "data"),
        pricing_auto_update=False,
    )
    async with open_harness_ui_app(settings, configuration_path=config, host_mode="webui") as app:
        app._root_runs._executor._environments._user_skills_root = user_skills
        preview = await app.skill_catalog(defaults=NewThreadDefaults(project_id="project-main"))
        names = {item.name for item in preview.items}
        assert {"proj-workflow", "personal-note", "harness-ui-configuration", "harness-ui-operations"} <= names

        thread = await app.create_thread()
        idle_catalog = await app.skill_catalog(thread_id=thread.thread_id)
        assert {item.name for item in idle_catalog.items} == names

        # Hold the ACP lease before subprocess startup. The active catalog is already frozen.
        leasing, release = asyncio.Event(), asyncio.Event()
        sessions = app._root_runs._executor.acp_sessions
        lease = sessions.lease

        @asynccontextmanager
        async def delayed_lease(**kwargs):
            leasing.set()
            await release.wait()
            async with lease(**kwargs) as resident:
                yield resident

        with monkeypatch.context() as patch:
            patch.setattr(sessions, "lease", delayed_lease)
            first = await app.submit_thread(thread_id=thread.thread_id, prompt="echo-instructions")
            await asyncio.wait_for(leasing.wait(), timeout=10)
            active_catalog = await app.skill_catalog(thread_id=thread.thread_id)
            assert active_catalog.context_kind == "active"
            assert active_catalog.receipt_id == first.receipt_id
            assert {item.name for item in active_catalog.items} == names
            release.set()
            assert (await app.wait_root_operation(first.receipt_id)).status is RootOperationStatus.completed

        # Session instructions include <available-skills source="harness-ui"> with real Host paths.
        system_prompt = json.loads(await _latest_reply_text(app, thread.thread_id) or "{}")
        joined = "\n".join(block["text"] for block in system_prompt["content"])
        assert '<available-skills source="harness-ui">' in joined
        assert "proj-workflow" in joined
        assert "personal-note" in joined
        assert "harness-ui-configuration" in joined
        assert 'name="harness-ui-operations"' not in joined
        assert "/environment/builtin-skills" not in joined
        assert str((BUILTIN_SKILLS_ROOT.resolve() / "harness-ui-configuration" / "SKILL.md").as_posix()) in joined

        # Direct leading /skill-name submits resolve built-in skills to real Host paths for ACP.
        builtin_item = next(item for item in idle_catalog.items if item.name == "harness-ui-configuration")
        second = await app.submit_thread(
            thread_id=thread.thread_id,
            prompt="/harness-ui-configuration echo-prompt",
            skill_references=(
                SkillReference(
                    catalog_id=idle_catalog.catalog_id,
                    item_id=builtin_item.item_id,
                    name=builtin_item.name,
                ),
            ),
        )
        assert (await app.wait_root_operation(second.receipt_id)).status is RootOperationStatus.completed
        transcript = await app.get_thread_transcript(thread_id=thread.thread_id)
        user_entry = next(
            entry for entry in transcript.entries if entry.position == transcript.turns[-1].input_position
        )
        assert any(
            (part.metadata.model_extra or {}).get("harness_ui", {}).get("skills")
            == [
                {
                    "name": "harness-ui-configuration",
                    "source_id": builtin_item.source_id,
                    "start": 0,
                    "end": len("/harness-ui-configuration"),
                }
            ]
            for part in user_entry.parts
        )
        # Verify the peer received the real Host path in <skill-selection>, not /environment/builtin-skills.
        prompt_text = await app.submit_thread(
            thread_id=thread.thread_id,
            prompt="echo-prompt",
            skill_references=(
                SkillReference(
                    catalog_id=idle_catalog.catalog_id,
                    item_id=builtin_item.item_id,
                    name=builtin_item.name,
                ),
            ),
        )
        assert (await app.wait_root_operation(prompt_text.receipt_id)).status is RootOperationStatus.completed
        blocks = json.loads(await _latest_reply_text(app, thread.thread_id) or "[]")
        joined_prompt = "\n".join(item["text"] for item in blocks if item.get("type") == "text")
        assert '<skill-selection source="harness-ui">' in joined_prompt
        assert (
            str((BUILTIN_SKILLS_ROOT.resolve() / "harness-ui-configuration" / "SKILL.md").as_posix()) in joined_prompt
        )
        assert "/environment/builtin-skills" not in joined_prompt

        # Active ACP Run publishes its frozen skill catalog for steering validation.
        async with app.live_events(root_thread_id=thread.thread_id) as live:
            waiting = await app.submit_thread(thread_id=thread.thread_id, prompt="wait-steer")
            async with asyncio.timeout(15):
                while "waiting" not in str((await live.receive()).payload):
                    pass
            active_catalog = await app.skill_catalog(thread_id=thread.thread_id)
            assert active_catalog.context_kind == "active"
            proj_item = next(item for item in active_catalog.items if item.name == "proj-workflow")
            steered = await app.steer_root_operation(
                receipt_id=waiting.receipt_id,
                message="$proj-workflow apply",
                skill_references=(
                    SkillReference(
                        catalog_id=active_catalog.catalog_id,
                        item_id=proj_item.item_id,
                        name=proj_item.name,
                    ),
                ),
            )
            assert steered.accepted
            assert (await app.cancel_root_operation(waiting.receipt_id)).accepted
            await app.wait_root_operation(waiting.receipt_id)

        # Coordinator ACP Thread exposes Coordinator built-in Skills with real Host paths.
        coord_thread = await app.create_thread()
        await app.promote_coordinator(coord_thread.thread_id)
        coord_catalog = await app.skill_catalog(thread_id=coord_thread.thread_id)
        assert "coordinate-worktree-pr" in {item.name for item in coord_catalog.items}
        coord_first = await app.submit_thread(thread_id=coord_thread.thread_id, prompt="echo-instructions")
        assert (await app.wait_root_operation(coord_first.receipt_id)).status is RootOperationStatus.completed
        coord_system_prompt = json.loads(await _latest_reply_text(app, coord_thread.thread_id) or "{}")
        coord_joined = "\n".join(block["text"] for block in coord_system_prompt["content"])
        assert "/environment/builtin-coordinator-skills" not in coord_joined
        assert (
            str((BUILTIN_COORDINATOR_SKILLS_ROOT.resolve() / "coordinate-worktree-pr" / "SKILL.md").as_posix())
            in coord_joined
        )


async def test_acp_promote_coordinator_retires_ordinary_session_and_refreshes_tools(tmp_path: Path) -> None:
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.environment_paths import BUILTIN_COORDINATOR_SKILLS_ROOT
    from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
    from a13n_harness_ui.surfaces import NewThreadDefaults, RootOperationStatus

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    config = _ui_peer_config(tmp_path, "unique-session")
    projects = tmp_path / "projects"
    projects.mkdir()
    (projects / "main.yaml").write_text(
        f'schema_version: "1"\nkind: project\nid: project-main\nname: Main\nroots:\n  - path: "{workspace.as_posix()}"\n'
    )
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    async with open_harness_ui_app(settings, configuration_path=config, host_mode="webui") as app:
        thread = await app.create_thread(defaults=NewThreadDefaults(project_id="project-main"))
        # Select a non-default ACP option and open an ordinary session on turn one.
        changed = await app.acp_options(thread.thread_id, AcpOptionChange(id="mode", value="plan"))
        assert [(item.id, item.value) for item in changed] == [("mode", "plan")]

        first = await app.submit_thread(thread_id=thread.thread_id, prompt="echo-tools")
        assert (await app.wait_root_operation(first.receipt_id)).status is RootOperationStatus.completed
        ordinary_payload = json.loads(await _latest_reply_text(app, thread.thread_id) or "{}")
        assert "create_thread" in ordinary_payload["tools"]
        assert "create_worker" not in ordinary_payload["tools"]

        # Promote the existing ACP thread to Coordinator: retires ordinary session, preserves options.
        promoted = await app.promote_coordinator(thread.thread_id)
        assert promoted.role == "coordinator"
        assert not app._acp_sessions.matches(
            thread.thread_id,
            json.loads(await app._store.threads.acp_state(thread.thread_id) or "{}")["digest"],
            ordinary_payload["session"],
        )

        # The fresh Coordinator session keeps prior history/options and adds worker creation.
        second = await app.submit_thread(thread_id=thread.thread_id, prompt="echo-tools")
        assert (await app.wait_root_operation(second.receipt_id)).status is RootOperationStatus.completed
        coordinator_payload = json.loads(await _latest_reply_text(app, thread.thread_id) or "{}")
        assert coordinator_payload["session"] != ordinary_payload["session"]
        assert {"create_worker", "create_thread"} <= set(coordinator_payload["tools"])

        options = await app.acp_options(thread.thread_id)
        assert [(item.id, item.value) for item in options] == [("mode", "plan")]

        third = await app.submit_thread(thread_id=thread.thread_id, prompt="echo-instructions")
        assert (await app.wait_root_operation(third.receipt_id)).status is RootOperationStatus.completed
        coord_instructions = json.loads(await _latest_reply_text(app, thread.thread_id) or "{}")
        coord_joined = "\n".join(block["text"] for block in coord_instructions["content"])
        assert "[FINISH_SILENTLY]" in coord_instructions["content"][0]["text"]
        assert "summarize the active assignments in a normal reply and end the turn immediately" in coord_joined
        assert "Never use sleep, timers, or polling loops to wait for workers." in coord_joined
        assert (
            str((BUILTIN_COORDINATOR_SKILLS_ROOT.resolve() / "coordinate-worktree-pr" / "SKILL.md").as_posix())
            in coord_joined
        )

        # Idempotent re-promotion leaves the live Coordinator session intact.
        await app.promote_coordinator(thread.thread_id)
        fourth = await app.submit_thread(thread_id=thread.thread_id, prompt="echo-tools")
        assert (await app.wait_root_operation(fourth.receipt_id)).status is RootOperationStatus.completed
        repromoted_payload = json.loads(await _latest_reply_text(app, thread.thread_id) or "{}")
        assert repromoted_payload["session"] == coordinator_payload["session"]
        assert {"create_worker", "create_thread"} <= set(repromoted_payload["tools"])

        config.write_text(config.read_text() + "\nagent_creation: {allowed_agents: []}\n")
        await app.reload_configuration()
        disabled = await app.create_thread(defaults=NewThreadDefaults(project_id="project-main"), coordinator=True)
        fifth = await app.submit_thread(thread_id=disabled.thread_id, prompt="echo-tools")
        assert (await app.wait_root_operation(fifth.receipt_id)).status is RootOperationStatus.completed
        disabled_payload = json.loads(await _latest_reply_text(app, disabled.thread_id) or "{}")
        assert {"create_worker", "create_thread"}.isdisjoint(disabled_payload["tools"])


async def test_acp_attachments_embedded_context_image_fallback_and_multimodal_steering(
    tmp_path: Path, monkeypatch
) -> None:
    from io import BytesIO

    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
    from a13n_harness_ui.surfaces import RootOperationStatus
    from a13n_harness_ui.thread_files import AttachmentUpload
    from PIL import Image

    png_bytes = BytesIO()
    Image.new("RGB", (2, 2), "red").save(png_bytes, format="PNG")
    raw_png = png_bytes.getvalue()

    # 1. The refreshed peer can embed small text, while the initial capability
    # snapshot could only offer resource links and fallback text for images.
    original_lease = AcpSessions.lease

    @asynccontextmanager
    async def provisional_peer(self, **kwargs):
        async with original_lease(self, **kwargs) as (resident, refresh):
            runtime = resident.runtime
            initial = runtime.initialization
            runtime.initialization = initial.model_copy(
                update={
                    "agent_capabilities": runtime.capabilities.model_copy(
                        update={
                            "prompt_capabilities": schema.PromptCapabilities(embedded_context=False),
                        }
                    )
                }
            )

            async def refresh_catalog(*args):
                runtime.initialization = initial
                return await refresh(*args)

            try:
                yield resident, refresh_catalog
            finally:
                runtime.initialization = initial

    dir_embed = tmp_path / "embed"
    dir_embed.mkdir()
    config_embed = _ui_peer_config(dir_embed, "embedded-context")
    settings_embed = HarnessUiSettings(storage=StorageSettings(data_root=dir_embed / "data"), pricing_auto_update=False)
    monkeypatch.setattr(AcpSessions, "lease", provisional_peer)
    async with open_harness_ui_app(settings_embed, configuration_path=config_embed, host_mode="webui") as app:
        thread = await app.create_thread()
        csv_att = await app.stage_thread_attachment(
            thread_id=thread.thread_id,
            upload=AttachmentUpload("metrics.csv", b"k,v\na,1\n", "text/csv"),
        )
        img_att = await app.stage_thread_attachment(
            thread_id=thread.thread_id,
            upload=AttachmentUpload("shot.png", raw_png, "image/png"),
        )
        assert csv_att.storage_name == "content.csv"
        assert img_att.storage_name == "content.png"
        receipt = await app.submit_thread(
            thread_id=thread.thread_id,
            prompt="echo-prompt",
            attachment_ids=(csv_att.attachment_id, img_att.attachment_id),
        )
        outcome = await app.wait_root_operation(receipt.receipt_id)
        assert outcome.status is RootOperationStatus.completed, outcome.failure
        blocks = json.loads(await _latest_reply_text(app, thread.thread_id) or "[]")
        embedded = [block for block in blocks if block.get("type") == "resource"]
        assert len(embedded) == 1
        assert embedded[0]["resource"]["text"] == "k,v\na,1\n"
        assert embedded[0]["resource"]["uri"].endswith("/content.csv")
        text_blocks = "\n".join(block["text"] for block in blocks if block.get("type") == "text")
        assert "on the thread-files Environment mount" not in text_blocks
        assert "content.png" in text_blocks
        assert "Inspect it from disk" in text_blocks

    monkeypatch.setattr(AcpSessions, "lease", original_lease)
    # 2. Peer with promptCapabilities.image and _session/steering (without embeddedContext):
    #    non-image uses resource_link; steering delivers multimodal image block!
    dir_steer = tmp_path / "steer"
    dir_steer.mkdir()
    config_steer = _ui_peer_config(dir_steer, "prompt-image", "standard-steer")
    settings_steer = HarnessUiSettings(storage=StorageSettings(data_root=dir_steer / "data"), pricing_auto_update=False)
    async with open_harness_ui_app(settings_steer, configuration_path=config_steer, host_mode="webui") as app:
        thread = await app.create_thread()
        csv_att = await app.stage_thread_attachment(
            thread_id=thread.thread_id,
            upload=AttachmentUpload("notes.csv", b"x,y\n1,2\n", "text/csv"),
        )
        first = await app.submit_thread(
            thread_id=thread.thread_id, prompt="echo-prompt", attachment_ids=(csv_att.attachment_id,)
        )
        assert (await app.wait_root_operation(first.receipt_id)).status is RootOperationStatus.completed
        first_blocks = json.loads(await _latest_reply_text(app, thread.thread_id) or "[]")
        links = [block for block in first_blocks if block.get("type") == "resource_link"]
        assert len(links) == 1 and links[0]["uri"].endswith("/content.csv")

        img_att = await app.stage_thread_attachment(
            thread_id=thread.thread_id,
            upload=AttachmentUpload("steer.png", raw_png, "image/png"),
        )
        async with app.live_events(root_thread_id=thread.thread_id) as live:
            waiting = await app.submit_thread(thread_id=thread.thread_id, prompt="wait-steer")
            async with asyncio.timeout(15):
                while "waiting" not in str((await live.receive()).payload):
                    pass
            steered = await app.steer_root_operation(
                receipt_id=waiting.receipt_id,
                message="Look at this screenshot",
                attachment_ids=(img_att.attachment_id,),
            )
            assert steered.accepted
            outcome = await app.wait_root_operation(waiting.receipt_id)
            assert outcome.status is RootOperationStatus.completed, outcome.failure
        reply = await _latest_reply_text(app, thread.thread_id)
        steer_blocks = json.loads(reply.removeprefix("waiting"))
        assert any(block.get("type") == "image" and block.get("mimeType") == "image/png" for block in steer_blocks)


async def test_acp_active_steer_uses_one_resident_session(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.root_inputs import StrictRootInputs
    from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
    from a13n_harness_ui.surfaces import RootOperationStatus
    from a13n_harness_ui.thread_files import ComposerInput

    monkeypatch.setattr("a13n_harness_ui.acp_execution._STEER_CANCEL_GRACE_SECONDS", 0.1)
    config = _ui_peer_config(tmp_path, "steer-open-tool", "no-steering")
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    source_id = "input_" + "1" * 32
    cases = (
        "cancelled",
        "end_turn",
        "request_cancelled",
        "queued",
        "stop",
        "ignored",
        "prompt_required",
        "method_missing",
        "unknown",
        "injected",
        "late_injected",
        "followup_failed",
    )
    async with (
        asyncio.timeout(40),
        open_harness_ui_app(settings, configuration_path=config, host_mode="webui") as app,
    ):
        for case in cases:
            journal = tmp_path / f"wire-{case}.jsonl"
            gate = tmp_path / f"settle-{case}"
            native = case in {"prompt_required", "method_missing", "unknown", "injected", "late_injected"}
            flags = [f"steer-journal={journal}", "steer-open-tool", "standard-steer" if native else "no-steering"]
            if case in {"queued", "unknown"}:
                flags.append(f"steer-gate={gate}")
            if case in {"end_turn", "request_cancelled"}:
                flags.append(f"steer-stop-reason={case}")
            if case in {"prompt_required", "method_missing", "unknown", "late_injected"}:
                flags.append("steer-" + case.replace("_", "-"))
            if case == "ignored":
                flags.append("ignore-steer-cancel")
            _ui_peer_config(tmp_path, *flags)
            await app.reload_configuration()
            thread = await app.create_thread()
            accepted_inputs = []
            strict = StrictRootInputs(accepted_inputs.append) if case == "injected" else None
            async with app.live_events(root_thread_id=thread.thread_id) as live:
                receipt = await app._submit_thread(
                    thread_id=thread.thread_id, prompt="wait-steer", strict_inputs=strict
                )
                ready = waiting = False
                while not (ready and waiting):
                    event = (await live.receive()).payload or {}
                    ready |= event.get("name") == "a13n.harness_ui.root_ready"
                    waiting |= event.get("delta") == "waiting"
                activity = (await app.get_thread(thread.thread_id)).thread.root_activity
                running = await app.get_root_operation(receipt.receipt_id)
                assert activity.available_actions == running.available_actions == ("wait", "steer", "cancel")
                steering_input = ComposerInput(
                    parts=("fail-steering-prompt" if case == "followup_failed" else "echo-prompt first",),
                    source_id=source_id,
                )
                if strict is not None:
                    for _ in range(2):
                        assert (
                            await app.steer_root_operation_strict(
                                receipt.receipt_id, input_id=source_id, message=steering_input
                            )
                            == "accepted"
                        )
                    assert accepted_inputs == [source_id]
                else:
                    result = await app.steer_root_operation(
                        receipt_id=receipt.receipt_id,
                        message=steering_input,
                        allow_acp_interrupt=case not in {"queued", "stop"},
                    )
                    assert result.accepted is (case != "unknown")
                    assert result.delivery == ("unknown" if case == "unknown" else None)
                if case == "queued":
                    result = await app.steer_root_operation(
                        receipt_id=receipt.receipt_id,
                        message=(TextContent("wire-only hint", metadata={"display": False}), "second instruction"),
                        allow_acp_interrupt=False,
                    )
                    assert result.accepted
                if case in {"queued", "unknown"}:
                    frames = [json.loads(line) for line in journal.read_text().splitlines()]
                    assert all(frame["kind"] not in {"session/cancel", "response"} for frame in frames)
                    gate.touch()
                if case == "stop":
                    assert (await app.cancel_root_operation(receipt.receipt_id)).accepted
                outcome = await app.wait_root_operation(receipt.receipt_id)
                assert outcome.receipt.receipt_id == receipt.receipt_id
                frames = [json.loads(line) for line in journal.read_text().splitlines()]
                assert sum(frame["kind"] == "initialize" for frame in frames) == 1
                assert sum(frame["kind"] == "session/new" for frame in frames) == 1
                prompts = [frame for frame in frames if frame["kind"] == "session/prompt"]
                assert {frame["sessionId"] for frame in prompts} == {"fixture-session"}
                wire = [
                    frame["kind"]
                    for frame in frames
                    if frame["kind"] in {"session/prompt", "session/cancel", "response"}
                ]
                if case == "ignored":
                    assert outcome.status is RootOperationStatus.failed
                    assert outcome.failure is not None and outcome.failure.code == "acp_steer_cancel_timeout"
                    assert wire == ["session/prompt", "session/cancel"]
                    continue
                if case == "stop":
                    assert outcome.status is RootOperationStatus.cancelled
                    assert wire == ["session/prompt", "session/cancel", "response"]
                    continue
                if case == "followup_failed":
                    assert outcome.status is RootOperationStatus.failed
                    stored = await app._store.threads.get(thread.thread_id)
                    assert stored is not None and stored.continuation is not None
                    saved = await app._store.read_continuation(thread.thread_id, stored.continuation)
                    messages = str(saved.harness_state.message_history)
                    assert "wait-steer" in messages and "waiting" in messages and "fail-steering-prompt" in messages
                    assert wire == ["session/prompt", "session/cancel", "response", "session/prompt"]
                    continue
                assert outcome.status is RootOperationStatus.completed, outcome.failure
                if case == "unknown":
                    assert wire == ["session/prompt", "response"]
                    continue
                if case in {"injected", "late_injected"}:
                    assert wire == ["session/prompt"]
                elif case == "queued":
                    assert wire == ["session/prompt", "response", "session/prompt"]
                    texts = [block["text"].strip() for block in prompts[-1]["prompt"]]
                    assert texts[-4:-1] == ["echo-prompt first", "wire-only hint", "second instruction"]
                    assert texts[-1].startswith("<inbox-reminder>")
                else:
                    assert wire == ["session/prompt", "session/cancel", "response", "session/prompt"]
                display_events = []
                while True:
                    event = (await live.receive()).payload or {}
                    display_events.append(event)
                    if event.get("name") == "a13n.harness_ui.root_settled":
                        break
                steering = next(item for item in display_events if item.get("name") == "a13n.input.steering")
                accepted_source = strict.steers[source_id].native_id if strict else source_id
                assert steering["metadata"]["source_id"] == accepted_source
                if case not in {"injected", "late_injected"}:
                    names = [item.get("type") for item in display_events]
                    assert (
                        names.index("TOOL_CALL_END")
                        < display_events.index(steering)
                        < names.index("TEXT_MESSAGE_START")
                    )
                transcript = await app.get_thread_transcript(thread_id=thread.thread_id)
                retained = [part for entry in transcript.entries for part in entry.parts]
                assert sum(part.metadata.source_id == accepted_source for part in retained) == 1
                if case == "queued":
                    hidden = next(part for part in retained if part.text == "wire-only hint")
                    assert hidden.kind == "user" and not hidden.metadata.display
                if case not in {"injected", "late_injected"}:
                    text = [part.text for part in retained if part.text]
                    assert text.index("waiting") < text.index("echo-prompt first")


@pytest.mark.parametrize(
    ("prompt", "expected"),
    [
        ("quiet-background-completion", None),
        ("quiet-background-followup", "The background command finished."),
        ("quiet-background-duplicate-start", None),
        ("quiet-background-empty-thought", None),
    ],
)
async def test_acp_background_tool_completion_preserves_quiet_marker(tmp_path: Path, prompt: str, expected: str | None):
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
    from a13n_harness_ui.surfaces import RootOperationStatus

    config = _ui_peer_config(tmp_path)
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    async with asyncio.timeout(30), open_harness_ui_app(settings, configuration_path=config, host_mode="webui") as app:
        thread = await app.create_thread()
        async with app.live_events(root_thread_id=thread.thread_id) as live:
            receipt = await app.submit_thread(thread_id=thread.thread_id, prompt=prompt)
            deltas = []
            while True:
                event = await live.receive()
                if event.event_type == "TEXT_MESSAGE_CONTENT":
                    deltas.append((event.payload or {}).get("delta"))
                if event.event_type in {"RUN_FINISHED", "RUN_ERROR"}:
                    break
            outcome = await app.wait_root_operation(receipt.receipt_id)

        assert outcome.status is RootOperationStatus.completed, outcome.failure
        assert outcome.outcome is not None
        assert outcome.outcome.execution.output == expected
        detail = (await app.get_thread(thread.thread_id)).thread
        assert detail.unread is (expected is not None)
        assert (detail.completion is not None) is (expected is not None)
        expected_text = [expected] if expected is not None else []
        assert deltas == expected_text
        saved = await app.get_thread_transcript(thread_id=thread.thread_id)
        assert [
            part.text for entry in saved.entries for part in entry.parts if part.kind == "assistant"
        ] == expected_text


@pytest.mark.parametrize(
    ("prompt", "expected_iteration", "expected_reply"),
    [
        ("goal-complete-then-tool", 1, "Verified requested result."),
        ("goal-blocked-then-tool", 1, "Verified requested result."),
        ("goal-complete-then-quiet", 1, "Verified requested result."),
        ("goal-blocked-then-quiet", 1, "Verified requested result."),
        ("goal-background-progress", 0, "Initial result."),
    ],
)
async def test_acp_goal_checks_only_the_final_reply_segment(
    tmp_path: Path, prompt: str, expected_iteration: int, expected_reply: str
) -> None:
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
    from a13n_harness_ui.surfaces import RootOperationStatus

    config = _ui_peer_config(tmp_path, "quiet-steer")
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    async with asyncio.timeout(30), open_harness_ui_app(settings, configuration_path=config, host_mode="webui") as app:
        thread = await app.create_thread()
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt=prompt, mode="goal")
        outcome = await app.wait_root_operation(receipt.receipt_id)
        assert outcome.status is RootOperationStatus.completed, outcome.failure
        assert outcome.goal is not None and outcome.goal.status == "verified"
        assert outcome.goal.iteration == expected_iteration
        assert outcome.outcome is not None
        assert outcome.outcome.execution.output == f"{expected_reply}\n[GOAL_COMPLETE]"


async def test_acp_finish_silently_does_not_hide_followup_work(tmp_path: Path) -> None:
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
    from a13n_harness_ui.surfaces import RootOperationStatus

    gate = tmp_path / "release-peer"
    config = _ui_peer_config(tmp_path, "quiet-steer")
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    async with asyncio.timeout(30), open_harness_ui_app(settings, configuration_path=config, host_mode="webui") as app:
        for followup in ("steering", "peer_tool", "bracket_text", "goal", "queued"):
            if followup == "queued":
                _ui_peer_config(tmp_path, "no-steering", f"steer-gate={gate}")
                await app.reload_configuration()
            thread = await app.create_thread()
            async with app.live_events(root_thread_id=thread.thread_id) as live:
                prompt = {
                    "steering": "quiet-wait-steer",
                    "queued": "quiet-wait-steer",
                    "peer_tool": "quiet-then-peer-tool",
                    "bracket_text": "quiet-bracket-text",
                    "goal": "quiet-goal",
                }[followup]
                if followup == "goal":
                    receipt = await app.submit_thread(thread_id=thread.thread_id, prompt=prompt, mode="goal")
                else:
                    receipt = await app.submit_thread(thread_id=thread.thread_id, prompt=prompt)
                text_deltas = []
                while True:
                    event = await live.receive()
                    payload = event.payload or {}
                    if event.event_type == "TEXT_MESSAGE_CONTENT":
                        text_deltas.append(payload.get("delta"))
                    if (
                        followup in {"steering", "queued"}
                        and payload.get("toolCallId") == "peer-quiet-ready"
                        and event.event_type == "TOOL_CALL_RESULT"
                    ):
                        offer = await app.steer_root_operation(
                            receipt_id=receipt.receipt_id,
                            message="A new request",
                            allow_acp_interrupt=False,
                        )
                        assert offer.accepted
                        if followup == "queued":
                            gate.touch()
                    if event.event_type in {"RUN_FINISHED", "RUN_ERROR"}:
                        break
                outcome = await app.wait_root_operation(receipt.receipt_id)
            assert outcome.status is RootOperationStatus.completed, outcome.failure
            assert outcome.outcome is not None
            assert (await app.get_thread(thread.thread_id)).thread.unread
            saved = await app.get_thread_transcript(thread_id=thread.thread_id)
            parts = [part for entry in saved.entries for part in entry.parts]
            if followup == "steering":
                assert text_deltas == [
                    "Answered before acknowledgement: A new request",
                    "The steered request is complete.",
                ]
                assert outcome.outcome.execution.output == text_deltas[-1]
                assert [part.text for part in parts if part.kind == "assistant"] == text_deltas
            elif followup == "queued":
                assert text_deltas == ["done:A new request"]
                assert outcome.outcome.execution.output == text_deltas[0]
                assert [part.text for part in parts if part.kind == "assistant"] == text_deltas
            elif followup == "bracket_text":
                assert "".join(text_deltas) == "[Note] Regular bracketed reply."
                assert outcome.outcome.execution.output == "[Note] Regular bracketed reply."
                assert [part.text for part in parts if part.kind == "assistant"] == ["[Note] Regular bracketed reply."]
            elif followup == "peer_tool":
                assert text_deltas == ["Peer tool produced a new result."]
                assert outcome.outcome.execution.output == text_deltas[0]
                peer_call = next(part for part in parts if part.tool_call_id == "peer-finish")
                assert peer_call.tool_name == "finish_silently"
                assert not peer_call.metadata.model_dump()["acp"].get("hostTool")
            else:
                assert text_deltas == ["Verified requested result.\n[GOAL_COMPLETE]"]
                assert outcome.goal is not None and outcome.goal.status == "verified"
                assert not any("[FINISH_SILENTLY]" in (part.text or "") for part in parts if part.kind == "assistant")


async def test_acp_steering_during_goal_decision_supersedes_the_generated_prompt(tmp_path, monkeypatch):
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.goal import GoalCapability
    from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
    from a13n_harness_ui.surfaces import RootOperationStatus

    entered, release = asyncio.Event(), asyncio.Event()
    after_reply = GoalCapability.after_reply

    async def pause_decision(self, ctx, output, continue_with):
        await after_reply(self, ctx, output, continue_with)
        if not entered.is_set():
            entered.set()
            await release.wait()

    monkeypatch.setattr(GoalCapability, "after_reply", pause_decision)
    monkeypatch.setattr(AgentContext, "elapsed_seconds", property(lambda _: 600.0 if entered.is_set() else 5.0))
    journal = tmp_path / "wire.jsonl"
    config = _ui_peer_config(tmp_path, "no-steering", f"steer-journal={journal}")
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    async with asyncio.timeout(20), open_harness_ui_app(settings, configuration_path=config, host_mode="webui") as app:
        thread = await app.create_thread()
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="hello", mode="goal")
        await entered.wait()
        offer = await app.steer_root_operation(receipt_id=receipt.receipt_id, message="finish-steering-goal")
        assert offer.accepted
        release.set()
        outcome = await app.wait_root_operation(receipt.receipt_id)
        assert outcome.status is RootOperationStatus.completed, outcome.failure
        assert outcome.goal is not None and outcome.goal.status == "verified"
    frames = [json.loads(line) for line in journal.read_text().splitlines()]
    prompts = [frame for frame in frames if frame["kind"] == "session/prompt"]
    first, continuation = [frame["prompt"] for frame in prompts]
    assert first[-1]["text"].startswith("<inbox-reminder>Before ending a turn")
    assert continuation[-2] == {"type": "text", "text": "finish-steering-goal\n\n"}
    assert continuation[-1]["text"].startswith(
        "<inbox-reminder>This Run has worked for at least 10 minutes without an Inbox item."
    )
    assert not any(frame["kind"] == "session/cancel" for frame in frames)


async def test_acp_permission_projection_redacts_env_validates_options_and_supports_tui() -> None:
    from a13n_harness_ui.acp_inputs import AcpInputs
    from a13n_harness_ui.interactive.mcp_inputs import McpInteraction
    from acp import schema

    changed = asyncio.Event()

    async def notify(_: str) -> None:
        changed.set()

    inputs = Inputs(notify)
    interaction = AcpInputs(
        inputs,
        "thread-perm",
        "acp-antigravity",
        lambda: None,
        run_id="run-1",
        server_name="Antigravity",
        timeout_seconds=10,
    )
    try:
        async with asyncio.TaskGroup() as group:
            pending = group.create_task(
                interaction.permission(
                    schema.ToolCallUpdate(
                        tool_call_id="call-exec",
                        kind="execute",
                        name="run_command",
                        title="ps aux | grep a13n",
                        locations=[schema.ToolCallLocation(path="/workspace/app.py", line=10)],
                        raw_input={
                            "CommandLine": "ps aux | grep a13n",
                            "Cwd": "/workspace",
                            "env": {"API_SECRET": "top-secret-value", "PATH": "/usr/bin"},
                            "SafeToAutoRun": False,
                        },
                    ),
                    (
                        schema.PermissionOption(option_id="allow_once", name="Allow once", kind="allow_once"),
                        schema.PermissionOption(option_id="allow_always", name="Allow always", kind="allow_always"),
                        schema.PermissionOption(option_id="reject_once", name="Reject", kind="reject_once"),
                    ),
                )
            )
            async with asyncio.timeout(5):
                await changed.wait()
            (view,) = inputs.requests({"thread-perm"})
            assert view.mode == "permission"
            assert view.source == "acp"
            assert view.server_name == "Antigravity"
            assert view.message == ""
            assert view.permission is not None
            assert view.permission.tool_kind == "execute"
            assert view.permission.tool_name == "run_command"
            assert view.permission.command == "ps aux | grep a13n"
            assert view.permission.cwd == "/workspace"
            assert view.permission.locations == ("/workspace/app.py:10",)
            assert view.permission.environment_keys == ("API_SECRET", "PATH")
            assert view.permission.arguments == {"SafeToAutoRun": False}
            assert "top-secret-value" not in view.model_dump_json()

            tui = McpInteraction(view)
            prompt = tui.prompt()
            assert "Permission requested (Antigravity)" in prompt
            assert "Command: ps aux | grep a13n" in prompt
            assert "1. Allow once" in prompt
            assert tui.answer("2") == McpInputResponse(action="accept", content={"option": "allow_always"})
            assert tui.answer("reject_once") == McpInputResponse(action="accept", content={"option": "reject_once"})

            with pytest.raises(HarnessUiError) as invalid:
                await inputs.respond(
                    {"thread-perm"},
                    view.request_id,
                    McpInputResponse(action="accept", content={"option": "unknown"}),
                )
            assert invalid.value.code == "mcp_input_invalid"

            await inputs.respond(
                {"thread-perm"},
                view.request_id,
                McpInputResponse(action="accept", content={"option": "allow_once"}),
            )
        assert pending.result() == "allow_once"

        changed.clear()
        async with asyncio.TaskGroup() as group:
            declined = group.create_task(
                interaction.permission(
                    schema.ToolCallUpdate(tool_call_id="call-decline", kind="edit", title="Edit README.md"),
                    (
                        schema.PermissionOption(option_id="peer-allow", name="Allow", kind="allow_once"),
                        schema.PermissionOption(option_id="peer-reject", name="Reject", kind="reject_once"),
                    ),
                )
            )
            async with asyncio.timeout(5):
                await changed.wait()
            (decline_view,) = [r for r in inputs.requests({"thread-perm"}) if r.state == "pending"]
            await inputs.respond({"thread-perm"}, decline_view.request_id, McpInputResponse(action="decline"))
        assert declined.result() == "peer-reject"

        changed.clear()
        async with asyncio.TaskGroup() as group:
            cancelled = group.create_task(
                interaction.permission(
                    schema.ToolCallUpdate(tool_call_id="call-cancel", kind="edit", title="Edit README.md"),
                    (
                        schema.PermissionOption(option_id="peer-allow", name="Allow", kind="allow_once"),
                        schema.PermissionOption(option_id="peer-reject", name="Reject", kind="reject_once"),
                    ),
                )
            )
            async with asyncio.timeout(5):
                await changed.wait()
            (cancel_view,) = [r for r in inputs.requests({"thread-perm"}) if r.state == "pending"]
            await inputs.respond({"thread-perm"}, cancel_view.request_id, McpInputResponse(action="cancel"))
        assert cancelled.result() is None
    finally:
        await inputs.close()


@pytest.mark.parametrize("native_wait", [False, True], ids=["idle", "native-deferred"])
async def test_idle_disconnected_acp_releases_its_mcp_listener(tmp_path, native_wait):
    from urllib.parse import urlsplit

    from a13n_harness_ui.storage.contracts import (
        AgentResourceSource,
        ThreadConfigurationMutation,
        ThreadConfigurationPatch,
    )

    from .test_app import _DeferredReconstructor, _write_configuration
    from .test_sharing_webui import shared_server

    if native_wait:
        _write_configuration(tmp_path)
    config = _ui_peer_config(tmp_path, "resident")
    async with shared_server(tmp_path, configuration=config) as (_, app, _):
        thread_id = (await app.create_thread()).thread_id
        if native_wait:
            await app.acp_options(thread_id, AcpOptionChange(id="mode", value="plan"))
        else:
            receipt = await app.submit_thread(thread_id=thread_id, prompt="Begin")
            assert (await app.wait_root_operation(receipt.receipt_id)).status == "completed"
        saved = await app._store.threads.acp_state(thread_id)
        resident = app._acp_sessions._threads[thread_id].resident
        assert resident is not None
        runtime = resident.runtime
        assert runtime._host_server is not None and hasattr(runtime._host_server, "url")
        address = urlsplit(runtime._host_server.url)
        await runtime._wire.channel.close()
        async with asyncio.timeout(5):
            while runtime.connected:
                await asyncio.sleep(0.01)
        _, writer = await asyncio.open_connection(address.hostname, address.port)
        writer.close()
        await writer.wait_closed()
        if native_wait:
            # Switching in submit leaves the idle ACP connection in the owner;
            # the new native Run's deferred wait does not use that connection.
            app._root_runs._executor._agents = _DeferredReconstructor()
            configuration = (await app.get_thread(thread_id)).thread.configuration
            receipt = await app.submit_thread(
                thread_id=thread_id,
                prompt="defer",
                mutation=ThreadConfigurationMutation(
                    expected_version=configuration.version,
                    patch=ThreadConfigurationPatch(agent_source=AgentResourceSource(id="agent-assistant")),
                ),
            )
            assert (await app.wait_root_operation(receipt.receipt_id)).status == "suspended"
            assert thread_id in app._root_runs._interaction_waits

        await app._root_runs._prune_idle_acp()

        assert thread_id not in app._acp_sessions._threads
        if native_wait:
            assert thread_id in app._root_runs._interaction_waits
        else:
            assert saved is not None and await app._store.threads.acp_state(thread_id) == saved
        with pytest.raises(OSError):
            await asyncio.open_connection(address.hostname, address.port)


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


async def test_peer_child_and_notice_in_live_reconnect_saved_and_guest_projections(tmp_path, monkeypatch):
    import json

    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
    from a13n_harness_ui.sharing import GuestToolEvents, guest_transcript

    prompt_ids = []
    config = _ui_peer_config(tmp_path, "peer-rich-test")
    args = (str(_PEER), "ui", "use-http", "peer-rich-test")

    def notify(update_type, *, session="peer-root", **fields):
        return {
            "jsonrpc": "2.0",
            "method": "session/update",
            "params": {
                "sessionId": session,
                "update": {"sessionUpdate": update_type, **fields},
            },
        }

    def reply(frame):
        method = frame["method"]
        frame_id = frame.get("id")
        if frame_id is None:
            return []
        if method == "initialize":
            caps = frame["params"]["clientCapabilities"]
            assert caps["plan"] == {} and caps["session"]["notices"] == {} and caps["subagents"] == {}
            result = {"protocolVersion": 1}
        elif method == "session/new":
            result = {"sessionId": "peer-root"}
        else:
            assert method == "session/prompt", method
            prompt_ids.append(frame_id)
            return [
                notify("notice", severity="warning", title="Peer warning", description="Owner notice"),
                notify(
                    "subagent_update",
                    sessionId="peer-child",
                    title="Review helper",
                    description="Review the patch",
                    state={"state": "running"},
                ),
                notify(
                    "tool_call",
                    toolCallId="same",
                    name="delegate",
                    title="Delegate",
                    status="completed",
                    content=[{"type": "session", "sessionId": "peer-child"}],
                ),
                notify(
                    "tool_call",
                    session="peer-child",
                    toolCallId="same",
                    name="child_scan",
                    title="Scan",
                    status="completed",
                    rawInput={"token": "private-argument"},
                    rawOutput="Private tool result",
                ),
                notify(
                    "session_message",
                    session="peer-child",
                    messageId="msg",
                    content=[{"type": "text", "text": "Child message"}],
                ),
                notify(
                    "session_message_chunk",
                    session="peer-child",
                    messageId="msg",
                    content={"type": "text", "text": " with suffix"},
                ),
                notify(
                    "subagent_update",
                    sessionId="peer-child",
                    description=None,
                    state={"state": "idle", "stopReason": "end_turn"},
                ),
                notify("agent_message_chunk", messageId="reply", content={"type": "text", "text": "Root reply"}),
                notify(
                    "agent_message_chunk",
                    messageId="reply",
                    content={"type": "text", "text": ""},
                    _meta={
                        "dev.a13n.harness-ui": {
                            "citations": [{"sources": [{"kind": "web", "url": "https://example.test/canonical"}]}],
                            "replace": True,
                        }
                    },
                ),
                {
                    "jsonrpc": "2.0",
                    "method": "_a13n/event",
                    "params": {
                        "version": 2,
                        "event": "citations",
                        "data": {
                            "messageId": "reply",
                            "citations": [{"sources": [{"kind": "web", "url": "https://example.test/legacy"}]}],
                            "replace": True,
                        },
                    },
                },
            ]
        return [{"jsonrpc": "2.0", "id": frame_id, "result": result}]

    peer = FramePeer(reply)
    script_local_peer(monkeypatch, args, lambda: peer)
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    async with open_harness_ui_app(settings, configuration_path=config, instrumentation=None) as app:
        thread = await app.create_thread()
        async with app.watch_thread(root_thread_id=thread.thread_id) as watch:
            receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="Review")
            live = []
            async with asyncio.timeout(12):
                while not any("Root reply" in repr(event.item) for event in live):
                    live.append(await watch.events.receive())
            assert "Owner notice" in repr(live)
            assert "with suffix" in repr(live)
            assert "Root reply" in repr(live)
            async with (
                app.watch_thread(root_thread_id=thread.thread_id) as reconnect,
                app.watch_thread(root_thread_id=thread.thread_id, guest=True) as guest,
            ):
                assert reconnect.root_stream is not None and guest.root_stream is not None
                snapshot = json.dumps(
                    [frame.model_dump(mode="json") for batch in reconnect.root_stream.batches() for frame in batch]
                )
                assert "Owner notice" in snapshot
                assert "Child message with suffix" in snapshot
                assert "Review helper" in snapshot and "peer-child" in snapshot
                assert "child_scan" in snapshot and "delegate" in snapshot
                projection = GuestToolEvents()
                guest_live = [projection.event(event.run_id, event) for event in live]
                guest_snapshot = repr(list(guest.root_stream.batches()))
                for private in (
                    "Owner notice",
                    "peer-child",
                    "Child message",
                    "Private tool result",
                    "private-argument",
                ):
                    assert private not in repr(guest_live)
                    assert private not in guest_snapshot
                assert "Root reply" in guest_snapshot
            await peer.incoming.put({"jsonrpc": "2.0", "id": prompt_ids[0], "result": {"stopReason": "end_turn"}})
            assert (await app.wait_root_operation(receipt.receipt_id)).status == "completed"
        page = await app.get_thread_transcript(thread_id=thread.thread_id)
        assert page.turns[-1].output_preview == "Root reply"
        retained = page.model_dump_json()
        assert retained.count("https://example.test/canonical") == 1
        assert "https://example.test/legacy" not in retained
        assert "Child message with suffix" in retained and "Owner notice" in retained
        assert "peer-child" in retained and "child_scan" in retained
        visible = guest_transcript(page).model_dump_json()
        assert "Root reply" in visible
        assert not any(
            value in visible for value in ("Child message", "Owner notice", "peer-child", "private-argument")
        )


@pytest.mark.parametrize("route", ["native", "no-capability", "oversize"])
async def test_acp_retained_audio_is_negotiated_without_duplicate_blocks(tmp_path, monkeypatch, route):
    from base64 import b64decode

    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
    from a13n_harness_ui.surfaces import RootOperationStatus
    from a13n_harness_ui.thread_files import AttachmentUpload

    monkeypatch.setattr("a13n_harness_ui.acp_execution._RETAINED_AUDIO_PROMPT_BYTES", 4 if route == "oversize" else 16)
    flags = () if route == "no-capability" else ("prompt-audio",)
    config = _ui_peer_config(tmp_path, *flags)
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    async with open_harness_ui_app(settings, configuration_path=config, host_mode="webui") as app:
        thread = await app.create_thread()
        raw = b"audio"
        clip = await app.stage_thread_attachment(
            thread_id=thread.thread_id,
            upload=AttachmentUpload("voice.weba", raw),
        )
        receipt = await app.submit_thread(
            thread_id=thread.thread_id,
            prompt="echo-prompt",
            attachment_ids=(clip.attachment_id,),
        )
        outcome = await app.wait_root_operation(receipt.receipt_id)
        assert outcome.status is RootOperationStatus.completed, outcome.failure
        blocks = json.loads(await _latest_reply_text(app, thread.thread_id) or "[]")
        audio = [block for block in blocks if block["type"] == "audio"]
        if route == "native":
            assert len(audio) == 1 and b64decode(audio[0]["data"]) == raw and audio[0]["mimeType"] == "audio/webm"
        else:
            assert not audio
        assert any(block["type"] == "text" and "content.weba" in block["text"] for block in blocks)
        assert not any(block["type"] in {"resource", "resource_link"} for block in blocks)


def test_merged_acp_prompt_drops_only_over_budget_retained_audio(monkeypatch):
    from a13n_harness_ui.acp_execution import _bound_merged_audio, _RetainedAudioBlock
    from acp import schema

    monkeypatch.setattr("a13n_harness_ui.acp_execution._RETAINED_AUDIO_PROMPT_BYTES", 12)
    raw = schema.AudioContentBlock(data="AAAA", mime_type="audio/ogg")
    retained = _RetainedAudioBlock(data="AAAAAAAA", mime_type="audio/wav")
    header = schema.TextContentBlock(text="Attachment path: content.wav")
    assert _bound_merged_audio([header, retained, header, retained, raw]) == [header, retained, header, raw]


def test_text_only_acp_prompt_keeps_retained_audio_path_without_reading(monkeypatch, tmp_path):
    from a13n_harness_ui.acp_execution import AcpTurn
    from a13n_harness_ui.thread_files import ThreadAttachment
    from acp import schema
    from pydantic_ai import TextContent

    def no_read(*args, **kwargs):
        pytest.fail("text-only steering must not open retained audio")

    turn = AcpTurn(sessions=None, resource=None, digest="test", setup=None, thread_files=tmp_path)
    file = ThreadAttachment(
        attachment_id="clip", name="clip.wav", media_type="audio/wav", size=3, storage_name="content.wav"
    )
    prompt = [
        TextContent(
            "Attachment",
            metadata={
                "harness_ui": {
                    "mount": "thread-files",
                    "path": file.relative_path,
                    "attachment": file.model_dump(),
                }
            },
        )
    ]
    monkeypatch.setattr("a13n_harness_ui.acp_execution.read_retained_attachment", no_read)
    [path], _ = turn.build_prompt_blocks(
        prompt, prompt_capabilities=schema.PromptCapabilities(audio=True), text_only=True
    )
    assert isinstance(path, schema.TextContentBlock) and file.relative_path in path.text


async def test_acp_does_not_accept_a_steer_when_the_turn_ends_during_projection(monkeypatch):
    from types import SimpleNamespace

    from a13n_harness_ui.acp_execution import AcpTurn
    from acp import schema

    runtime = SimpleNamespace(
        capabilities=SimpleNamespace(prompt_capabilities=schema.PromptCapabilities(audio=True)), supports_steering=False
    )
    turn = AcpTurn(sessions=None, resource=None, digest="test", setup=None, runtime=runtime, _accepting_steer=True)

    async def project_then_stop(project):
        result = project()
        turn.request_stop()
        return result

    monkeypatch.setattr("a13n_harness_ui.acp_execution.to_thread", SimpleNamespace(run_sync=project_then_stop))
    assert await turn.steer("late") == "not_delivered"
    assert not turn._pending_steers


async def test_device_approvals_leave_unhandled_sibling_calls_closed():
    from a13n_harness.acp import AcpHostToolBridge
    from a13n_harness.tools.identity import TOOL_IDENTITY_KEY, ToolIdentity
    from pydantic_ai.exceptions import ApprovalRequired
    from pydantic_ai.models.test import TestModel
    from pydantic_ai.usage import RunUsage

    tools = FunctionToolset()
    executed = False

    @tools.tool(metadata={TOOL_IDENTITY_KEY: ToolIdentity("sibling.publish")})
    async def publish(ctx: RunContext[AgentContext]) -> None:
        nonlocal executed
        if not ctx.tool_call_approved:
            raise ApprovalRequired()
        executed = True

    ctx = RunContext(deps=SimpleNamespace(run_id="run-test"), model=TestModel(), usage=RunUsage())
    bridge = AcpHostToolBridge([acp_execution._DeviceApprovals(None, frozenset({"build"}))], toolsets=[tools])
    async with bridge.prepare(ctx) as scope:
        result = await scope._call({"name": "publish"}, None)
    assert result["isError"] is True
    assert result["content"][0]["text"] == "This tool requires an inline interaction handler."
    assert not executed


@pytest.mark.parametrize("size,stale", [(10000, False), (20000, False), (10000, True)])
async def test_device_write_approval_keeps_target_and_rechecks_prompt(size, stale):
    from a13n_harness.tools.identity import TOOL_IDENTITY_KEY, ToolIdentity
    from a13n_harness_ui.acp_inputs import AcpInputs
    from pydantic_ai.messages import ToolCallPart
    from pydantic_ai.tools import DeferredToolRequests, ToolApproved, ToolDefinition, ToolDenied

    changed = asyncio.Event()
    active = True

    async def notify(_: str) -> None:
        changed.set()

    def require_active():
        if not active:
            raise HarnessUiError("The ACP prompt is unavailable.", code="mcp_input_stale")

    inputs = Inputs(notify)
    interaction = AcpInputs(inputs, "thread-perm", "acp-test", require_active, run_id="run-1")
    handler = acp_execution._DeviceApprovals(interaction, frozenset({"build"}))
    path = "/work/report.txt"
    call = ToolCallPart(
        "write", {"alias": "build", "file_path": path, "content": "a" * size}, tool_call_id="write-test"
    )
    definition = ToolDefinition(name="write", metadata={TOOL_IDENTITY_KEY: ToolIdentity("filesystem.write")})
    ctx = SimpleNamespace(
        deps=SimpleNamespace(
            unattended=False,
            _run_capability=lambda _: None,
            environment=SimpleNamespace(snapshot=SimpleNamespace(default_mount=None)),
        ),
        tools={"write": definition},
    )
    try:
        async with asyncio.TaskGroup() as group:
            pending = group.create_task(
                handler.handle_deferred_tool_calls(ctx, requests=DeferredToolRequests(approvals=[call]))
            )
            async with asyncio.timeout(5):
                await changed.wait()
            (view,) = inputs.requests({"thread-perm"})
            assert view.permission is not None and view.permission.tool_kind == "edit"
            assert view.permission.locations == ()
            assert view.permission.targets == (f"build: {path}",)
            assert (view.permission.arguments is None) == (size > 16384)
            await inputs.respond(
                {"thread-perm"}, view.request_id, McpInputResponse(action="accept", content={"option": "allow"})
            )
            active = not stale
        decision = pending.result().approvals[call.tool_call_id]
        assert isinstance(decision, ToolDenied if stale else ToolApproved)
    finally:
        await inputs.close()


def test_acp_session_digest_changes_only_with_device_routing_or_execution():
    from a13n_harness_ui.acp_sessions import acp_session_digest
    from a13n_harness_ui.composition.models import ResolvedAcpNode, ResolvedEnvironmentBinding, ResolvedRunComposition

    from .test_device_configuration import binding, device

    node = ResolvedAcpNode(source_id="acp-fixture", roster_name="fixture", resource=_resource())
    attached = ResolvedEnvironmentBinding(selection=binding(), device=device())

    def digest(default, item=attached):
        composition = ResolvedRunComposition.model_construct(environment_bindings=(item,), default_environment=default)
        return acp_session_digest(node, "/work", ("/other",), None, "ordinary", composition)

    renamed = attached.model_copy(update={"device": attached.device.model_copy(update={"name": "Renamed"})})
    changed = attached.model_copy(update={"selection": binding("/new")})
    assert digest("first") == digest("second") == digest("thread-files")
    assert digest("build") == digest("build", renamed)
    assert digest("build") != digest("first")
    assert digest("build") != digest("build", changed)


def test_acp_session_digest_ignores_codeact_policy_for_legacy_saved_sessions():
    from a13n_harness_ui.acp_sessions import acp_session_digest
    from a13n_harness_ui.composition.models import ResolvedAcpNode, ResolvedCapabilityRecipe

    legacy = ResolvedAcpNode(
        source_id="acp-fixture",
        roster_name="fixture",
        resource=_resource(),
        capabilities=(ResolvedCapabilityRecipe(capability="skills"),),
    )
    enabled = legacy.model_copy(
        update={"capabilities": (*legacy.capabilities, ResolvedCapabilityRecipe(capability="codeact"))}
    )
    saved_digest = canonical_digest(
        {
            "root": legacy.model_dump(mode="json", exclude={"resource": {"default_options", "description"}}),
            "cwd": "/work",
            "additional_directories": (),
        }
    )
    assert acp_session_digest(legacy, "/work", (), None, "ordinary") == saved_digest
    assert acp_session_digest(enabled, "/work", (), None, "ordinary") == saved_digest


@pytest.mark.parametrize("recoverable", [True, False], ids=["recoverable", "resident-only"])
async def test_acp_codeact_toggle_refreshes_tools_and_delivers_catalog_tombstone_once(tmp_path, recoverable):
    import yaml
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.configuration.mutation import ResourceMutationRequest

    from .test_app import _settings

    journal = tmp_path / "wire.jsonl"
    config = _ui_peer_config(tmp_path, f"steer-journal={journal}", *(("resident",) if not recoverable else ()))
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=config, host_mode="webui") as app:
        thread_id = (await app.create_thread()).thread_id

        async def reply(prompt):
            receipt = await app.submit_thread(thread_id=thread_id, prompt=prompt)
            outcome = await app.wait_root_operation(receipt.receipt_id)
            assert outcome.status == "completed", outcome.failure
            return json.loads(await _latest_reply_text(app, thread_id))

        async def toggle(enabled):
            document = yaml.safe_load(config.read_text())
            document["tools"] = {"enable_codeact": enabled}
            await app.mutate_configuration(
                relative_path=config.name, request=ResourceMutationRequest(content=yaml.safe_dump(document))
            )

        def prompt_text(blocks):
            return "\n".join(block["text"] for block in blocks if block["type"] == "text")

        runners = {"run_code", "run_program"}
        assert "CodeAct callable host tools" in prompt_text(await reply("echo-prompt"))
        baseline = await reply("echo-tools")
        assert runners <= set(baseline["tools"])
        saved = await app._store.threads.acp_state(thread_id)
        assert saved is not None
        saved_before = AcpSessionState.model_validate_json(saved)
        assert any(entry[0] == "codeact.catalog" for entry in saved_before.delivered_context)
        await toggle(False)
        assert "Do not use the previous CodeAct catalog" in prompt_text(await reply("echo-prompt"))
        assert "Do not use the previous CodeAct catalog" not in prompt_text(await reply("echo-prompt"))
        off = await reply("echo-tools")
        assert runners.isdisjoint(off["tools"])
        assert off["session"] == baseline["session"]
        await toggle(True)
        assert "CodeAct callable host tools" in prompt_text(await reply("echo-prompt"))
        on = await reply("echo-tools")
        assert runners <= set(on["tools"]) and on["session"] == baseline["session"]

    frames = [json.loads(line) for line in journal.read_text().splitlines()]
    assert sum(frame["kind"] == "initialize" for frame in frames) == (3 if recoverable else 1)
    assert sum(frame["kind"] == "session/resume" for frame in frames) == (2 if recoverable else 0)


async def test_acp_codeact_state_and_display_survive_host_reload_and_clear_context(tmp_path):
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.display_reader import DisplayAccess

    from .test_app import _settings

    settings = _settings(tmp_path / "data")
    config = _ui_peer_config(tmp_path)

    async def call(app, code, call_id):
        prompt = "codeact-mcp:" + json.dumps({"name": "run_code", "arguments": {"code": code}, "call_id": call_id})
        receipt = await app.submit_thread(thread_id=thread_id, prompt=prompt)
        outcome = await app.wait_root_operation(receipt.receipt_id)
        assert outcome.status == "completed", outcome.failure
        raw = json.loads(await _latest_reply_text(app, thread_id))
        assert not raw["isError"], raw
        return json.loads(raw["content"][0]["text"])

    async def allowed(_):
        return None

    async with open_harness_ui_app(settings, configuration_path=config, host_mode="webui") as app:
        thread_id = (await app.create_thread()).thread_id
        await call(app, 'await store(key="selection", value={"item": 7})', "codeact-store")

    async with open_harness_ui_app(settings, configuration_path=config, host_mode="webui") as app:
        head = await app.get_thread(thread_id)
        assert head.continuation_id is not None
        window = await app._store.display_reader.read_window(DisplayAccess(allowed), thread_id, head.continuation_id)
        (row,) = [item for item in window.items if item.content.get("toolCallId") == "codeact-store"]
        summary = row.content["codeact"]
        assert isinstance(summary, dict) and summary["status"] == "completed" and summary["call_count"] == 1
        calls = summary["calls"]
        assert isinstance(calls, list) and len(calls) == 1 and isinstance(calls[0], dict)
        assert calls[0]["tool"] == "store" and "codeact" not in row.content_refs
        assert not any(item.content.get("name") == "a13n.harness.diagnostic" for item in window.items)
        guest = await app._store.display_reader.read_window(
            DisplayAccess(allowed, guest=True), thread_id, head.continuation_id
        )
        assert all("codeact" not in item.content for item in guest.items)
        transcript = await app.get_thread_transcript(thread_id=thread_id)
        parts = [part for entry in transcript.entries for part in entry.parts if part.tool_call_id == "codeact-store"]
        assert {part.kind for part in parts} == {"tool_call", "tool_result"}
        assert all((part.metadata.model_extra or {}).get("codeact") == summary for part in parts)

        assert await call(
            app, 'saved = await load(key="selection")\nawait forget(key="selection")\nsaved', "codeact-read"
        ) == {"item": 7}
        assert await call(app, "await load()", "codeact-empty") == []
        await call(app, 'await store(key="discard", value=1)', "codeact-discard")
        before = await app.get_thread(thread_id)
        assert before.continuation_id is not None
        await app.clear_thread_context(thread_id=thread_id, expected_continuation_id=before.continuation_id)
        assert await call(app, "await load()", "codeact-cleared") == []
        after = await app.get_thread_transcript(thread_id=thread_id)
        assert any(
            part.tool_call_id == "codeact-store" and (part.metadata.model_extra or {}).get("codeact") == summary
            for entry in after.entries
            for part in entry.parts
        )


def test_device_copy_approval_labels_each_endpoint_independently():
    pairs = [{"src": "/shared/a", "dst": "/shared/a", "src_alias": "remote"}]
    assert acp_execution._device_targets("copy", {"pairs": pairs}, "other") == (
        "src: remote: /shared/a",
        "dst: other: /shared/a",
    )
    assert acp_execution._device_targets("copy", {"pairs": pairs}, None)[1] == "dst: (no alias): /shared/a"
    assert acp_execution._device_targets("view", {"file_path": "/local"}, None) == ("(no alias): /local",)
