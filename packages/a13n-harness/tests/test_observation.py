from __future__ import annotations

from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import asynccontextmanager
from decimal import Decimal
from typing import Any

import pytest
from a13n_harness import (
    AbstractHarnessPlugin,
    AgentDefinition,
    AgentIdentityRef,
    AgentInstanceContext,
    DefinitionError,
    HarnessBuilder,
    HarnessInstrumentation,
    HarnessRunResult,
    HarnessTraceContent,
    ModelRecoveryPolicy,
    RunBindings,
    RunCleanupError,
    SubagentDefinition,
)
from a13n_harness.capabilities import SubagentCapability
from a13n_harness.observation import redact_json
from a13n_harness.plugins import (
    PluginRunExchange,
    PluginRunNext,
)
from a13n_harness.pricing import (
    AbstractModelCostCapability,
    ModelCostInput,
    ModelCostQuote,
)
from a13n_harness.tools import InvocationPolicyCapability, InvocationPolicyDecision
from a13n_harness.usage import RunUsageSummary
from opentelemetry import trace
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor, SpanExporter, SpanExportResult
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode
from pydantic_ai import RunContext
from pydantic_ai.agent.spec import AgentSpec
from pydantic_ai.capabilities import AbstractCapability, Instrumentation
from pydantic_ai.exceptions import UnexpectedModelBehavior
from pydantic_ai.messages import ModelMessage, ModelRequest, ToolReturnPart
from pydantic_ai.models import ModelRequestParameters, StreamedResponse
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, DeltaToolCalls, FunctionModel
from pydantic_ai.models.instrumented import InstrumentationSettings, InstrumentedModel
from pydantic_ai.models.test import TestModel
from pydantic_ai.settings import ModelSettings

pytestmark = pytest.mark.anyio


def _providers() -> tuple[TracerProvider, InMemorySpanExporter, MeterProvider, InMemoryMetricReader]:
    span_exporter = InMemorySpanExporter()
    tracer_provider = TracerProvider()
    tracer_provider.add_span_processor(SimpleSpanProcessor(span_exporter))
    metric_reader = InMemoryMetricReader()
    meter_provider = MeterProvider(metric_readers=[metric_reader])
    return tracer_provider, span_exporter, meter_provider, metric_reader


def _model(current_span_ids: list[int] | None = None) -> FunctionModel:
    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        del messages, info
        if current_span_ids is not None:
            current_span_ids.append(trace.get_current_span().get_span_context().span_id)
        yield "ok"

    return FunctionModel(stream_function=stream)


def _build(
    instrumentation: HarnessInstrumentation | None,
    *,
    model: Any | None = None,
):
    return HarnessBuilder(instrumentation=instrumentation).build(
        AgentSpec(name="observed-agent"),
        output_type=str,
        model=model or _model(),
    )


def _instrumentation_capabilities(executable: Any) -> list[Instrumentation]:
    leaves: list[AbstractCapability[Any]] = []
    executable._agent.root_capability.apply(leaves.append)
    return [capability for capability in leaves if isinstance(capability, Instrumentation)]


def _metric_map(reader: InMemoryMetricReader) -> dict[str, Any]:
    data = reader.get_metrics_data()
    return {
        metric.name: metric
        for resource_metrics in data.resource_metrics
        for scope_metrics in resource_metrics.scope_metrics
        for metric in scope_metrics.metrics
    }


def test_instrumentation_configuration_rejects_invalid_ownership_and_policy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(DefinitionError, match="at least one") as missing:
        HarnessInstrumentation()
    assert missing.value.code == "instrumentation_provider_missing"

    _, _, meter_provider, _ = _providers()
    metrics_only = HarnessInstrumentation(meter_provider=meter_provider)
    assert metrics_only.trace_content is HarnessTraceContent.STANDARD

    with pytest.raises(DefinitionError, match="trace_content") as content:
        HarnessInstrumentation(
            meter_provider=meter_provider,
            trace_content="standard",  # type: ignore[arg-type]
        )
    assert content.value.code == "instrumentation_policy_invalid"

    with pytest.raises(DefinitionError, match="HarnessInstrumentation") as invalid:
        HarnessBuilder(instrumentation=object())  # type: ignore[arg-type]
    assert invalid.value.code == "instrumentation_invalid"

    assert _build(None) is not None
    with pytest.raises(DefinitionError) as selection_invalid:
        HarnessBuilder(instrumentation="invalid")  # type: ignore[arg-type]
    assert selection_invalid.value.code == "instrumentation_invalid"


@pytest.mark.parametrize(
    ("name", "value"),
    (
        ("A13N_HARNESS_TRACE_LEVEL", "standard"),
        ("A13N_HARNESS_TRACE_CONTENT", "invalid"),
        ("A13N_HARNESS_METRICS", "invalid"),
    ),
)
def test_environment_rejects_unsupported_observation_policy(
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    value: str,
) -> None:
    monkeypatch.setenv(name, value)

    with pytest.raises(DefinitionError) as invalid:
        HarnessBuilder()

    assert invalid.value.code == "instrumentation_environment_invalid"
    assert invalid.value.details == {"field": name}


class _DynamicInstrumentationCapability(AbstractCapability[Any]):
    def __init__(self, instrumentation: Instrumentation) -> None:
        self._instrumentation = instrumentation

    async def for_run(self, ctx: Any) -> AbstractCapability[Any]:
        del ctx
        return self._instrumentation


def test_pydantic_instrumentation_and_instrumented_models_are_rejected() -> None:
    tracer_provider, _, _, _ = _providers()
    pydantic_instrumentation = Instrumentation(settings=InstrumentationSettings(tracer_provider=tracer_provider))
    with pytest.raises(DefinitionError, match="reserved") as definition_conflict:
        HarnessBuilder().build(
            AgentSpec(name="conflict"),
            output_type=str,
            model=_model(),
            capabilities=[pydantic_instrumentation],
        )
    assert definition_conflict.value.code == "instrumentation_owner_conflict"

    executable = _build(None)
    with pytest.raises(DefinitionError, match="Agent instrumentation") as run_conflict:
        executable.stream(
            "hello",
            bindings=RunBindings.embedded(capabilities=[pydantic_instrumentation]),
        )
    assert run_conflict.value.code == "instrumentation_owner_conflict"

    wrapped = InstrumentedModel(
        _model(),
        InstrumentationSettings(tracer_provider=tracer_provider),
    )
    with pytest.raises(DefinitionError, match="InstrumentedModel") as model_conflict:
        _build(None, model=wrapped)
    assert model_conflict.value.code == "instrumentation_owner_conflict"


async def test_enabled_trace_uses_current_host_parent_and_detaches_at_public_boundaries() -> None:
    tracer_provider, exporter, _, _ = _providers()
    model_span_ids: list[int] = []
    executable = _build(
        HarnessInstrumentation(tracer_provider=tracer_provider),
        model=_model(model_span_ids),
    )
    host_tracer = tracer_provider.get_tracer("test-host")

    with host_tracer.start_as_current_span("host.root") as host_span:
        async with executable.stream("hello", bindings=RunBindings.embedded()) as stream:
            assert trace.get_current_span() is host_span
            async for item in stream:
                assert trace.get_current_span() is host_span
                assert item.run_id == stream.run_id

    spans = exporter.get_finished_spans()
    run_span = next(span for span in spans if span.name == "harness.run")
    attempt_span = next(span for span in spans if span.attributes.get("gen_ai.operation.name") == "invoke_agent")
    request_span = next(span for span in spans if span.attributes.get("gen_ai.operation.name") == "chat")
    assert run_span.parent is not None
    assert run_span.parent.span_id == host_span.get_span_context().span_id
    assert attempt_span.parent is not None and attempt_span.parent.span_id == run_span.context.span_id
    assert request_span.parent is not None and request_span.parent.span_id == attempt_span.context.span_id
    assert model_span_ids == [request_span.context.span_id]
    assert run_span.attributes["a13n.run.outcome"] == "completed"
    assert run_span.status.status_code is StatusCode.UNSET


async def test_identity_and_lineage_use_only_the_bounded_attribute_registry() -> None:
    tracer_provider, exporter, _, _ = _providers()
    instance = AgentInstanceContext(
        identity=AgentIdentityRef(
            issuer="https://identity.example",
            subject="workload-subject",
            agent_id="research-agent",
            user_id="user-42",
            tenant_id="must-not-be-projected",
        ),
        agent_instance_id="agent-instance-42",
        parent_agent_instance_id="agent-instance-parent",
        delegation_id="delegation-42",
        actor="host.scheduler",
        host_refs={"request_id": "must-not-be-projected"},
    )
    bindings = RunBindings(instance=instance)
    executable = _build(
        HarnessInstrumentation(
            tracer_provider=tracer_provider,
        )
    )

    result = await executable.run("hello", bindings=bindings)
    assert result.status == "completed"

    spans = exporter.get_finished_spans()
    run_span = next(span for span in spans if span.name == "harness.run")
    attempt_span = next(span for span in spans if span.attributes.get("gen_ai.operation.name") == "invoke_agent")
    identity_attributes = {
        "a13n.agent.identity.issuer": "https://identity.example",
        "a13n.agent.identity.subject": "workload-subject",
        "a13n.agent.id": "research-agent",
        "a13n.user.id": "user-42",
        "a13n.agent.instance.id": "agent-instance-42",
        "a13n.agent.parent_instance.id": "agent-instance-parent",
        "a13n.delegation.id": "delegation-42",
        "a13n.actor": "host.scheduler",
    }
    assert {key: run_span.attributes[key] for key in identity_attributes} == identity_attributes
    assert {key: attempt_span.attributes[key] for key in identity_attributes} == identity_attributes
    assert "tenant_id" not in str(run_span.attributes)
    assert "must-not-be-projected" not in str(run_span.attributes)
    assert "tenant_id" not in str(attempt_span.attributes)
    assert "must-not-be-projected" not in str(attempt_span.attributes)


class _ObservedFixedCostCapability(AbstractModelCostCapability):
    @property
    def revision(self) -> str:
        return "pricing-2026-08"

    def quote(self, value: ModelCostInput) -> ModelCostQuote:
        del value
        return ModelCostQuote(
            cost_usd=Decimal("0.125"),
            source="custom",
            pricing_revision=self.revision,
            rule_id="fixed-observation-test",
        )


class _ObservedUsageModel(TestModel):
    @asynccontextmanager
    async def request_stream(
        self,
        messages: list[ModelMessage],
        model_settings: ModelSettings | None,
        model_request_parameters: ModelRequestParameters,
        run_context: RunContext[object] | None = None,
    ) -> AsyncGenerator[StreamedResponse]:
        async with super().request_stream(
            messages,
            model_settings,
            model_request_parameters,
            run_context,
        ) as stream:
            stream.usage.input_tokens = 100
            stream.usage.cache_write_tokens = 20
            stream.usage.cache_read_tokens = 30
            stream.usage.output_tokens = 40
            stream.usage.input_audio_tokens = 5
            stream.usage.cache_audio_read_tokens = 6
            stream.usage.output_audio_tokens = 7
            stream.usage.details = {
                "input_tokens": 100,
                "output_tokens": 40,
                "reasoning_tokens": 8,
            }
            yield stream


async def test_model_span_uses_native_usage_and_bounded_custom_cost_enrichment() -> None:
    tracer_provider, exporter, _, _ = _providers()

    executable = HarnessBuilder(
        instrumentation=HarnessInstrumentation(
            tracer_provider=tracer_provider,
        )
    ).build(
        AgentSpec(name="usage-observation-agent"),
        output_type=str,
        model=_ObservedUsageModel(custom_output_text="done", model_name="usage-observation-model"),
        capabilities=(_ObservedFixedCostCapability(),),
    )

    result = await executable.run("hello", bindings=RunBindings.embedded())
    assert result.status == "completed"

    request_span = next(
        span for span in exporter.get_finished_spans() if span.attributes.get("gen_ai.operation.name") == "chat"
    )
    assert request_span.attributes["gen_ai.usage.input_tokens"] == 100
    assert request_span.attributes["gen_ai.usage.output_tokens"] >= 40
    assert request_span.attributes["gen_ai.usage.cache_creation.input_tokens"] == 20
    assert request_span.attributes["gen_ai.usage.cache_read.input_tokens"] == 30
    assert request_span.attributes["gen_ai.usage.details.input_audio_tokens"] == 5
    assert request_span.attributes["gen_ai.usage.details.cache_audio_read_tokens"] == 6
    assert request_span.attributes["gen_ai.usage.details.output_audio_tokens"] == 7
    assert request_span.attributes["gen_ai.usage.details.reasoning_tokens"] == 8
    assert request_span.attributes["gen_ai.usage.cost"] == 0.125
    assert request_span.attributes["a13n.usage.cost.source"] == "custom"
    assert request_span.attributes["a13n.usage.pricing.status"] == "applied"
    assert request_span.attributes["a13n.usage.pricing.revision"] == "pricing-2026-08"
    assert request_span.attributes["a13n.usage.pricing.rule.id"] == "fixed-observation-test"
    assert "gen_ai.usage.details.input_tokens" not in request_span.attributes
    assert "gen_ai.usage.details.output_tokens" not in request_span.attributes
    assert "a13n.usage.input_tokens" not in request_span.attributes
    assert "a13n.usage.output_tokens" not in request_span.attributes
    attempt_span = next(
        span for span in exporter.get_finished_spans() if span.attributes.get("gen_ai.operation.name") == "invoke_agent"
    )
    assert "gen_ai.usage.cost" not in attempt_span.attributes
    assert not any(key.startswith("a13n.usage.") for key in attempt_span.attributes)


async def test_enabled_trace_uses_native_pydantic_spans_and_attempt_correlation() -> None:
    tracer_provider, exporter, _, _ = _providers()
    bindings = RunBindings.embedded()
    executable = _build(
        HarnessInstrumentation(
            tracer_provider=tracer_provider,
        )
    )

    result = await executable.run("hello", bindings=bindings)
    assert result.status == "completed"

    spans = exporter.get_finished_spans()
    run_span = next(span for span in spans if span.name == "harness.run")
    attempt_span = next(span for span in spans if span.attributes.get("gen_ai.operation.name") == "invoke_agent")
    request_span = next(span for span in spans if span.attributes.get("gen_ai.operation.name") == "chat")
    assert attempt_span.parent is not None and attempt_span.parent.span_id == run_span.context.span_id
    assert request_span.parent is not None and request_span.parent.span_id == attempt_span.context.span_id
    assert attempt_span.attributes["a13n.model_attempt.index"] == 0
    assert attempt_span.attributes["a13n.agent.instance.id"] == bindings.instance.agent_instance_id
    assert attempt_span.attributes["gen_ai.conversation.id"] == result.thread_id
    assert str(attempt_span.attributes["gen_ai.agent.call.id"]).startswith("model-attempt-")
    assert "hello" in str(attempt_span.attributes)


async def test_metrics_only_records_exact_low_cardinality_harness_registry() -> None:
    tracer_provider, exporter, meter_provider, reader = _providers()
    model_span_ids: list[int] = []
    executable = _build(
        HarnessInstrumentation(meter_provider=meter_provider),
        model=_model(model_span_ids),
    )

    host_tracer = tracer_provider.get_tracer("test-host")
    with host_tracer.start_as_current_span("host.root") as host_span:
        result = await executable.run("hello", bindings=RunBindings.embedded())
    assert result.status == "completed"
    assert model_span_ids == [host_span.get_span_context().span_id]
    assert [span.name for span in exporter.get_finished_spans()] == ["host.root"]

    metrics = _metric_map(reader)
    assert {
        "a13n.harness.run.duration",
        "a13n.harness.run.active",
        "a13n.harness.run.model_attempts",
        "gen_ai.client.token.usage",
        "gen_ai.client.operation.time_to_first_chunk",
    } <= set(metrics)
    assert metrics["a13n.harness.run.duration"].unit == "s"
    assert metrics["a13n.harness.run.active"].unit == "{run}"
    assert metrics["a13n.harness.run.model_attempts"].unit == "{attempt}"
    assert "a13n.harness.operation.duration" not in metrics

    duration_point = metrics["a13n.harness.run.duration"].data.data_points[0]
    attempts_point = metrics["a13n.harness.run.model_attempts"].data.data_points[0]
    active_point = metrics["a13n.harness.run.active"].data.data_points[0]
    assert dict(duration_point.attributes) == {"a13n.run.outcome": "completed"}
    # Seconds get buckets sized for seconds, not the OpenTelemetry defaults sized for milliseconds.
    assert duration_point.explicit_bounds[:3] == (1, 2.5, 5)
    assert dict(attempts_point.attributes) == {"a13n.run.outcome": "completed"}
    assert attempts_point.sum == 1
    assert active_point.value == 0


async def test_recovery_attempts_share_one_run_and_record_attempt_count() -> None:
    calls = 0

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        nonlocal calls
        del messages, info
        calls += 1
        if calls == 1:
            raise UnexpectedModelBehavior("Streamed response ended without content or tool calls")
        yield "recovered"

    tracer_provider, exporter, meter_provider, reader = _providers()
    executable = HarnessBuilder(
        instrumentation=HarnessInstrumentation(
            tracer_provider=tracer_provider,
            meter_provider=meter_provider,
        )
    ).build(
        AgentSpec(name="recovery-agent"),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        model_recovery=ModelRecoveryPolicy(
            enabled=True,
            max_attempts=2,
            backoff_initial_seconds=0.001,
            backoff_max_seconds=0.001,
        ),
    )

    result = await executable.run("hello", bindings=RunBindings.embedded())
    assert result.output == "recovered"
    metrics = _metric_map(reader)
    attempts = metrics["a13n.harness.run.model_attempts"].data.data_points[0]
    assert attempts.sum == 2
    recovery_points = [
        point
        for point in metrics["a13n.harness.operation.duration"].data.data_points
        if point.attributes["a13n.operation.kind"] == "recovery"
    ]
    assert recovery_points
    recovery_spans = [
        span
        for span in exporter.get_finished_spans()
        if span.name == "harness.operation" and span.attributes["a13n.operation.kind"] == "recovery"
    ]
    assert {span.attributes["a13n.recovery.step"] for span in recovery_spans} == {"backoff", "build_prompt"}
    for span in recovery_spans:
        assert span.attributes["a13n.recovery.next_attempt"] == 2
        assert span.attributes["a13n.operation.status"] == "completed"
        assert span.attributes["a13n.output.capture"] == "captured"


class _ShortCircuitPlugin(AbstractHarnessPlugin):
    @property
    def plugin_id(self) -> str:
        return "observation-short-circuit"

    async def wrap_run(
        self,
        exchange: PluginRunExchange,
        call_next: PluginRunNext,
    ) -> HarnessRunResult:
        del call_next
        return HarnessRunResult(
            thread_id=exchange.context.thread_id,
            run_id=exchange.context.run_id,
            status="completed",
            output="cached",
            state=await exchange.export_current_state(),
            usage=RunUsageSummary(),
        )


class _CleanupFailurePlugin(AbstractHarnessPlugin):
    @property
    def plugin_id(self) -> str:
        return "observation-cleanup-failure"

    async def wrap_run(
        self,
        exchange: PluginRunExchange,
        call_next: PluginRunNext,
    ) -> HarnessRunResult:
        try:
            return await call_next(exchange)
        finally:
            raise RuntimeError("cleanup failed")


async def test_cleanup_failure_marks_the_logical_run_failed_without_raw_exception_fields() -> None:
    tracer_provider, exporter, _, _ = _providers()
    executable = HarnessBuilder(instrumentation=HarnessInstrumentation(tracer_provider=tracer_provider)).build(
        AgentSpec(name="cleanup-agent"),
        output_type=str,
        model=_model(),
        plugins=[_CleanupFailurePlugin()],
    )

    with pytest.raises(RunCleanupError):
        await executable.run("hello", bindings=RunBindings.embedded())

    run_span = next(span for span in exporter.get_finished_spans() if span.name == "harness.run")
    assert run_span.attributes["a13n.run.outcome"] == "failed"
    assert run_span.attributes["a13n.run.failure.code"] == "run_cleanup_failed"
    assert run_span.status.status_code is StatusCode.ERROR
    assert run_span.events == ()
    assert "cleanup failed" not in str(run_span.attributes)


class _RaisingExporter(SpanExporter):
    def export(self, spans: Any) -> SpanExportResult:
        del spans
        raise RuntimeError("export failed")

    def shutdown(self) -> None:
        pass


async def test_inline_subagent_native_spans_preserve_root_conversation_id() -> None:
    provider, exporter, _, _ = _providers()

    async def parent_model(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str | DeltaToolCalls]:
        if isinstance(messages[-1], ModelRequest) and any(
            isinstance(part, ToolReturnPart) for part in messages[-1].parts
        ):
            yield "parent done"
        else:
            yield {
                0: DeltaToolCall(
                    name="delegate", json_args='{"subagent":"reviewer","prompt":"Review"}', tool_call_id="delegate-1"
                )
            }

    async def allow(*args: Any, **kwargs: Any) -> InvocationPolicyDecision:
        return InvocationPolicyDecision.allow()

    child = AgentDefinition(agent=AgentSpec(name="reviewer"), output_type=str, model=_model())
    parent = AgentDefinition(
        agent=AgentSpec(name="parent"),
        output_type=str,
        model=FunctionModel(stream_function=parent_model),
        capabilities=(SubagentCapability(),),
        subagents=(SubagentDefinition(name="reviewer", description="Review a task.", agent=child),),
    )
    executable = HarnessBuilder(instrumentation=HarnessInstrumentation(tracer_provider=provider)).build(parent)
    result = await executable.run(
        "Delegate the review",
        bindings=RunBindings.embedded(
            capabilities=(InvocationPolicyCapability(evaluator=allow),),
        ),
    )
    assert result.output_or_raise() == "parent done"
    assert result.state is not None
    parent_thread_id = result.state.thread_id
    root_conversation = "pydantic_ai.root_conversation_id"
    conversation = "gen_ai.conversation.id"
    native_spans = [
        span.attributes
        for span in exporter.get_finished_spans()
        if span.attributes.get("gen_ai.operation.name") in {"invoke_agent", "chat"}
        and span.attributes.get(conversation) is not None
    ]
    parent_spans = [attrs for attrs in native_spans if attrs[conversation] == parent_thread_id]
    child_spans = [attrs for attrs in native_spans if attrs[conversation] != parent_thread_id]
    assert parent_spans and all(root_conversation not in attrs for attrs in parent_spans)
    assert {attrs["gen_ai.operation.name"] for attrs in child_spans} == {"invoke_agent", "chat"}
    for attrs in child_spans:
        assert attrs[root_conversation] == parent_thread_id
        assert attrs["a13n.thread.id"] == attrs[conversation]
        assert attrs["langfuse.observation.type"] in {"agent", "generation"}


# Root and phase content only distinguish NONE from recorded content; FULL adds only binary and request detail.
@pytest.mark.parametrize("content", [HarnessTraceContent.NONE, HarnessTraceContent.STANDARD])
async def test_run_content_and_phases_follow_policy_and_native_ownership(content):
    import json

    provider, exporter, _, _ = _providers()
    executable = _build(HarnessInstrumentation(tracer_provider=provider, trace_content=content))
    result = await executable.run("only this turn")
    spans = exporter.get_finished_spans()
    root = next(span for span in spans if span.name == "harness.run")
    prepare = next(span for span in spans if span.name == "harness.prepare")
    finalize = next(span for span in spans if span.name == "harness.finalize")
    attempt = next(span for span in spans if span.attributes.get("gen_ai.operation.name") == "invoke_agent")
    assert prepare.parent.span_id == finalize.parent.span_id == attempt.parent.span_id == root.context.span_id
    assert root.start_time <= prepare.start_time < prepare.end_time <= attempt.start_time
    assert attempt.end_time <= finalize.start_time < finalize.end_time <= root.end_time
    assert root.attributes["a13n.output.kind"] == result.status
    if content is HarnessTraceContent.NONE:
        assert "a13n.input" not in root.attributes and "a13n.output" not in root.attributes
        assert "langfuse.trace.input" not in root.attributes
    else:
        assert json.loads(root.attributes["a13n.input"]) == "only this turn"
        assert json.loads(root.attributes["a13n.output"]) == result.output
        assert root.attributes["langfuse.observation.output"] == root.attributes["a13n.output"]
    for span in spans:
        if span is not root:
            assert "a13n.input" not in span.attributes
            assert "langfuse.trace.output" not in span.attributes
            if span.name not in {"harness.prepare", "harness.finalize"} or content is HarnessTraceContent.NONE:
                assert "a13n.output" not in span.attributes
    assert prepare.attributes["a13n.phase.status"] == "completed"
    assert finalize.attributes["langfuse.observation.metadata.finalize_cleanup_error_count"] == 0
    if content is not HarnessTraceContent.NONE:
        assert json.loads(prepare.attributes["a13n.output"]) == {
            "environment_bound": True,
            "context_ready": True,
            "plugin_count": 0,
        }
        assert json.loads(finalize.attributes["a13n.output"]) == {
            "state_available": True,
            "cleanup_error_count": 0,
            "state_export_failed": False,
            "cancelled": False,
        }


def test_redact_json_hides_authority_but_keeps_usage_counts():
    value = {
        "Authorization": "Bearer abc",
        "headers": {"x-api-key": "sk-live", "accept": "application/json"},
        "usage": {"input_tokens": 3, "output_tokens": 5},
        "messages": ["use Bearer xyz.123 now", {"password": "hunter2"}],
    }

    assert redact_json(value) == {
        "Authorization": "[REDACTED]",
        "headers": {"x-api-key": "[REDACTED]", "accept": "application/json"},
        "usage": {"input_tokens": 3, "output_tokens": 5},
        "messages": ["use Bearer [REDACTED] now", {"password": "[REDACTED]"}],
    }
    assert value["messages"][1] == {"password": "hunter2"}
