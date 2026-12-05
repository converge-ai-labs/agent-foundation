from __future__ import annotations

import ssl
from collections.abc import AsyncIterator, Sequence

import httpx2
import pytest
from a13n_harness import (
    AgentContext,
    DeferredToolResume,
    HarnessBuilder,
    HarnessEvent,
    ModelRecoveryPolicy,
    RunBindings,
)
from a13n_harness.capabilities.lifecycle import LifecycleEventCapability
from a13n_harness.events import HarnessExtensionEvent
from a13n_harness.recovery import is_recoverable_model_failure
from openai import AsyncOpenAI
from pydantic_ai import Agent, RunContext
from pydantic_ai.agent.spec import AgentSpec
from pydantic_ai.capabilities import AbstractCapability, Capability
from pydantic_ai.exceptions import (
    ContentFilterError,
    ModelAPIError,
    ModelConnectionError,
    ModelContextWindowExceededError,
    ModelEmptyResponseError,
    ModelHTTPError,
    ModelInvalidResponseError,
    ModelOverloadedError,
    ModelQuotaExceededError,
    ModelRateLimitError,
    ModelServerError,
    ModelTimeoutError,
    ModelUnavailableError,
    UnexpectedModelBehavior,
)
from pydantic_ai.messages import ModelMessage, ModelRequest, ModelResponse, TextPart, ToolReturnPart
from pydantic_ai.models import ModelRequestContext
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.openai import OpenAIProvider
from pydantic_ai.tools import ToolDefinition
from pydantic_ai.toolsets import ExternalToolset

pytestmark = pytest.mark.anyio


async def test_success_replenishes_budget_and_resets_backoff(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = 0
    tools = 0
    delays: list[int] = []
    prompts: list[int] = []

    def delay(self: ModelRecoveryPolicy, index: int) -> float:
        delays.append(index)
        return 0

    def prompt(error: BaseException, index: int, messages: Sequence[ModelMessage]) -> str:
        prompts.append(index)
        return "continue"

    def progress() -> str:
        nonlocal tools
        tools += 1
        return "done"

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str | dict[int, DeltaToolCall]]:
        nonlocal calls
        calls += 1
        if calls % 3:
            yield "partial"
            raise httpx2.ReadError("disconnected")
        if calls < 9:
            yield {0: DeltaToolCall(name="progress", json_args="{}", tool_call_id=f"call-{calls}")}
        else:
            yield "finished"

    monkeypatch.setattr(ModelRecoveryPolicy, "delay", delay)
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        capabilities=(Capability(tools=[progress], id="progress"),),
        model_recovery=ModelRecoveryPolicy(enabled=True, max_attempts=3, prompt_factory=prompt),
    )
    events = []
    async with executable.stream("start") as run:
        async for event in run:
            if isinstance(event, HarnessEvent):
                events.append(event)
        result = run.result
    assert result is not None
    notices = [
        event.event.payload["attempt"]
        for event in events
        if isinstance(event.event, HarnessExtensionEvent) and event.event.kind == "recovery"
    ]
    assert notices == [2, 3, 2, 3, 2, 3]
    assert [event.sequence for event in events] == sorted({event.sequence for event in events})

    assert result.output_or_raise() == "finished"
    assert calls == result.usage.requests == 9
    assert tools == 2
    assert delays == prompts == [1, 2, 1, 2, 1, 2]
    assert len({message.run_id for message in result.all_messages() if isinstance(message, ModelResponse)}) == 7


async def test_auxiliary_success_does_not_replenish_primary_budget() -> None:
    auxiliary_calls = 0
    primary_calls = 0

    def auxiliary_response(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        nonlocal auxiliary_calls
        auxiliary_calls += 1
        return ModelResponse(parts=[TextPart("summary")])

    auxiliary = Agent(
        model=FunctionModel(auxiliary_response),
        deps_type=AgentContext,
        capabilities=[LifecycleEventCapability()],
    )

    class AuxiliaryRequest(AbstractCapability[AgentContext]):
        async def before_model_request(
            self, ctx: RunContext[AgentContext], request_context: ModelRequestContext
        ) -> ModelRequestContext:
            # Like compaction, use a different native invocation with shared deps
            # and a non-streamed successful response before the primary request.
            result = await auxiliary.run("summarize", deps=ctx.deps)
            assert result.output == "summary"
            return request_context

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        nonlocal primary_calls
        primary_calls += 1
        raise httpx2.ConnectError("unavailable")
        yield "unreachable"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        capabilities=(AuxiliaryRequest(),),
        model_recovery=ModelRecoveryPolicy(enabled=True, max_attempts=3, backoff_initial_seconds=0),
    )
    result = await executable.run("start")
    assert result.failure is not None
    assert result.failure.code == "model_recovery_exhausted"
    assert primary_calls == auxiliary_calls == 3


def _raw_http_error(status: int, body: object = None) -> httpx2.HTTPStatusError:
    request = httpx2.Request("POST", "https://example.test/model")
    response = httpx2.Response(status, json=body, request=request)
    return httpx2.HTTPStatusError("provider error", request=request, response=response)


def test_http_status_recoverability_classification() -> None:
    for status in (408, 429, 500, 502, 503, 504, 529):
        assert is_recoverable_model_failure(ModelHTTPError(status, "test"))
        assert is_recoverable_model_failure(_raw_http_error(status))

    for status in (400, 401, 501, 505):
        assert not is_recoverable_model_failure(ModelHTTPError(status, "test"))
        assert not is_recoverable_model_failure(_raw_http_error(status))
        assert not is_recoverable_model_failure(
            ModelHTTPError.for_category(ModelServerError, status_code=status, model_name="test")
        )


def test_native_transient_and_terminal_category_classification() -> None:
    for category in (
        ModelRateLimitError,
        ModelUnavailableError,
        ModelOverloadedError,
        ModelServerError,
        ModelConnectionError,
        ModelTimeoutError,
    ):
        error = category("test", "opaque provider failure")
        assert is_recoverable_model_failure(error)
        wrapper = ModelAPIError("test", "provider wrapper")
        wrapper.__cause__ = error
        assert is_recoverable_model_failure(wrapper)

    for category in (ModelQuotaExceededError, ModelContextWindowExceededError):
        for status in (None, 429, 503):
            error = (
                category("test", "opaque provider failure")
                if status is None
                else ModelHTTPError.for_category(category, status_code=status, model_name="test")
            )
            assert not is_recoverable_model_failure(error)
            wrapper = ModelConnectionError("test", "provider wrapper")
            wrapper.__cause__ = error
            assert not is_recoverable_model_failure(wrapper)
            http_wrapper = ModelHTTPError(503, "test")
            http_wrapper.__cause__ = wrapper
            assert not is_recoverable_model_failure(http_wrapper)


@pytest.mark.parametrize(
    ("code", "attempts", "failure_code"),
    [
        ("credit_balance_exhausted", 1, "agent_run_failed"),
        ("organization_spend_limit_exceeded", 1, "agent_run_failed"),
        ("rate_limit_exceeded", 2, "model_recovery_exhausted"),
    ],
)
async def test_openai_native_quota_and_rate_limit_recovery(code: str, attempts: int, failure_code: str) -> None:
    calls = 0

    def handle(request: httpx2.Request) -> httpx2.Response:
        nonlocal calls
        calls += 1
        return httpx2.Response(429, json={"error": {"code": code, "message": "opaque provider failure"}})

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handle)) as http_client:
        async with AsyncOpenAI(
            api_key="test", base_url="https://example.test/v1", http_client=http_client, max_retries=0
        ) as client:
            executable = HarnessBuilder().build(
                AgentSpec(),
                output_type=str,
                model=OpenAIChatModel("test", provider=OpenAIProvider(openai_client=client)),
                model_recovery=ModelRecoveryPolicy(enabled=True, max_attempts=2, backoff_initial_seconds=0),
            )
            result = await executable.run("start", bindings=RunBindings.embedded())

    assert result.failure is not None
    assert result.failure.code == failure_code
    assert calls == attempts


def test_quota_network_tls_stream_and_unknown_cause_classification() -> None:
    # Every recognized code once, and every placement of the code field at least once.
    for nested, field, code in (
        (True, "code", "insufficient_quota"),
        (False, "code", "insufficient_quota"),
        (False, "type", "billing_hard_limit_reached"),
        (True, "type", "usage_limit_reached"),
    ):
        body = {"error": {field: code}} if nested else {field: code}
        assert not is_recoverable_model_failure(ModelHTTPError(429, "test", body))
        assert not is_recoverable_model_failure(_raw_http_error(429, body))

    for error in (
        httpx2.ConnectError("offline"),
        httpx2.ReadTimeout("timeout"),
        httpx2.RemoteProtocolError("truncated"),
        _raw_http_error(429),
        ConnectionResetError("reset"),
        TimeoutError("timeout"),
    ):
        wrapper = ModelAPIError("test", "provider request failed")
        sdk_error = Exception("SDK wrapper")
        sdk_error.__cause__ = error
        wrapper.__cause__ = sdk_error
        assert is_recoverable_model_failure(error)
        assert is_recoverable_model_failure(wrapper)

    for error in (
        httpx2.ConnectError("TLS failed"),
        ModelConnectionError("test", "TLS failed"),
        ModelHTTPError(503, "test"),
    ):
        error.__cause__ = ssl.SSLCertVerificationError("invalid certificate")
        assert not is_recoverable_model_failure(error)

    for error in (
        ModelAPIError("test", "Streamed response ended without a `finish_reason`"),
        ModelEmptyResponseError("test", "Streamed response ended without content or tool calls"),
        UnexpectedModelBehavior("Streamed response ended without content or tool calls"),
    ):
        assert is_recoverable_model_failure(error)

    unknown = ModelAPIError("test", "SDK connection error")
    unknown.__cause__ = ValueError("invalid configuration")
    assert not is_recoverable_model_failure(unknown)

    cyclic = ModelAPIError("test", "unknown")
    cyclic.__cause__ = cyclic
    assert not is_recoverable_model_failure(cyclic)

    for terminal in (
        ContentFilterError("filtered"),
        ModelEmptyResponseError("test", "Chat completion returned no choices"),
        ModelInvalidResponseError("test", "Streamed response ended without content or tool calls"),
        RuntimeError("programming error"),
        httpx2.LocalProtocolError("invalid headers"),
    ):
        assert not is_recoverable_model_failure(terminal)


@pytest.mark.parametrize(
    "error",
    [
        ModelHTTPError(401, "test"),
        ModelQuotaExceededError("test", "quota exhausted"),
        ModelContextWindowExceededError("test", "context exhausted"),
        RuntimeError("programming error"),
    ],
)
async def test_permanent_and_unknown_model_failures_stop_without_retry(error: Exception) -> None:
    from a13n_harness import ContextRecoveryPolicy

    calls = 0

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        nonlocal calls
        calls += 1
        raise error
        yield "unreachable"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        model_recovery=ModelRecoveryPolicy(enabled=True, backoff_initial_seconds=0),
        # This test isolates transient retries from independent native overflow recovery.
        context_recovery=ContextRecoveryPolicy(enabled=False),
    )
    events = []
    async with executable.stream("start", bindings=RunBindings.embedded()) as run:
        async for event in run:
            if isinstance(event, HarnessEvent):
                events.append(event)
        result = run.result
    assert result is not None and result.failure is not None
    assert result.failure.code == "agent_run_failed"
    assert calls == 1
    assert not any(
        isinstance(event.event, HarnessExtensionEvent) and event.event.kind == "recovery" for event in events
    )


@pytest.mark.parametrize(
    "error",
    [
        httpx2.ReadError("tool network failure"),
        ModelConnectionError("tool", "opaque failure"),
    ],
)
async def test_transient_errors_from_tools_do_not_restart_model_execution(error: Exception) -> None:
    calls = 0

    def fail() -> str:
        raise error

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[dict[int, DeltaToolCall]]:
        nonlocal calls
        calls += 1
        yield {0: DeltaToolCall(name="fail", json_args="{}", tool_call_id="call-1")}

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        capabilities=(Capability(tools=[fail], id="fail"),),
        model_recovery=ModelRecoveryPolicy(enabled=True, backoff_initial_seconds=0),
    )
    if isinstance(error, ModelAPIError):
        result = await executable.run("start")
        assert result.failure is not None
        assert result.failure.code == "agent_run_failed"
    else:
        with pytest.raises(type(error)):
            await executable.run("start")
    assert calls == 1


async def test_budget_reset_does_not_reinject_deferred_results() -> None:
    calls = 0
    tools = 0

    external = ExternalToolset(
        [ToolDefinition(name="external", parameters_json_schema={"type": "object", "properties": {}})]
    )

    def progress() -> str:
        nonlocal tools
        tools += 1
        return "progress"

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str | dict[int, DeltaToolCall]]:
        nonlocal calls
        calls += 1
        if calls == 1:
            yield {0: DeltaToolCall(name="external", json_args="{}", tool_call_id="external-1")}
        elif calls in (2, 4):
            raise httpx2.ReadError("disconnected")
        elif calls == 3:
            yield {0: DeltaToolCall(name="progress", json_args="{}", tool_call_id="progress-1")}
        else:
            yield "finished"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        capabilities=(Capability(tools=[progress], toolsets=[external], id="tools"),),
        model_recovery=ModelRecoveryPolicy(enabled=True, max_attempts=2, backoff_initial_seconds=0),
    )
    first = await executable.run("start")
    assert first.deferred is not None and first.state is not None
    result = await executable.run(
        previous_state=first.state,
        deferred_resume=DeferredToolResume(
            first.deferred,
            first.deferred.build_results(calls={"external-1": "external result"}),
        ),
    )
    assert result.output_or_raise() == "finished"
    assert calls == 5 and tools == 1
    results = [
        part
        for message in result.all_messages()
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, ToolReturnPart) and part.tool_call_id == "external-1"
    ]
    assert len(results) == 1
    assert results[0].content == "external result"
