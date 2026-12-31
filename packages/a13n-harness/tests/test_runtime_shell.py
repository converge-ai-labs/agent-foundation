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
from a13n_harness.toolsets.process_manager import _ProcessController
from a13n_harness.toolsets.shell import ShellToolset
from pydantic_ai import ToolReturn
from pydantic_ai.messages import ToolReturnPart
from pydantic_ai.models.function import DeltaToolCall, FunctionModel

from .environment_helpers import DirectLocalSource
from .test_monitored_process import _bound_process_environment, _ctx

pytestmark = [pytest.mark.anyio, pytest.mark.skipif(sys.platform == "win32", reason="POSIX shell fixture")]


@pytest.fixture(autouse=True)
def _fast_shell_observation(monkeypatch: pytest.MonkeyPatch) -> None:
    from a13n_harness.toolsets import process_manager

    monkeypatch.setattr(process_manager, "_OWNED_OBSERVATION_WAIT_SECONDS", 0.02)
    monkeypatch.setattr(process_manager, "_OBSERVATION_RETRY_BASE_SECONDS", 0.005)


@pytest.fixture
async def status_controller(tmp_path):
    async with _bound_process_environment(tmp_path) as environment:
        controller = _ProcessController(environment)
        try:
            yield controller
        finally:
            await controller.close()


async def _start_blocked_process(controller):
    request = ShellToolset._command_request(
        "read release", cwd=None, environment=None, execution_timeout_seconds=None, keep_stdin_open=True
    )
    started = await controller.start(request, alias="local", yield_time_seconds=0)
    return controller._entry(started["process_id"])


async def _poll_status(controller, entry):
    return await controller._observe_owned(
        entry, stdout_offset=0, stderr_offset=0, wait_seconds=0, max_inline_bytes=1024
    )


async def test_internal_shell_status_is_deduplicated_per_process_and_attempt(status_controller):
    controller = status_controller
    first = await _start_blocked_process(controller)
    second = await _start_blocked_process(controller)
    ctx = _ctx()

    for _ in range(2):
        async with controller.active_run(ctx):
            for entry in (first, first, second, second):
                await _poll_status(controller, entry)

    assert [(event.process_id, event.phase, event.exit_code) for event in ctx.events] == [
        (first.process_id, "running", None),
        (second.process_id, "running", None),
    ] * 2


@pytest.mark.parametrize("cancel_delivery", [False, True])
async def test_internal_shell_status_can_retry_after_unsuccessful_delivery(status_controller, cancel_delivery):
    controller = status_controller
    entry = await _start_blocked_process(controller)
    ctx = _ctx()
    delivered = ctx.emit
    delivery_started = asyncio.Event()

    async def fail_delivery(event):
        delivery_started.set()
        if cancel_delivery:
            await asyncio.Future()
        raise RuntimeError("status delivery failed")

    async with controller.active_run(ctx):
        ctx.emit = fail_delivery
        if cancel_delivery:
            async with asyncio.TaskGroup() as tasks:
                poll = tasks.create_task(_poll_status(controller, entry))
                await asyncio.wait_for(delivery_started.wait(), timeout=5)
                poll.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await poll
        else:
            with pytest.raises(RuntimeError, match="status delivery failed"):
                await _poll_status(controller, entry)
        assert entry.last_emitted_status is None

        ctx.emit = delivered
        await _poll_status(controller, entry)
        await _poll_status(controller, entry)

    assert [(event.phase, event.exit_code) for event in ctx.events] == [("running", None)]


@pytest.mark.parametrize("callback_first", [False, True])
async def test_explicit_shell_status_and_completion_callback_remain_independent(
    status_controller, monkeypatch, callback_first
):
    controller = status_controller
    ctx = _ctx()
    original_watch = controller._watch
    release_watch = asyncio.Event()

    async def gated_watch(entry):
        await release_watch.wait()
        await original_watch(entry)

    monkeypatch.setattr(controller, "_watch", gated_watch)
    async with controller.active_run(ctx):
        entry = await _start_blocked_process(controller)
        await _poll_status(controller, entry)
        for _ in range(2):
            await controller.wait(entry.process_id, stdout_offset=0, stderr_offset=0, timeout_seconds=0)
        await _poll_status(controller, entry)
        assert [(event.phase, event.callback) for event in ctx.events] == [("running", False)] * 4

        await controller.write_input(entry.process_id, data="go\n", close_stdin=True)
        await controller._environment.processes.wait(entry.handle, condition="initial_terminal", timeout_seconds=5)
        if callback_first:
            release_watch.set()
            await asyncio.wait_for(entry.watcher, timeout=5)
        await _poll_status(controller, entry)
        await _poll_status(controller, entry)
        if not callback_first:
            release_watch.set()
            await asyncio.wait_for(entry.watcher, timeout=5)

    assert [(event.phase, event.exit_code, event.callback) for event in ctx.events[4:]] == [
        ("exited", 0, callback_first),
        ("exited", 0, not callback_first),
    ]


def source(root, **configuration):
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
    return RunBindings.embedded(tool_execution=runtime, **kwargs)


@pytest.mark.parametrize(
    ("code", "dispatch_stage"),
    [
        ("environment_unavailable", "pre_dispatch"),
        ("environment_timeout", "dispatched"),
        ("environment_unknown_outcome", None),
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


@pytest.mark.parametrize("mode", ["inline", "auto"])
async def test_shell_survives_run_close_and_next_run_controls_original_process(tmp_path, mode):
    runtime = ToolExecutionRuntime()
    first_results, next_results = [], []
    try:
        async with asyncio.timeout(15):
            first = await executable(
                [("shell_exec", {"command": "printf ready; read line; printf 'done:%s' \"$line\""})],
                first_results,
                mode=mode,
            ).run("start", environment=source(tmp_path), bindings=bindings(runtime))
            assert first.output_or_raise() == "done"
            receipt = first_results[0]
            assert receipt["type"] == "tool_execution_receipt"
            execution_id = receipt["execution_id"]
            thread_id = first.state.thread_id
            while runtime.resource(thread_id, execution_id) is None:
                record = await runtime.info(thread_id, execution_id)
                assert not record.terminal, record
                await asyncio.sleep(0.01)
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


@pytest.mark.parametrize("selection", ["only", "default", "alias", "cwd"])
async def test_inline_foreground_only_target_does_not_handoff(tmp_path, selection):
    from a13n_harness.environment import EnvironmentAction, EnvironmentMount, EnvironmentPermissionSet
    from a13n_harness.environment.advanced import create_environment_runtime

    foreground = tmp_path / "foreground"
    foreground.mkdir()
    mounts = {
        "3d_engine.v2": EnvironmentMount(
            source=source(foreground),
            permission_ceiling=EnvironmentPermissionSet(operations=frozenset({EnvironmentAction.SHELL_EXEC})),
        )
    }
    if selection != "only":
        process = tmp_path / "process"
        process.mkdir()
        mounts["process"] = EnvironmentMount(source=source(process))
    environment = create_environment_runtime(
        mounts=mounts, default_mount="process" if selection in {"alias", "cwd"} else "3d_engine.v2"
    )
    arguments = {"command": "sleep 0.05; printf finished"}
    if selection == "alias":
        arguments["alias"] = "3d_engine.v2"
    elif selection == "cwd":
        arguments.update(alias="3d_engine.v2", cwd=foreground.as_posix())
    runtime = ToolExecutionRuntime()
    results = []
    try:
        first = await executable([("shell_exec", arguments)], results, mode="inline").run(
            "foreground", bindings=bindings(runtime, environment=environment)
        )
        assert results[0]["stdout"]["text"] == "finished", results
        records = await runtime.summarize(first.thread_id)
        assert len(records) == 1
        assert records[0].status == "succeeded" and not records[0].foreground_released
    finally:
        await runtime.close()


@pytest.mark.parametrize("change", ["add", "replace"])
async def test_shell_routes_to_live_mount_after_runtime_admission(tmp_path, monkeypatch, change):
    from a13n_harness.environment import EnvironmentAction, EnvironmentMount, EnvironmentPermissionSet
    from a13n_harness.environment.advanced import create_environment_runtime

    original, live = tmp_path / "original", tmp_path / "live"
    original.mkdir()
    live.mkdir()
    (original / "marker").write_text("original")
    (live / "marker").write_text("live")
    original_mount = EnvironmentMount(source=source(original))
    live_mount = EnvironmentMount(
        source=source(live),
        permission_ceiling=EnvironmentPermissionSet(operations=frozenset({EnvironmentAction.SHELL_EXEC})),
    )
    initial_name = "other" if change == "add" else "target"
    environment = create_environment_runtime(mounts={initial_name: original_mount}, default_mount=initial_name)
    runtime = ToolExecutionRuntime()

    async def change_mount(record, *, sequential):
        assert record.tool_name == "shell_exec"
        assert record.status == "queued"
        if change == "add":
            await environment.mount("target", live_mount)
        else:
            await environment.replace("target", live_mount)

    monkeypatch.setattr(runtime, "before_dispatch", change_mount)
    results = []
    try:
        async with asyncio.timeout(10):
            result = await executable(
                [("shell_exec", {"command": "cat marker", "alias": "target"})],
                results,
                wait_seconds=5,
                mode="inline",
            ).run("route shell", bindings=bindings(runtime, environment=environment))
        assert result.output_or_raise() == "done"
        (response,) = results
        assert isinstance(response, dict) and response["ok"] is True, response
        assert response["stdout"]["text"] == "live"
    finally:
        await runtime.close()


async def test_inline_quick_shell_returns_final_result(tmp_path):
    (tmp_path / "output.txt").write_bytes(b"finished\nBearer fixture-value\n")
    runtime = ToolExecutionRuntime()
    results = []
    try:
        first = await executable(
            [("shell_exec", {"command": "cat output.txt"})], results, mode="inline", wait_seconds=5
        ).run("quick", environment=source(tmp_path), bindings=bindings(runtime))
        assert results[0]["stdout"]["text"] == "finished\nBearer [REDACTED]\n", results
        assert "process_id" not in results[0]
        records = await runtime.summarize(first.thread_id)
        assert len(records) == 1 and not records[0].foreground_released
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
            await asyncio.sleep(0.01)
    return first, execution_id, runtime.resource(first.thread_id, execution_id)


@pytest.mark.parametrize(("wait_tool", "immediate"), [("shell_wait", False), ("tool_execution_wait", True)])
async def test_steering_releases_control_wait_without_stopping_original_shell(
    tmp_path, monkeypatch, wait_tool, immediate
):
    from a13n_harness.capabilities.steering import steering_input_ids
    from a13n_harness.toolsets.process_manager import _ProcessController

    runtime = ToolExecutionRuntime()
    waiting = asyncio.Event()
    original_wait = _ProcessController.wait if wait_tool == "shell_wait" else runtime.wait

    async def observe(*args, **kwargs):
        if kwargs.get("timeout_seconds") == 30:
            waiting.set()
        return await original_wait(*args, **kwargs)

    try:
        async with asyncio.timeout(10):
            first, execution_id, resource = await start_live(runtime, tmp_path)
            if wait_tool == "shell_wait":
                monkeypatch.setattr(_ProcessController, "wait", observe)
            else:
                monkeypatch.setattr(runtime, "wait", observe)
            arguments = {
                "process_id" if wait_tool == "shell_wait" else "execution_id": execution_id,
                "timeout_seconds": 30,
            }
            results = []
            async with executable([(wait_tool, arguments)], results, mode="inline").stream(
                "wait", previous_state=first.state, environment=source(tmp_path), bindings=bindings(runtime)
            ) as stream:

                async def consume():
                    return [event async for event in stream]

                consumer = asyncio.create_task(consume())
                try:
                    await waiting.wait()
                    await stream.steer("continue now", input_id="guidance", immediate=immediate, best_effort=True)
                    if immediate:
                        await asyncio.wait_for(asyncio.shield(consumer), timeout=2)
                        assert steering_input_ids(stream.result.state.message_history) == ("guidance",)
                        status = results[0]["status"]
                        assert (status["phase"] if wait_tool == "shell_wait" else status) == "running"
                    else:
                        assert not consumer.done()
                    assert (await runtime.info(first.thread_id, execution_id)).status == "running"
                    await resource.controller.write_input(resource.process_id, "finished\n", close_stdin=False)
                    await consumer
                    if not immediate:
                        value = results[0]
                        if wait_tool == "tool_execution_wait":
                            value, header = value
                            assert header == f"Tool result · shell_exec · execution_id={execution_id} · succeeded"
                        assert value["status"]["phase"] == "exited"
                        assert value["stdout"]["text"] == "readyfinished"
                    settled = await runtime.wait(first.thread_id, execution_id)
                    assert settled.record.status == "succeeded"
                    assert settled.result["stdout"]["text"] == "readyfinished"
                    assert len(await runtime.summarize(first.thread_id)) == 1
                finally:
                    consumer.cancel()
                    await asyncio.gather(consumer, return_exceptions=True)
    finally:
        await runtime.close()


async def test_retained_controls_use_current_guard_and_ceiling(tmp_path, monkeypatch):
    from contextlib import asynccontextmanager

    from a13n_harness.environment import EnvironmentAction, EnvironmentError, EnvironmentMount, EnvironmentPermissionSet
    from a13n_harness.providers.environment.direct_local.processes import LocalProcessManager

    guarded, writes = [], []
    inflight = 0
    original_write = LocalProcessManager.write_stdin

    async def observe_write(self, handle, data, **kwargs):
        writes.append(data)
        return await original_write(self, handle, data, **kwargs)

    monkeypatch.setattr(LocalProcessManager, "write_stdin", observe_write)

    @asynccontextmanager
    async def deny_input(action):
        nonlocal inflight
        guarded.append(action)
        if action == EnvironmentAction.PROCESS_WRITE_STDIN:
            raise EnvironmentError("Input denied by current Host.", code="environment_denied")
        inflight += 1
        try:
            yield
        except EnvironmentError as exc:
            if action == EnvironmentAction.PROCESS_INSPECT or exc.details.get("dispatch_stage") == "pre_dispatch":
                inflight -= 1
            raise
        else:
            inflight -= 1

    def environment(*, denied=frozenset(), guard=None):
        return EnvironmentMount(
            source=source(tmp_path),
            permission_ceiling=EnvironmentPermissionSet(operations=frozenset(EnvironmentAction) - denied),
            operation_guard=guard,
        )

    runtime = ToolExecutionRuntime()
    try:
        first, execution_id, resource = await start_live(
            runtime, tmp_path, environment=environment(denied={EnvironmentAction.PROCESS_KILL})
        )
        results = []
        await executable(
            [("shell_input", {"process_id": execution_id, "data": "forbidden\n", "close_stdin": True})], results
        ).run(
            "denied", previous_state=first.state, environment=environment(guard=deny_input), bindings=bindings(runtime)
        )
        assert results[0]["error"]["code"] == "environment_denied", results
        assert EnvironmentAction.PROCESS_WRITE_STDIN in guarded
        assert EnvironmentAction.PROCESS_CLOSE_STDIN in guarded
        assert writes == []
        assert inflight == 0
        # Run A's ceiling cannot veto a control newly authorized by Run B.
        await executable([("shell_signal", {"process_id": execution_id, "signal": "kill"})], results).run(
            "kill", previous_state=first.state, environment=environment(), bindings=bindings(runtime)
        )
        assert results[-1]["accepted"], results
        async with asyncio.timeout(10):
            final = await runtime.wait(first.thread_id, execution_id)
        assert final.record.status == "succeeded", final
        assert resource._closed and not resource.controller._entries
    finally:
        await runtime.close()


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
            environment=EnvironmentMount(source=source(other), operation_guard=record_admission),
            bindings=bindings(runtime),
        )
        assert results[0]["ok"] is False, results
        assert results[0]["error"]["code"] == "environment_stale_mount"
        assert guarded == []
        assert (await runtime.info(first.thread_id, execution_id)).status == "running"
    finally:
        await runtime.close()


async def test_retained_wait_does_not_block_input(tmp_path):
    from a13n_harness.environment import EnvironmentAction

    runtime = ToolExecutionRuntime()
    try:
        first, execution_id, resource = await start_live(runtime, tmp_path)
        # Exercise simultaneous controls on the same exact process. A wait lease
        # must not serialize the input that allows the command to terminate.
        environment = resource.controller._environment
        waiting = asyncio.Event()

        async def wait():
            async with environment.authorize_retained_process(
                resource.identity,
                backing_identity=resource.backing_identity,
                actions=frozenset(
                    {
                        EnvironmentAction.PROCESS_WAIT,
                        EnvironmentAction.PROCESS_READ_OUTPUT,
                        EnvironmentAction.PROCESS_INSPECT,
                    }
                ),
                alias=None,
                timeout_seconds=10,
            ):
                waiting.set()
                return await runtime.call_resource(
                    first.thread_id, execution_id, {"operation": "wait", "timeout_seconds": 10}
                )

        waiter = asyncio.create_task(wait())
        async with asyncio.timeout(2):
            await waiting.wait()
        async with asyncio.timeout(2):
            async with environment.authorize_retained_process(
                resource.identity,
                backing_identity=resource.backing_identity,
                actions=frozenset({EnvironmentAction.PROCESS_WRITE_STDIN, EnvironmentAction.PROCESS_INSPECT}),
                alias=None,
                timeout_seconds=0,
            ):
                await runtime.call_resource(
                    first.thread_id, execution_id, {"operation": "input", "data": "unblocked\n"}
                )
            observed = await waiter
        assert observed["stdout"]["text"] == "readyunblocked"
        assert (await runtime.wait(first.thread_id, execution_id)).record.status == "succeeded"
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


@pytest.mark.parametrize("mode", ["inline", "auto"])
async def test_codeact_shell_calls_return_native_results_without_nested_executions(tmp_path, monkeypatch, mode):
    from a13n_harness.capabilities import CodeActCapability
    from a13n_harness.codeact.state import CodeActStateOwner
    from a13n_harness.environment.dynamic import _DynamicEnvironmentRunCapability
    from a13n_harness.toolsets.codeact import CodeActPolicyToolset, CodeActToolPolicy

    original = _DynamicEnvironmentRunCapability._toolset_for_current_environment

    def enabled(self, ctx):
        return CodeActPolicyToolset(
            wrapped=original(self, ctx),
            policy=CodeActToolPolicy(tools={name: True for name in ("shell_exec", "shell_input", "shell_wait")}),
        )

    monkeypatch.setattr(_DynamicEnvironmentRunCapability, "_toolset_for_current_environment", enabled)
    runtime = ToolExecutionRuntime()
    results = []
    try:
        first = await executable(
            [
                (
                    "run_code",
                    {
                        "code": (
                            'started = await shell_exec(command="read line; printf %s \\"$line\\"")\n'
                            'await shell_input(process_id=started["process_id"], data="nested\\n")\n'
                            'finished = await shell_wait(process_id=started["process_id"], timeout_seconds=5)\n'
                            'finished["stdout"]["text"]'
                        )
                    },
                )
            ],
            results,
            capabilities=(CodeActCapability(),),
            mode=mode,
        ).run("nested", environment=source(tmp_path), bindings=bindings(runtime, codeact_state=CodeActStateOwner()))
        records = await runtime.summarize(first.thread_id)
        if mode == "inline":
            assert results[0] == "nested"
            assert not records[0].foreground_released
        else:
            async with asyncio.timeout(10):
                settled = await runtime.wait(first.thread_id, results[0]["execution_id"])
            assert settled.record.status == "succeeded", settled
            assert settled.result.return_value == "nested", settled.result
        assert len(records) == 1 and records[0].tool_name == "run_code"
    finally:
        await runtime.close()


def test_direct_local_default_termination_grace(tmp_path):
    assert (
        DirectLocalEnvironmentConfiguration(
            root=DirectLocalRootConfiguration(path=tmp_path),
        ).terminate_grace_seconds
        == 5.0
    )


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
                await asyncio.sleep(0.01)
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


async def test_cancel_during_admission_starts_once_then_terminates(tmp_path, monkeypatch):
    from a13n_harness.toolsets.process_manager import _ProcessController

    admitted, publish = asyncio.Event(), asyncio.Event()
    entries = []
    original = _ProcessController._admit

    async def delayed(self, *args, **kwargs):
        entry = await original(self, *args, **kwargs)
        entries.append((self, entry))
        admitted.set()
        await publish.wait()
        return entry

    monkeypatch.setattr(_ProcessController, "_admit", delayed)
    runtime = ToolExecutionRuntime()
    results = []
    try:
        first = await executable([("shell_exec", {"command": "read line"})], results).run(
            "start", environment=source(tmp_path), bindings=bindings(runtime)
        )
        await asyncio.wait_for(admitted.wait(), 5)
        execution_id = results[0]["execution_id"]
        await runtime.cancel(first.thread_id, execution_id)
        await runtime.cancel(first.thread_id, execution_id)
        publish.set()
        async with asyncio.timeout(10):
            settled = await runtime.wait(first.thread_id, execution_id)
        assert settled.record.status == "cancelled", settled
        assert len(entries) == 1
        assert not entries[0][0]._entries
    finally:
        publish.set()
        await runtime.close()


@pytest.mark.parametrize(
    ("operation", "code"),
    [
        ("wait", "environment_unavailable"),
        ("wait", "environment_denied"),
        ("read_output", "environment_reference_stale"),
    ],
)
async def test_shell_observation_failure_does_not_kill_native_process(tmp_path, monkeypatch, operation, code):
    import os

    from a13n_harness.environment.models import EnvironmentError
    from a13n_harness.providers.environment.direct_local.processes import LocalProcessManager

    fail = asyncio.Event()
    original = getattr(LocalProcessManager, operation)
    target = None
    failures = 0

    async def failed_observation(self, handle, **kwargs):
        nonlocal target, failures
        if target is None:
            target = handle
        if handle == target:
            await fail.wait()
            failures += 1
            raise EnvironmentError("Observation failed", code=code, details={"dispatch_stage": "pre_dispatch"})
        return await original(self, handle, **kwargs)

    monkeypatch.setattr(LocalProcessManager, operation, failed_observation)
    runtime = ToolExecutionRuntime()
    results = []
    try:
        first = await executable(
            [
                ("shell_exec", {"command": "echo $$ > first.pid; read line"}),
                ("shell_exec", {"command": "read line"}),
            ],
            results,
        ).run("two shells", environment=source(tmp_path), bindings=bindings(runtime))
        async with asyncio.timeout(5):
            while not (tmp_path / "first.pid").exists():
                await asyncio.sleep(0.01)
        pid = int((tmp_path / "first.pid").read_text())
        fail.set()
        settled = await runtime.wait(first.thread_id, results[0]["execution_id"], timeout_seconds=5)
        assert settled.record.status == "succeeded", settled
        assert isinstance(settled.result, ToolReturn)
        assert settled.result.metadata["a13n.system-failure"] is True
        assert settled.result.return_value["ok"] is False
        error = settled.result.return_value["error"]
        assert (error["code"], error["outcome_known"]) == (code, False)
        assert error["details"]["dispatch_stage"] == "dispatched"
        assert "before repeating" in error["details"]["hint"]
        assert failures == (4 if code == "environment_unavailable" else 1)
        assert (await runtime.info(first.thread_id, results[1]["execution_id"])).status == "running"
        # The sibling keeps the provider scope alive. Observation failure alone cannot kill its process.
        os.kill(pid, 0)
    finally:
        fail.set()
        await runtime.close()


async def test_shell_settles_only_after_output_capture_closes(tmp_path, monkeypatch):
    from a13n_harness.providers.environment.direct_local.processes import LocalProcessManager

    cleanup_started, cleanup_release = asyncio.Event(), asyncio.Event()
    original = LocalProcessManager._cleanup_group

    async def delayed_cleanup(self, pid):
        cleanup_started.set()
        await cleanup_release.wait()
        return await original(self, pid)

    monkeypatch.setattr(LocalProcessManager, "_cleanup_group", delayed_cleanup)
    runtime = ToolExecutionRuntime()
    results = []
    try:
        first = await executable([("shell_exec", {"command": "printf exited"})], results).run(
            "capture", environment=source(tmp_path), bindings=bindings(runtime)
        )
        await asyncio.wait_for(cleanup_started.wait(), 5)
        execution_id = results[0]["execution_id"]
        assert (await runtime.info(first.thread_id, execution_id)).status == "running"
        cleanup_release.set()
        async with asyncio.timeout(10):
            settled = await runtime.wait(first.thread_id, execution_id)
        assert settled.record.status == "succeeded", settled
        assert settled.result["stdout"]["text"] == "exited"
        assert settled.result["stdout"]["observation_closed"]
        assert settled.result["stderr"]["observation_closed"]
    finally:
        cleanup_release.set()
        await runtime.close()


@pytest.mark.parametrize("failure_at", ["delta", "final"])
async def test_owned_shell_reads_deltas_but_materializes_final_result_from_origin(tmp_path, monkeypatch, failure_at):
    from a13n_harness.environment.models import EnvironmentError
    from a13n_harness.providers.environment.direct_local.processes import LocalProcessManager
    from a13n_harness.toolsets.shell_observation import ShellObservation

    original = LocalProcessManager.read_output
    offsets, observations = [], []
    observed_tail = asyncio.Event()
    failed = False

    async def read(self, handle, **kwargs):
        nonlocal failed
        offset = kwargs.get("stdout_start_offset")
        offsets.append(offset)
        if not failed and (
            (failure_at == "delta" and offset == 5) or (failure_at == "final" and offset == 0 and len(offsets) > 1)
        ):
            failed = True
            raise EnvironmentError("Transient output failure", code="environment_unavailable")
        return await original(self, handle, **kwargs)

    def observe(value):
        assert isinstance(value, ShellObservation)
        observations.append(value)
        if value.stdout.start_offset == 5:
            observed_tail.set()

    monkeypatch.setattr(LocalProcessManager, "read_output", read)
    runtime = ToolExecutionRuntime()
    monkeypatch.setattr(runtime, "observe_resource", observe)
    results = []
    try:
        first = await executable([("shell_exec", {"command": "printf first; read line; printf last"})], results).run(
            "capture", environment=source(tmp_path), bindings=bindings(runtime)
        )
        await asyncio.wait_for(observed_tail.wait(), 5)
        assert offsets[:2] == [0, 5]
        assert observations[1].stdout.data == b""
        execution_id = results[0]["execution_id"]
        from a13n_harness.toolsets.shell_control import ShellControl

        await runtime.call_resource(
            first.thread_id, execution_id, ShellControl(operation="input", data="done\n").model_dump(mode="json")
        )
        settled = await runtime.wait(first.thread_id, execution_id, timeout_seconds=5)
        assert settled.record.status == "succeeded"
        assert settled.result["stdout"]["text"] == "firstlast"
        assert offsets[-1] == 0
        assert failed == (failure_at is not None)
        if failure_at == "delta":
            assert offsets[:3] == [0, 5, 5]
        if failure_at == "final":
            assert offsets[-2:] == [0, 0]
    finally:
        await runtime.close()


@pytest.mark.parametrize(
    ("operation", "code"),
    [("wait", "environment_timeout"), ("read_output", "environment_unavailable")],
)
async def test_shell_transient_observation_preserves_original_control(tmp_path, monkeypatch, operation, code):
    from a13n_harness.environment.models import EnvironmentError
    from a13n_harness.providers.environment.direct_local.processes import LocalProcessManager
    from a13n_harness.toolsets.shell_control import ShellControl

    original = getattr(LocalProcessManager, operation)
    failed, recovered = asyncio.Event(), asyncio.Event()
    handles = []

    async def transient(self, handle, **kwargs):
        handles.append(handle)
        if not failed.is_set():
            failed.set()
            raise EnvironmentError("Transient observation failure", code=code)
        try:
            result = await original(self, handle, **kwargs)
        except EnvironmentError as exc:
            # A live process normally times out its bounded terminal wait.
            if operation == "wait" and exc.code == "environment_timeout":
                recovered.set()
            raise
        recovered.set()
        return result

    monkeypatch.setattr(LocalProcessManager, operation, transient)
    runtime = ToolExecutionRuntime()
    results = []
    try:
        first = await executable(
            [("shell_exec", {"command": 'echo started >> starts; read line; printf %s "$line"'})], results
        ).run("start", environment=source(tmp_path), bindings=bindings(runtime))
        execution_id = results[0]["execution_id"]
        await asyncio.wait_for(recovered.wait(), 5)
        assert (await runtime.info(first.thread_id, execution_id)).status == "running"
        assert runtime.resource(first.thread_id, execution_id) is not None
        response = await runtime.call_resource(
            first.thread_id, execution_id, ShellControl(operation="input", data="done\n").model_dump(mode="json")
        )
        assert response["accepted_bytes"] == 5
        settled = await runtime.wait(first.thread_id, execution_id, timeout_seconds=5)
        assert settled.result["ok"] and settled.result["stdout"]["text"] == "done"
        assert len(handles) >= 2 and all(handle == handles[0] for handle in handles)
        assert (tmp_path / "starts").read_text() == "started\n"
    finally:
        await runtime.close()


async def test_shell_cancel_interrupts_observation_backoff(tmp_path, monkeypatch):
    import os

    from a13n_harness.environment.models import EnvironmentError
    from a13n_harness.providers.environment.direct_local.processes import LocalProcessManager
    from a13n_harness.toolsets import process_manager

    monkeypatch.setattr(process_manager, "_OBSERVATION_RETRY_BASE_SECONDS", 5.0)

    fail, failed = asyncio.Event(), asyncio.Event()
    observations = 0

    async def unavailable(self, handle, **kwargs):
        nonlocal observations
        await fail.wait()
        observations += 1
        failed.set()
        raise EnvironmentError("Observation unavailable", code="environment_unavailable")

    monkeypatch.setattr(LocalProcessManager, "read_output", unavailable)
    runtime = ToolExecutionRuntime()
    results = []
    try:
        first = await executable([("shell_exec", {"command": "echo $$ > pid; read line"})], results).run(
            "start", environment=source(tmp_path), bindings=bindings(runtime)
        )
        async with asyncio.timeout(5):
            while not (tmp_path / "pid").exists():
                await asyncio.sleep(0.01)
        pid = int((tmp_path / "pid").read_text())
        fail.set()
        await asyncio.wait_for(failed.wait(), 5)
        execution_id = results[0]["execution_id"]
        await runtime.cancel(first.thread_id, execution_id)
        settled = await runtime.wait(first.thread_id, execution_id, timeout_seconds=5)
        assert settled.record.status == "cancelled"
        assert observations == 1
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)
    finally:
        fail.set()
        await runtime.close()


async def test_supported_deadline_preserves_nonzero_exit_as_shell_result(tmp_path):
    runtime = ToolExecutionRuntime()
    results = []
    try:
        outcome = await executable(
            [("shell_exec", {"command": "exit 1", "execution_timeout_seconds": 5})],
            results,
            wait_seconds=5,
        ).run("run", environment=source(tmp_path), bindings=bindings(runtime))
        assert outcome.output_or_raise() == "done"
        assert results[0]["ok"] is True
        assert results[0]["status"]["exit_code"] == 1
        assert "error" not in results[0]
    finally:
        await runtime.close()


async def test_kill_does_not_wait_for_backpressured_stdin(status_controller, monkeypatch):
    from a13n_harness.environment.models import EnvironmentError
    from a13n_harness.providers.environment.direct_local.processes import LocalProcessManager

    controller = status_controller
    request = ShellToolset._command_request(
        "exec sleep 30", cwd=None, environment=None, execution_timeout_seconds=None, keep_stdin_open=True
    )
    started = await controller.start(request, alias="local", yield_time_seconds=0)
    writing = asyncio.Event()
    write_stdin = LocalProcessManager.write_stdin

    async def observe_write(*args, **kwargs):
        writing.set()
        return await write_stdin(*args, **kwargs)

    monkeypatch.setattr(LocalProcessManager, "write_stdin", observe_write)
    task = asyncio.create_task(controller.write_input(started["process_id"], "x" * (1024 * 1024), close_stdin=True))
    try:
        await asyncio.wait_for(writing.wait(), timeout=2)
        assert not task.done()
        signaled = await asyncio.wait_for(controller.signal(started["process_id"], "kill"), timeout=2)
        assert signaled["accepted"]
        assert signaled["stdin_open"] is False
        with pytest.raises(EnvironmentError) as caught:
            await asyncio.wait_for(task, timeout=2)
        assert caught.value.code == "environment_conflict"
        assert "accepted_bytes" in caught.value.details
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def test_late_snapshot_cannot_reopen_stdin_or_revert_cleanup(status_controller):
    controller = status_controller
    entry = await _start_blocked_process(controller)
    running = entry.latest
    await controller.write_input(entry.process_id, "", close_stdin=True)
    controller._adopt_info(entry, running)
    assert entry.latest.stdin_open is False

    completed = await controller._environment.processes.wait(entry.handle, condition="tree_cleaned", timeout_seconds=3)
    controller._adopt_info(entry, completed)
    controller._adopt_info(
        entry, completed.model_copy(update={"status": completed.status.model_copy(update={"cleanup": "pending"})})
    )
    assert entry.latest.status.cleanup == "complete"


async def test_shell_reads_complete_utf8_character_from_one_byte_native_pages(status_controller, monkeypatch):
    from a13n_harness.providers.environment.direct_local.processes import LocalProcessManager

    controller = status_controller
    request = ShellToolset._command_request(
        "read release; printf '🧪X'", cwd=None, environment=None, execution_timeout_seconds=None, keep_stdin_open=True
    )
    started = await controller.start(request, alias="local", yield_time_seconds=0)
    pid = started["process_id"]
    entry = controller._entry(pid)
    await controller.write_input(pid, "\n", close_stdin=True)
    await controller._environment.processes.wait(entry.handle, condition="tree_cleaned", timeout_seconds=3)
    read_output = LocalProcessManager.read_output

    async def read_one_byte(self, handle, *, policy, **kwargs):
        return await read_output(self, handle, policy=policy.model_copy(update={"max_inline_bytes": 1}), **kwargs)

    monkeypatch.setattr(LocalProcessManager, "read_output", read_one_byte)
    page = await controller.wait(pid, stdout_offset=0, stderr_offset=0, timeout_seconds=0)
    assert page["stdout"]["text"] == "🧪"
    assert page["stdout"]["next_offset"] == 4
    assert page["stdout"]["content_complete"] is False
    tail = await controller.wait(pid, stdout_offset=4, stderr_offset=0, timeout_seconds=0)
    assert tail["stdout"]["text"] == "X"
    assert tail["stdout"]["next_offset"] == tail["stdout"]["available_end"] == 5
