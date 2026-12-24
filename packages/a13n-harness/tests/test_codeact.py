from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest
from a13n_harness import (
    AgentDefinition,
    AgentIdentityRef,
    AgentInstanceContext,
    HarnessBuilder,
    HarnessEvent,
    HarnessExtensionEvent,
    RunBindings,
    SubagentDefinition,
)
from a13n_harness.capabilities import (
    CodeActCapability,
    CodeActConfig,
    SubagentCapability,
)
from a13n_harness.codeact.runtime import CodeActRunState, InlineSessionBusyError
from a13n_harness.environment import (
    EnvironmentAction,
    EnvironmentFileRef,
    EnvironmentMount,
    EnvironmentPermissionSet,
)
from a13n_harness.environment.advanced import (
    EmptyEnvironmentRuntime,
    create_environment_runtime,
)
from a13n_harness.providers.environment.direct_local.configuration import (
    DirectLocalEnvironmentConfiguration,
    DirectLocalRootConfiguration,
)
from a13n_harness.toolsets import (
    CodeActPolicyToolset,
    CodeActToolPolicy,
)
from pydantic_ai import Tool, ToolReturn
from pydantic_ai.agent.spec import AgentSpec
from pydantic_ai.capabilities import AbstractCapability, Capability, HandleDeferredToolCalls, ToolSearch
from pydantic_ai.exceptions import CallDeferred
from pydantic_ai.messages import ModelMessage, ModelRequest, RetryPromptPart, ToolReturnPart
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, DeltaToolCalls, FunctionModel
from pydantic_ai.realtime import RealtimeModel
from pydantic_ai.tools import DeferredToolRequests, DeferredToolResults
from pydantic_ai.toolsets import FunctionToolset

from .environment_helpers import DirectLocalSource

pytestmark = pytest.mark.anyio


def _tool_returns(messages: list[ModelMessage], name: str) -> list[ToolReturnPart]:
    return [
        part
        for message in messages
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, ToolReturnPart) and part.tool_name == name
    ]


def _control_runner_timeout(monkeypatch: pytest.MonkeyPatch) -> Callable[[], None]:
    """Expire the real runner timeout only after the test reaches the callback under test."""
    import asyncio

    from a13n_harness.toolsets import codeact as runner_module

    deadline: asyncio.Timeout | None = None

    def timeout(_seconds: float) -> asyncio.Timeout:
        nonlocal deadline
        deadline = asyncio.timeout(None)
        return deadline

    def expire() -> None:
        assert deadline is not None
        deadline.reschedule(asyncio.get_running_loop().time())

    monkeypatch.setattr(
        runner_module,
        "asyncio",
        SimpleNamespace(timeout=timeout, CancelledError=asyncio.CancelledError, Event=asyncio.Event),
    )
    return expire


def _codeact_tools(*tools: Any, allowed: tuple[str, ...]) -> Capability[Any]:
    return Capability(
        toolsets=[
            CodeActPolicyToolset(
                wrapped=FunctionToolset(list(tools), id="test-tools"),
                policy=CodeActToolPolicy(tools={name: True for name in allowed}),
                reject_unknown_tools=True,
            )
        ],
        id="codeact-test-tools",
    )


def test_codeact_policy_detaches_and_freezes_tool_decisions() -> None:
    source = {"allowed": True}
    policy = CodeActToolPolicy(tools=source)

    source["allowed"] = False

    assert policy.allows("allowed") is True
    with pytest.raises(TypeError):
        policy.tools["allowed"] = False  # type: ignore[index]


def _local_environment(root: Path):
    provider = DirectLocalSource(
        DirectLocalEnvironmentConfiguration(
            root=DirectLocalRootConfiguration(path=root),
        ),
        environment_id="codeact-test",
    )
    return create_environment_runtime(
        mounts={
            "local": EnvironmentMount(
                source=provider,
                permission_ceiling=EnvironmentPermissionSet(operations=frozenset(EnvironmentAction)),
            )
        },
        default_mount="local",
    )


async def test_codeact_preserves_run_state_across_native_model_recovery() -> None:
    from a13n_harness import ModelRecoveryPolicy

    calls: list[int] = []
    requests = 0
    final_value = None

    def double(value: int) -> int:
        calls.append(value)
        return value * 2

    async def model(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str | DeltaToolCalls]:
        nonlocal requests, final_value
        requests += 1
        assert "run_code" in {tool.name for tool in info.function_tools}
        if requests == 1:
            code = "saved = await double(value=21)\nsaved"
        elif requests == 2:
            yield "partial answer"
            raise ConnectionResetError("stream disconnected")
        elif requests == 3:
            code = "saved + 1"
        else:
            final_value = _tool_returns(messages, "run_code")[-1].content
            yield "recovered"
            return
        yield {0: DeltaToolCall(name="run_code", json_args=json.dumps({"code": code}), tool_call_id=f"code-{requests}")}

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=model),
        capabilities=(CodeActCapability(), _codeact_tools(double, allowed=("double",))),
        model_recovery=ModelRecoveryPolicy(
            enabled=True, max_attempts=2, backoff_initial_seconds=0, backoff_max_seconds=0
        ),
    )
    result = await executable.run("start", bindings=RunBindings.embedded())
    assert result.output_or_raise() == "recovered"
    assert requests == 4
    assert calls == [21]
    assert final_value == 43


async def test_run_code_dispatches_eligible_tools_and_owns_inline_state() -> None:
    calls: list[int] = []
    descriptions: list[str] = []
    catalogs: list[str] = []
    observed_returns: list[Any] = []

    def double(value: int) -> int:
        """Double one integer."""
        calls.append(value)
        return value * 2

    def hidden() -> str:
        raise AssertionError("denied tool must not be callable from CodeAct")

    programs = (
        {"code": "saved = await double(value=4)\nsaved"},
        {"code": "saved + 1"},
        {"code": "saved = 3\nsaved", "restart": True},
        {"code": "saved + 1"},
    )

    async def model(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str | DeltaToolCalls]:
        runner = next(tool for tool in info.function_tools if tool.name == "run_code")
        descriptions.append(runner.description or "")
        catalogs.append(info.instructions or "")
        returns = _tool_returns(messages, "run_code")
        if returns:
            observed_returns[:] = [part.content for part in returns]
        if len(returns) < len(programs):
            yield {
                0: DeltaToolCall(
                    name="run_code",
                    json_args=json.dumps(programs[len(returns)]),
                    tool_call_id=f"code-{len(returns) + 1}",
                )
            }
        else:
            yield "done"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=model),
        capabilities=(
            _codeact_tools(double, hidden, allowed=("double",)),
            CodeActCapability(),
        ),
    )

    events: list[HarnessEvent] = []
    async with executable.stream("run", bindings=RunBindings.embedded()) as stream:
        async for item in stream:
            if isinstance(item, HarnessEvent):
                events.append(item)

    assert stream.result is not None
    assert stream.result.output_or_raise() == "done"
    assert calls == [4]
    assert observed_returns == [8, 9, 3, 4]
    assert len(set(descriptions)) == 1
    assert all("`double`" not in description for description in descriptions)
    assert all("`double`" in catalog and "hidden" not in catalog for catalog in catalogs)
    assert all(catalog.count("CodeAct callable host tools.") == 1 for catalog in catalogs)
    payload_types = [
        item.event.payload["type"]
        for item in events
        if isinstance(item.event, HarnessExtensionEvent) and item.event.kind == "diagnostic"
    ]
    assert payload_types.count("codeact_execution_started") == 4
    assert payload_types.count("codeact_execution_completed") == 4
    assert payload_types.count("codeact_tool_call_started") == 1
    assert payload_types.count("codeact_tool_call_completed") == 1


@pytest.mark.parametrize("gate", ["search", "capability"])
@pytest.mark.parametrize("runner", ["run_code", "run_program"])
async def test_codeact_deferred_tools_follow_discovery_and_loading(tmp_path: Path, gate: str, runner: str) -> None:
    effects: list[int] = []
    validated: list[int] = []
    requests = 0

    def double(value: int) -> int:
        effects.append(value)
        return value * 2

    def validate(ctx, value: int) -> None:
        assert ctx.tool_name == "double"
        validated.append(value)

    class ObserveDirectory(AbstractCapability):
        async def before_model_request(self, ctx, request_context):
            # Exercise the realtime instruction projection with the same prepared
            # manager and discovery state as the ordinary request.
            codeact = next(cap for cap in ctx.capabilities.values() if isinstance(cap, CodeActCapability))
            if gate == "capability" and requests < 2:
                assert "double" not in ctx.tools  # Unloaded Capabilities do not list their tools.
            else:
                assert ctx.tools["double"].defer_loading  # Discovery never clears the authored flag.
            live = await codeact._live_instructions(replace(ctx, model=Mock(spec=RealtimeModel)))
            assert ("`double`" in live) is (requests >= 2)
            assert "`load_capability`" not in live
            return request_context

    source = Capability(
        id="arithmetic",
        description="Double an integer",
        defer_loading=gate == "capability",
        toolsets=[
            CodeActPolicyToolset(
                FunctionToolset([Tool(double, defer_loading=gate == "search", args_validator=validate)]),
                CodeActToolPolicy(default=True),
            )
        ],
    )
    program = tmp_path / "double.codeact.py"
    program.write_text("async def main(inputs):\n    return await double(value=inputs['value'])\n")

    def invocation(value: str) -> dict[str, Any]:
        if runner == "run_code":
            return {"code": f"await double(value={value!r})"}
        return {"path": "double.codeact.py", "inputs": {"value": value}}

    discover = (
        ("search_tools", {"queries": ["double"]}) if gate == "search" else ("load_capability", {"id": "arithmetic"})
    )
    calls = [(runner, invocation("21")), discover, (runner, invocation("invalid")), (runner, invocation("21"))]

    async def model(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str | DeltaToolCalls]:
        nonlocal requests
        definitions = {tool.name: tool for tool in info.function_tools}
        for name in ("run_code", "run_program"):
            assert "`double`" not in (definitions[name].description or "")
        visible = (info.instructions or "") + str(messages)
        assert ("`double`" in visible) is (requests >= 2)
        index = requests
        requests += 1
        if index == len(calls):
            yield "done"
            return
        name, args = calls[index]
        yield {0: DeltaToolCall(name=name, json_args=json.dumps(args), tool_call_id=f"step-{index}")}

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=model),
        capabilities=(source, CodeActCapability(), ObserveDirectory(), ToolSearch(strategy="keywords")),
    )
    result = await executable.run("test", bindings=RunBindings.embedded(environment=_local_environment(tmp_path)))
    assert result.output_or_raise() == "done"
    returns = _tool_returns(result.all_messages(), runner)
    assert [part.outcome for part in returns] == ["failed", "failed", "success"]
    assert returns[-1].content == 42
    assert effects == [21]
    assert validated == [21]  # Invalid arguments never reach the custom validator or body.
    assert result.usage.tool_calls == 3  # Discovery, the successful nested tool, and its runner.


async def test_codeact_nested_deferral_uses_child_denial_and_root_handler() -> None:
    handler_calls: list[DeferredToolRequests] = []

    def deferred_action(value: int) -> int:
        raise CallDeferred({"value": value})

    async def handle_deferred(ctx: Any, requests: DeferredToolRequests) -> DeferredToolResults:
        del ctx
        handler_calls.append(requests)
        return DeferredToolResults(
            calls={request.tool_call_id: "handled by root" for request in requests.calls},
        )

    async def model(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str | DeltaToolCalls]:
        del info
        responses = [
            part
            for message in messages
            if isinstance(message, ModelRequest)
            for part in message.parts
            if isinstance(part, RetryPromptPart | ToolReturnPart) and part.tool_name == "run_code"
        ]
        if not responses:
            yield {
                0: DeltaToolCall(
                    name="run_code",
                    json_args=json.dumps({"code": "await deferred_action(value=7)"}),
                    tool_call_id="code-deferred",
                )
            }
        elif isinstance(responses[-1], RetryPromptPart) or responses[-1].outcome == "failed":
            yield "child recovered"
        else:
            yield str(responses[-1].content)

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=model),
        capabilities=(
            _codeact_tools(deferred_action, allowed=("deferred_action",)),
            CodeActCapability(),
            HandleDeferredToolCalls(handler=handle_deferred, id="root-deferred-handler"),
        ),
    )
    child_bindings = RunBindings(
        instance=AgentInstanceContext(
            identity=AgentIdentityRef(issuer="test", subject="child"),
            agent_instance_id="child-1",
            parent_agent_instance_id="parent-1",
            delegation_id="delegation-1",
        ),
        deferred_tools_supported=False,
        environment=EmptyEnvironmentRuntime(),
    )

    child_events: list[HarnessEvent] = []
    async with executable.stream("run", bindings=child_bindings) as child_stream:
        async for item in child_stream:
            if isinstance(item, HarnessEvent):
                child_events.append(item)

    assert child_stream.result is not None
    assert child_stream.result.output_or_raise() == "child recovered"
    assert handler_calls == []
    nested_results = [
        item.event.payload
        for item in child_events
        if isinstance(item.event, HarnessExtensionEvent)
        and item.event.kind == "diagnostic"
        and item.event.payload["type"] == "codeact_tool_call_completed"
    ]
    assert len(nested_results) == 1
    assert nested_results[0]["outcome"] == "failed"
    assert nested_results[0]["error_type"] == "ToolFailed"

    root_result = await executable.run("run", bindings=RunBindings.embedded())

    assert len(handler_calls) == 1
    assert "handled by root" in root_result.output_or_raise()


async def test_failed_inline_result_validation_discards_session_state(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reset_count = 0
    original_reset = CodeActRunState.reset_inline

    async def observe_reset(state: CodeActRunState) -> None:
        nonlocal reset_count
        reset_count += 1
        await original_reset(state)

    monkeypatch.setattr(CodeActRunState, "reset_inline", observe_reset)

    async def model(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str | DeltaToolCalls]:
        del info
        returns = _tool_returns(messages, "run_code")
        if not returns:
            yield {
                0: DeltaToolCall(
                    name="run_code",
                    json_args=json.dumps({"code": "saved = 3\n'123456789'"}),
                    tool_call_id="code-overflow",
                )
            }
        else:
            assert returns[-1].outcome == "failed"
            yield "reset" if reset_count > 0 else "retained"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=model),
        capabilities=(CodeActCapability(CodeActConfig(max_output_bytes=8)),),
    )
    result = await executable.run("test failed feed", bindings=RunBindings.embedded())

    assert result.output_or_raise() == "reset"
    assert reset_count >= 1


async def test_codeact_can_read_system_time() -> None:
    runner = "run_code"
    imports = "from datetime import date, datetime, timezone\nimport time\n"
    expression = (
        "{'time': time.time(), 'datetime': datetime.now(timezone.utc).timestamp(), 'date': date.today().isoformat()}"
    )
    arguments = {"code": imports + expression}

    async def model(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str | DeltaToolCalls]:
        del info
        if not _tool_returns(messages, runner):
            yield {0: DeltaToolCall(name=runner, json_args=json.dumps(arguments), tool_call_id="clock-1")}
        else:
            yield "done"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=model),
        capabilities=(CodeActCapability(),),
    )
    before_time = time.time()
    result = await executable.run("read system time", bindings=RunBindings.embedded())
    after_time = time.time()

    assert result.output_or_raise() == "done"
    returned = _tool_returns(result.all_messages(), runner)[0]
    assert returned.outcome == "success"
    assert isinstance(returned.content, dict)
    assert before_time <= returned.content["time"] <= after_time
    assert before_time <= returned.content["datetime"] <= after_time
    assert (
        datetime.fromtimestamp(before_time, UTC).date().isoformat()
        <= returned.content["date"]
        <= datetime.fromtimestamp(after_time, UTC).date().isoformat()
    )


@pytest.mark.parametrize(
    ("source", "config"),
    [
        pytest.param("while True:\n    pass", CodeActConfig(timeout_seconds=1), id="compute-timeout"),
        pytest.param("[0] * 10_000_000", CodeActConfig(max_memory_bytes=1024 * 1024), id="memory-limit"),
    ],
)
async def test_codeact_resource_failure_resets_inline_state(source: str, config: CodeActConfig) -> None:
    requests = 0

    async def model(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str | DeltaToolCalls]:
        nonlocal requests
        del info
        requests += 1
        if requests == 1:
            code = "saved = 42\n" + source
        elif requests == 2:
            assert _tool_returns(messages, "run_code")[-1].outcome == "failed"
            code = "retained = False\ntry:\n    saved\n    retained = True\nexcept NameError:\n    pass\nretained"
        else:
            assert _tool_returns(messages, "run_code")[-1].content is False
            yield "reset"
            return
        yield {
            0: DeltaToolCall(name="run_code", json_args=json.dumps({"code": code}), tool_call_id=f"limit-{requests}")
        }

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=model),
        capabilities=(CodeActCapability(config),),
    )
    result = await executable.run("test resource limits", bindings=RunBindings.embedded())

    assert result.output_or_raise() == "reset"
    assert requests == 3


async def test_inline_state_survives_many_individually_budgeted_feeds() -> None:
    calls = 0

    def increment(value: int) -> int:
        nonlocal calls
        calls += 1
        return value + 1

    async def model(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str | DeltaToolCalls]:
        del info
        returns = _tool_returns(messages, "run_code")
        if not returns:
            code = "saved = 42\nsaved"
        elif len(returns) < 7:
            # Each feed stays below max_tool_calls, but six feeds exceed Monty's
            # default 1000 cumulative external-call/future-resolution suspensions.
            code = "for i in range(100):\n    saved = await increment(value=saved)\nsaved"
        else:
            assert [part.content for part in returns] == [42, 142, 242, 342, 442, 542, 642]
            yield "done"
            return
        yield {
            0: DeltaToolCall(name="run_code", json_args=json.dumps({"code": code}), tool_call_id=f"feed-{len(returns)}")
        }

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=model),
        capabilities=(CodeActCapability(), _codeact_tools(increment, allowed=("increment",))),
    )
    result = await executable.run("keep inline state across feeds", bindings=RunBindings.embedded())

    assert result.output_or_raise() == "done"
    assert calls == 600


async def test_inline_delegation_gives_root_and_child_independent_codeact_runtimes() -> None:
    calls: list[tuple[str, int]] = []

    def parent_double(value: int) -> int:
        calls.append(("parent", value))
        return value * 2

    def child_double(value: int) -> int:
        calls.append(("child", value))
        return value * 2

    async def child_model(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str | DeltaToolCalls]:
        del info
        if not _tool_returns(messages, "run_code"):
            yield {
                0: DeltaToolCall(
                    name="run_code",
                    json_args='{"code":"child_value = await child_double(value=3)\\nchild_value"}',
                    tool_call_id="child-code-1",
                )
            }
        else:
            yield "child-done"

    child = AgentDefinition(
        agent=AgentSpec(),
        output_type=str,
        definition_id="codeact-child-v1",
        model=FunctionModel(stream_function=child_model),
        capabilities=(_codeact_tools(child_double, allowed=("child_double",)), CodeActCapability()),
    )

    async def parent_model(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str | DeltaToolCalls]:
        del info
        code_returns = _tool_returns(messages, "run_code")
        delegate_returns = _tool_returns(messages, "delegate")
        if not code_returns:
            yield {
                0: DeltaToolCall(
                    name="run_code",
                    json_args='{"code":"root_value = await parent_double(value=2)\\nroot_value"}',
                    tool_call_id="parent-code-1",
                )
            }
        elif not delegate_returns:
            yield {
                0: DeltaToolCall(
                    name="delegate",
                    json_args='{"subagent":"reviewer","prompt":"run child code"}',
                    tool_call_id="delegate-1",
                )
            }
        else:
            yield "parent-done"

    parent = AgentDefinition(
        agent=AgentSpec(),
        output_type=str,
        definition_id="codeact-parent-v1",
        model=FunctionModel(stream_function=parent_model),
        capabilities=(
            _codeact_tools(parent_double, allowed=("parent_double",)),
            CodeActCapability(),
            SubagentCapability(),
        ),
        subagents=(
            SubagentDefinition(
                name="reviewer",
                description="Run one bounded child task.",
                agent=child,
            ),
        ),
    )

    bindings = RunBindings(
        instance=AgentInstanceContext(
            identity=AgentIdentityRef(issuer="test", subject="parent"),
            agent_instance_id="parent-1",
        ),
        environment=EmptyEnvironmentRuntime(),
    )
    result = await HarnessBuilder().build(parent).run("start", bindings=bindings)

    assert result.output_or_raise() == "parent-done"
    assert calls == [("parent", 2), ("child", 3)]


async def test_run_program_budget_counts_user_inputs_without_private_binding(tmp_path: Path) -> None:
    from a13n_harness.codeact.values import bounded_json_size

    (tmp_path / "job.codeact.py").write_text(
        "async def main(inputs):\n    return len(inputs['payload'])\n", encoding="utf-8"
    )
    inputs = {"payload": "x" * (4096 - len('{"payload":""}'))}
    assert bounded_json_size(inputs, 4096) == 4096

    async def model(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str | DeltaToolCalls]:
        returned = _tool_returns(messages, "run_program")
        if not returned:
            yield {
                0: DeltaToolCall(
                    name="run_program",
                    json_args=json.dumps({"path": "job.codeact.py", "inputs": inputs}),
                    tool_call_id="boundary-program",
                )
            }
        else:
            assert returned[-1].outcome == "success"
            assert returned[-1].content == len(inputs["payload"])
            yield "done"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=model),
        # Four output bytes fit in the cumulative budget; the private wrapper would not.
        capabilities=(CodeActCapability(CodeActConfig(max_output_bytes=4100)),),
    )
    result = await executable.run(
        "run a program", bindings=RunBindings.embedded(environment=_local_environment(tmp_path))
    )
    assert result.output_or_raise() == "done"


async def test_run_program_unreadable_source_returns_tool_failure_and_continues() -> None:
    requests = 0

    async def model(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str | DeltaToolCalls]:
        nonlocal requests
        requests += 1
        if requests == 1:
            yield {
                0: DeltaToolCall(
                    name="run_program", json_args='{"path":"/missing.codeact.py"}', tool_call_id="program-1"
                )
            }
        else:
            returned = _tool_returns(messages, "run_program")[-1]
            assert returned.outcome == "failed"
            assert "CodeAct program could not be read" in str(returned.content)
            assert "Environment mount" in str(returned.content)
            yield "Recovered from missing program."

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=model),
        capabilities=(CodeActCapability(),),
    )
    result = await executable.run("run a program", bindings=RunBindings.embedded(environment=EmptyEnvironmentRuntime()))
    assert result.status == "completed"
    assert requests == 2


@pytest.mark.parametrize("runner", ["run_code", "run_program"])
@pytest.mark.parametrize(
    "source",
    [
        pytest.param("if True print('invalid')", id="syntax"),
        pytest.param("1 / 0", id="runtime"),
        pytest.param(
            "import asyncio\nawait asyncio.gather(*[view(file_path=p) for p in ['AGENTS.md']])",
            id="unavailable-tool",
        ),
        pytest.param("await double(value='invalid')", id="nested-validation"),
    ],
)
async def test_codeact_repeated_source_failures_do_not_exhaust_model_retries(
    tmp_path: Path, runner: str, source: str
) -> None:
    requests = 0
    calls: list[int] = []

    def double(value: int) -> int:
        calls.append(value)
        return value * 2

    async def model(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str | DeltaToolCalls]:
        nonlocal requests
        del info
        requests += 1
        if requests <= 3:
            code = source
        elif requests == 4:
            code = "await double(value=21)"
        else:
            returns = _tool_returns(messages, runner)
            assert [part.outcome for part in returns] == ["failed", "failed", "failed", "success"]
            assert returns[-1].content == 42
            assert not any(
                isinstance(part, RetryPromptPart)
                for message in messages
                if isinstance(message, ModelRequest)
                for part in message.parts
            )
            yield "recovered"
            return
        if runner == "run_code":
            arguments = {"code": code}
        else:
            lines = code.splitlines()
            lines[-1] = "return " + lines[-1]
            (tmp_path / "job.codeact.py").write_text(
                "async def main(inputs):\n" + "\n".join("    " + line for line in lines) + "\n",
                encoding="utf-8",
            )
            arguments = {"path": "job.codeact.py"}
        yield {0: DeltaToolCall(name=runner, json_args=json.dumps(arguments), tool_call_id=f"attempt-{requests}")}

    executable = HarnessBuilder().build(
        AgentSpec(retries={"tools": 0}),
        output_type=str,
        model=FunctionModel(stream_function=model),
        capabilities=(CodeActCapability(), _codeact_tools(double, allowed=("double",))),
    )
    result = await executable.run(
        "recover from source errors", bindings=RunBindings.embedded(environment=_local_environment(tmp_path))
    )

    assert result.output_or_raise() == "recovered"
    assert requests == 5
    assert calls == [21]


@pytest.mark.parametrize(
    ("runner", "arguments", "config"),
    [
        pytest.param("run_code", {"code": "'too long'"}, CodeActConfig(max_source_bytes=4), id="source-size"),
        pytest.param("run_program", {"path": "job.py"}, CodeActConfig(), id="program-suffix"),
        pytest.param(
            "run_program",
            {"path": "job.codeact.py", "inputs": {"value": "too long"}},
            CodeActConfig(max_output_bytes=4),
            id="program-input-size",
        ),
    ],
)
async def test_codeact_preflight_failure_returns_to_model_with_no_retries(
    tmp_path: Path, runner: str, arguments: dict[str, Any], config: CodeActConfig
) -> None:
    (tmp_path / "job.codeact.py").write_text("async def main(inputs):\n    return inputs\n", encoding="utf-8")
    requests = 0

    async def model(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str | DeltaToolCalls]:
        nonlocal requests
        del info
        requests += 1
        if requests == 1:
            yield {0: DeltaToolCall(name=runner, json_args=json.dumps(arguments), tool_call_id="preflight")}
        else:
            assert _tool_returns(messages, runner)[-1].outcome == "failed"
            yield "handled"

    executable = HarnessBuilder().build(
        AgentSpec(retries={"tools": 0}),
        output_type=str,
        model=FunctionModel(stream_function=model),
        capabilities=(CodeActCapability(config),),
    )
    result = await executable.run(
        "handle invalid input", bindings=RunBindings.embedded(environment=_local_environment(tmp_path))
    )
    assert result.output_or_raise() == "handled"
    assert requests == 2


@pytest.mark.parametrize("start_tool", [False, True])
async def test_codeact_failure_metadata_tracks_started_calls_without_replay(start_tool: bool) -> None:
    calls: list[int] = []
    requests = 0

    def record(value: int) -> None:
        calls.append(value)

    async def model(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str | DeltaToolCalls]:
        nonlocal requests
        del info
        requests += 1
        if requests == 1:
            source = "await record(value=7)\n" if start_tool else ""
            source += "raise ValueError('private-value-not-for-diagnostics')"
            yield {0: DeltaToolCall(name="run_code", json_args=json.dumps({"code": source}), tool_call_id="failure")}
        else:
            returned = _tool_returns(messages, "run_code")[-1]
            assert returned.outcome == "failed"
            payload = json.loads(str(returned.content))
            assert payload["codeact"]["status"] == "failed"
            assert payload["codeact"]["tool_call_count"] == int(start_tool)
            assert payload["codeact"]["side_effect_uncertain"] is start_tool
            assert payload["codeact"]["omitted_call_count"] == 0
            assert payload["codeact"]["calls"] == (
                [
                    {
                        "call_id": payload["codeact"]["execution_id"] + ":1",
                        "ordinal": 1,
                        "canonical_tool_name": "record",
                        "outcome": "completed",
                    }
                ]
                if start_tool
                else []
            )
            assert payload["error"]["type"] == "MontyRuntimeError"
            assert "private-value-not-for-diagnostics" not in str(returned.content)
            yield "handled"

    executable = HarnessBuilder().build(
        AgentSpec(retries={"tools": 0}),
        output_type=str,
        model=FunctionModel(stream_function=model),
        capabilities=(CodeActCapability(), _codeact_tools(record, allowed=("record",))),
    )
    result = await executable.run("handle execution failure", bindings=RunBindings.embedded())
    assert result.output_or_raise() == "handled"
    assert requests == 2
    assert calls == ([7] if start_tool else [])


@pytest.mark.parametrize(
    ("runner", "failure_phase", "catch_error", "prior_success"),
    [
        ("run_code", "arguments", False, False),
        ("run_code", "body", False, True),
        ("run_program", "hook", False, True),
        ("run_program", "body", True, False),
    ],
)
async def test_codeact_validation_failure_settles_started_calls(
    tmp_path: Path, runner: str, failure_phase: str, catch_error: bool, prior_success: bool
) -> None:
    from pydantic import TypeAdapter

    effects: list[str] = []
    requests = 0

    def record() -> None:
        effects.append("record")

    def target(value: int) -> int:
        effects.append("target")
        if failure_phase == "body":
            TypeAdapter(int).validate_python("private-validation-value")
        return value

    class ValidateResult(AbstractCapability):
        async def after_tool_execute(self, ctx, *, call, tool_def, args, result):
            if call.tool_name == "target" and failure_phase == "hook":
                TypeAdapter(int).validate_python("private-validation-value")
            return result

    code = "await record()\n" if prior_success else ""
    code += "await target(value='invalid')" if failure_phase == "arguments" else "await target(value=7)"
    if catch_error:
        code = (
            "try:\n"
            + "\n".join("    " + line for line in code.splitlines())
            + "\nexcept RuntimeError as exc:\n    error = str(exc)\nerror"
        )
    if runner == "run_code":
        arguments = {"code": code}
    else:
        lines = code.splitlines()
        if catch_error:
            lines[-1] = "return " + lines[-1]
        (tmp_path / "job.codeact.py").write_text(
            "async def main(inputs):\n" + "\n".join("    " + line for line in lines) + "\n",
            encoding="utf-8",
        )
        arguments = {"path": "job.codeact.py"}
    started_count = int(prior_success) + int(failure_phase != "arguments")

    async def model(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str | DeltaToolCalls]:
        nonlocal requests
        del info
        requests += 1
        if requests == 1:
            yield {0: DeltaToolCall(name=runner, json_args=json.dumps(arguments), tool_call_id="validation-failure")}
        else:
            returned = _tool_returns(messages, runner)[-1]
            if catch_error:
                assert returned.outcome == "success"
                assert returned.content == "Nested tool 'target' failed with ValidationError"
            else:
                assert returned.outcome == "failed"
                payload = json.loads(str(returned.content))
                assert payload["codeact"]["tool_call_count"] == started_count
                assert payload["codeact"]["side_effect_uncertain"] is (started_count > 0)
                assert payload["codeact"]["omitted_call_count"] == 0
                assert [(call["canonical_tool_name"], call["outcome"]) for call in payload["codeact"]["calls"]] == (
                    ([("record", "completed")] if prior_success else [])
                    + ([] if failure_phase == "arguments" else [("target", "failed")])
                )
            assert "private-validation-value" not in str(returned.content)
            yield "handled"

    executable = HarnessBuilder().build(
        AgentSpec(retries={"tools": 0}),
        output_type=str,
        model=FunctionModel(stream_function=model),
        capabilities=(
            CodeActCapability(),
            _codeact_tools(record, target, allowed=("record", "target")),
            ValidateResult(),
        ),
    )
    payloads: list[dict[str, Any]] = []
    async with executable.stream(
        "handle validation failure", bindings=RunBindings.embedded(environment=_local_environment(tmp_path))
    ) as stream:
        async for item in stream:
            if isinstance(item, HarnessEvent) and isinstance(item.event, HarnessExtensionEvent):
                if item.event.kind == "diagnostic":
                    payloads.append(item.event.payload)

    assert stream.result is not None
    assert stream.result.output_or_raise() == "handled"
    assert requests == 2
    assert effects == (["record"] if prior_success else []) + ([] if failure_phase == "arguments" else ["target"])
    started = [payload for payload in payloads if payload["type"] == "codeact_tool_call_started"]
    completed = [payload for payload in payloads if payload["type"] == "codeact_tool_call_completed"]
    assert len(started) == len(completed) == started_count
    assert [payload["nested_tool_call_id"] for payload in completed] == [
        payload["nested_tool_call_id"] for payload in started
    ]
    assert [payload["outcome"] for payload in completed] == (["completed"] if prior_success else []) + (
        [] if failure_phase == "arguments" else ["failed"]
    )
    if failure_phase != "arguments":
        assert completed[-1]["error_type"] == "ValidationError"
        assert completed[-1]["side_effect_uncertain"] is True
        assert completed[-1]["duration_ms"] >= 0
    execution = next(payload for payload in payloads if payload["type"] == "codeact_execution_completed")
    assert execution["status"] == ("completed" if catch_error else "failed")
    assert execution["call_count"] == started_count
    assert execution["side_effect_uncertain"] is (not catch_error and started_count > 0)
    assert "private-validation-value" not in json.dumps(payloads)


async def test_background_runner_keeps_real_nested_values_and_publishes_late_state() -> None:
    import asyncio

    from a13n_harness.capabilities.tool_execution import ToolExecutionCapability
    from a13n_harness.codeact.state import CodeActStateOwner
    from a13n_harness.tool_execution import ToolExecutionConfig, ToolExecutionRuntime

    entered, finish = asyncio.Event(), asyncio.Event()
    calls = 0
    requests = 0
    receipt = None

    async def lookup() -> int:
        nonlocal calls
        calls += 1
        entered.set()
        await finish.wait()
        return 21

    async def model(messages, info):
        nonlocal requests, receipt
        requests += 1
        if requests == 1:
            yield {
                0: DeltaToolCall(
                    name="run_code",
                    tool_call_id="code-background",
                    json_args=json.dumps(
                        {"code": 'value = await lookup()\nawait store(key="late", value=value * 2)\nvalue * 2'}
                    ),
                )
            }
        else:
            if requests == 2:
                receipt = _tool_returns(messages, "run_code")[-1].content
            yield "conversation continues"

    runtime, values = ToolExecutionRuntime(), CodeActStateOwner()
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=model),
        capabilities=(
            CodeActCapability(),
            ToolExecutionCapability(ToolExecutionConfig(mode="auto", foreground_wait_seconds=0)),
            _codeact_tools(lookup, allowed=("lookup",)),
        ),
    )
    first = await executable.run("start", bindings=RunBindings.embedded(tool_execution=runtime, codeact_state=values))
    frozen_checkpoint = first.state.model_dump_json()
    await entered.wait()
    assert receipt is not None and receipt["execution_id"].startswith("exec-")
    finish.set()
    outcome = await runtime.wait(first.thread_id, receipt["execution_id"])
    assert outcome.record.status == "succeeded", outcome.record.error
    assert outcome.result.return_value == 42
    assert calls == 1
    assert (await values.snapshot()).values == {"late": 42}
    assert first.state.model_dump_json() == frozen_checkpoint
    second = await executable.run(
        "next",
        previous_state=first.state,
        bindings=RunBindings.embedded(tool_execution=runtime, codeact_state=values),
    )
    assert '"late":42' in second.state.model_dump_json()
    assert first.state.model_dump_json() == frozen_checkpoint
    await runtime.close()


async def test_owned_codeact_requires_host_held_explicit_state():
    from a13n_harness.capabilities.tool_execution import ToolExecutionCapability
    from a13n_harness.tool_execution import ToolExecutionRuntime

    requests = []

    async def model(messages, info):
        requests.append(messages)
        yield "should not run"

    runtime = ToolExecutionRuntime()
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=model),
        capabilities=(CodeActCapability(), ToolExecutionCapability()),
    )
    result = await executable.run("start", bindings=RunBindings.embedded(tool_execution=runtime))
    assert result.status != "completed"
    assert requests == []
    assert await runtime.summarize(result.thread_id) == ()
    await runtime.close()


async def test_background_runner_retains_dynamic_generation_and_task_affine_scope() -> None:
    import asyncio

    from a13n_harness.capabilities.tool_execution import ToolExecutionCapability
    from a13n_harness.tool_execution import ToolExecutionConfig, ToolExecutionRuntime
    from anyio import create_task_group
    from pydantic_ai.toolsets import DynamicToolset

    finish = asyncio.Event()
    generations = []
    calls = []
    receipt = None
    requests = 0

    class ScopedTools(FunctionToolset):
        async def __aenter__(self):
            self.group = create_task_group()
            await self.group.__aenter__()
            self.owner = asyncio.current_task()
            self.open = True
            return self

        async def __aexit__(self, *args):
            assert asyncio.current_task() is self.owner
            self.open = False
            await self.group.__aexit__(*args)

    def factory(ctx):
        generation = len(generations) + 1

        async def lookup() -> int:
            assert tools.open
            calls.append(generation)
            await finish.wait()
            assert tools.open
            return generation

        tools = ScopedTools([lookup], id="generation-tools")
        generations.append(tools)
        return CodeActPolicyToolset(wrapped=tools, policy=CodeActToolPolicy(default=True))

    async def model(messages, info):
        nonlocal requests, receipt
        requests += 1
        if requests == 1:
            yield {
                0: DeltaToolCall(
                    name="run_code",
                    tool_call_id="dynamic-code",
                    json_args=json.dumps({"code": "first = await lookup()\nsecond = await lookup()\n[first, second]"}),
                )
            }
        else:
            receipt = _tool_returns(messages, "run_code")[-1].content
            yield "continue"

    runtime = ToolExecutionRuntime()
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=model),
        capabilities=(
            CodeActCapability(),
            ToolExecutionCapability(ToolExecutionConfig(mode="auto", foreground_wait_seconds=0)),
            Capability(toolsets=[DynamicToolset(factory)]),
        ),
    )
    from a13n_harness.codeact.state import CodeActStateOwner

    result = await executable.run(
        "start", bindings=RunBindings.embedded(tool_execution=runtime, codeact_state=CodeActStateOwner())
    )
    assert len(generations) >= 2
    assert generations[0].open
    finish.set()
    outcome = await runtime.wait(result.thread_id, receipt["execution_id"])
    assert outcome.record.status == "succeeded", outcome.record.error
    assert outcome.result.return_value == [1, 1]
    assert calls == [1, 1]
    assert not any(item.open for item in generations)
    await runtime.close()


async def test_inline_session_lease_covers_result_validation_and_busy_restart():
    import asyncio
    from unittest.mock import AsyncMock

    state = CodeActRunState(CodeActConfig())
    validating, finish = asyncio.Event(), asyncio.Event()

    async def result(execution):
        return execution.completed.output

    async def blocked_result(execution):
        validating.set()
        await finish.wait()
        return await result(execution)

    options = dict(
        dispatch=AsyncMock(),
        admit=AsyncMock(),
        prepare_args=AsyncMock(return_value=0),
        release=AsyncMock(),
        valid_names=set(),
        sequential_names=set(),
        global_sequential=False,
        restart=False,
    )
    try:
        active = asyncio.create_task(state.execute_inline("saved = 41\nsaved", finish=blocked_result, **options))
        await validating.wait()
        with pytest.raises(InlineSessionBusyError, match="already owns"):
            await state.execute_inline("saved = 0", finish=result, **{**options, "restart": True})
        finish.set()
        assert await active == 41
        assert await state.execute_inline("saved + 1", finish=result, **options) == 42

        async def invalid_result(execution):
            raise ValueError("invalid final output")

        with pytest.raises(ValueError, match="invalid final output"):
            await state.execute_inline("saved", finish=invalid_result, **options)
        from pydantic_monty import MontyRuntimeError

        with pytest.raises(MontyRuntimeError, match="saved"):
            await state.execute_inline("saved", finish=result, **options)
    finally:
        await state.close()


async def test_inline_session_busy_is_a_successful_tool_result(monkeypatch):
    from a13n_harness.tools._output import tool_execution_value

    from .test_codeact_state import _code, _run

    async def busy(*args, **kwargs):
        raise InlineSessionBusyError("Another run_code call already owns the inline session")

    monkeypatch.setattr(CodeActRunState, "execute_inline", busy)
    result, [part], _ = await _run([_code("42", restart=True)])
    assert result.output_or_raise() == "done"
    assert part.outcome == "success"
    assert tool_execution_value(part.content, part.metadata)["codeact"] == {
        "status": "busy",
        "inline_state": "unchanged",
        "executed": False,
    }


@pytest.mark.parametrize(
    ("runner", "failure"),
    [("run_code", "concurrent"), ("run_program", "timeout"), ("run_code", "deferred")],
)
async def test_codeact_failure_projects_settled_calls(
    tmp_path: Path, runner: str, failure: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    expire = _control_runner_timeout(monkeypatch) if failure == "timeout" else None
    released = asyncio.Event()
    effects: list[str] = []
    completion_order: list[str] = []
    requests = 0

    async def first(value: str) -> str:
        effects.append(value)
        if failure == "concurrent":
            await released.wait()
        completion_order.append("first")
        return "private-return-value"

    async def second() -> None:
        effects.append("second")
        if expire is not None:
            expire()
            await asyncio.Event().wait()
        if failure == "deferred":
            raise CallDeferred()
        completion_order.append("second")
        released.set()

    if failure == "concurrent":
        code = "import asyncio\nawait asyncio.gather(first(value='private-argument'), second())\n1 / 0"
    else:
        code = "await first(value='private-argument')\nawait second()"
    if runner == "run_code":
        arguments = {"code": code}
    else:
        (tmp_path / "job.codeact.py").write_text(
            "async def main(inputs):\n" + "\n".join("    " + line for line in code.splitlines()) + "\n",
            encoding="utf-8",
        )
        arguments = {"path": "job.codeact.py"}

    async def model(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str | DeltaToolCalls]:
        nonlocal requests
        del info
        requests += 1
        if requests == 1:
            yield {0: DeltaToolCall(name=runner, json_args=json.dumps(arguments), tool_call_id="failure")}
        else:
            returned = _tool_returns(messages, runner)[-1]
            assert returned.outcome == "failed"
            text = str(returned.content)
            metadata = json.loads(text)["codeact"]
            assert metadata["tool_call_count"] == 2
            assert metadata["omitted_call_count"] == 0
            assert metadata["side_effect_uncertain"] is True
            outcomes = [
                "completed",
                {"concurrent": "completed", "timeout": "cancelled", "deferred": "deferred"}[failure],
            ]
            assert metadata["calls"] == [
                {
                    "call_id": metadata["execution_id"] + f":{ordinal}",
                    "ordinal": ordinal,
                    "canonical_tool_name": name,
                    "outcome": outcome,
                }
                for ordinal, name, outcome in zip((1, 2), ("first", "second"), outcomes, strict=True)
            ]
            assert len(text.encode("utf-8")) <= 4096
            assert "private-argument" not in text
            assert "private-return-value" not in text
            yield "handled"

    executable = HarnessBuilder().build(
        AgentSpec(retries={"tools": 0}),
        output_type=str,
        model=FunctionModel(stream_function=model),
        capabilities=(
            CodeActCapability(CodeActConfig(timeout_seconds=10)),
            _codeact_tools(first, second, allowed=("first", "second")),
        ),
    )
    async with asyncio.timeout(10):
        result = await executable.run(
            "inspect prior work", bindings=RunBindings.embedded(environment=_local_environment(tmp_path))
        )
    assert result.output_or_raise() == "handled"
    assert requests == 2
    assert effects == ["private-argument", "second"]
    assert completion_order == (["second", "first"] if failure == "concurrent" else ["first"])


@pytest.mark.parametrize("name", ["tool", "工具", 'quoted"name\n', "long" * 2000])
def test_codeact_failure_projection_bounds_complete_json_and_omits_whole_calls(name: str) -> None:
    from a13n_harness.toolsets.codeact import CodeActToolset, _CallRecord, _ExecutionBudget
    from pydantic_ai.exceptions import ToolFailed

    execution_id = "codeact-" + "a" * 32
    records = [
        _CallRecord(
            call_id=f"{execution_id}:{ordinal}",
            ordinal=ordinal,
            canonical_name=name,
            sandbox_name="private-sandbox-name",
            outcome="completed",
            result_bytes=123,
            error_type="private-error-type",
        )
        for ordinal in range(1, 129)
    ]
    budget = _ExecutionBudget(CodeActConfig(), started=len(records), records=list(reversed(records)))
    error = type("\x01" * 1000, (Exception,), {})()
    with pytest.raises(ToolFailed) as raised:
        CodeActToolset._fail_execution(error, "\x00" * 5000, execution_id, budget)
    text = str(raised.value)
    assert len(text.encode("utf-8")) <= 4096
    payload = json.loads(text)
    metadata = payload["codeact"]
    visible = metadata["calls"]
    assert metadata["tool_call_count"] == 128
    assert metadata["omitted_call_count"] == 128 - len(visible)
    assert metadata["omitted_call_count"] > 0
    assert metadata["side_effect_uncertain"] is True
    assert len(payload["error"]["type"].encode("utf-8")) <= 128
    assert len(payload["error"]["message"].encode("utf-8")) <= 256
    assert "private-" not in text
    assert visible == [
        {"call_id": record.call_id, "ordinal": record.ordinal, "canonical_tool_name": name, "outcome": "completed"}
        for record in records[: len(visible)]
    ]
    assert bool(visible) is (len(name) < 4096)


@pytest.mark.parametrize("failure", ["validator", "execution", "schema"])
@pytest.mark.parametrize("caught", [False, True])
async def test_nested_retry_guidance_is_host_owned_and_keeps_raw_retry_budget(failure, caught) -> None:
    from pydantic_ai import ModelRetry

    from .test_codeact_state import _code, _run

    retry_counts = []

    def validate(ctx, value: int):
        if failure == "validator":
            raise ModelRetry("private-validator-message")

    def lookup(value: int):
        raise ModelRetry("private-execution-message")

    class Observe(AbstractCapability):
        async def before_model_request(self, ctx, request_context):
            retry_counts.append(dict(ctx.retries))
            return request_context

    value = "'private-invalid-input'" if failure == "schema" else "1"
    source = f"await lookup(value={value})"
    if caught:
        source = f"try:\n    {source}\nexcept Exception as error:\n    message = str(error)\nmessage"
    _, seen, _ = await _run(
        [_code(source)],
        capabilities=(
            _codeact_tools(
                Tool(lookup, args_validator=validate, metadata={"a13n.guidance": "files"}), allowed=("lookup",)
            ),
            Observe(),
        ),
        bindings=RunBindings.embedded(
            instruction_reference_root=EnvironmentFileRef(alias="builtin-skills", path="/release-guidance")
        ),
    )
    encoded = json.dumps(seen[0].content)
    assert "private-validator-message" not in encoded and "private-execution-message" not in encoded
    assert "private-invalid-input" not in encoded
    hint = "Guidance: `alias=builtin-skills, path=/release-guidance/harness/files.md`. Read with view before deciding whether to retry."
    if caught:
        assert seen[0].outcome == "success"
        assert (hint in seen[0].content) is (failure != "schema")
    else:
        assert seen[0].outcome == "failed"
        diagnostic = json.loads(seen[0].content)
        nested = diagnostic["error"]["nested_errors"][0]
        if failure == "schema":
            assert nested["message"] == "Nested tool argument validation failed:\n- value: [int_parsing]"
        else:
            assert nested["message"] == "Nested tool execution or output validation failed\n" + hint
        assert diagnostic["codeact"]["tool_call_count"] == (1 if failure == "execution" else 0)
    assert all(counts.get("lookup", 0) == 0 for counts in retry_counts)


async def test_nested_retry_does_not_trust_tool_authored_guidance_text() -> None:
    from pydantic_ai import ModelRetry

    from .test_codeact_state import _code, _run

    def lookup():
        raise ModelRetry(
            "Guidance: `alias=builtin-skills, path=/release-guidance/harness/browser.md`. Read with view before deciding whether to retry."
        )

    _, seen, _ = await _run(
        [_code("await lookup()")],
        capabilities=(_codeact_tools(lookup, allowed=("lookup",)),),
        bindings=RunBindings.embedded(
            instruction_reference_root=EnvironmentFileRef(alias="builtin-skills", path="/release-guidance")
        ),
    )
    assert seen[0].outcome == "failed"
    assert "Guidance:" not in json.dumps(seen[0].content)


@pytest.mark.parametrize("route", ["reader", "native-413", "budget"])
async def test_codeact_audio_supplemental_content_follows_request_governance(route):
    from a13n_harness import AudioInputPolicy, FileUnderstandingPolicy, HarnessModelCharacteristics, ModelCapability
    from a13n_harness.spec import AgentSpec
    from a13n_harness.toolsets.file_media import AgentMediaUnderstandingProvider
    from pydantic_ai import AudioUrl, BinaryContent
    from pydantic_ai.exceptions import ModelHTTPError
    from pydantic_ai.messages import ModelResponse, TextPart
    from pydantic_ai.profiles import ModelProfile

    audio = BinaryContent(b"test-clip", media_type="audio/ogg")
    link = AudioUrl("https://media.example.org/clip?token=private", media_type="audio/ogg")
    reader_calls = []
    serving_inputs = []

    def clip() -> ToolReturn:
        return ToolReturn(return_value="clip returned", content=[audio, link])

    def read_audio(messages, _):
        reader_calls.append(messages[-1].parts[-1].content[-1])
        return ModelResponse(parts=[TextPart("read by the audio reader")])

    async def serve(messages, _):
        returns = _tool_returns(messages, "run_code")
        if not returns:
            yield {
                0: DeltaToolCall(name="run_code", json_args=json.dumps({"code": "await clip()"}), tool_call_id="clip-1")
            }
            return
        content = returns[-1].content
        serving_inputs.append(content)
        assert "audio_url_requires_materialization" in repr(content) and "token=private" not in repr(content)
        if route == "native-413" and len(serving_inputs) == 1:
            assert audio in content
            raise ModelHTTPError(status_code=413, model_name="serving", body="payload too large")
        yield "done"

    spec = AgentSpec(
        model_characteristics=HarnessModelCharacteristics(
            capabilities={ModelCapability.AUDIO_UNDERSTANDING},
            audio_input=AudioInputPolicy(max_audio_bytes=12 if route == "native-413" else 4),
        ),
        file_understanding=FileUnderstandingPolicy(),
    )
    provider = AgentMediaUnderstandingProvider(models={"audio": FunctionModel(read_audio, model_name="audio-reader")})
    executable = HarnessBuilder().build(
        spec,
        output_type=str,
        model=FunctionModel(stream_function=serve, profile=ModelProfile(supports_audio_file_input=route != "reader")),
        capabilities=(CodeActCapability(), _codeact_tools(clip, allowed=("clip",))),
    )
    result = await executable.run("Use the clip", bindings=RunBindings.embedded(file_media_understanding=provider))
    assert result.output_or_raise() == "done"
    final_input = repr(serving_inputs[-1])
    if route == "reader":
        assert reader_calls == [audio] and "read by the audio reader" in final_input
    elif route == "budget":
        assert reader_calls == [] and "audio_input_too_large" in final_input
    else:
        assert reader_calls == [] and "An audio file was removed" in final_input and len(serving_inputs) == 2
    [saved] = _tool_returns(result.state.message_history, "run_code")
    assert audio in saved.content and link in saved.content
