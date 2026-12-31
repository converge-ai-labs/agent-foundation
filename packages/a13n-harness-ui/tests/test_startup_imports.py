"""Default startup leaves execution-only dependencies unloaded in a fresh interpreter."""

import asyncio
import os
import subprocess
import sys
from pathlib import Path

import pytest


def _startup_environment(tmp_path: Path) -> dict[str, str]:
    env = dict.fromkeys(("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME"), str(tmp_path))
    env["A13N_OFFICIAL_MODELS_AUTO_UPDATE"] = "0"
    return env


def _run_isolated(tmp_path: Path, script: str, *, blocked: tuple[str, ...]) -> None:
    env = {key: value for key, value in os.environ.items() if not key.startswith("OTEL_")}
    env.update(_startup_environment(tmp_path))
    result = subprocess.run(
        [sys.executable, "-I", "-c", script, *blocked],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr or result.stdout


_EXECUTION_ONLY = (
    "acp",
    "a13n_harness._capability_contract",
    "a13n_harness.environment.accessibility",
    "a13n_harness.environment.accessibility_mutations",
    "a13n_harness_ui.composition.reconstruction",
    "pydantic_ai_harness.guardrails",
)


_MCP_RUNTIME = ("mcp", "mcp_types", "fastmcp", "key_value", "beartype", "a13n_harness.mcp")


@pytest.mark.parametrize("legacy_device_client", [False, True], ids=["current-sdk", "legacy-sdk"])
def test_idle_webui_defers_execution_imports(tmp_path: Path, legacy_device_client: bool) -> None:
    _run_isolated(
        tmp_path,
        """
import asyncio
import sys
from contextlib import asynccontextmanager
from pathlib import Path

import httpx

if "--legacy-device-client" in sys.argv:
    import a13n_envd_client
    from a13n_envd_client import EIPDeviceConnection
    from a13n_envd_client.eip.v1 import models

    # The current SDK eagerly re-exports its own transport. Hide those exports
    # after its bootstrap to reproduce the older SDK surface before importing UI.
    sys.modules.pop("a13n_envd_client.browser")
    for name in ("browser", "CDP_SUBPROTOCOL", "CDP_TUNNEL_TOKEN_HEADER", "CdpTunnelTransport"):
        delattr(a13n_envd_client, name)

    for name in ("BrowserChannel", "BrowserMode", "BrowserPhase", "BrowserPolicy", "BrowserReason", "BrowserState", "BrowserStopAction"):
        delattr(models, name)
    for name in ("browser_describe", "browser_prepare", "browser_open_cdp", "browser_stop"):
        delattr(EIPDeviceConnection, name)

    class NoBrowserTransport:
        def find_spec(self, fullname, path=None, target=None):
            if fullname == "a13n_envd_client.browser":
                raise ModuleNotFoundError(fullname, name=fullname)

    sys.meta_path.insert(0, NoBrowserTransport())

from a13n_harness_ui.app import open_harness_ui_app
from a13n_harness_ui.device_browser import DeviceBrowsers
from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
from a13n_harness_ui.webui import create_webui

root = Path.cwd()

@asynccontextmanager
async def factory():
    settings = HarnessUiSettings(storage=StorageSettings(data_root=root / "state"), pricing_auto_update=False)
    async with open_harness_ui_app(
        settings, configuration_path=root / "config.yaml", host_mode="webui", share_computer=False,
    ) as app:
        yield app

async def run():
    web = create_webui(factory, api_key=None, no_update_check=True)
    async with web.router.lifespan_context(web):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=web), base_url="http://127.0.0.1") as client:
            response = await client.get("/api/schedules")
            response.raise_for_status()
            assert response.json()["items"] == []
            response = await client.get("/api/setup")
            response.raise_for_status()
        assert {"mcp", "fastmcp"} <= sys.modules.keys()
        auth = web.openapi()["paths"]["/api/acp-agents/preset-auth"]["post"]
        assert auth["requestBody"]["content"]["application/json"]["schema"]["title"] == "AcpPresetAuthRequest"
        assert "AcpAuthStatus" in web.openapi()["components"]["schemas"]
        assert "DeviceBrowserStatus" in web.openapi()["components"]["schemas"]
        assert not DeviceBrowsers().snapshot("device-offline").browser_supported
        blocked = sys.argv[1:]
        loaded = {name for name in sys.modules if name in blocked or name.startswith(tuple(k + "." for k in blocked))}
        assert not loaded, sorted(loaded)

    # Discovery stays lightweight without removing the capability from the catalog.
    from a13n_harness_ui.extensions import HarnessUiExtensionCatalog

    catalog = HarnessUiExtensionCatalog()
    assert any(item.key == "DetectLoops" and item.source == "harness" for item in catalog.references)
    (selected,) = catalog.capabilities((("DetectLoops", {}),))
    assert selected.capability.get_serialization_name() == "DetectLoops"
    assert "pydantic_ai_harness.guardrails" in sys.modules

asyncio.run(run())
""",
        blocked=(
            *_EXECUTION_ONLY,
            *(("--legacy-device-client", "a13n_envd_client.browser") if legacy_device_client else ()),
            "requests",
            "charset_normalizer",
            "opentelemetry.exporter.otlp.proto.http",
            "croniter",
        ),
    )


@pytest.mark.parametrize("resume", (False, True), ids=("new", "resume"))
def test_idle_terminal_defers_execution_imports(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, resume: bool) -> None:
    (tmp_path / "config.yaml").write_text(
        'schema_version: "1"\ndefaults: {agent: agent-assistant}\n'
        "browser: {mode: disabled}\nprocess: {pricing_auto_update: false, update_check: false}\n"
    )
    (tmp_path / "models").mkdir()
    (tmp_path / "agents").mkdir()
    (tmp_path / "models" / "primary.yaml").write_text(
        'schema_version: "1"\nkind: model\nid: model-primary\nname: Primary\n'
        "route: openai:gpt-5\nauthentication: {kind: api_key, env: STARTUP_TEST_API_KEY}\n"
    )
    (tmp_path / "agents" / "assistant.yaml").write_text(
        'schema_version: "1"\nkind: agent\nid: agent-assistant\nname: Assistant\nmodel: model-primary\n'
    )
    if resume:
        from a13n_harness_ui.app import open_harness_ui_app
        from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings

        async def seed_thread() -> str:
            settings = HarnessUiSettings(
                storage=StorageSettings(data_root=tmp_path / "state"), pricing_auto_update=False
            )
            async with open_harness_ui_app(
                settings, configuration_path=tmp_path / "config.yaml", share_computer=False, instrumentation=None
            ) as app:
                return (await app.create_thread()).thread_id

        with monkeypatch.context() as seed:
            for name, value in _startup_environment(tmp_path).items():
                seed.setenv(name, value)
            seed.setenv("STARTUP_TEST_API_KEY", "synthetic-local-unused")
            seed.chdir(tmp_path)
            thread_id = asyncio.run(seed_thread())
        (tmp_path / "resume-id").write_text(thread_id)
    _run_isolated(
        tmp_path,
        """
import asyncio
import os
import sys
from pathlib import Path

from prompt_toolkit.application import create_app_session
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput

from a13n_harness_ui.cli import CliRequest
from a13n_harness_ui.interactive.startup import run_terminal

os.environ["STARTUP_TEST_API_KEY"] = "synthetic-local-unused"
root = Path.cwd()
seen = ""
probe = "startupinputprobe"
sent = echoed = False

class Output(DummyOutput):
    def write(self, data):
        global seen
        seen += data

    def flush(self):
        global sent, echoed
        if not sent and "/help for commands" in seen and "Ready" in seen:
            sent = True
            pipe.send_text(probe)
        if not echoed and probe in seen:
            echoed = True
            pipe.send_bytes(b"\\x03\\x03")  # Clear the draft and exit without executing a Run.

with create_pipe_input() as pipe, create_app_session(input=pipe, output=Output()):
    resume_id = root / "resume-id"
    request = CliRequest(
        config_path=root / "config.yaml", data_root=root / "state", no_update_check=True,
        thread_id=resume_id.read_text() if resume_id.exists() else None,
    )
    try:
        asyncio.run(asyncio.wait_for(run_terminal(request, directory=root), timeout=40))
    except TimeoutError as exc:
        raise AssertionError(seen) from exc
assert echoed, seen
blocked = sys.argv[1:]
loaded = {name for name in sys.modules if name in blocked or name.startswith(tuple(k + "." for k in blocked))}
assert not loaded, sorted(loaded)
""",
        blocked=(*_EXECUTION_ONLY, *_MCP_RUNTIME),
    )
