from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any

import pytest
from a13n_harness import (
    HarnessBuilder,
    HarnessEvent,
    RunBindings,
)
from a13n_harness.tools import (
    HarnessTool,
    HarnessToolMetadata,
    ToolOutputPolicy,
    current_invocation_scope,
)
from a13n_harness.tools._output import _apply_result_policy
from pydantic_ai.agent.spec import AgentSpec
from pydantic_ai.capabilities import Capability
from pydantic_ai.exceptions import ToolFailed
from pydantic_ai.messages import ModelMessage, ModelRequest, ToolReturnPart
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, DeltaToolCalls, FunctionModel

pytestmark = pytest.mark.anyio


def _model(tool_name: str, args: dict[str, Any]) -> FunctionModel:
    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str | DeltaToolCalls]:
        del info
        returns = [
            part
            for message in messages
            if isinstance(message, ModelRequest)
            for part in message.parts
            if isinstance(part, ToolReturnPart)
        ]
        if not returns:
            yield {0: DeltaToolCall(name=tool_name, json_args=json.dumps(args), tool_call_id="call-1")}
        else:
            yield "done"

    return FunctionModel(stream_function=stream)


def _metadata(*, output_policy: ToolOutputPolicy | None = None) -> HarnessToolMetadata:
    return HarnessToolMetadata(
        tool_id="managed.tool",
        output_policy=output_policy or ToolOutputPolicy(max_inline_bytes=1024, max_output_bytes=4096),
    )


async def _run(tool):
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=_model(tool.name, {"value": "3"} if "value" in tool.function_schema.json_schema["properties"] else {}),
        capabilities=(Capability(tools=[tool], id="test-tools"),),
    )
    return await executable.run("go", bindings=RunBindings.embedded())


async def test_unknown_provider_outcome_is_safe_and_observable() -> None:
    calls = 0

    def uncertain() -> str:
        nonlocal calls
        calls += 1
        raise TimeoutError("provider reply lost")

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=_model("uncertain", {}),
        capabilities=(
            Capability(
                tools=[HarnessTool(uncertain, harness_metadata=_metadata())],
                id="test-tools",
            ),
        ),
    )
    async with executable.stream(
        "go",
        bindings=RunBindings.embedded(),
    ) as stream:
        items = [item async for item in stream]

    phases = [
        item.event.payload["phase"]
        for item in items
        if isinstance(item, HarnessEvent) and hasattr(item.event, "kind") and item.event.kind == "invocation"
    ]
    assert phases == ["prepared", "dispatching", "unknown_outcome"]
    assert calls == 1
    assert items[-1].result.status == "completed"


async def test_managed_dispatch_cancellation_resets_invocation_scope() -> None:
    started = asyncio.Event()

    async def blocking() -> str:
        scope = current_invocation_scope()
        assert scope is not None
        assert (scope.invocation.tool_call_id, scope.invocation.tool_name) == ("call-1", "blocking")
        started.set()
        await asyncio.Event().wait()
        return "unreachable"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=_model("blocking", {}),
        capabilities=(
            Capability(
                tools=[HarnessTool(blocking, harness_metadata=_metadata())],
                id="test-tools",
            ),
        ),
    )

    async with executable.stream(
        "go",
        bindings=RunBindings.embedded(),
    ) as stream:

        async def consume():
            items = [item async for item in stream]
            with pytest.raises(RuntimeError, match="No managed tool invocation"):
                current_invocation_scope()
            return items

        consumer = asyncio.create_task(consume())
        await started.wait()
        stream.cancel()
        items = await asyncio.wait_for(consumer, timeout=2)

    assert items[-1].result.status == "cancelled"
    with pytest.raises(RuntimeError, match="No managed tool invocation"):
        current_invocation_scope()


async def test_result_redaction_and_unavailable_spill_fallback_are_bounded() -> None:
    def produce() -> dict[str, str]:
        return {"token": "top-secret", "content": "x" * 2000, "hint": "continue"}

    result = await _run(
        HarnessTool(
            produce,
            harness_metadata=_metadata(
                output_policy=ToolOutputPolicy(
                    max_inline_bytes=512,
                    max_output_bytes=1024,
                    overflow="spill",
                    redact=True,
                )
            ),
        ),
    )

    returns = [
        part
        for message in result.all_messages()
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, ToolReturnPart)
    ]
    content = returns[-1].content
    assert isinstance(content, dict)
    assert content["truncated"] is True
    assert content["output_file_path"] is None
    assert content["output_bytes"] > 1024
    assert isinstance(content["result"], dict)
    assert content["result"]["hint"] == "continue"
    assert len(json.dumps(content).encode()) <= 512
    assert "top-secret" not in repr(content)


async def test_managed_results_reject_non_native_values_before_json_projection() -> None:
    with pytest.raises(ToolFailed, match="invalid result"):
        await _apply_result_policy(tuple(range(10_000)), _metadata().output_policy)
