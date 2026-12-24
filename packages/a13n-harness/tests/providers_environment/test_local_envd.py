from __future__ import annotations

import asyncio
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest
from a13n_envd_client.eip.v1 import PathStyle
from a13n_harness.environment.errors import EnvironmentProviderError
from a13n_harness.environment.models import (
    EnvironmentAvailability,
    EnvironmentDescriptor,
    EnvironmentPermissionSet,
    EnvironmentState,
)
from a13n_harness.environment.operations import EnvironmentOperations
from a13n_harness.providers.environment.eip.paths import from_eip_path
from a13n_harness.providers.environment.local_envd import _daemon as daemon_module
from a13n_harness.providers.environment.local_envd import provider as provider_module
from a13n_harness.providers.environment.local_envd import runtime as runtime_module
from a13n_harness.providers.environment.local_envd.configuration import (
    LocalEnvdEnvironmentConfiguration,
    LocalEnvdLaunchConfiguration,
    local_envd_path,
)
from a13n_harness.providers.environment.local_envd.provider import LOCAL_ENVD
from a13n_harness.providers.environment.local_envd.runtime import (
    LocalEnvdProviderRuntime,
    TemporaryLocalEnvdRuntimeAllocator,
)
from pydantic import ValidationError

pytestmark = pytest.mark.anyio


def test_executable_roots_preserve_search_precedence(tmp_path):
    first, second = tmp_path / "z-first", tmp_path / "a-second"
    first.mkdir()
    second.mkdir()
    configuration = daemon_module._canonical_configuration(
        LocalEnvdLaunchConfiguration(default_working_directory=tmp_path, trusted_executable_roots=(first, second))
    )
    assert configuration.trusted_executable_roots == (first.resolve(), second.resolve())


class BoundEIP:
    def __init__(self, directory, generation):
        self.descriptor = EnvironmentDescriptor(
            generation=generation,
            working_directory=from_eip_path(directory, windows=os.name == "nt"),
            path_style="windows" if os.name == "nt" else "posix",
            operation_families=frozenset(),
            permissions=EnvironmentPermissionSet(),
        )
        self.operations = EnvironmentOperations()
        self.availability = EnvironmentAvailability(status="available")
        self.closed = False

    async def check_ready(self, operations):
        pass


def runtime(tmp_path, *, discovery=True, macos_event_user_data=None):
    return LocalEnvdProviderRuntime(
        executable=tmp_path / "a13n-envd",
        allocate_private_runtime=TemporaryLocalEnvdRuntimeAllocator(parent=tmp_path),
        configuration=LocalEnvdLaunchConfiguration(default_working_directory=tmp_path, directory_discovery=discovery),
        macos_event_user_data=macos_event_user_data,
    )


def environment(owner, directory: Path):
    return LOCAL_ENVD.execution_connector(
        LocalEnvdEnvironmentConfiguration(working_directory=local_envd_path(directory)),
        runtime=owner,
        environment_id="local-test",
    )


@pytest.fixture
def owners(monkeypatch):
    owners = []

    class Daemon:
        def __init__(self):
            self.device = None
            self.closed = False
            owners.append(self)

        async def launch(self, executable, allocator, configuration, *, device_id, macos_event_user_data):
            await asyncio.sleep(0)
            self.configuration = configuration
            self.macos_event_user_data = macos_event_user_data
            self.device = SimpleNamespace(
                descriptor=SimpleNamespace(
                    device_id=device_id,
                    path_style=PathStyle.WINDOWS if os.name == "nt" else PathStyle.POSIX,
                    boundary=SimpleNamespace(policy_digest="test-boundary"),
                )
            )
            return self.device

        async def close(self):
            self.closed = True

    monkeypatch.setattr(runtime_module, "LocalDaemon", Daemon)
    return owners


@pytest.fixture
def scopes(monkeypatch):
    scopes = []

    @asynccontextmanager
    async def open_environment(**kwargs):
        bound = BoundEIP(kwargs["working_directory"], f"1:session-{len(scopes)}")
        scopes.append(bound)
        try:
            yield bound
        finally:
            bound.closed = True

    monkeypatch.setattr(provider_module, "open_eip_environment", open_environment)
    return scopes


async def test_local_adapters_share_device_but_own_distinct_scopes(tmp_path, owners, scopes):
    owner = runtime(tmp_path, macos_event_user_data=91)
    first = environment(owner, tmp_path)
    second = environment(owner, tmp_path)
    assert owners == []
    first, second = await asyncio.gather(first.open(), second.open())
    assert len(owners) == 1
    assert owners[0].macos_event_user_data == 91
    assert first.descriptor.generation != second.descriptor.generation
    assert first.descriptor.backing_identity == second.descriptor.backing_identity
    assert first.state is None
    await first.close()
    assert scopes[0].closed and not scopes[1].closed and not owners[0].closed
    await second.close()
    assert scopes[1].closed and not owners[0].closed
    await owner.close()
    assert owners[0].closed and tmp_path.is_dir()
    with pytest.raises(EnvironmentProviderError):
        await owner.acquire_device()


async def test_backing_identity_tracks_filesystem_and_launch_not_sessions(tmp_path, owners, scopes):
    root = tmp_path / "workspace"
    root.mkdir()

    async def observe(*, discovery=True):
        async with runtime(tmp_path, discovery=discovery) as owner:
            adapter = environment(owner, root)
            assert adapter.descriptor.backing_identity is None
            execution = await adapter.open()
            try:
                return execution.descriptor.backing_identity
            finally:
                await execution.close()

    identity = await observe()
    assert identity is not None
    (root / "content").write_text("ordinary write")
    assert await observe() == identity
    assert await observe(discovery=False) != identity
    root.rename(tmp_path / "old-workspace")
    root.mkdir()
    assert await observe() != identity


async def test_local_session_open_failure_does_not_close_shared_device(tmp_path, owners, monkeypatch):
    owner = runtime(tmp_path)

    @asynccontextmanager
    async def failed(**kwargs):
        raise ValueError("invalid cwd")
        yield

    monkeypatch.setattr(provider_module, "open_eip_environment", failed)
    adapter = environment(owner, tmp_path / "missing")
    with pytest.raises(EnvironmentProviderError) as failure:
        await adapter.open()
    assert failure.value.code == "provider_session_failed"
    assert isinstance(failure.value.__cause__, ValueError)
    assert len(owners) == 1 and not owners[0].closed
    assert await owner.acquire_device() is owners[0].device
    await owner.close()


async def test_local_session_open_cancellation_preserves_shared_device(tmp_path, owners, monkeypatch):
    started = asyncio.Event()

    @asynccontextmanager
    async def pending(**kwargs):
        started.set()
        await asyncio.Event().wait()
        yield

    monkeypatch.setattr(provider_module, "open_eip_environment", pending)
    async with runtime(tmp_path) as owner:
        adapter = environment(owner, tmp_path)
        task = asyncio.create_task(adapter.open())
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert not owners[0].closed
        assert await owner.acquire_device() is owners[0].device


async def test_local_runtime_shutdown_waits_for_launch_and_fences_acquisition(tmp_path, owners, monkeypatch):
    started, release = asyncio.Event(), asyncio.Event()
    original = runtime_module.LocalDaemon.launch

    async def blocked(self, *args, **kwargs):
        started.set()
        await release.wait()
        return await original(self, *args, **kwargs)

    monkeypatch.setattr(runtime_module.LocalDaemon, "launch", blocked)
    owner = runtime(tmp_path)
    acquire = asyncio.create_task(owner.acquire_device())
    await started.wait()
    close = asyncio.create_task(owner.close())
    await asyncio.sleep(0)
    assert not close.done()
    release.set()
    await asyncio.gather(acquire, close)
    assert len(owners) == 1 and owners[0].closed
    with pytest.raises(EnvironmentProviderError):
        await owner.acquire_device()


async def test_local_envd_requires_host_runtime_and_has_no_management(tmp_path):
    assert not hasattr(LOCAL_ENVD, "open_provider")
    with pytest.raises(EnvironmentProviderError) as failure:
        await LOCAL_ENVD.execution_connector({}).open()
    assert failure.value.code == "provider_runtime_required"


def test_local_configuration_contains_only_session_selection(tmp_path):
    assert LocalEnvdEnvironmentConfiguration(working_directory="/C:/work").working_directory == "/C:/work"
    with pytest.raises(ValidationError):
        LocalEnvdEnvironmentConfiguration(working_directory="relative")
    with pytest.raises(ValidationError):
        LocalEnvdEnvironmentConfiguration.model_validate({"execution_network": "deny"})
    with pytest.raises(EnvironmentProviderError) as failure:
        LOCAL_ENVD.execution_connector(
            LocalEnvdEnvironmentConfiguration(),
            environment_id="logical",
            state=EnvironmentState(provider_key=LOCAL_ENVD.type, state_version="1", state={"pid": 12}),
            runtime=runtime(tmp_path),
        )
    assert failure.value.code == "provider_state_invalid"


@pytest.mark.parametrize("output_size", [70000, 10000000])
async def test_runtime_version_output_is_bounded(output_size):
    with pytest.raises(EnvironmentProviderError, match="bounded limit"):
        await daemon_module._run_checked_subprocess(
            Path(sys.executable), "-c", f"import sys; sys.stdout.write('x' * {output_size})", environment=None
        )


async def test_runtime_validation_reads_both_pipes_without_deadlock():
    stdout, stderr = await daemon_module._run_checked_subprocess(
        Path(sys.executable),
        "-c",
        "import sys; sys.stderr.write('e' * 60000); sys.stdout.write('o' * 60000)",
        environment=None,
    )
    assert stdout == b"o" * 60000 and stderr == b"e" * 60000


@pytest.mark.skipif(sys.platform != "linux", reason="Linux process state inspection")
async def test_cancelled_runtime_validation_stops_its_process_group(tmp_path):
    from anyio import CancelScope, create_task_group, fail_after

    child_file = tmp_path / "child.pid"
    script = "import subprocess,sys,time; from pathlib import Path; p=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)']); Path(sys.argv[1]).write_text(str(p.pid)); time.sleep(60)"
    scope = CancelScope()

    async def run_validation():
        with scope:
            await daemon_module._run_checked_subprocess(
                Path(sys.executable), "-c", script, str(child_file), environment=None
            )

    async with create_task_group() as group:
        group.start_soon(run_validation)
        with fail_after(10):
            while not child_file.exists() or not child_file.read_text().strip():
                await asyncio.sleep(0.01)
        scope.cancel()
    assert scope.cancel_called
    status = Path(f"/proc/{child_file.read_text().strip()}/stat")
    async with asyncio.timeout(5):
        while True:
            try:
                state = status.read_text().split()[2]
            except (FileNotFoundError, ProcessLookupError):
                # Reaping can remove procfs state before opening or during the read.
                break
            if state == "Z":
                break
            await asyncio.sleep(0.01)


@pytest.mark.parametrize("directory", [None, "project"])
async def test_lazy_descriptor_preserves_recipe_working_directory(tmp_path, directory):
    owner = runtime(tmp_path)
    path = tmp_path / directory if directory else None
    recipe = LocalEnvdEnvironmentConfiguration(working_directory=local_envd_path(path) if path else None)
    expected = path.as_posix() if path else None
    connector = LOCAL_ENVD.execution_connector(recipe, runtime=owner, environment_id="local-test")
    assert LOCAL_ENVD.describe_environment(recipe).working_directory == expected
    assert connector.descriptor.working_directory == expected
    await owner.close()


def test_desktop_launch_policy_and_bootstrap_are_explicit(tmp_path):
    import json

    from a13n_envd_client.eip.v1 import RestrictedSandbox

    assert not LocalEnvdLaunchConfiguration().computer_use
    with pytest.raises(ValidationError, match="computer_use requires"):
        LocalEnvdLaunchConfiguration(computer_use=True, sandbox=RestrictedSandbox(mode="restricted", grants=()))
    with pytest.raises(ValidationError, match="full_control cannot"):
        LocalEnvdLaunchConfiguration(full_control=True, trusted_executable_roots=(tmp_path,))
    configuration = LocalEnvdLaunchConfiguration(
        full_control=True, computer_use=True, default_working_directory=tmp_path
    )
    _, config, _ = daemon_module._write_private_bootstrap(tmp_path, configuration)
    payload = json.loads(config.read_text())
    assert payload["full_control"] is True
    assert payload["computer_use"] is True
    assert payload["computer_use_permission_timeout_ms"] == 120000
    assert payload["shell_profiles"] == []
