"""Harness policies at each native ModelFallback attempt."""

from dataclasses import replace
from decimal import Decimal

import pytest
from a13n_harness import AgentSpec, HarnessBuilder, HarnessState, RunBindings
from a13n_harness.metering import ModelUsageBinding, ModelUsageCapability
from a13n_harness.model_affinity import derive_model_affinity_id
from a13n_harness.model_calls import ModelCall, ModelCallCheckError
from a13n_harness.models.capability import SelfHealingModelCapability
from a13n_harness.models.request_headers import ModelRequestHeadersCapability
from a13n_harness.models.self_healing import SelfHealingModel
from a13n_harness.pricing import AbstractModelCostCapability
from a13n_harness.usage import ModelUsageRecord, UsageCapability
from pydantic_ai import Agent
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.capabilities.model_fallback import ModelFallback
from pydantic_ai.exceptions import ModelHTTPError, RetryModelRequest
from pydantic_ai.messages import ModelRequest, ModelResponse, TextPart, ThinkingPart, UserPromptPart
from pydantic_ai.models.function import FunctionModel
from pydantic_ai.models.wrapper import WrapperModel
from pydantic_ai.usage import RequestUsage, UsageLimits

pytestmark = pytest.mark.anyio


class _Admission:
    def __init__(self, *, deny: str | None = None) -> None:
        self.calls: list[ModelCall] = []
        self.deny = deny

    async def check(self, call: ModelCall) -> None:
        self.calls.append(call)
        if self.deny is not None and call.model_name == self.deny:
            raise PermissionError("fallback denied")


@pytest.mark.parametrize("sticky", [False, True])
async def test_streaming_fallback_meters_both_models_and_derives_attempt_local_affinity(sticky):
    requests = []
    admission = _Admission()

    async def primary(messages, info):
        requests.append(("gpt-4.1", info.model_settings))
        raise ModelHTTPError(503, "gpt-4.1", {"error": "unavailable"})
        yield  # pragma: no cover

    async def secondary(messages, info):
        requests.append(("secondary", info.model_settings))
        yield "done"

    fallback = FunctionModel(
        stream_function=secondary,
        model_name="secondary",
        settings={"extra_headers": {"X-Candidate": "secondary"}},
    )
    executable = HarnessBuilder(session_affinity_header="x-session-id").build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(
            stream_function=primary,
            model_name="gpt-4.1",
            settings={"extra_headers": {"X-Candidate": "primary"}},
        ),
        capabilities=(ModelFallback(fallback, sticky=sticky),),
    )
    bindings = RunBindings.embedded(model_call_check=admission)
    first = await executable.run("go", bindings=bindings)
    assert first.output_or_raise() == "done"
    assert first.usage.requests == 2
    assert [record.model_name for record in first.usage_records if isinstance(record, ModelUsageRecord)] == [
        "gpt-4.1",
        "secondary",
    ]
    affinity_id = derive_model_affinity_id(first.thread_id)
    assert [name for name, _ in requests] == ["gpt-4.1", "secondary"]
    assert requests[0][1]["openai_prompt_cache_key"] == affinity_id
    assert "openai_prompt_cache_key" not in requests[1][1]
    assert [{key.lower(): value for key, value in settings["extra_headers"].items()} for _, settings in requests] == [
        {"x-session-id": affinity_id, "x-candidate": "primary"},
        {"x-session-id": affinity_id, "x-candidate": "secondary"},
    ]
    if sticky:
        second = await executable.run("again", bindings=bindings, previous_state=first.state)
        assert second.output_or_raise() == "done"
        assert second.usage.requests == 1
        assert requests[2:] == [requests[1]]
    assert [call.model_name for call in admission.calls] == [name for name, _ in requests]
    assert len({call.call_id for call in admission.calls}) == len(requests)


@pytest.mark.parametrize("guard", ["admission", "request-limit"])
async def test_fallback_cannot_bypass_dispatch_guards(guard):
    admission = _Admission(deny="secondary" if guard == "admission" else None)

    async def primary(messages, info):
        raise ModelHTTPError(503, "primary", {"error": "unavailable"})
        yield  # pragma: no cover

    async def secondary(messages, info):
        pytest.fail("the fallback must not be dispatched")
        yield  # pragma: no cover

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=primary, model_name="primary"),
        capabilities=(ModelFallback(FunctionModel(stream_function=secondary, model_name="secondary")),),
    )
    bindings = RunBindings.embedded(model_call_check=admission)
    if guard == "admission":
        async with executable.stream("go", bindings=bindings) as stream:
            with pytest.raises(ModelCallCheckError):
                async for _ in stream:
                    pass
            assert stream.usage.requests == 1
    else:
        result = await executable.run("go", bindings=bindings, usage_limits=UsageLimits(request_limit=1))
        assert result.status == "failed"
        assert result.usage.requests == 1
    assert [call.model_name for call in admission.calls] == (
        ["primary", "secondary"] if guard == "admission" else ["primary"]
    )


@pytest.mark.parametrize("nested_healing", [False, True])
async def test_streaming_fallback_self_heals_and_meters_the_secondary_repair(nested_healing):
    admission = _Admission()
    secondary_attempts = []

    async def primary(messages, info):
        raise ModelHTTPError(503, "primary", {"error": "unavailable"})
        yield  # pragma: no cover

    async def secondary(messages, info):
        ids = [part.id for msg in messages for part in msg.parts if isinstance(part, ThinkingPart)]
        secondary_attempts.append(ids)
        if len(secondary_attempts) == 1:
            raise ModelHTTPError(404, "secondary", {"code": 5008, "message": "Item with id 'rs_old' not found."})
        yield "repaired"

    candidate = FunctionModel(stream_function=secondary, model_name="secondary")
    healing = SelfHealingModel(candidate)
    wrapped = WrapperModel(healing)
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=primary, model_name="primary"),
        capabilities=(ModelFallback(wrapped if nested_healing else candidate),),
    )
    result = await executable.run(
        "continue",
        bindings=RunBindings.embedded(model_call_check=admission),
        previous_state=HarnessState.new(
            message_history=[
                ModelRequest(parts=[UserPromptPart("before")]),
                ModelResponse(parts=[ThinkingPart("reasoning", id="rs_old"), TextPart("answer")]),
            ]
        ),
    )
    assert result.output_or_raise() == "repaired"
    assert secondary_attempts[0] == ["rs_old"]
    assert "rs_old" not in secondary_attempts[1]
    assert result.usage.requests == 3
    assert [call.model_name for call in admission.calls] == ["primary", "secondary", "secondary"]
    assert wrapped.wrapped is healing and healing.wrapped is candidate


async def test_native_same_model_retry_replaces_the_previous_attempt_meter():
    class RetryOnce(AbstractCapability):
        async def on_model_request_error(self, ctx, *, request_context, error):
            if request_context.attempt == 1:
                raise RetryModelRequest()
            raise error

    attempts = 0
    admission = _Admission()

    async def provider(messages, info):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise ModelHTTPError(503, "primary", {"error": "unavailable"})
        yield "done"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=provider, model_name="primary"),
        capabilities=(RetryOnce(),),
    )
    result = await executable.run("go", bindings=RunBindings.embedded(model_call_check=admission))
    assert result.output_or_raise() == "done"
    assert attempts == result.usage.requests == len(admission.calls) == 2


@pytest.mark.parametrize("auxiliary", [False, True])
async def test_ordinary_fallback_meters_rejected_response_and_enriches_accepted_response(auxiliary):
    admission = _Admission()

    def primary(messages, info):
        return ModelResponse(parts=[], finish_reason="error", usage=RequestUsage(input_tokens=2, cost=Decimal("0.1")))

    def secondary(messages, info):
        return ModelResponse(parts=[TextPart("done")], usage=RequestUsage(input_tokens=3, cost=Decimal("0.2")))

    model = FunctionModel(primary, model_name="primary")
    fallback = ModelFallback(FunctionModel(secondary, model_name="secondary"))
    if auxiliary:
        binding = replace(ModelUsageBinding.standalone(source="media"), model_call_check=admission)
        agent = Agent(model, capabilities=[fallback, ModelUsageCapability(binding)])
        result = await agent.run("go")
        ledger = binding.ledger
    else:
        executable = HarnessBuilder().build(AgentSpec(), output_type=str, model=model, capabilities=(fallback,))
        agent = executable._agent
        capabilities = []

        def collect(capability):
            if isinstance(
                capability,
                ModelFallback
                | SelfHealingModelCapability
                | UsageCapability
                | ModelRequestHeadersCapability
                | AbstractModelCostCapability,
            ):
                capabilities.append(capability)

        agent.root_capability.apply(collect)
        # Keep the built model policies but omit the tool event processors that force native streaming.
        async with executable.stream("go", bindings=RunBindings.embedded(model_call_check=admission)) as stream:
            with agent.override(capabilities=capabilities):
                result = await agent.run("go", deps=stream.context)
            ledger = stream.context.usage_attribution
    assert result.output == "done"
    assert result.response.usage.cost == Decimal("0.2")
    assert ledger.summary().requests == 2
    assert ledger.summary().cost == Decimal("0.3")
    assert [call.model_name for call in admission.calls] == ["primary", "secondary"]
