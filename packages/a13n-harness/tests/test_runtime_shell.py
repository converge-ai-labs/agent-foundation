"""Runtime-owned Shell commands survive foreground and logical Run closure."""

import asyncio
import json
import sys
from pathlib import Path

import pytest
from a13n_harness import AgentSpec, HarnessBuilder, RunBindings
from a13n_harness.capabilities import ToolExecutionCapability
from a13n_harness.environment import DynamicEnvironmentCapability, DynamicEnvironmentConfiguration
from a13n_harness.providers.environment.direct_local.configuration import (
    DirectLocalEnvironmentConfiguration,
    DirectLocalRootConfiguration,
    DirectLocalShellProfile,
)
from a13n_harness.tool_execution import ToolExecutionConfig, ToolExecutionRuntime
from a13n_harness.tools import InvocationPolicyCapability, InvocationPolicyDecision
from pydantic_ai.messages import ToolReturnPart
from pydantic_ai.models.function import DeltaToolCall, FunctionModel

from .environment_helpers import DirectLocalSource

pytestmark = [pytest.mark.anyio, pytest.mark.skipif(sys.platform == "win32", reason="POSIX shell fixture")]


@pytest.fixture(autouse=True)
def _fast_process_polling(monkeypatch):
    from a13n_harness.providers.environment.direct_local import processes as dl_processes
    from a13n_harness.toolsets import process_manager

    real_sleep = asyncio.sleep

    class _FastAsyncio:
        def __getattr__(self, name):
            return getattr(asyncio, name)

        async def sleep(self, delay, result=None):
            if delay > 0.002:
                delay = 0.002
            return await real_sleep(delay, result=result)

    fast = _FastAsyncio()
    monkeypatch.setattr(process_manager, "asyncio", fast)
    monkeypatch.setattr(dl_processes, "asyncio", fast)
    original_observe = process_manager._ProcessController._observe_owned

    async def _fast_observe_owned(self, entry, *, wait_seconds, **kwargs):
        if wait_seconds == 1:
            wait_seconds = 0.05
        return await original_observe(self, entry, wait_seconds=wait_seconds, **kwargs)

    monkeypatch.setattr(process_manager._ProcessController, "_observe_owned", _fast_observe_owned)


def source(root, **configuration):
    configuration.setdefault("terminate_grace_seconds", 0.02)
    return DirectLocalSource(
        DirectLocalEnvironmentConfiguration(
            root=DirectLocalRootConfiguration(path=root),
            shell_profiles=(DirectLocalShellProfile(profile_id="default", executable=Path("/bin/sh")),),
            **configuration,
        ),
        environment_id="runtime-shell",
    )


def executable(calls, results, *, capabilities=(), wait_seconds=0, mode="auto"):
    index = 0

    async def model(messages, info):
        nonlocal index
        returns = [part.content for message in messages for part in message.parts if isinstance(part, ToolReturnPart)]
        if index > 0:
            results.append(returns[-1])
        if index == len(calls):
            yield "done"
            return
        name, arguments = calls[index]
        index += 1
        yield {0: DeltaToolCall(name=name, json_args=json.dumps(arguments), tool_call_id=f"call-{index}")}

    return HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=model),
        capabilities=(
            DynamicEnvironmentCapability(DynamicEnvironmentConfiguration()),
            ToolExecutionCapability(ToolExecutionConfig(mode=mode, foreground_wait_seconds=wait_seconds)),
            *capabilities,
        ),
    )


def bindings(runtime, **kwargs):
    async def allow(invocation, metadata, *, context):
        return InvocationPolicyDecision.allow()

    return RunBindings.embedded(
        tool_execution=runtime, capabilities=(InvocationPolicyCapability(evaluator=allow),), **kwargs
    )


@pytest.mark.parametrize(
    ("code", "dispatch_stage"),
    [
        ("environment_unavailable", "pre_dispatch"),
    ],
)
async def test_owned_start_rejection_only_preserves_uncertain_effects(tmp_path, monkeypatch, code, dispatch_stage):
    from a13n_harness.environment import EnvironmentError
    from a13n_harness.environment.process_recovery import EnvdProcessState, current_process_checkpoint
    from a13n_harness.toolsets.process_manager import _ProcessController

    starts = []

    async def reject_start(self, request, **kwargs):
        starts.append(request.command.script)
        checkpoint = current_process_checkpoint()
        assert checkpoint is not None
        await checkpoint(
            EnvdProcessState(
                device_id="device",
                session_id="session",
                generation=1,
                start_operation_id="op-start",
                output_policy=request.output_policy,
            )
        )
        details = {} if dispatch_stage is None else {"dispatch_stage": dispatch_stage}
        raise EnvironmentError("Start rejected", code=code, details=details)

    monkeypatch.setattr(_ProcessController, "_admit", reject_start)
    runtime = ToolExecutionRuntime()
    results = []
    try:
        async with asyncio.timeout(10):
            result = await executable(
                [("shell_exec", {"command": "touch must-not-replay"})], results, wait_seconds=60
            ).run("start", environment=source(tmp_path), bindings=bindings(runtime))
            assert result.output_or_raise() == "done"
            (record,) = await runtime.summarize(result.thread_id)
            saved = await runtime.result(result.thread_id, record.execution_id)
            assert saved.shell.process.start_operation_id == "op-start"
            assert starts == ["touch must-not-replay"]
            assert not (tmp_path / "must-not-replay").exists()
            if dispatch_stage == "pre_dispatch" and code != "environment_unknown_outcome":
                assert record.terminal
                assert results[0]["ok"] is False
                assert results[0]["error"]["code"] == code
                assert results[0]["error"]["outcome_known"] is True
                assert results[0]["error"]["details"]["dispatch_stage"] == "pre_dispatch"
                assert results[0].get("type") != "tool_execution_receipt"
            else:
                assert record.status == "running"
                assert record.completed_at is None
                assert results[0]["type"] == "tool_execution_receipt"
    finally:
        await runtime.close()


@pytest.mark.parametrize("mode", ["auto"])
async def test_shell_survives_run_close_and_next_run_controls_original_process(tmp_path, mode):
    runtime = ToolExecutionRuntime()
    first_results, next_results = [], []
    try:
        async with asyncio.timeout(15):
            first = await executable(
                [("shell_exec", {"command": "printf ready; touch ready.flag; read line; printf 'done:%s' \"$line\""})],
                first_results,
                mode=mode,
            ).run("start", environment=source(tmp_path), bindings=bindings(runtime))
            assert first.output_or_raise() == "done"
            receipt = first_results[0]
            assert receipt["type"] == "tool_execution_receipt"
            execution_id = receipt["execution_id"]
            thread_id = first.state.thread_id
            while runtime.resource(thread_id, execution_id) is None or not (tmp_path / "ready.flag").exists():
                record = await runtime.info(thread_id, execution_id)
                assert not record.terminal, record
                await asyncio.sleep(0.002)
            assert (await runtime.info(thread_id, execution_id)).status == "running"
            assert runtime.resource("other-thread", execution_id) is None
            second = await executable(
                [
                    ("shell_info", {"process_id": execution_id}),
                    ("shell_wait", {"process_id": execution_id, "timeout_seconds": 0}),
                    ("shell_input", {"process_id": execution_id, "data": "accepted\n"}),
                ],
                next_results,
            ).run("continue", previous_state=first.state, environment=source(tmp_path), bindings=bindings(runtime))
            assert second.output_or_raise() == "done"
            assert next_results[0]["status"]["phase"] == "running", next_results
            assert next_results[1]["stdout"]["text"] == "ready", next_results
            assert next_results[2]["accepted_bytes"] == len("accepted\n"), next_results
            settled = await runtime.wait(thread_id, execution_id)
            assert settled.record.status == "succeeded", settled
            assert settled.result["status"]["exit_code"] == 0
            assert settled.result["stdout"]["text"] == "readydone:accepted"
            assert runtime.resource(thread_id, execution_id) is None
            assert len(await runtime.summarize(thread_id)) == 1
    finally:
        await runtime.close()


async def start_live(runtime, root, *, environment=None):
    results = []
    first = await executable(
        [("shell_exec", {"command": "printf ready; read line; printf '%s' \"$line\""})], results
    ).run("start", environment=source(root) if environment is None else environment, bindings=bindings(runtime))
    execution_id = results[0]["execution_id"]
    async with asyncio.timeout(10):
        while runtime.resource(first.thread_id, execution_id) is None:
            record = await runtime.info(first.thread_id, execution_id)
            assert not record.terminal, record
            await asyncio.sleep(0.002)
    return first, execution_id, runtime.resource(first.thread_id, execution_id)


async def test_changed_target_cannot_control_retained_process(tmp_path):
    from contextlib import asynccontextmanager

    from a13n_harness.environment import EnvironmentMount

    guarded = []

    @asynccontextmanager
    async def record_admission(action):
        guarded.append(action)
        yield

    runtime = ToolExecutionRuntime()
    other = tmp_path / "other"
    other.mkdir()
    try:
        first, execution_id, _resource = await start_live(runtime, tmp_path)
        results = []
        await executable([("shell_input", {"process_id": execution_id, "data": "rejected\n"})], results).run(
            "wrong target",
            previous_state=first.state,
            environment=EnvironmentMount(source=source(other), operation_guard=record_admission, working_directory="/"),
            bindings=bindings(runtime),
        )
        assert results[0]["ok"] is False, results
        assert results[0]["error"]["code"] == "environment_stale_mount"
        assert guarded == []
        assert (await runtime.info(first.thread_id, execution_id)).status == "running"
    finally:
        await runtime.close()


async def test_current_permissions_reject_input_before_any_bytes(tmp_path, monkeypatch):
    from a13n_harness.environment import EnvironmentAction, EnvironmentMount, EnvironmentPermissionSet
    from a13n_harness.environment.advanced import create_environment_runtime
    from a13n_harness.providers.environment.direct_local.processes import LocalProcessManager

    runtime = ToolExecutionRuntime()
    try:
        first, execution_id, _resource = await start_live(runtime, tmp_path)
        writes = []
        original = LocalProcessManager.write_stdin

        async def observe(self, handle, data, **kwargs):
            writes.append(data)
            return await original(self, handle, data, **kwargs)

        monkeypatch.setattr(LocalProcessManager, "write_stdin", observe)
        environment = create_environment_runtime(
            mounts={
                "local": EnvironmentMount(
                    source=source(tmp_path),
                    permission_ceiling=EnvironmentPermissionSet(
                        operations=frozenset(EnvironmentAction) - {EnvironmentAction.PROCESS_CLOSE_STDIN}
                    ),
                    working_directory="/",
                )
            },
            default_mount="local",
        )
        results = []
        await executable(
            [("shell_input", {"process_id": execution_id, "data": "forbidden\n", "close_stdin": True})], results
        ).run("denied", previous_state=first.state, bindings=bindings(runtime, environment=environment))
        assert results[0]["error"]["code"] == "environment_denied", results
        assert writes == []
    finally:
        await runtime.close()


async def test_cancel_waits_for_direct_local_child_cleanup(tmp_path):
    import os

    runtime = ToolExecutionRuntime()
    results = []
    try:
        first = await executable(
            [
                ("shell_exec", {"command": "(trap '' TERM; echo $$ > ready; sleep 60) & echo $! > child.pid; wait"}),
                ("shell_exec", {"command": "read line"}),
            ],
            results,
        ).run(
            "start children",
            environment=source(tmp_path, terminate_grace_seconds=0.05),
            bindings=bindings(runtime),
        )
        async with asyncio.timeout(5):
            while not (tmp_path / "child.pid").exists() or not (tmp_path / "ready").exists():
                await asyncio.sleep(0.002)
        child = int((tmp_path / "child.pid").read_text())
        execution_id = results[0]["execution_id"]
        await runtime.cancel(first.thread_id, execution_id)
        settled = await runtime.wait(first.thread_id, execution_id, timeout_seconds=15)
        assert settled.record.status == "cancelled", settled
        assert runtime.resource(first.thread_id, execution_id) is None
        assert (await runtime.info(first.thread_id, results[1]["execution_id"])).status == "running"
        with pytest.raises(ProcessLookupError):
            os.kill(child, 0)
    finally:
        await runtime.close()
