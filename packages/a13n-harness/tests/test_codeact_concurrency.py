"""Retained runners preserve explicit ordering without joining unrelated background work."""

import asyncio
import json
from unittest.mock import AsyncMock

import pytest
from a13n_harness import HarnessBuilder, RunBindings
from a13n_harness._tool_execution import TOOL_EXECUTION_METADATA_KEY
from a13n_harness.capabilities import CodeActCapability, CodeActConfig
from a13n_harness.capabilities.tool_execution import ToolExecutionCapability
from a13n_harness.codeact.runtime import CodeActRunState
from a13n_harness.codeact.state import CodeActStateOwner
from a13n_harness.tool_execution import ToolExecutionConfig, ToolExecutionRuntime
from pydantic_ai import Tool
from pydantic_ai.agent.spec import AgentSpec
from pydantic_ai.models.function import DeltaToolCall, FunctionModel
from pydantic_ai.tool_manager import ToolManager

from .test_codeact import _codeact_tools, _local_environment, _tool_returns

pytestmark = pytest.mark.anyio


def _runner_args(tmp_path, runner, code):
    if runner == "run_code":
        return {"code": code}
    path = tmp_path / "check.codeact.py"
    path.write_text("async def main(inputs):\n    " + code + "\n")
    return {"path": "/workspace/check.codeact.py"}


@pytest.mark.parametrize(("runner", "global_sequential"), [("run_program", True)])
async def test_post_receipt_runner_only_joins_explicit_thread_ordering(tmp_path, runner, global_sequential):
    runtime = ToolExecutionRuntime()
    entered, finish, checked = asyncio.Event(), asyncio.Event(), asyncio.Event()
    requests = 0
    receipt = None
    args = _runner_args(tmp_path, runner, "return await marker()" if runner == "run_program" else "await marker()")

    async def background() -> str:
        entered.set()
        await finish.wait()
        return "server stopped"

    async def marker() -> int:
        checked.set()
        return 42

    async def model(messages, info):
        nonlocal requests, receipt
        requests += 1
        if requests == 1:
            yield {0: DeltaToolCall(name="background", tool_call_id="background", json_args="{}")}
        elif requests == 2:
            receipt = _tool_returns(messages, "background")[-1].content
            assert receipt["type"] == "tool_execution_receipt"
            await entered.wait()
            yield {0: DeltaToolCall(name=runner, tool_call_id="check", json_args=json.dumps(args))}
        else:
            prior = next(record for record in runtime.active if record.tool_name == "background")
            assert prior.status == "running" and prior.foreground_released
            if global_sequential:
                pending = next(record for record in runtime.active if record.tool_name == runner)
                assert pending.status == "queued"
                assert not checked.is_set()
            else:
                await asyncio.wait_for(checked.wait(), 5)
            yield "independent work selected"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=model),
        capabilities=(
            CodeActCapability(),
            ToolExecutionCapability(ToolExecutionConfig(mode="auto", foreground_wait_seconds=0)),
            _codeact_tools(
                Tool(background, metadata={TOOL_EXECUTION_METADATA_KEY: "owned"}), marker, allowed=("marker",)
            ),
        ),
    )
    try:
        with ToolManager.parallel_execution_mode("sequential" if global_sequential else "parallel"):
            result = await executable.run(
                "start a server then check it",
                bindings=RunBindings.embedded(
                    tool_execution=runtime, codeact_state=CodeActStateOwner(), environment=_local_environment(tmp_path)
                ),
            )
        assert result.output_or_raise() == "independent work selected"
        finish.set()
        await runtime.join()
        records = await runtime.summarize(result.thread_id)
        assert {record.status for record in records} == {"succeeded"}
        assert checked.is_set()
        assert len(records) == 2
    finally:
        finish.set()
        await runtime.close()


async def test_cross_step_busy_inline_restart_preserves_the_active_feed():
    runtime = ToolExecutionRuntime()
    entered, finish = asyncio.Event(), asyncio.Event()
    requests = 0

    async def hold() -> int:
        entered.set()
        await finish.wait()
        return 41

    async def execution(call_id):
        records = await runtime.summarize(thread_id)
        record = next(record for record in records if record.tool_call_id == call_id)
        return await runtime.wait(thread_id, record.execution_id, timeout_seconds=5)

    async def model(messages, info):
        nonlocal requests
        requests += 1
        if requests == 1:
            code, restart = "saved = await hold()\nsaved", False
        elif requests == 2:
            await asyncio.wait_for(entered.wait(), 5)
            code, restart = "saved = 0", True
        elif requests == 3:
            busy = await execution("code-2")
            assert busy.record.status == "failed"
            assert json.loads(busy.record.error)["error"]["inline_state"] == "unchanged"
            assert "Wait for its active execution" in json.loads(busy.record.error)["error"]["message"]
            assert not (await execution_without_wait("code-1")).terminal
            finish.set()
            assert (await execution("code-1")).result.return_value == 41
            code, restart = "saved + 1", False
        else:
            assert (await execution("code-3")).result.return_value == 42
            yield "bindings preserved"
            return
        yield {
            0: DeltaToolCall(
                name="run_code",
                tool_call_id=f"code-{requests}",
                json_args=json.dumps({"code": code, "restart": restart}),
            )
        }

    async def execution_without_wait(call_id):
        return next(record for record in await runtime.summarize(thread_id) if record.tool_call_id == call_id)

    from a13n_harness import HarnessState

    previous = HarnessState.new()
    thread_id = previous.thread_id
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=model),
        capabilities=(
            CodeActCapability(),
            ToolExecutionCapability(ToolExecutionConfig(mode="auto", foreground_wait_seconds=0)),
            _codeact_tools(hold, allowed=("hold",)),
        ),
    )
    try:
        result = await executable.run(
            "busy restart",
            previous_state=previous,
            bindings=RunBindings.embedded(tool_execution=runtime, codeact_state=CodeActStateOwner()),
        )
        assert result.output_or_raise() == "bindings preserved"
    finally:
        finish.set()
        await runtime.close()


@pytest.mark.parametrize("mode", ["parallel", "limited", "global", "barrier"])
async def test_monty_tasks_wait_for_first_host_result_with_ordering_limits(mode):
    state = CodeActRunState(CodeActConfig(max_concurrency=1 if mode == "limited" else 2))
    first_result = asyncio.Event()
    first_started = asyncio.Event()
    second_started = asyncio.Event()
    signal_admitted = asyncio.Event()
    signal_started = asyncio.Event()
    marker = asyncio.Event()
    order = []
    ordinals = iter((1, 2, 3))
    released: list[int] = []

    async def admit(name):
        if name == "signal":
            signal_admitted.set()
        return next(ordinals)

    async def release(ordinal):
        released.append(ordinal)

    async def dispatch(name, kwargs, ordinal, argument_bytes):
        order.append(name)
        if name == "first":
            first_started.set()
            await first_result.wait()
        elif name == "second":
            second_started.set()
            await marker.wait()
        else:
            signal_started.set()
            marker.set()
        return name

    code = """
import asyncio
async def one():
    return await first()
async def two():
    return await second()
a = asyncio.create_task(one())
b = asyncio.create_task(two())
done, pending = await asyncio.wait([a, b], return_when=asyncio.FIRST_COMPLETED, timeout=5)
print("first wait settled")
count = len(done)
await signal()
await asyncio.wait(pending)
[count, a.result(), b.result()]
"""
    task = asyncio.create_task(
        state.execute_program(
            code,
            script_name="wait.codeact.py",
            inputs={},
            dispatch=dispatch,
            admit=admit,
            prepare_args=AsyncMock(return_value=0),
            release=release,
            valid_names={"first", "second", "signal"},
            sequential_names={"second"} if mode == "barrier" else set(),
            global_sequential=mode == "global",
        )
    )
    try:
        await asyncio.wait_for(first_started.wait(), 5)
        if mode == "parallel":
            await asyncio.wait_for(second_started.wait(), 5)
            first_result.set()
        else:
            assert not second_started.is_set()
            first_result.set()
            await asyncio.wait_for(second_started.wait(), 5)
            await asyncio.wait_for(signal_admitted.wait(), 5)
            # In limited, global, and barrier modes, signal must wait for second to finish.
            assert not signal_started.is_set()
            assert 1 in released
            marker.set()
        result = await asyncio.wait_for(task, 5)
        assert result.completed.output == [1, "first", "second"]
        assert result.printed == "first wait settled\n"
        assert order == ["first", "second", "signal"]
        assert sorted(released) == [1, 2, 3]
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await state.close()
