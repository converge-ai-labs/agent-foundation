"""Observable accounting, delivery and precision guarantees at the public Model boundary."""

import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal, localcontext

import pytest
from a13n_harness import HarnessBuilder, RunBindings
from a13n_harness.metering import ModelUsageBinding, ModelUsageCapability
from a13n_harness.money import sum_decimal
from a13n_harness.providers.usage import ProviderUsage
from a13n_harness.usage import (
    BoundedRequestUsage,
    ModelUsageRecord,
    ProviderUsageRecord,
    UsageReportError,
    summarize_usage,
)
from pydantic_ai import Agent
from pydantic_ai.agent.spec import AgentSpec
from pydantic_ai.exceptions import UsageLimitExceeded
from pydantic_ai.messages import ModelResponse, TextPart
from pydantic_ai.models.function import FunctionModel
from pydantic_ai.usage import RequestUsage, UsageLimits

pytestmark = pytest.mark.anyio
_NOW = datetime(2026, 9, 26, tzinfo=UTC)


def record(**fields) -> ModelUsageRecord:
    return ModelUsageRecord(
        record_id="usage-model",
        run_id="run-1",
        response_ordinal=0,
        agent_instance_id="agent-1",
        response_state="complete",
        response_timestamp=_NOW,
        request_started_at=_NOW,
        **fields,
    )


def test_current_contributions_cost_coverage_and_decimal_json() -> None:
    first = record(request_usage=BoundedRequestUsage(input_tokens=100, cache_read_tokens=80, cost="0.1"))
    second = first.model_copy(
        update={
            "request_usage": BoundedRequestUsage(input_tokens=200, cache_read_tokens=100, cost="0.2"),
        }
    )
    provider = ProviderUsageRecord(
        record_id="usage-provider",
        run_id="run-1",
        ordinal=1,
        agent_instance_id="agent-1",
        source="search",
        usage=ProviderUsage(
            usage_id="search-1", provider="search", product="web", timestamp=_NOW, cost="0.1", currency="USD"
        ),
    )
    unknown = first.model_copy(update={"record_id": "unknown", "request_usage": BoundedRequestUsage()})
    summary = summarize_usage((second, second, provider, unknown))
    assert summary.requests == 2 and summary.provider_receipts == 1
    assert summary.input_tokens == 200 and summary.cache_hit_rate == 0.5
    assert summary.cost == Decimal("0.3") and summary.unknown_cost_records == 1
    assert summary.model_dump(mode="json")["cost"] == "0.3"
    assert summarize_usage((unknown,)).cost is None
    assert summarize_usage((first.model_copy(update={"request_usage": BoundedRequestUsage(cost="0")}),)).cost == 0
    with pytest.raises(Exception, match="Conflicting"):
        summarize_usage((first, first.model_copy(update={"request_usage": BoundedRequestUsage(cost="9")})))
    with localcontext() as context:
        context.prec = 2
        assert sum_decimal((Decimal("123456789.0000000001"), Decimal("0.0000000002"))) == Decimal(
            "123456789.0000000003"
        )


async def test_streamed_generations_record_their_first_chunk() -> None:
    async def stream(messages, info):
        await asyncio.sleep(0.005)
        yield "hello "
        yield "world"

    binding = ModelUsageBinding.standalone(source="media")
    agent = Agent(FunctionModel(stream_function=stream), capabilities=[ModelUsageCapability(binding)])
    async with agent.run_stream("go") as result:
        await result.get_output()
    await Agent(
        FunctionModel(lambda messages, info: ModelResponse(parts=[TextPart("done")])),
        capabilities=[ModelUsageCapability(binding)],
    ).run("go")
    streamed, requested = binding.ledger.records
    assert streamed.first_chunk_at is not None and streamed.request_ended_at is not None
    assert streamed.first_chunk_at - streamed.request_started_at >= timedelta(seconds=0.005)
    assert streamed.first_chunk_at <= streamed.request_ended_at
    assert requested.first_chunk_at is None
    assert requested.request_ended_at is not None and requested.request_ended_at >= requested.request_started_at


async def test_auxiliary_concurrency_reserves_request_budget_before_dispatch() -> None:
    binding = ModelUsageBinding.standalone(source="media")
    binding.ledger._limits = UsageLimits(request_limit=1)
    entered, finish = asyncio.Event(), asyncio.Event()

    async def model(messages, info):
        entered.set()
        await finish.wait()
        return ModelResponse(parts=[TextPart("done")], usage=RequestUsage(input_tokens=3))

    agent = Agent(FunctionModel(model), capabilities=[ModelUsageCapability(binding)])
    first = asyncio.create_task(agent.run("first"))
    await entered.wait()
    try:
        with pytest.raises(UsageLimitExceeded):
            await agent.run("second")
    finally:
        finish.set()
        await first
    assert binding.ledger.summary().requests == 1


async def test_failed_reporter_preserves_usage_without_retrying_model() -> None:
    calls = []

    async def model(messages, info):
        calls.append(1)
        yield "done"

    class Broken:
        async def report(self, records):
            raise ConnectionError("delivery unavailable")

    executable = HarnessBuilder().build(AgentSpec(), output_type=str, model=FunctionModel(stream_function=model))
    async with executable.stream("go", bindings=RunBindings.embedded(usage_reporter=Broken())) as run:
        with pytest.raises(UsageReportError):
            async for _ in run:
                pass
        assert run.usage.requests == 1 and len(run.usage_records) == 1
    assert len(calls) == 1


def _delivery_ledger():
    ledger = ModelUsageBinding.standalone(source="test").ledger
    ledger._append(
        record(request_usage=BoundedRequestUsage(input_tokens=3)).model_copy(
            update={"run_id": ledger.run_id, "agent_instance_id": ledger.instance.agent_instance_id}
        )
    )
    return ledger


@pytest.mark.parametrize("failure", [TimeoutError("Host deadline"), asyncio.CancelledError("borrowed reporter")])
async def test_host_failure_retains_unacknowledged_snapshot(failure):
    class Reporter:
        async def report(self, snapshot):
            raise failure

    ledger = _delivery_ledger()
    ledger.reporter = Reporter()
    with pytest.raises(UsageReportError) as caught:
        await ledger._flush(reason="model_request")
    assert caught.value.__cause__ is failure
    assert len(ledger._pending) == 1
    assert ledger._persisted_sequence < ledger.snapshot.sequence


@pytest.mark.parametrize("stage", ["persist", "display"])
@pytest.mark.parametrize("cancel_kind", ["task", "scope"])
async def test_cancelled_delivery_persists_without_waiting_for_display(stage, cancel_kind):
    import anyio

    entered = asyncio.Event()
    reports = []
    displays = []
    scopes = []
    cancelled = []

    class Reporter:
        async def report(self, snapshot):
            reports.append(snapshot)
            if stage == "persist" and len(reports) == 1:
                entered.set()
                await anyio.sleep_forever()

    class Events:
        async def emit(self, event):
            displays.append(event)
            entered.set()
            await anyio.sleep_forever()

    ledger = _delivery_ledger()
    ledger.reporter, ledger._events = Reporter(), Events()

    async def deliver():
        with anyio.CancelScope() as scope:
            scopes.append(scope)
            try:
                await ledger._flush(reason="model_request")
            except asyncio.CancelledError:
                cancelled.append(True)
                raise

    task = asyncio.create_task(deliver())
    await entered.wait()
    if cancel_kind == "task":
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    else:
        scopes[0].cancel()
        await task
    assert cancelled == [True]
    assert len(reports) == (2 if stage == "persist" else 1)
    assert reports[0] == reports[-1]
    assert len(displays) == (1 if stage == "display" else 0)
    assert ledger._persisted_sequence == ledger.snapshot.sequence
    assert len(ledger._pending) == 1  # Display is not acknowledged by persistence cleanup.


@pytest.mark.parametrize("limits", [UsageLimits(total_tokens_limit=15), UsageLimits(cost_limit=Decimal("0.15"))])
async def test_auxiliary_cumulative_token_and_cost_limits_preserve_the_exceeded_call(limits) -> None:
    binding = ModelUsageBinding.standalone(source="media")
    binding.ledger._limits = limits
    calls = []

    def model(messages, info):
        calls.append(1)
        return ModelResponse(parts=[TextPart("done")], usage=RequestUsage(input_tokens=10, cost=Decimal("0.1")))

    agent = Agent(FunctionModel(model), capabilities=[ModelUsageCapability(binding)])
    await agent.run("first")
    with pytest.raises(UsageLimitExceeded):
        await agent.run("second")
    summary = binding.ledger.summary()
    assert summary.requests == 2 and summary.input_tokens == 20 and summary.cost == Decimal("0.2")
    with pytest.raises(UsageLimitExceeded):
        await agent.run("third")
    assert len(calls) == 2


async def test_record_capacity_is_checked_before_another_model_is_dispatched(monkeypatch) -> None:
    monkeypatch.setattr("a13n_harness.usage._MAX_RECORDS", 1)
    binding = ModelUsageBinding.standalone(source="media")
    calls = []

    def model(messages, info):
        calls.append(1)
        return ModelResponse(parts=[TextPart("done")])

    agent = Agent(FunctionModel(model), capabilities=[ModelUsageCapability(binding)])
    await agent.run("one")
    with pytest.raises(Exception, match="capacity"):
        await agent.run("two")
    assert len(calls) == 1 and binding.ledger.summary().requests == 1
