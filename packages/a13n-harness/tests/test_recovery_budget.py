from __future__ import annotations

import ssl
from collections.abc import AsyncIterator, Sequence

import httpx2
import pytest
from a13n_harness import (
    HarnessBuilder,
    HarnessEvent,
    ModelRecoveryPolicy,
    RunBindings,
)
from a13n_harness.events import HarnessExtensionEvent
from a13n_harness.recovery import is_recoverable_model_failure
from pydantic_ai.agent.spec import AgentSpec
from pydantic_ai.capabilities import Capability
from pydantic_ai.exceptions import (
    ModelAPIError,
    ModelConnectionError,
    ModelContextWindowExceededError,
    ModelHTTPError,
    ModelQuotaExceededError,
)
from pydantic_ai.messages import ModelMessage, ModelResponse
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel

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


def _raw_http_error(status: int, body: object = None) -> httpx2.HTTPStatusError:
    request = httpx2.Request("POST", "https://example.test/model")
    response = httpx2.Response(status, json=body, request=request)
    return httpx2.HTTPStatusError("provider error", request=request, response=response)


@pytest.mark.parametrize("status", [408, 429, 500, 502, 503, 504, 529])
def test_transient_http_status_is_recoverable(status: int) -> None:
    assert is_recoverable_model_failure(ModelHTTPError(status, "test"))
    assert is_recoverable_model_failure(_raw_http_error(status))


# Every recognized code once, and every placement of the code field at least once.
@pytest.mark.parametrize(
    ("nested", "field", "code"),
    [
        (True, "code", "insufficient_quota"),
        (False, "code", "insufficient_quota"),
        (False, "type", "billing_hard_limit_reached"),
        (True, "type", "usage_limit_reached"),
    ],
)
def test_permanent_quota_code_overrides_retryable_status(nested: bool, field: str, code: str) -> None:
    body = {"error": {field: code}} if nested else {field: code}
    assert not is_recoverable_model_failure(ModelHTTPError(429, "test", body))
    assert not is_recoverable_model_failure(_raw_http_error(429, body))


@pytest.mark.parametrize(
    "error",
    [httpx2.ConnectError("TLS failed"), ModelConnectionError("test", "TLS failed"), ModelHTTPError(503, "test")],
)
def test_certificate_verification_error_is_not_retried(error: Exception) -> None:
    error.__cause__ = ssl.SSLCertVerificationError("invalid certificate")
    assert not is_recoverable_model_failure(error)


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
        ModelHTTPError(503, "tool"),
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
