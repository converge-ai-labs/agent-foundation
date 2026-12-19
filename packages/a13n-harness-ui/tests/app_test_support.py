"""Fresh App configuration and in-process HTTP protocol fixtures."""

import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from a13n_harness_ui.app import HarnessUiApp, open_harness_ui_app
from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
from a13n_harness_ui.storage import Thread, ThreadConfiguration
from a13n_harness_ui.webui import create_webui


def age_scratch_tree(path: Path) -> None:
    """Make a scratch tree idle without following links outside it."""
    for item in (*path.rglob("*"), path):
        if os.utime in os.supports_follow_symlinks:
            os.utime(item, (1, 1), follow_symlinks=False)
        elif not (item.is_symlink() or item.is_junction()):
            os.utime(item, (1, 1))


def _settings(root: Path, *, shutdown_timeout_seconds: float = 1.0) -> HarnessUiSettings:
    return HarnessUiSettings(
        storage=StorageSettings(data_root=root),
        shutdown_timeout_seconds=shutdown_timeout_seconds,
    )


def _write_configuration(
    tmp_path: Path,
    *,
    instructions: str = "Help the user.",
    allow_agent_creation: bool = False,
    workspace_name: str = "workspace",
) -> Path:
    workspace = tmp_path / workspace_name
    workspace.mkdir(exist_ok=True)
    root = tmp_path / "a13n-harness-ui.yaml"
    root.write_text('schema_version: "1"\ndefaults:\n  project: project-main\n  agent: agent-assistant\n')
    if allow_agent_creation:
        with root.open("a") as config:
            config.write("agent_creation: {allowed_models: [model-primary], default_model: model-primary}\n")
    resources = {
        "models/primary.yaml": """
schema_version: "1"
kind: model
id: model-primary
name: Primary
route: openai:gpt-5
authentication: {kind: api_key, env: OPENAI_API_KEY}
""",
        "agents/assistant.yaml": f"""
schema_version: "1"
kind: agent
id: agent-assistant
name: Assistant
model: model-primary
instructions: {instructions}
""",
        "projects/main.yaml": f"""
schema_version: "1"
kind: project
id: project-main
name: Main
roots:
  - path: {workspace.as_posix()}
""",
    }
    for relative, content in resources.items():
        target = tmp_path / relative
        target.parent.mkdir(exist_ok=True)
        target.write_text(content.lstrip())
    return root


@asynccontextmanager
async def asgi_app(
    tmp_path: Path, *, configuration_path: Path, sharing: bool = False
) -> AsyncIterator[tuple[httpx.AsyncClient, HarnessUiApp]]:
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    async with open_harness_ui_app(
        settings, configuration_path=configuration_path, host_mode="webui", share_computer=sharing, instrumentation=None
    ) as app:

        @asynccontextmanager
        async def factory() -> AsyncIterator[HarnessUiApp]:
            yield app

        server = create_webui(factory, api_key="test-only-key")
        async with (
            server.router.lifespan_context(server),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=server),
                base_url="http://127.0.0.1",
                headers={"Authorization": "Bearer test-only-key"},
            ) as client,
        ):
            yield client, app


async def child_configuration(app: HarnessUiApp, parent: Thread) -> ThreadConfiguration:
    """Snapshot a parent's effective directories for a synthetic child."""
    selected = await app._threads.effective_configuration(parent)
    return ThreadConfiguration.model_validate(selected.model_dump() | {"working_directory_mode": "custom"})
