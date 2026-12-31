"""Native process lifecycle tests shared by Windows and POSIX CI."""

from __future__ import annotations

import asyncio
import base64
import os
import shutil
import signal
import sys
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from a13n_harness.environment.commands import (
    ArgvCommand,
    CommandEnvironment,
    CommandLimits,
    CommandRequest,
    ShellCommand,
)
from a13n_harness.environment.models import EnvironmentError
from a13n_harness.environment.retention import EnvironmentOutputPolicy
from a13n_harness.providers.environment.direct_local.execution import DirectLocalExecution
from a13n_harness.providers.environment.direct_local.processes import LocalProcessManager
from a13n_harness.providers.environment.direct_local.provider import DIRECT_LOCAL

pytestmark = pytest.mark.anyio
OUTPUT = EnvironmentOutputPolicy(max_inline_bytes=4096, max_output_bytes=65536, overflow="retain")


@asynccontextmanager
async def _processes(
    root: Path,
    *,
    powershell: bool | str = False,
    max_wall_time_seconds: float = 10,
    powershell_executable: str | None = None,
    inherit_environment: bool = False,
    allowed_environment_keys: tuple[str, ...] | None = ("SYSTEMROOT", "PATH"),
) -> AsyncGenerator[LocalProcessManager]:
    provider = DIRECT_LOCAL
    profiles = []
    if powershell or powershell_executable:
        executable = powershell_executable
        if executable is None:
            executable = (
                shutil.which(powershell)
                if isinstance(powershell, str)
                else shutil.which("pwsh") or shutil.which("powershell")
            )
        if executable is None:
            pytest.skip("PowerShell is unavailable")
        profiles = [
            {
                "profile_id": "powershell",
                "executable": executable,
                "dialect": "powershell",
                "fixed_arguments": ["-NoLogo", "-NoProfile", "-NonInteractive"],
            }
        ]
    configuration = provider.validate_environment(
        {
            "root": {"path": str(root)},
            "allowed_executables": [str(Path(sys.executable).resolve())],
            "inherit_environment": inherit_environment,
            "allowed_environment_keys": list(allowed_environment_keys)
            if allowed_environment_keys is not None
            else None,
            "shell_profiles": profiles,
            "terminate_grace_seconds": 0.2,
            "max_wall_time_seconds": max_wall_time_seconds,
        },
    )
    environment = DirectLocalExecution(
        configuration=configuration,
        environment_id="native-test",
    )
    await environment.open(execution_id="root")
    try:
        processes = environment.operations.processes
        assert isinstance(processes, LocalProcessManager)
        yield processes
    finally:
        await environment.close()


def _request(script: str, **kwargs: object) -> CommandRequest:
    return CommandRequest(
        command=ArgvCommand(executable=str(Path(sys.executable).resolve()), arguments=("-c", script)),
        environment=CommandEnvironment(
            set={key: os.environ[key] for key in ("SYSTEMROOT", "PATH") if key in os.environ}
        ),
        output_policy=OUTPUT,
        **kwargs,
    )


@pytest.mark.parametrize(
    "options, field",
    [
        ({"network": "deny"}, "network"),
        ({"limits": CommandLimits(memory_bytes=1024)}, "limits.memory_bytes"),
        ({"limits": CommandLimits(cpu_time_seconds=1)}, "limits.cpu_time_seconds"),
        ({"limits": CommandLimits(process_count=1)}, "limits.process_count"),
    ],
)
async def test_command_guarantee_rejected_before_local_process_starts(tmp_path, options, field):
    marker = tmp_path / "started"
    async with _processes(tmp_path) as processes:
        with pytest.raises(EnvironmentError) as error:
            await processes.exec(_request("from pathlib import Path; Path('started').touch()", **options))
    detail = error.value.safe_projection()
    assert detail["source"] == "system"
    assert detail["details"]["field"] == field
    assert detail["details"]["dispatch_stage"] == "pre_dispatch"
    assert detail["details"]["hint"]
    assert not marker.exists()


async def test_native_argv_unicode_stdin_stderr_and_exit(tmp_path: Path) -> None:
    async with _processes(tmp_path) as processes:
        result = await processes.exec(
            _request(
                "import sys; sys.stdout.buffer.write(sys.stdin.buffer.read()); sys.stderr.buffer.write(b'error'); sys.exit(7)",
                initial_stdin='Unicode: 中文 "quoted"\n'.encode(),
            )
        )
        assert result.status.exit_code == 7
        assert result.status.cleanup == "complete"
        assert result.output.stdout.inline == 'Unicode: 中文 "quoted"\n'.encode()
        assert result.output.stderr.inline == b"error"


@pytest.mark.skipif(os.name == "nt", reason="POSIX process groups")
@pytest.mark.parametrize("reaped", [True, False])
async def test_group_cleanup_after_kill_preserves_root_exit_and_output(tmp_path, monkeypatch, reaped):
    # The real root exits normally. Model a remaining descendant whose PID
    # stays visible after SIGKILL until its new parent reaps it.
    killed = False
    probes = 0

    def killpg(group, sig):
        nonlocal killed, probes
        if sig == signal.SIGKILL:
            killed = True
        elif sig == 0 and killed:
            probes += 1
            if reaped and probes == 2:
                raise ProcessLookupError

    monkeypatch.setattr(os, "killpg", killpg)
    async with _processes(tmp_path) as processes:
        result = await processes.exec(_request("print('captured'); raise SystemExit(7)"))
    assert result.status.exit_code == 7
    assert result.output.stdout.inline == b"captured\n"
    assert result.status.cleanup == ("complete" if reaped else "failed")
    assert probes >= 2


async def test_native_background_stdin_and_output(tmp_path: Path) -> None:
    async with _processes(tmp_path) as processes:
        started = await processes.start(
            _request(
                "import sys; sys.stdout.buffer.write(sys.stdin.buffer.read())",
                keep_stdin_open=True,
            )
        )
        await processes.write_stdin(started.process.handle, b"first\n")
        await processes.write_stdin(started.process.handle, b"second\n", close_after_write=True)
        terminal = await processes.wait(started.process.handle, condition="tree_cleaned", timeout_seconds=5)
        assert terminal.output is not None
        assert terminal.output.stdout.inline == b"first\nsecond\n"
        await processes.release(started.process.handle)


async def test_process_identity_follows_a_retyped_provider(tmp_path: Path) -> None:
    class Workspace(DirectLocalExecution):
        @property
        def provider_key(self) -> str:
            return "custom_workspace"

    configuration = DIRECT_LOCAL.validate_environment(
        {
            "root": {"path": str(tmp_path)},
            "allowed_executables": [str(Path(sys.executable).resolve())],
            "allowed_environment_keys": ["SYSTEMROOT", "PATH"],
        }
    )
    environment = Workspace(configuration, environment_id="w")
    await environment.open(execution_id="root")
    try:
        processes = environment.operations.processes
        assert processes is not None
        started = await processes.start(_request("pass"))
        assert started.process.handle.identity.provider_type == "custom_workspace"
        await processes.wait(started.process.handle, condition="tree_cleaned", timeout_seconds=5)
        await processes.release(started.process.handle)
    finally:
        await environment.close()


@pytest.mark.parametrize("ending", ["root_exit", "kill", "cancel", "close"])
async def test_native_owned_descendants_are_cleaned(tmp_path: Path, ending: str) -> None:
    # The child inherits its owner's output handles and holds a connection that closes only when it exits.
    disconnected = asyncio.Event()

    async def watch(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            await reader.read()
        except ConnectionError:
            pass
        disconnected.set()
        writer.close()

    server = await asyncio.start_server(watch, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    child = (
        "import pathlib,socket,time; "
        f"connection = socket.create_connection(('127.0.0.1', {port})); "
        "pathlib.Path('started').touch(); time.sleep(30)"
    )
    # The owner outlives the child's startup, so a root exit leaves a live descendant.
    parent = "\n".join(
        (
            "import pathlib,subprocess,sys,time",
            f"subprocess.Popen([sys.executable, '-c', {child!r}])",
            "while not pathlib.Path('started').exists():",
            "    time.sleep(0.01)",
            "" if ending == "root_exit" else "time.sleep(30)",
        )
    )
    async with server:
        async with _processes(tmp_path) as processes:
            limits = CommandLimits(wall_time_seconds=10)
            if ending == "cancel":
                task = asyncio.create_task(processes.exec(_request(parent, limits=limits)))
            else:
                started = await processes.start(_request(parent, limits=limits))
            async with asyncio.timeout(5):
                while not (tmp_path / "started").exists():
                    await asyncio.sleep(0.01)
            if ending == "cancel":
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
            elif ending == "close":
                await processes.close()
            else:
                if ending == "kill":
                    await processes.kill(started.process.handle)
                terminal = await processes.wait(started.process.handle, condition="tree_cleaned", timeout_seconds=5)
                assert terminal.status.cleanup == "complete"
                assert terminal.output is not None and terminal.output.stdout.producer_complete
        await asyncio.wait_for(disconnected.wait(), timeout=2)


async def test_native_execution_deadline_reports_timeout_and_cleanup(tmp_path: Path) -> None:
    # A deadline may expire during child startup; no readiness sentinel is required.
    async with _processes(tmp_path) as processes:
        result = await processes.exec(
            _request("import time; time.sleep(30)", limits=CommandLimits(wall_time_seconds=0.05))
        )
        assert result.status.phase == "timed_out"
        assert result.status.cleanup == "complete"
        assert result.output.stdout.producer_complete and result.output.stderr.producer_complete


async def test_native_powershell_io_and_exit_status(tmp_path: Path) -> None:
    # Exercise PowerShell UTF-8 encoding and quoting via pwsh; legacy Windows
    # PowerShell 5.1 cold-starts unreliably under shared CI runner load.
    async with _processes(tmp_path, powershell="pwsh", max_wall_time_seconds=60) as processes:
        result = await processes.exec(
            CommandRequest(
                command=ShellCommand(
                    profile_id="powershell",
                    script="param(); Write-Output ([Console]::In.ReadToEnd().Trim()); Write-Error '中文 failure'; exit 7",
                ),
                environment=CommandEnvironment(
                    set={key: os.environ[key] for key in ("SYSTEMROOT", "PATH") if key in os.environ}
                ),
                initial_stdin='中文 "quoted"\n'.encode(),
                output_policy=OUTPUT,
            )
        )
        assert result.status.exit_code == 7, (result.status, result.output)
        assert result.output.stdout.inline is not None
        assert result.output.stdout.inline.decode().strip() == '中文 "quoted"'
        assert result.output.stderr.inline is not None
        assert "中文 failure" in result.output.stderr.inline.decode()
        assert "CLIXML" not in result.output.stderr.inline.decode()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows signal contract")
async def test_windows_interrupt_is_explicitly_unsupported(tmp_path: Path) -> None:
    async with _processes(tmp_path) as processes:
        started = await processes.start(_request("import time; time.sleep(30)"))
        with pytest.raises(EnvironmentError, match="interrupt"):
            await processes.signal(started.process.handle, "interrupt")
        await processes.signal(started.process.handle, "terminate")
        terminal = await processes.wait(started.process.handle, condition="tree_cleaned", timeout_seconds=5)
        assert terminal.status.cleanup == "complete"


async def test_owned_worker_settles_before_repeated_cancellation_returns() -> None:
    from a13n_harness.providers.environment.direct_local.processes import _settle_task

    started = asyncio.Event()
    release = asyncio.Event()

    async def worker() -> str:
        started.set()
        await release.wait()
        return "settled"

    owned = asyncio.create_task(worker())
    waiter = asyncio.create_task(_settle_task(owned))
    await started.wait()
    for _ in range(3):
        waiter.cancel()
        await asyncio.sleep(0)
        assert not owned.cancelled()
        assert not waiter.done()
    release.set()
    value, cancellation = await waiter
    assert value == "settled"
    assert isinstance(cancellation, asyncio.CancelledError)


@pytest.mark.parametrize("inherit", [False, True])
async def test_native_environment_inheritance_is_opt_in_and_command_local(tmp_path, monkeypatch, inherit) -> None:
    import json

    monkeypatch.setenv("A13N_TEST_INHERITED", "parent")
    monkeypatch.setenv("A13N_TEST_REMOVED", "parent")
    script = (
        "import os,json; print(json.dumps([os.getenv(k) for k in "
        "['A13N_TEST_INHERITED','A13N_TEST_REMOVED','A13N_TEST_NEW']]))"
    )
    async with _processes(tmp_path, inherit_environment=inherit, allowed_environment_keys=None) as processes:
        baseline = _request(script)
        first = await processes.exec(baseline)
        assert json.loads(first.output.stdout.inline) == (["parent", "parent", None] if inherit else [None] * 3)
        changed = baseline.model_copy(
            update={
                "environment": CommandEnvironment(
                    set={**baseline.environment.set, "A13N_TEST_INHERITED": "override", "A13N_TEST_NEW": "new"},
                    unset=("A13N_TEST_REMOVED",),
                )
            }
        )
        result = await processes.exec(changed)
        assert json.loads(result.output.stdout.inline) == ["override", None, "new"]
        monkeypatch.setenv("A13N_TEST_INHERITED", "updated")
        again = await processes.exec(baseline)
        assert json.loads(again.output.stdout.inline) == (["updated", "parent", None] if inherit else [None] * 3)
    assert os.environ["A13N_TEST_REMOVED"] == "parent"
    assert "A13N_TEST_NEW" not in os.environ


@pytest.mark.parametrize("inherit", [False, True])
async def test_native_environment_allowlist_still_gates_explicit_changes(tmp_path, inherit) -> None:
    async with _processes(tmp_path, inherit_environment=inherit) as processes:
        for environment in (
            CommandEnvironment(set={"NOT_ALLOWED": "value"}),
            CommandEnvironment(unset=("NOT_ALLOWED",)),
        ):
            request = _request("pass").model_copy(update={"environment": environment})
            with pytest.raises(EnvironmentError, match="not allowed"):
                await processes.exec(request)


@pytest.mark.skipif(os.name != "nt", reason="Windows environment names are case-insensitive")
async def test_native_windows_environment_overrides_and_unsets_ignore_case(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("A13N_TEST_MIXED", "parent")
    async with _processes(
        tmp_path, inherit_environment=True, allowed_environment_keys=("A13N_TEST_MIXED",)
    ) as processes:
        base = _request("import os; print(os.getenv('A13N_TEST_MIXED', 'absent'))")
        changed = await processes.exec(
            base.model_copy(update={"environment": CommandEnvironment(set={"a13n_test_mixed": "changed"})})
        )
        assert changed.output.stdout.inline.strip() == b"changed"
        removed = await processes.exec(
            base.model_copy(update={"environment": CommandEnvironment(unset=("a13n_test_mixed",))})
        )
        assert removed.output.stdout.inline.strip() == b"absent"


async def test_powershell_argv_preserves_script_boundaries(tmp_path: Path) -> None:
    async with _processes(tmp_path, powershell_executable=sys.executable) as processes:
        script = "param(); Write-Output '中文 \"quoted\"'`"
        argv = processes._argv(
            CommandRequest(command=ShellCommand(profile_id="powershell", script=script), output_policy=OUTPUT)
        )
    assert argv[-4:-1] == ("-OutputFormat", "Text", "-Command")
    loader = argv[-1]
    assert loader.isascii() and '"' not in loader
    assert loader.index("try { [Console]::InputEncoding = [Console]::OutputEncoding") < loader.index(
        "} catch {}; $OutputEncoding = [System.Text.UTF8Encoding]::new($false);"
    )
    encoded = loader.split("FromBase64String('", 1)[1].split("')", 1)[0]
    assert base64.b64decode(encoded).decode() == script
    assert ". ([scriptblock]::Create([scriptblock]::Create(" in loader
    assert ".ToString() + [char]10 + [char]10 + 'if (-not $?) { exit 1 }'" in loader


@pytest.mark.skipif(sys.platform != "linux", reason="POSIX sessions with inherited pipes")
@pytest.mark.parametrize("overflow", ["retain", "fail"])
async def test_root_exit_settles_with_partial_output_when_a_pipe_stays_open(tmp_path, overflow):
    stop = tmp_path / "stop"
    child_script = (
        "import os,sys,time; deadline=time.monotonic()+10\n"
        "while time.monotonic()<deadline and not os.path.exists(sys.argv[1]): time.sleep(.02)"
    )
    root_script = (
        "import os,subprocess,sys; "
        f"subprocess.Popen([sys.executable, '-c', {child_script!r}, {str(stop)!r}], "
        "stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True); "
        "print('root output',flush=True); sys.exit(7)"
    )
    try:
        async with _processes(tmp_path) as processes:
            request = _request(root_script)
            if overflow == "fail":
                request = request.model_copy(
                    update={
                        "output_policy": EnvironmentOutputPolicy(
                            max_inline_bytes=8, max_output_bytes=8, overflow="fail"
                        )
                    }
                )
                with pytest.raises(EnvironmentError) as caught:
                    await asyncio.wait_for(processes.exec(request), timeout=3)
                assert caught.value.code == "environment_too_large"
                return
            result = await asyncio.wait_for(processes.exec(request), timeout=3)
            assert result.status.exit_code == 7
            assert result.output.stdout.inline == b"root output\n"
            assert result.output.stdout.produced_bytes is None
            assert result.output.stdout.observation_closed
            assert not result.output.stdout.content_complete
            assert result.output.stdout.reason == "connection_lost"
            assert result.output.stderr.content_complete
    finally:
        stop.touch()
