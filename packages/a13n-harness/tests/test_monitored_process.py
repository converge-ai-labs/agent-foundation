from __future__ import annotations

import asyncio
import re
import sys
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from a13n_harness import RunBindings
from a13n_harness._tool_execution import RunToolExecutions
from a13n_harness.environment import (
    EnvironmentAction,
    EnvironmentError,
    EnvironmentMount,
    EnvironmentPermissionSet,
)
from a13n_harness.environment.advanced import create_environment_runtime
from a13n_harness.environment.commands import ProcessStreamRead
from a13n_harness.environment.providers import BoundEnvironment
from a13n_harness.environment.retention import EnvironmentOutputCapture, EnvironmentOutputSegment
from a13n_harness.providers.environment.direct_local.configuration import (
    DirectLocalEnvironmentConfiguration,
    DirectLocalRootConfiguration,
    DirectLocalShellProfile,
)
from a13n_harness.tool_execution import ToolExecutionConfig
from a13n_harness.toolsets.process_manager import (
    _ProcessController,
    _validate_stream,
)
from a13n_harness.toolsets.shell import ShellToolset
from a13n_harness.toolsets.shell_observation import _project_stream

from .environment_helpers import DirectLocalSource

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.skipif(sys.platform == "win32", reason="Direct Local process groups require POSIX"),
]


@pytest.fixture(autouse=True)
def _fast_process_watch(monkeypatch: pytest.MonkeyPatch) -> None:
    from a13n_harness.providers.environment.direct_local import processes as dl_processes
    from a13n_harness.toolsets import process_manager

    real_sleep = asyncio.sleep

    class _FastAsyncio:
        def __getattr__(self, name: str) -> Any:
            return getattr(asyncio, name)

        async def sleep(self, delay: float, result: Any = None) -> Any:
            return await real_sleep(min(delay, 0.002), result=result)

    fast = _FastAsyncio()
    monkeypatch.setattr(process_manager, "asyncio", fast)
    monkeypatch.setattr(dl_processes, "asyncio", fast)


_PROCESS_ID = re.compile(r"^process-[0-9a-f]{4}-[1-9][0-9]*$")


class _Steering:
    def __init__(self) -> None:
        self.notifications: list[tuple[str, str, tuple[str, ...]]] = []
        self.notified = asyncio.Event()

    async def notify(
        self,
        message: str,
        *,
        source: str,
        references: tuple[str, ...],
    ) -> str:
        self.notifications.append((message, source, references))
        self.notified.set()
        return f"notification-{len(self.notifications)}"

    async def discard_notifications(self, *, source: str, references: tuple[str, ...]) -> None:
        self.notifications[:] = [notice for notice in self.notifications if notice[1:] != (source, references)]


class _ToolDeps:
    def __init__(self) -> None:
        self._steering = _Steering()
        self._tool_executions = RunToolExecutions()
        self._tool_executions.config = ToolExecutionConfig(mode="auto", foreground_wait_seconds=0)

    async def _spill_tool_result(self, data: bytes, *, suffix: str) -> None:
        del data, suffix
        return None


def _ctx(wait_seconds: float = 0) -> Any:
    events = []

    async def emit(event) -> None:
        events.append(event)

    deps = _ToolDeps()
    deps._tool_executions.config = ToolExecutionConfig(mode="auto", foreground_wait_seconds=wait_seconds)
    return SimpleNamespace(deps=deps, emit=emit, events=events, tool_call_id=None)


@asynccontextmanager
async def _bound_process_environment(
    root: Path,
    operations: frozenset[EnvironmentAction] | None = None,
) -> AsyncGenerator[BoundEnvironment]:
    runtime = create_environment_runtime(
        mounts={
            "local": EnvironmentMount(
                source=DirectLocalSource(
                    DirectLocalEnvironmentConfiguration(
                        root=DirectLocalRootConfiguration(path=root),
                        shell_profiles=(
                            DirectLocalShellProfile(
                                profile_id="default",
                                executable=Path("/bin/sh"),
                            ),
                        ),
                        allowed_executables=frozenset({Path(sys.executable).resolve()}),
                        terminate_grace_seconds=0.02,
                    ),
                    environment_id="run-process-test",
                ),
                permission_ceiling=EnvironmentPermissionSet(
                    operations=frozenset(EnvironmentAction) if operations is None else operations,
                ),
                working_directory="/",
            )
        },
        default_mount="local",
    )
    instance = RunBindings.embedded().instance
    async with runtime.bind(
        thread_id="thread-test",
        run_id="run-test",
        instance=instance,
        host_refs={},
    ) as environment:
        await runtime._activate()
        yield environment


async def test_shell_exec_returns_no_id_for_quick_completion_and_run_id_for_live_process(
    tmp_path: Path,
) -> None:
    async with _bound_process_environment(tmp_path) as environment:
        toolset = ShellToolset(environment)
        ctx = _ctx()

        quick = await toolset.shell_exec(_ctx(2), "printf quick")
        live = await toolset.shell_exec(ctx, "printf ready; sleep 30")

        assert quick["ok"] is True
        assert "process_id" not in quick
        assert quick["stdout"]["text"] == "quick"
        assert quick["stdout"]["next_offset"] == 5
        assert live["ok"] is True
        process_id = cast(str, live["process_id"])
        assert _PROCESS_ID.fullmatch(process_id)
        assert live["status"]["phase"] not in {
            "exited",
            "signaled",
            "timed_out",
            "cancelled",
            "failed",
        }

        stopped = await toolset.shell_signal(ctx, process_id, "kill")
        final = await toolset.shell_wait(
            ctx,
            process_id,
            stdout_offset=live["stdout"]["next_offset"],
            stderr_offset=live["stderr"]["next_offset"],
            timeout_seconds=2,
        )
        assert stopped["ok"] is True
        assert set(stopped) == {"ok", "process_id", "accepted", "stdin_open", "status"}
        assert final["ok"] is True
        await toolset.close()


async def test_shell_input_and_signal_mutate_without_returning_output(tmp_path: Path) -> None:
    async with _bound_process_environment(tmp_path) as environment:
        toolset = ShellToolset(environment)
        ctx = _ctx()
        started = await toolset.shell_exec(
            ctx,
            'IFS= read -r value; printf "got:%s" "$value"',
        )
        process_id = cast(str, started["process_id"])

        written = await toolset.shell_input(ctx, process_id, "hello\n", close_stdin=True)
        final = await toolset.shell_wait(
            ctx,
            process_id,
            stdout_offset=0,
            stderr_offset=0,
            timeout_seconds=2,
        )

        assert written["ok"] is True
        assert written["accepted_bytes"] == len(b"hello\n")
        assert written["stdin_open"] is False
        assert set(written) == {"ok", "process_id", "accepted_bytes", "stdin_open", "status"}
        assert final["stdout"]["text"] == "got:hello"
        await toolset.close()


async def test_cancellation_during_admission_settles_original_process(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with _bound_process_environment(tmp_path) as environment:
        controller = _ProcessController(environment)
        started, publish = asyncio.Event(), asyncio.Event()
        original_start = environment.processes.start
        calls = 0

        async def blocked_start(*args, **kwargs):
            nonlocal calls
            calls += 1
            result = await original_start(*args, **kwargs)
            started.set()
            await publish.wait()
            return result

        monkeypatch.setattr(environment.processes, "start", blocked_start)
        request = ShellToolset._command_request(
            "sleep 30", cwd=None, environment=None, execution_timeout_seconds=None, keep_stdin_open=True
        )
        task = asyncio.create_task(controller.start(request, alias=None, yield_time_seconds=30))
        await started.wait()
        task.cancel()
        await asyncio.sleep(0)
        assert not task.done()
        task.cancel()
        publish.set()
        result = await task
        assert calls == 1
        entry = controller._entries[result["process_id"]]
        assert entry.model_visible.is_set()
        await controller.close()
        assert (await environment.processes.inspect(entry.handle)).status.phase == "running"


def test_output_projection_reports_retention_omission_without_false_advancement() -> None:
    capture = EnvironmentOutputCapture(
        kind="retained",
        producer_complete=False,
        content_complete=False,
        produced_bytes=12,
        captured_bytes=7,
        dropped_bytes=5,
        available_start=5,
        available_end=12,
    )
    stream = ProcessStreamRead(
        chunks=(EnvironmentOutputSegment(start_offset=5, data=b"retained"[:7]),),
        next_cursor=None,
        capture=capture,
    )

    _validate_stream(stream, requested_offset=0)
    projected = _project_stream(
        stream,
        requested_offset=0,
        data=b"ret",
        full_page_bytes=7,
    )

    assert projected["requested_offset"] == 0
    assert projected["start_offset"] == 5
    assert projected["next_offset"] == 8
    assert projected["available_start"] == 5
    assert projected["available_end"] == 12
    assert projected["omitted_before_bytes"] == 5
    assert projected["content_complete"] is False
    assert projected["text"] == "ret"


def test_output_validation_rejects_noncontiguous_provider_page() -> None:
    capture = EnvironmentOutputCapture(
        kind="retained",
        producer_complete=False,
        content_complete=True,
        produced_bytes=8,
        captured_bytes=8,
        dropped_bytes=0,
        available_start=0,
        available_end=8,
    )
    malformed = ProcessStreamRead(
        chunks=(EnvironmentOutputSegment(start_offset=1, data=b"invalid"),),
        next_cursor=None,
        capture=capture,
    )

    with pytest.raises(EnvironmentError) as error:
        _validate_stream(malformed, requested_offset=0)
    assert error.value.code == "environment_provider_failure"


async def test_invented_alias_does_not_start_process_and_valid_interactive_flow_still_works(
    tmp_path: Path,
) -> None:
    async with _bound_process_environment(tmp_path) as environment:
        toolset = ShellToolset(environment)
        ctx = _ctx()
        try:
            first = await toolset.shell_exec(_ctx(1), "printf ordinary")
            assert first["ok"] and first["stdout"]["text"] == "ordinary"
            invalid = await toolset.shell_exec(ctx, "cat", alias="shell-smoke-input")
            assert not invalid["ok"]
            assert invalid["error"]["code"] == "environment_selection_invalid"
            assert invalid["error"]["details"]["field"] == "alias"
            assert "not a process label" in invalid["error"]["details"]["hint"]
            assert "process_id" not in invalid
            assert not toolset._process_controller._entries

            started = await toolset.shell_exec(ctx, "cat; printf 'stdin: EOF' >&2")
            assert started["ok"]
            ref = started["process_id"]
            inspected = await toolset.shell_inspect(ctx, ref)
            assert inspected["ok"]
            written = await toolset.shell_input(ctx, ref, "hello\\n", close_stdin=True)
            assert written["ok"]
            final = await toolset.shell_wait(ctx, ref, timeout_seconds=2)
            assert final["ok"]
            assert final["status"]["exit_code"] == 0
            assert final["stdout"]["text"] == "hello\\n"
            assert final["stderr"]["text"] == "stdin: EOF"
        finally:
            await toolset.close()


async def test_input_close_permission_is_checked_before_writing(tmp_path: Path, monkeypatch) -> None:
    from a13n_harness.providers.environment.direct_local.processes import LocalProcessManager

    writes = []
    original = LocalProcessManager.write_stdin

    async def observe_write(self, handle, data, **kwargs):
        writes.append(data)
        return await original(self, handle, data, **kwargs)

    monkeypatch.setattr(LocalProcessManager, "write_stdin", observe_write)
    operations = frozenset(EnvironmentAction) - {EnvironmentAction.PROCESS_CLOSE_STDIN}
    async with _bound_process_environment(tmp_path, operations) as environment:
        toolset = ShellToolset(environment)
        request = ShellToolset._command_request(
            "cat",
            cwd=None,
            environment=None,
            execution_timeout_seconds=None,
            keep_stdin_open=True,
        )
        started = await toolset._process_controller.start(request, alias=None, yield_time_seconds=0)
        result = await toolset.shell_input(_ctx(), started["process_id"], "not-written", close_stdin=True)
        assert not result["ok"]
        assert result["error"]["code"] == "environment_denied"
        assert writes == []
        await toolset.close()
