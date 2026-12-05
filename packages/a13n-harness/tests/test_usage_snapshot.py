"""Context-owned accounting continuation through the public Harness entry points."""

from contextlib import asynccontextmanager
from decimal import Decimal

import pytest
from a13n_harness import HarnessBuilder, HarnessState, StateError
from a13n_harness.usage import UsageSnapshot
from pydantic_ai.agent.spec import AgentSpec
from pydantic_ai.models.function import FunctionModel
from pydantic_ai.usage import RequestUsage, RunUsage, UsageLimits

pytestmark = pytest.mark.anyio


def executable():
    async def chunks(messages, info):
        yield "done"

    class FixedUsageModel(FunctionModel):
        @asynccontextmanager
        async def request_stream(self, *args, **kwargs):
            async with super().request_stream(*args, **kwargs) as response:
                yield response
                response._usage = RequestUsage(input_tokens=10, output_tokens=2, cost=Decimal("0.1"))

    return HarnessBuilder().build(AgentSpec(), output_type=str, model=FixedUsageModel(stream_function=chunks))


async def consume(stream):
    async for _ in stream:
        pass
    assert stream.result is not None
    return stream.result


def snapshot(state: HarnessState | None) -> UsageSnapshot:
    assert state is not None
    value = UsageSnapshot.from_state(state)
    assert value is not None
    return value


async def test_default_resets_and_explicit_resume_preserves_accounting() -> None:
    agent = executable()
    first = await agent.run("first")
    assert first.output_or_raise() == "done"
    initial = snapshot(first.state)
    assert first.usage == initial.summary
    assert initial.sequence == 1 and initial.summary.requests == 1
    assert "revision" not in initial.records[0].model_dump()
    assert first.state is not None
    restored = HarnessState.model_validate_json(first.state.model_dump_json())

    ordinary = await agent.run("next", previous_state=restored)
    fresh = snapshot(ordinary.state)
    assert fresh.usage_id != initial.usage_id and fresh.summary.requests == 1

    continued = await agent.run("continue", previous_state=restored, resume_usage=True)
    resumed = snapshot(continued.state)
    assert continued.run_id != first.run_id
    assert resumed.usage_id == initial.usage_id and resumed.run_id == first.run_id
    assert resumed.sequence == 2 and resumed.summary.requests == 2
    assert resumed.summary.input_tokens == 20 and resumed.summary.cost == Decimal("0.2")
    assert resumed.records[0] == initial.records[0]
    assert first.state == restored


async def test_restored_requests_count_toward_limits_but_not_external_baseline_twice() -> None:
    agent = executable()
    first = await agent.run("first")
    async with agent.stream(
        "second", previous_state=first.state, resume_usage=True, usage_limits=UsageLimits(request_limit=1)
    ) as stream:
        result = await consume(stream)
    assert result.status == "failed" and result.usage.requests == 1
    # The native argument is a Host budget baseline, not part of the current scope.
    fresh = await agent.run("fresh", usage=RunUsage(requests=5), usage_limits=UsageLimits(request_limit=6))
    assert fresh.usage.requests == 1


@pytest.mark.parametrize("baseline,limit,allowed", [(3, 4, False), (3, 5, True)])
async def test_resumed_native_tool_budget_includes_saved_scope_only_once(baseline, limit, allowed):
    from a13n_harness import RunBindings
    from a13n_harness.tools import HarnessTool, InvocationPolicyCapability
    from pydantic_ai.capabilities import Capability
    from pydantic_ai.models.function import DeltaToolCall

    from .test_usage import _allow, _metadata

    executed = []

    async def metered_search():
        executed.append(True)
        return "ok"

    request = 0

    async def chunks(messages, info):
        nonlocal request
        request += 1
        if request % 2:
            yield {0: DeltaToolCall(name="metered_search", json_args="{}", tool_call_id=f"tool-{request}")}
        else:
            yield "done"

    agent = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=chunks),
        capabilities=(Capability(tools=[HarnessTool(metered_search, harness_metadata=_metadata())], id="tools"),),
    )
    bindings = RunBindings.embedded(capabilities=(InvocationPolicyCapability(evaluator=_allow),))
    first = await agent.run("first", bindings=bindings)
    assert first.output_or_raise() == "done"
    assert snapshot(first.state).tool_calls == first.usage.tool_calls == 1
    result = await agent.run(
        "second",
        previous_state=first.state,
        resume_usage=True,
        bindings=bindings,
        usage=RunUsage(tool_calls=baseline),
        usage_limits=UsageLimits(tool_calls_limit=limit),
    )
    assert len(executed) == (2 if allowed else 1)
    assert result.status == ("completed" if allowed else "failed")
    assert result.usage.tool_calls == (2 if allowed else 1)
    assert snapshot(result.state).summary == result.usage


async def test_public_provider_continuation_uses_latest_scope_and_rejects_reset_before_dispatch():
    from a13n_harness import RunBindings
    from pydantic_ai.messages import ModelResponse, TextPart

    replies = iter([(10, "suspended"), (20, "complete"), (10, "suspended"), (30, "complete")])
    dispatched = []

    async def chunks(messages, info):
        yield "done"

    class BackgroundModel(FunctionModel):
        @asynccontextmanager
        async def request_stream(self, *args, **kwargs):
            tokens, state = next(replies)
            dispatched.append(tokens)
            async with super().request_stream(*args, **kwargs) as response:
                response.provider_response_id = "job-one"
                response.state = state
                yield response
                response._usage = RequestUsage(input_tokens=tokens, cost=Decimal(tokens) / 100)

    class Reports:
        def __init__(self):
            self.values = []

        async def report(self, value):
            self.values.append(value)

    reports = Reports()
    bindings = RunBindings.embedded(usage_reporter=reports)
    agent = HarnessBuilder().build(AgentSpec(), output_type=str, model=BackgroundModel(stream_function=chunks))
    first = await agent.run("go", bindings=bindings)
    assert first.output_or_raise() == "done"
    latest = snapshot(first.state)
    assert latest.summary.requests == 1 and latest.summary.input_tokens == 20
    assert first.state is not None
    checkpoint = HarnessState.new(
        thread_id=first.state.thread_id,
        agent_context_state=first.state.agent_context_state,
        message_history=(
            first.state.message_history[0],
            ModelResponse(
                parts=[TextPart("pending")],
                state="suspended",
                provider_response_id="job-one",
                metadata={"a13n_usage": {"usage_id": latest.usage_id, "record_id": latest.records[0].record_id}},
                usage=RequestUsage(input_tokens=10),
            ),
        ),
    )
    with pytest.raises(StateError) as refused:
        await agent.run(previous_state=checkpoint)
    assert refused.value.code == "usage_resume_required" and len(dispatched) == 2
    report_count = len(reports.values)
    resumed = await agent.run(previous_state=checkpoint, resume_usage=True, bindings=bindings)
    assert resumed.output_or_raise() == "done"
    assert resumed.usage.requests == 1 and resumed.usage.input_tokens == 30
    assert snapshot(resumed.state).records[0].record_id == latest.records[0].record_id
    assert all(value.summary.input_tokens >= 20 for value in reports.values[report_count:])
