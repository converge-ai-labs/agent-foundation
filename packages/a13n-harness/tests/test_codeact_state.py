from __future__ import annotations

import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from a13n_harness import HarnessBuilder, HarnessState, RunBindings
from a13n_harness.capabilities import CodeActCapability, CodeActConfig
from a13n_harness.model_context import user_prompt_content
from a13n_harness.state import AgentContextStateSnapshot, CapabilityState
from pydantic_ai.agent.spec import AgentSpec
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.messages import ModelMessage, ModelRequest, RetryPromptPart, ToolReturnPart, UserPromptPart
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, DeltaToolCalls, FunctionModel
from pydantic_ai.usage import UsageLimits

from .test_codeact import _codeact_tools, _local_environment

pytestmark = pytest.mark.anyio


async def _run(
    calls: list[tuple[str, dict[str, Any]]],
    *,
    previous_state: HarnessState | None = None,
    config: CodeActConfig | None = None,
    capabilities: tuple[AbstractCapability[Any], ...] = (),
    bindings: RunBindings | None = None,
    usage_limits: UsageLimits | None = None,
):
    seen: list[ToolReturnPart | RetryPromptPart] = []
    contexts: list[str] = []
    index = 0

    async def model(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str | DeltaToolCalls]:
        nonlocal index
        contexts.append(
            "\n".join(
                item.content
                for message in messages
                if isinstance(message, ModelRequest)
                for part in message.parts
                if isinstance(part, UserPromptPart)
                for item in user_prompt_content(part)
            )
            + (info.instructions or "")
        )
        if index:
            responses = [
                part
                for message in messages
                if isinstance(message, ModelRequest)
                for part in message.parts
                if isinstance(part, ToolReturnPart | RetryPromptPart) and part.tool_call_id == f"step-{index}"
            ]
            seen.append(responses[-1])
        if index == len(calls):
            yield "done"
            return
        name, args = calls[index]
        index += 1
        yield {0: DeltaToolCall(name=name, json_args=json.dumps(args), tool_call_id=f"step-{index}")}

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=model),
        capabilities=(*capabilities, CodeActCapability(config)),
    )
    result = await executable.run(
        "run", bindings=bindings or RunBindings.embedded(), previous_state=previous_state, usage_limits=usage_limits
    )
    assert result.output_or_raise() == "done"
    return result, seen, contexts


def _code(source: str, *, restart: bool = False) -> tuple[str, dict[str, Any]]:
    return "run_code", {"code": source, "restart": restart}


def _values(state: HarnessState | None) -> Any:
    assert state is not None
    return state.agent_context_state.entries["a13n.codeact"].data["values"]


def _stored(values: dict[str, Any]) -> HarnessState:
    return HarnessState.new(
        agent_context_state=AgentContextStateSnapshot(
            entries={"a13n.codeact": CapabilityState(version="1", data={"values": values})}
        )
    )


async def test_explicit_values_survive_failure_restart_and_json_continuation() -> None:
    result, seen, _ = await _run(
        [
            _code('temporary = 9\nawait store(key="search.results", value={"ids": [1, 2]})\n1 / 0'),
            _code('await load(key="search.results")', restart=True),
            _code("temporary"),
            _code('value = await load(key="search.results")\nvalue["ids"].append(3)\nawait load(key="search.results")'),
        ]
    )
    assert isinstance(seen[0], ToolReturnPart) and seen[0].outcome == "failed"
    assert seen[1].content == {"ids": [1, 2]}
    assert isinstance(seen[2], ToolReturnPart) and seen[2].outcome == "failed"
    assert seen[3].content == {"ids": [1, 2]}
    assert _values(result.state) == {"search.results": {"ids": [1, 2]}}
    assert result.state is not None
    restored = HarnessState.model_validate_json(result.state.model_dump_json())
    continued, seen, contexts = await _run([_code('await load(key="search.results")')], previous_state=restored)
    assert seen[0].content == {"ids": [1, 2]}
    assert "CodeAct stored keys (1 of 1)" in contexts[0]
    assert continued.state is not None and continued.state.thread_id == restored.thread_id
    fork, _, _ = await _run([_code('await store(key="search.results", value=[3])')], previous_state=restored.fork())
    assert _values(fork.state) == {"search.results": [3]}
    assert _values(restored) == {"search.results": {"ids": [1, 2]}}
    _, empty, _ = await _run([_code("await load()")])
    assert empty[0].content == []


@pytest.mark.parametrize("runner", ["run_code"])
async def test_complex_values_cross_boundaries_only_as_json(runner: str, tmp_path: Path) -> None:
    received: list[Any] = []

    def echo(value: Any) -> Any:
        received.append(value)
        return value

    source = (
        "z = (1 + 2j) * 2\n"
        'value = await echo(value={"real": z.real, "imag": z.imag})\n'
        'await store(key="complex.parts", value=value)\n'
    )
    if runner == "run_program":
        (tmp_path / "complex.codeact.py").write_text(
            "async def main(inputs):\n"
            + "".join(f"    {line}\n" for line in source.splitlines())
            + "    return value\n"
        )
        calls = [(runner, {"path": "complex.codeact.py"})]
    else:
        calls = [_code(source + "value"), _code("[z.real, z.imag]")]
    calls.append(_code('await load(key="complex.parts")'))
    result, seen, _ = await _run(
        calls,
        capabilities=(_codeact_tools(echo, allowed=("echo",)),),
        bindings=RunBindings.embedded(environment=_local_environment(tmp_path)),
    )
    expected = {"real": 2.0, "imag": 4.0}
    assert received == [expected]
    assert seen[0].content == seen[-1].content == expected
    if runner == "run_code":
        assert seen[1].content == [2.0, 4.0]
    assert result.state is not None
    restored = HarnessState.model_validate_json(result.state.model_dump_json())
    assert _values(restored) == {"complex.parts": expected}


async def test_restored_values_cannot_restore_old_tool_authority() -> None:
    invoked: list[int] = []

    def hidden(value: int) -> int:
        invoked.append(value)
        return value

    result, seen, _ = await _run(
        [_code('await store(key="saved", value=2)\nawait hidden(value=1)')],
        previous_state=_stored({"tool.name": "hidden"}),
        capabilities=(_codeact_tools(hidden, allowed=()),),
    )
    assert not invoked
    assert isinstance(seen[0], ToolReturnPart) and seen[0].outcome == "failed"
    assert _values(result.state) == {"tool.name": "hidden", "saved": 2}


async def test_parent_budget_rejects_real_overflow_before_nested_effect() -> None:
    calls = []

    async def work(value: int) -> int:
        calls.append(value)
        return value

    result, seen, _ = await _run(
        [_code("await work(value=1)\nawait work(value=2)")],
        capabilities=(_codeact_tools(work, allowed=("work",)),),
        usage_limits=UsageLimits(tool_calls_limit=2),
    )
    assert calls == [1]
    assert seen[0].outcome == "failed"
    assert result.usage.tool_calls == 1


async def test_restored_values_obey_current_limits_before_model_execution() -> None:
    reached_model = False

    async def model(messages, info):
        nonlocal reached_model
        reached_model = True
        yield "unreachable"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=model),
        capabilities=(CodeActCapability(CodeActConfig(max_state_entries=1)),),
    )
    with pytest.raises(ValueError, match="max_state_entries"):
        await executable.run("run", bindings=RunBindings.embedded(), previous_state=_stored({"one": 1, "two": 2}))
    assert not reached_model
