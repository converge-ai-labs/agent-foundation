from unittest.mock import AsyncMock

import pytest
import yaml
from a13n_harness.providers.environment.local_envd.configuration import local_envd_path
from a13n_harness_ui import setup
from a13n_harness_ui.app import open_harness_ui_app
from a13n_harness_ui.composition import ResolvedEnvironmentProfile
from a13n_harness_ui.errors import RuntimeResolutionError
from a13n_harness_ui.extensions.environment_adapters import LocalEnvdProfileConfiguration
from a13n_harness_ui.managed_runtime import ManagedEnvdRuntime
from a13n_harness_ui.settings import EnvdRuntimeSettings, HarnessUiSettings, StorageSettings

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("migrated_databases")]


async def test_runtime_inspection_never_downloads_or_executes(tmp_path, monkeypatch):
    from a13n_harness_ui import managed_runtime

    def forbidden(*args, **kwargs):
        pytest.fail("Status must be inert")

    monkeypatch.setattr(managed_runtime, "_matches_version", forbidden)
    monkeypatch.setattr(managed_runtime, "_download_archive", forbidden)
    runtime = ManagedEnvdRuntime(
        cache_root=tmp_path / "cache",
        staging_root=tmp_path / "staging",
        settings=EnvdRuntimeSettings(),
        version="1.2.3",
    )
    status = await runtime.status()
    assert status.required_version == "1.2.3" and not status.installed
    assert status.verified_version is None and status.phase == "idle"
    assert not (tmp_path / "cache").exists()


async def test_envd_preflight_does_not_request_desktop_unless_selected(tmp_path, monkeypatch):
    resolve = AsyncMock(return_value=tmp_path / "envd")
    probe = AsyncMock(return_value=None)
    monkeypatch.setattr(setup, "validate_local_envd_runtime", probe)
    assert (await setup.preflight_environment("environment-envd", tmp_path, resolve_executable=resolve)).ready
    probe.assert_awaited_once_with(tmp_path / "envd", tmp_path, computer_use=False)


async def test_configure_failure_preserves_default_and_unrelated_fields(tmp_path, monkeypatch):
    path = tmp_path / "config.yaml"
    original = (
        'schema_version: "1"\ndefaults: {environment_profile: environment-native}\ntools: {enable_codeact: false}\n'
    )
    path.write_text(original)
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"))
    async with open_harness_ui_app(settings, configuration_path=path) as app:
        app._resolve_sandbox_executable = AsyncMock(side_effect=RuntimeResolutionError("Offline", code="offline"))
        result = await app.configure_local_environment("environment-envd")
        assert not result.ready and path.read_text() == original
        result = await app.configure_local_environment("environment-native")
        assert result.ready
        assert yaml.safe_load(path.read_text())["tools"] == {"enable_codeact": False}
        app._resolve_sandbox_executable.assert_awaited_once()


def _profile(profile_id):
    from a13n_harness_ui.environment_profiles import built_in_environment_profile

    item = built_in_environment_profile(profile_id)
    assert item is not None
    return ResolvedEnvironmentProfile(
        profile_id=profile_id,
        behavior_digest="0" * 64,
        provider_key=item.provider_key,
        adapter_key=item.adapter_key,
        provider_configuration=item.provider_configuration,
    )


async def test_manager_shares_launcher_without_merging_session_grants(tmp_path, monkeypatch):
    from a13n_harness_ui.envd_runtime import EnvdRuntimeManager

    manager = EnvdRuntimeManager(settings=EnvdRuntimeSettings(), runtime_parent=tmp_path / "runtimes")
    monkeypatch.setattr(manager, "resolve_executable", AsyncMock(return_value=tmp_path / "a13n-envd"))
    roots = (tmp_path / "first", tmp_path / "second")
    for root in roots:
        root.mkdir()
    try:
        first = await manager.runtime(profile=_profile("environment-envd"))
        second = await manager.runtime(profile=_profile("environment-sandbox"))
        assert first is second
        assert first.running_device() is None
        for root in roots:
            thread_files = root / "thread-files"
            (thread_files / "tmp").mkdir(parents=True)
            profile = await manager.session_profile(
                _profile("environment-sandbox"), (root,), thread_files_root=thread_files
            )
            assert await manager.runtime(profile=profile) is first
            session = LocalEnvdProfileConfiguration.model_validate(profile.provider_configuration).session.session
            assert session.sandbox.mode == "restricted"
            assert local_envd_path(root) in {grant.path for grant in session.sandbox.grants}
            assert local_envd_path(roots[1] if root == roots[0] else roots[0]) not in {
                grant.path for grant in session.sandbox.grants
            }
    finally:
        await manager.close()
    assert not (await manager.status()).instances


async def test_desktop_requires_host_opt_in_before_resolving_executable(tmp_path, monkeypatch):
    from a13n_harness_ui.envd_runtime import EnvdRuntimeManager
    from a13n_harness_ui.errors import EnvironmentLifecycleError

    manager = EnvdRuntimeManager(settings=EnvdRuntimeSettings(), runtime_parent=tmp_path / "runtimes")
    resolve = AsyncMock()
    monkeypatch.setattr(manager, "resolve_executable", resolve)
    with pytest.raises(EnvironmentLifecycleError, match="Enable Computer Use"):
        await manager.runtime(profile=_profile("environment-desktop"))
    resolve.assert_not_awaited()
    assert not (tmp_path / "runtimes").exists()


async def test_envd_configuration_is_captured_on_app_start_without_launch(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text('schema_version: "1"\nenvd: {executable: null, computer_use: true}\n')
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    async with open_harness_ui_app(settings, configuration_path=path) as app:
        status = await app.envd_runtime_status()
        assert status.computer_use and not status.instances
        assert not status.restart_required
        assert not (tmp_path / "data" / "runtimes" / "host").exists()


async def test_envd_runtime_accepts_published_constructor_without_event_tag(tmp_path, monkeypatch):
    from a13n_harness_ui import envd_runtime
    from a13n_harness_ui.configuration.models import EnvdConfiguration

    current_runtime = envd_runtime.LocalEnvdProviderRuntime

    def published_runtime(*, executable, allocate_private_runtime, configuration):
        return current_runtime(
            executable=executable, allocate_private_runtime=allocate_private_runtime, configuration=configuration
        )

    monkeypatch.setattr(envd_runtime, "LocalEnvdProviderRuntime", published_runtime)
    manager = envd_runtime.EnvdRuntimeManager(
        settings=EnvdRuntimeSettings(),
        runtime_parent=tmp_path / "runtimes",
        configuration=EnvdConfiguration(computer_use=True),
    )
    monkeypatch.setattr(manager, "synthetic_event_tag", 123)
    monkeypatch.setattr(manager, "resolve_executable", AsyncMock(return_value=tmp_path / "a13n-envd"))
    try:
        assert not (await manager.runtime(profile=_profile("environment-envd"))).configuration.computer_use
        assert (await manager.runtime(profile=_profile("environment-desktop"))).configuration.computer_use
    finally:
        await manager.close()


async def test_explicit_start_keeps_app_owned_runtime_and_stop_clears_it(tmp_path, monkeypatch):
    from a13n_harness_ui import envd_runtime

    manager = envd_runtime.EnvdRuntimeManager(settings=EnvdRuntimeSettings(), runtime_parent=tmp_path / "runtimes")
    monkeypatch.setattr(manager, "resolve_executable", AsyncMock(return_value=tmp_path / "a13n-envd"))
    probe = AsyncMock(return_value=None)
    monkeypatch.setattr(envd_runtime, "probe_local_envd_runtime", probe)
    owner = await manager.runtime(profile=_profile("environment-envd"))
    device = AsyncMock()
    device.is_closed = False
    acquire = AsyncMock(return_value=device)
    monkeypatch.setattr(owner, "acquire_device", acquire)
    checked = await manager.start("environment-envd", tmp_path)
    acquire.assert_awaited_once()
    assert checked.ready
    owner = probe.call_args.args[0]
    assert owner is await manager.runtime(profile=_profile("environment-envd"))
    close = AsyncMock(wraps=owner.close)
    monkeypatch.setattr(owner, "close", close)
    assert (await manager.status()).readiness == (checked,)
    await manager.stop()
    close.assert_awaited_once()
    status = await manager.status()
    assert status.instances == () and status.readiness == ()
    assert await manager.runtime(profile=_profile("environment-envd")) is not owner
    await manager.close()


async def test_explicit_start_replaces_only_a_disconnected_owner(tmp_path, monkeypatch):
    from a13n_harness_ui import envd_runtime

    manager = envd_runtime.EnvdRuntimeManager(settings=EnvdRuntimeSettings(), runtime_parent=tmp_path / "runtimes")
    monkeypatch.setattr(manager, "resolve_executable", AsyncMock(return_value=tmp_path / "a13n-envd"))
    owner = await manager.runtime(profile=_profile("environment-envd"))
    device = AsyncMock()
    device.is_closed = True
    monkeypatch.setattr(owner, "acquire_device", AsyncMock(return_value=device))
    close = AsyncMock(wraps=owner.close)
    monkeypatch.setattr(owner, "close", close)
    probe = AsyncMock(return_value=None)
    monkeypatch.setattr(envd_runtime, "probe_local_envd_runtime", probe)
    try:
        assert (await manager.start("environment-envd", tmp_path)).ready
        replacement = probe.call_args.args[0]
        assert replacement is not owner
        assert replacement is await manager.runtime(profile=_profile("environment-envd"))
        close.assert_awaited_once()
    finally:
        await manager.close()


async def test_restart_replaces_owned_runtime_and_clears_old_readiness(tmp_path, monkeypatch):
    from a13n_harness_ui import envd_runtime

    manager = envd_runtime.EnvdRuntimeManager(settings=EnvdRuntimeSettings(), runtime_parent=tmp_path / "runtimes")
    monkeypatch.setattr(manager, "resolve_executable", AsyncMock(return_value=tmp_path / "a13n-envd"))
    device = AsyncMock()
    device.is_closed = False
    monkeypatch.setattr(envd_runtime.LocalEnvdProviderRuntime, "acquire_device", AsyncMock(return_value=device))
    monkeypatch.setattr(envd_runtime, "probe_local_envd_runtime", AsyncMock(return_value=None))
    try:
        assert (await manager.start("environment-envd", tmp_path)).ready
        owner = await manager.runtime(profile=_profile("environment-envd"))
        close = AsyncMock(wraps=owner.close)
        monkeypatch.setattr(owner, "close", close)
        assert (await manager.start("environment-envd", tmp_path, restart=True)).ready
        close.assert_awaited_once()
        assert await manager.runtime(profile=_profile("environment-envd")) is not owner
        assert len((await manager.status()).readiness) == 1
    finally:
        await manager.close()


async def test_custom_reinstall_fails_before_stopping_and_download(tmp_path, monkeypatch):
    from a13n_harness_ui.envd_runtime import EnvdRuntimeManager

    manager = EnvdRuntimeManager(
        settings=EnvdRuntimeSettings(executable=tmp_path / "a13n-envd"), runtime_parent=tmp_path / "runtimes"
    )
    stop = AsyncMock()
    monkeypatch.setattr(manager, "_stop_owned", stop)
    result = await manager.start("environment-envd", tmp_path, reinstall=True)
    assert not result.ready and "Custom executables" in result.message
    stop.assert_not_awaited()
    assert not (await manager.status()).preparing


@pytest.mark.parametrize("shares", [True, False])
async def test_saved_desktop_configuration_applies_without_host_restart(tmp_path, monkeypatch, shares):
    path = tmp_path / "config.yaml"
    path.write_text('schema_version: "1"\n')
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    async with open_harness_ui_app(settings, configuration_path=path, share_computer=shares) as app:
        start = AsyncMock()
        monkeypatch.setattr(app._envd, "start", start)
        path.write_text('schema_version: "1"\nenvd: {computer_use: true}\n')
        await app.reload_configuration()
        status = await app.envd_runtime_status()
        assert status.computer_use is status.computer_use_allowed is shares
        assert not status.restart_required
        await app.restart_envd()
        assert start.await_args.kwargs == {"restart": True, "reinstall": False}


async def test_envd_hot_apply_retires_only_affected_daemons(tmp_path, monkeypatch):
    from a13n_harness_ui.configuration.models import EnvdConfiguration
    from a13n_harness_ui.envd_runtime import EnvdRuntimeManager
    from a13n_harness_ui.setup import EnvironmentReadiness

    manager = EnvdRuntimeManager(settings=EnvdRuntimeSettings(), runtime_parent=tmp_path / "runtimes")
    monkeypatch.setattr(manager, "resolve_executable", AsyncMock(return_value=tmp_path / "a13n-envd"))
    normal = await manager.runtime(profile=_profile("environment-envd"))
    enabled = EnvdConfiguration(computer_use=True)
    await manager.apply_configuration(enabled)
    desktop = await manager.runtime(profile=_profile("environment-desktop"))
    assert await manager.runtime(profile=_profile("environment-envd")) is normal
    close_desktop = AsyncMock(wraps=desktop.close)
    close_normal = AsyncMock(wraps=normal.close)
    monkeypatch.setattr(desktop, "close", close_desktop)
    monkeypatch.setattr(normal, "close", close_normal)
    for name in ("environment-envd", "environment-desktop"):
        manager.record_readiness(EnvironmentReadiness(profile_id=name, ready=True, code="ready", message="Ready"))
    await manager.apply_configuration(None)
    close_desktop.assert_awaited_once()
    close_normal.assert_not_awaited()
    assert [row.profile_id for row in (await manager.status()).readiness] == ["environment-envd"]
    await manager.apply_configuration(EnvdConfiguration(executable=str(tmp_path / "a13n-envd")))
    close_normal.assert_awaited_once()
    assert not (await manager.status()).readiness


@pytest.mark.parametrize("endpoint", ["restart", "reinstall"])
async def test_runtime_mutations_require_authentication_and_confirmation(tmp_path, monkeypatch, endpoint):
    import httpx
    from a13n_harness_ui.setup import EnvironmentReadiness
    from a13n_harness_ui.webui import create_webui

    path = tmp_path / "config.yaml"
    path.write_text('schema_version: "1"\n')
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    async with open_harness_ui_app(settings, configuration_path=path) as app:
        restart = AsyncMock(
            return_value=EnvironmentReadiness(
                profile_id="environment-envd", ready=True, code="envd_ready", message="Runtime ready"
            )
        )
        monkeypatch.setattr(app, "restart_envd", restart)
        from contextlib import asynccontextmanager

        @asynccontextmanager
        async def factory():
            yield app

        server = create_webui(factory, api_key="test-only-key")
        async with server.router.lifespan_context(server):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=server), base_url="http://127.0.0.1"
            ) as client:
                url = f"/api/envd/{endpoint}"
                assert (await client.post(url, json={"confirm": True})).status_code >= 400
                headers = {"Authorization": "Bearer test-only-key"}
                for body in ({}, {"confirm": False}):
                    assert (await client.post(url, json=body, headers=headers)).status_code >= 400
                restart.assert_not_awaited()
                response = await client.post(url, json={"confirm": True}, headers=headers)
                assert response.status_code == 200, response.text
                assert response.json()["ready"]
                restart.assert_awaited_once_with(**({"reinstall": True} if endpoint == "reinstall" else {}))
