"""Filesystem profiles use the same Host grant selection as restricted profiles."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from a13n_envd_client.eip.v1 import FilesystemSandbox, GrantAccess
from a13n_harness.providers.environment.local_envd.configuration import LocalEnvdLaunchConfiguration, local_envd_path
from a13n_harness_ui import sandbox
from a13n_harness_ui.composition import ResolvedEnvironmentProfile
from a13n_harness_ui.envd_runtime import EnvdRuntimeManager
from a13n_harness_ui.errors import EnvironmentLifecycleError
from a13n_harness_ui.extensions.environment_adapters import LocalEnvdProfileConfiguration
from a13n_harness_ui.settings import EnvdRuntimeSettings
from pydantic import JsonValue

pytestmark = pytest.mark.anyio


async def test_filesystem_profile_projects_thread_grants_and_reports_launch_status(tmp_path, monkeypatch):
    monkeypatch.setattr(sandbox, "sys", SimpleNamespace(platform="linux"))
    project, state = tmp_path / "project", tmp_path / "state"
    project.mkdir()
    thread = state / "threads" / "example"
    thread.mkdir(parents=True)
    policy: dict[str, JsonValue] = {
        "mode": "filesystem",
        "grants": [
            {"path": local_envd_path(project), "access": "read_only"},
            {"path": local_envd_path(thread / "attachments"), "access": "read_only"},
            {"path": local_envd_path(thread / "tmp"), "access": "read_write"},
        ],
    }
    profile = ResolvedEnvironmentProfile(
        profile_id="filesystem-test",
        behavior_digest="0" * 64,
        provider_key="local_envd",
        adapter_key="local_envd_project",
        adapter_configuration={"project_access": "read_only"},
        provider_configuration={
            "launch": {"sandbox": policy},
            "session": {"session": {"sandbox": {"mode": "filesystem", "grants": []}}},
        },
    )
    manager = EnvdRuntimeManager(
        settings=EnvdRuntimeSettings(), runtime_parent=tmp_path / "runtimes", protected_roots=(state,)
    )
    monkeypatch.setattr(manager, "resolve_executable", AsyncMock(return_value=tmp_path / "envd"))
    try:
        projected = await manager.session_profile(profile, (project,), thread_files_root=thread)
        session = LocalEnvdProfileConfiguration.model_validate(projected.provider_configuration).session.session
        assert isinstance(session.sandbox, FilesystemSandbox)
        assert {grant.path: grant.access for grant in session.sandbox.grants} == {
            local_envd_path(project): GrantAccess.READ_ONLY,
            local_envd_path(thread / "attachments"): GrantAccess.READ_ONLY,
            local_envd_path(thread / "tmp"): GrantAccess.READ_WRITE,
        }
        assert session.working_directory == local_envd_path(thread / "tmp")
        assert (thread / "tmp").is_dir() and (thread / "attachments").is_dir()
        with pytest.raises(EnvironmentLifecycleError, match="overlaps"):
            await manager.session_profile(profile, (state,), thread_files_root=thread)
        await manager.runtime(profile=profile)
        status = await manager.status()
        assert len(status.instances) == 1
        assert status.instances[0].sandbox
        assert set(status.instances[0].roots) == {
            local_envd_path(project),
            local_envd_path(thread / "attachments"),
            local_envd_path(thread / "tmp"),
        }
        assert not status.instances[0].running
    finally:
        await manager.close()


def test_filesystem_runtime_checks_explicit_grants_and_projects_private_thread_paths(tmp_path, monkeypatch):
    monkeypatch.setattr(sandbox, "sys", SimpleNamespace(platform="linux"))
    state = tmp_path / "state"
    thread = state / "threads" / "example"
    thread.mkdir(parents=True)
    launch = LocalEnvdLaunchConfiguration(full_control=True, sandbox=FilesystemSandbox(mode="filesystem", grants=()))
    runtime = sandbox.create_sandbox_runtime(
        tmp_path / "envd", roots=(thread,), launch=launch, protected_roots=(state,), thread_files_root=thread
    )
    assert isinstance(runtime.configuration.sandbox, FilesystemSandbox)
    assert {grant.path: grant.access for grant in runtime.configuration.sandbox.grants} == {
        local_envd_path(thread / "attachments"): GrantAccess.READ_ONLY,
        local_envd_path(thread / "tmp"): GrantAccess.READ_WRITE,
    }
    forbidden = FilesystemSandbox.model_validate(
        {"mode": "filesystem", "grants": [{"path": local_envd_path(state), "access": "read_only"}]}
    )
    with pytest.raises(EnvironmentLifecycleError, match="overlaps"):
        sandbox.project_sandbox(forbidden, roots=(thread,), protected_roots=(state,), thread_files_root=thread)


@pytest.mark.parametrize("platform", ["darwin", "win32"])
def test_filesystem_runtime_rejects_non_linux_before_resolving_paths(tmp_path, monkeypatch, platform):
    monkeypatch.setattr(sandbox, "sys", SimpleNamespace(platform=platform))
    launch = LocalEnvdLaunchConfiguration(sandbox=FilesystemSandbox(mode="filesystem", grants=()))
    with pytest.raises(EnvironmentLifecycleError, match="requires Linux"):
        sandbox.create_sandbox_runtime(tmp_path / "envd", roots=(tmp_path / "missing",), launch=launch)
