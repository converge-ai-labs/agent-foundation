from __future__ import annotations

import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from a13n_harness import (
    AgentIdentityRef,
    AgentInstanceContext,
    HarnessBuilder,
    HarnessEvent,
    HarnessExtensionEvent,
    RunBindings,
)
from a13n_harness.capabilities import (
    CodeActCapability,
    CodeActConfig,
)
from a13n_harness.codeact.runtime import CodeActRunState
from a13n_harness.environment import (
    EnvironmentAction,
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
from pydantic_ai.agent.spec import AgentSpec
from pydantic_ai.capabilities import Capability, HandleDeferredToolCalls
from pydantic_ai.exceptions import CallDeferred
from pydantic_ai.messages import ModelMessage, ModelRequest, RetryPromptPart, ToolReturnPart
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, DeltaToolCalls, FunctionModel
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
                working_directory="/",
            )
        },
        default_mount="local",
    )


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


@pytest.mark.parametrize(
    ("source", "config"),
    [
        pytest.param("while True:\n    pass", CodeActConfig(timeout_seconds=0.05), id="compute-timeout"),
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
    from a13n_harness.codeact.config import CodeActConfig

    calls = 0

    async def dispatch(name: str, kwargs: dict[str, object], _call_id: int, _ordinal: int) -> int:
        nonlocal calls
        assert name == "increment"
        calls += 1
        return int(kwargs["value"]) + 1  # type: ignore[arg-type]

    async def admit(name: str) -> int:
        return 0

    async def prepare_args(kwargs: dict[str, object], ordinal: int) -> int:
        return ordinal

    async def release(ordinal: int) -> None:
        return None

    async def finish(execution: object) -> object:
        return execution.completed.output  # type: ignore[attr-defined]

    runtime = CodeActRunState(CodeActConfig())
    results: list[object] = []
    try:
        # Five feeds of 101 calls stay below max_tool_calls (128) while exceeding Monty's
        # default 1000 cumulative external-call/future-resolution suspensions (1010 > 1000).
        codes = [
            "import asyncio\nsaved = 42\nsaved",
            *(
                "vals = await asyncio.gather(*(increment(value=saved) for _ in range(101)))\n"
                "saved = saved + len(vals)\nsaved"
                for _ in range(5)
            ),
        ]
        for code in codes:
            results.append(
                await runtime.execute_inline(
                    code,
                    dispatch=dispatch,
                    admit=admit,
                    prepare_args=prepare_args,
                    release=release,
                    valid_names={"increment"},
                    sequential_names=set(),
                    global_sequential=False,
                    restart=False,
                    finish=finish,
                )
            )
    finally:
        await runtime.close()

    assert results == [42, 143, 244, 345, 446, 547]
    assert calls == 505


@pytest.mark.parametrize("start_tool", [True])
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


async def test_nested_retry_does_not_trust_tool_authored_guidance_text() -> None:
    from pydantic_ai import ModelRetry

    from .test_codeact_state import _code, _run

    def lookup():
        raise ModelRetry(
            "Guidance: `/release-guidance/harness/browser.md`. Read with view before deciding whether to retry."
        )

    _, seen, _ = await _run(
        [_code("await lookup()")],
        capabilities=(_codeact_tools(lookup, allowed=("lookup",)),),
        bindings=RunBindings.embedded(instruction_reference_root="/release-guidance"),
    )
    assert seen[0].outcome == "failed"
    assert "Guidance:" not in json.dumps(seen[0].content)
