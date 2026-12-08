"""Host grant selection; Envd owns the complete Session execution boundary."""

from __future__ import annotations

import asyncio
import os
import shlex
import sys
import tempfile
from pathlib import Path

from a13n_envd_client.eip.v1 import DisabledSandbox, FilesystemSandbox, GrantAccess, RestrictedSandbox, SandboxGrant
from a13n_harness.environment.commands import CommandRequest, ShellCommand
from a13n_harness.environment.computer import ComputerDescription
from a13n_harness.environment.envd_policy import EnvdNetworkConfiguration
from a13n_harness.environment.retention import EnvironmentOutputPolicy
from a13n_harness.providers.environment.local_envd.configuration import (
    LocalEnvdEnvironmentConfiguration,
    LocalEnvdLaunchConfiguration,
    LocalEnvdShellProfile,
    local_envd_native_path,
    local_envd_path,
)
from a13n_harness.providers.environment.local_envd.provider import LOCAL_ENVD
from a13n_harness.providers.environment.local_envd.runtime import (
    LocalEnvdProviderRuntime,
    TemporaryLocalEnvdRuntimeAllocator,
)
from anyio import CancelScope, to_thread

from a13n_harness_ui.errors import EnvironmentLifecycleError


def create_sandbox_runtime(
    executable: Path,
    *,
    roots: tuple[Path, ...],
    runtime_parent: Path | None = None,
    protected_roots: tuple[Path, ...] = (),
    thread_files_root: Path | None = None,
    launch: LocalEnvdLaunchConfiguration | None = None,
    project_access: GrantAccess = GrantAccess.READ_WRITE,
) -> LocalEnvdProviderRuntime:
    """Build an inert Device owner with platform-native filesystem grants."""
    launch = launch or LocalEnvdLaunchConfiguration(
        sandbox=RestrictedSandbox(mode="restricted", grants=(), full_disk_read=sys.platform == "win32"),
        egress=EnvdNetworkConfiguration(mode="inherit"),
    )
    if isinstance(launch.sandbox, RestrictedSandbox) and sys.platform not in {"linux", "darwin", "win32"}:
        raise _unavailable("Local Sandbox is not available on this platform.")
    if isinstance(launch.sandbox, FilesystemSandbox) and sys.platform != "linux":
        raise _unavailable("filesystem Sandbox requires Linux.")
    canonical = tuple(dict.fromkeys(root.resolve(strict=True) for root in roots))
    if not canonical or any(not root.is_dir() for root in canonical):
        raise _unavailable("Sandbox roots must be existing directories.")
    if isinstance(launch.sandbox, (RestrictedSandbox, FilesystemSandbox)):
        launch = launch.model_copy(
            update={
                "sandbox": project_sandbox(
                    launch.sandbox,
                    roots=canonical,
                    protected_roots=protected_roots,
                    thread_files_root=thread_files_root,
                    project_access=project_access,
                )
            }
        )
    launch = launch.model_copy(update={"default_working_directory": launch.default_working_directory or canonical[0]})
    if not launch.full_control:
        from a13n_harness_ui.extensions.environment_adapters import _host_shell

        shell = _host_shell() if sys.platform == "win32" else Path("/bin/bash")
        assert shell is not None
        shell = shell.resolve(strict=True)
        arguments = ("-NoLogo", "-NoProfile", "-NonInteractive", "-Command") if sys.platform == "win32" else ("-c",)
        executable_roots = (
            _windows_executable_roots(shell) if sys.platform == "win32" else (Path("/usr/bin"), Path("/bin"))
        )
        launch = launch.model_copy(
            update={
                "trusted_executable_roots": launch.trusted_executable_roots or executable_roots,
                "shell_profiles": launch.shell_profiles
                or (LocalEnvdShellProfile(profile_id="default", executable=shell, fixed_arguments=arguments),),
            }
        )
    return LocalEnvdProviderRuntime(
        executable=executable,
        allocate_private_runtime=TemporaryLocalEnvdRuntimeAllocator(parent=runtime_parent),
        configuration=launch,
    )


def project_sandbox(
    policy: RestrictedSandbox | FilesystemSandbox,
    *,
    roots: tuple[Path, ...],
    protected_roots: tuple[Path, ...] = (),
    thread_files_root: Path | None = None,
    project_access: GrantAccess = GrantAccess.READ_WRITE,
) -> RestrictedSandbox | FilesystemSandbox:
    """Select Session grants without changing the Device's launch authority."""
    if isinstance(policy, FilesystemSandbox) and sys.platform != "linux":
        raise _unavailable("filesystem Sandbox requires Linux.")
    if sys.platform not in {"linux", "darwin", "win32"}:
        raise _unavailable("Local Sandbox is not available on this platform.")
    canonical = tuple(dict.fromkeys(root.resolve(strict=True) for root in roots))
    thread_root = None if thread_files_root is None else thread_files_root.resolve(strict=True)
    protected = tuple(path.resolve() for path in protected_roots)
    # Explicit grants never receive the internal Thread-files exemption.
    for root in (
        *[root for root in canonical if root != thread_root],
        *(local_envd_native_path(grant.path).resolve(strict=True) for grant in policy.grants),
    ):
        if not root.is_dir():
            raise _unavailable("Sandbox grants must be existing directories.")
        if any(root.is_relative_to(path) or path.is_relative_to(root) for path in protected):
            raise _unavailable("A Sandbox grant overlaps Host configuration or application state.")
    grants = list(policy.grants)
    for root in canonical:
        if root == thread_root:
            for name, access in (("attachments", GrantAccess.READ_ONLY), ("tmp", GrantAccess.READ_WRITE)):
                child = root / name
                child.mkdir(exist_ok=True)
                grants.append(SandboxGrant(path=local_envd_path(child), access=access))
        else:
            grants.append(SandboxGrant(path=local_envd_path(root), access=project_access))
    return policy.model_copy(
        update={"grants": tuple(sorted(set(grants), key=lambda grant: (grant.path, grant.access)))}
    )


def _windows_executable_roots(shell: Path) -> tuple[Path, ...]:
    """Use installed Host tools without inheriting the Host command environment."""
    candidates = [shell.parent]
    system_root = os.environ.get("SystemRoot")
    if system_root:
        candidates.append(Path(system_root) / "System32")
    candidates.extend(Path(entry) for entry in os.get_exec_path() if entry)
    # Relative and stale PATH entries must not become cwd-dependent authority
    # or fail daemon preparation. The native Sandbox still owns file access.
    return tuple(dict.fromkeys(path.resolve() for path in candidates if path.is_absolute() and path.is_dir()))


async def validate_local_envd_runtime(
    executable: Path,
    project_path: Path,
    *,
    computer_use: bool = False,
) -> ComputerDescription | None:
    """Explicit execution and desktop readiness probe, without screenshots or input."""
    runtime = await to_thread.run_sync(
        lambda: create_sandbox_runtime(
            executable,
            roots=(project_path,),
            launch=LocalEnvdLaunchConfiguration(
                sandbox=DisabledSandbox(mode="disabled"), full_control=True, computer_use=computer_use
            ),
        )
    )
    try:
        return await probe_local_envd_runtime(runtime, project_path, computer_use=computer_use)
    finally:
        with CancelScope(shield=True):
            await runtime.close()


async def probe_local_envd_runtime(
    runtime: LocalEnvdProviderRuntime,
    project_path: Path,
    *,
    computer_use: bool = False,
) -> ComputerDescription | None:
    """Check a shared Host runtime; release only the probe's own Session."""
    connector = LOCAL_ENVD.execution_connector(
        LocalEnvdEnvironmentConfiguration(working_directory=local_envd_path(project_path.resolve())),
        runtime=runtime,
        environment_id="local-envd-probe",
    )
    environment = None
    try:
        environment = await connector.open()
        processes = environment.operations.processes
        if processes is None:
            raise _unavailable("Local envd execution is unavailable.")
        started = await processes.start(
            CommandRequest(
                command=ShellCommand(profile_id="default", script="echo envd-ready"),
                output_policy=EnvironmentOutputPolicy(max_inline_bytes=1024, max_output_bytes=4096, overflow="retain"),
            )
        )
        result = await processes.wait(started.process.handle, condition="tree_cleaned", timeout_seconds=10)
        await processes.release(started.process.handle)
        if result.status.exit_code != 0:
            raise _unavailable("Local envd execution check failed.")
        if computer_use:
            computer = environment.operations.computer
            if computer is None:
                raise _unavailable("Computer Use is unavailable on this Host.")
            return await computer.describe()
        return None
    finally:
        with CancelScope(shield=True):
            if environment is not None:
                await environment.close()


async def validate_sandbox_runtime(
    executable: Path,
    project_path: Path,
    *,
    protected_roots: tuple[Path, ...] = (),
    owned_probe_root: Path | None = None,
) -> None:
    """Probe actual Device, file and process operations inside the production boundary."""
    # This private parent is deliberately outside the sole granted project root.
    with tempfile.TemporaryDirectory(prefix="a13n-sandbox-probe-") as temporary:
        parent = Path(temporary).resolve()
        sentinel = parent / "host-only"
        await to_thread.run_sync(sentinel.write_text, "not granted")
        runtime = await to_thread.run_sync(
            lambda: create_sandbox_runtime(
                executable, roots=(project_path,), protected_roots=protected_roots, thread_files_root=owned_probe_root
            )
        )
        connector = LOCAL_ENVD.execution_connector(
            LocalEnvdEnvironmentConfiguration(working_directory=local_envd_path(project_path.resolve())),
            runtime=runtime,
            environment_id="sandbox-probe",
        )
        environment = None
        server = await asyncio.start_server(lambda reader, writer: writer.close(), "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        try:
            environment = await connector.open()
            files, processes = environment.operations.files, environment.operations.processes
            assert files is not None and processes is not None
            from a13n_harness.environment.models import EnvironmentError

            if sys.platform == "win32":
                if (await files.read_text(local_envd_path(sentinel))).text != "not granted":
                    raise _unavailable("Sandbox ambient read probe failed.")
                try:
                    await files.write_text(local_envd_path(sentinel), "forbidden", mode="replace")
                except EnvironmentError:
                    pass
                else:
                    raise _unavailable("Sandbox allowed an unrelated Host write.")
            else:
                try:
                    await files.read_text(local_envd_path(sentinel))
                except EnvironmentError:
                    pass
                else:
                    raise _unavailable("Sandbox exposed an unrelated Host file.")
            process_check = f"test ! -e /proc/{os.getpid()}/status || exit 42; " if sys.platform == "linux" else ""
            script = (
                f"test ! -r {shlex.quote(str(sentinel))} || exit 40; "
                f"(echo probe > /dev/tcp/127.0.0.1/{port}) 2>/dev/null || exit 41; "
                f"{process_check}printf sandbox-ready"
            )
            if sys.platform == "win32":
                path = str(sentinel).replace("'", "''")
                script = (
                    f"if ([IO.File]::ReadAllText('{path}') -ne 'not granted') {{ exit 40 }}; "
                    f"try {{ [IO.File]::WriteAllText('{path}', 'forbidden'); exit 42 }} catch {{}}; "
                    "$client = [Net.Sockets.TcpClient]::new(); "
                    f"try {{ $client.Connect('127.0.0.1', {port}) }} "
                    "catch { exit 41 } finally { $client.Dispose() }; Write-Output sandbox-ready; exit 0"
                )
            started = await processes.start(
                CommandRequest(
                    command=ShellCommand(profile_id="default", script=script),
                    output_policy=EnvironmentOutputPolicy(
                        max_inline_bytes=1024, max_output_bytes=4096, overflow="retain"
                    ),
                )
            )
            result = await processes.wait(started.process.handle, condition="tree_cleaned", timeout_seconds=10)
            if result.status.exit_code != 0:
                raise _unavailable("Sandbox filesystem, process or Host localhost connectivity probe failed.")
            await processes.release(started.process.handle)
        finally:
            with CancelScope(shield=True):
                server.close()
                await server.wait_closed()
                try:
                    if environment is not None:
                        await environment.close()
                finally:
                    await runtime.close()


def _unavailable(message: str) -> EnvironmentLifecycleError:
    return EnvironmentLifecycleError(message, code="sandbox_unavailable")
