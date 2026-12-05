from __future__ import annotations

import json
from collections.abc import AsyncIterator
from dataclasses import dataclass

import pytest
from a13n_harness import (
    DeferredToolResume,
    DefinitionError,
    HarnessBuilder,
    RunBindings,
    RunError,
)
from a13n_harness.capabilities import CompactionCapability, CompactionPolicy
from a13n_harness.tools import (
    APPROVAL_PRESENTATION_KEY,
    HarnessTool,
    HarnessToolMetadata,
    InvocationPolicyCapability,
    InvocationPolicyDecision,
    ToolOutputPolicy,
)
from pydantic_ai import ToolApproved
from pydantic_ai.agent.spec import AgentSpec
from pydantic_ai.capabilities import Capability
from pydantic_ai.messages import ModelMessage, ModelRequest, ToolReturnPart
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, DeltaToolCalls, FunctionModel

pytestmark = pytest.mark.anyio


def _model() -> FunctionModel:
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
            yield {
                0: DeltaToolCall(
                    name="change",
                    json_args=json.dumps({"value": 1}),
                    tool_call_id="approval-1",
                )
            }
        else:
            yield f"done:{returns[-1].content}"

    return FunctionModel(stream_function=stream)


def _metadata(resolver=None) -> HarnessToolMetadata:
    return HarnessToolMetadata(
        tool_id="change",
        effects=frozenset({"write"}),
        credential_audiences=(),
        idempotency="provider_key",
        output_policy=ToolOutputPolicy(max_inline_bytes=1024, max_output_bytes=4096),
        resource_resolver=resolver,
    )


@dataclass
class _Policy:
    decision: InvocationPolicyDecision
    seen_values: list[int]

    async def __call__(self, invocation, metadata, *, context):
        del metadata, context
        self.seen_values.append(invocation.normalized_arguments["value"])
        return self.decision


def _build(
    executed: list[int],
    *,
    resolver=None,
    requires_approval: bool = True,
    retain_inputs: bool = False,
):
    def change(value: int) -> int:
        executed.append(value)
        return value

    capabilities = [
        Capability(
            tools=[
                HarnessTool(
                    change,
                    harness_metadata=_metadata(resolver),
                    requires_approval=requires_approval,
                )
            ],
            id="test-tools",
        )
    ]
    if retain_inputs:
        capabilities.append(CompactionCapability(CompactionPolicy(trigger_tokens=1_000_000)))
    return HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=_model(),
        capabilities=tuple(capabilities),
    )


async def _suspend(executable, policy: _Policy):
    result = await executable.run(
        "go",
        bindings=RunBindings.embedded(capabilities=(InvocationPolicyCapability(evaluator=policy),)),
    )
    assert result.status == "suspended"
    assert result.state is not None
    assert result.deferred is not None
    assert len(result.deferred.approvals) == 1
    return result


async def test_native_approval_suspends_and_resumes_with_fresh_authority() -> None:
    executed: list[int] = []
    executable = _build(executed)
    first = await _suspend(executable, _Policy(InvocationPolicyDecision.allow(), []))
    requests = first.deferred
    assert requests is not None

    fresh_policy = _Policy(InvocationPolicyDecision.allow(), [])
    second = await executable.run(
        bindings=RunBindings.embedded(capabilities=(InvocationPolicyCapability(evaluator=fresh_policy),)),
        previous_state=first.state,
        deferred_resume=DeferredToolResume(requests, requests.build_results(approve_all=True)),
    )

    assert second.status == "completed"
    assert executed == [1]
    assert fresh_policy.seen_values == [1]
    from a13n_harness.usage import UsageSnapshot

    assert first.state is not None and second.state is not None
    before = UsageSnapshot.from_state(first.state)
    after = UsageSnapshot.from_state(second.state)
    assert before is not None and after is not None
    assert before.usage_id != after.usage_id
    assert first.usage.requests == second.usage.requests == 1
    assert second.usage.tool_calls == 1


async def test_policy_requested_approval_is_satisfied_on_native_resume() -> None:
    executed: list[int] = []
    executable = _build(executed, requires_approval=False)
    first = await _suspend(
        executable,
        _Policy(InvocationPolicyDecision.require_approval("confirm write"), []),
    )
    requests = first.deferred
    assert requests is not None
    call_id = requests.approvals[0].target_call.tool_call_id
    assert requests.metadata[call_id][APPROVAL_PRESENTATION_KEY] == {
        "tool_id": "change",
        "target": "",
        "reason": "Tool policy requires approval.",
    }

    second = await executable.run(
        bindings=RunBindings.embedded(
            capabilities=(
                InvocationPolicyCapability(
                    evaluator=_Policy(InvocationPolicyDecision.require_approval("confirm write"), []),
                ),
            )
        ),
        previous_state=first.state,
        deferred_resume=DeferredToolResume(
            requests,
            requests.build_results(
                approve_all=True,
                metadata={call_id: {"approved_by": "user-1"}},
            ),
        ),
    )

    assert second.status == "completed"
    assert executed == [1]


async def test_approved_override_is_schema_validated_and_resources_are_resolved_again() -> None:
    executed: list[int] = []
    resolved: list[int] = []

    async def resolver(arguments, *, context):
        del context
        resolved.append(arguments["value"])
        return ()

    executable = _build(executed, resolver=resolver)
    first = await _suspend(executable, _Policy(InvocationPolicyDecision.allow(), []))
    requests = first.deferred
    assert requests is not None
    call_id = requests.approvals[0].target_call.tool_call_id

    second = await executable.run(
        bindings=RunBindings.embedded(
            capabilities=(InvocationPolicyCapability(evaluator=_Policy(InvocationPolicyDecision.allow(), [])),)
        ),
        previous_state=first.state,
        deferred_resume=DeferredToolResume(
            requests,
            requests.build_results(approvals={call_id: ToolApproved(override_args={"value": "4"})}),
        ),
    )

    assert second.status == "completed"
    assert executed == [4]
    assert resolved == [4]


async def test_resume_rejects_replaced_tool_identity_even_with_legacy_metadata() -> None:
    managed_executed: list[int] = []
    first_executable = _build(managed_executed)
    first = await _suspend(
        first_executable,
        _Policy(InvocationPolicyDecision.allow(), []),
    )
    assert first.state is not None and first.deferred is not None
    requests = first.deferred
    call_id = requests.approvals[0].target_call.tool_call_id
    requests.metadata[call_id] = {"a13n.harness.managed-tool-id": "obsolete-tool"}

    unmanaged_executed: list[int] = []

    def change(value: int) -> int:
        unmanaged_executed.append(value)
        return value

    replacement = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=_model(),
        capabilities=(Capability(tools=[change], id="test-tools"),),
    )
    with pytest.raises(DefinitionError) as error:
        await replacement.run(
            bindings=RunBindings.embedded(),
            previous_state=first.state,
            deferred_resume=DeferredToolResume(requests, requests.build_results(approve_all=True)),
        )
    assert error.value.code == "deferred_surface_mismatch"
    assert managed_executed == []
    assert unmanaged_executed == []


async def test_live_deny_after_approval_never_dispatches() -> None:
    executed: list[int] = []
    executable = _build(executed)
    first = await _suspend(executable, _Policy(InvocationPolicyDecision.allow(), []))
    requests = first.deferred
    assert requests is not None

    second = await executable.run(
        bindings=RunBindings.embedded(
            capabilities=(InvocationPolicyCapability(evaluator=_Policy(InvocationPolicyDecision.deny("revoked"), [])),)
        ),
        previous_state=first.state,
        deferred_resume=DeferredToolResume(requests, requests.build_results(approve_all=True)),
    )

    assert second.status == "completed"
    assert executed == []


# Current deny wins; resource changes and native overrides are not historical proof failures.


@pytest.mark.parametrize("retry", [True])
async def test_deferred_resume_still_rejects_results_integrated_after_the_pending_response(retry: bool) -> None:
    from a13n_harness import HarnessState
    from pydantic_ai.messages import RetryPromptPart

    executable = _build([])
    suspended = await executable.run("go")
    assert suspended.state is not None and suspended.deferred is not None
    call = suspended.deferred.approvals[0].target_call
    result_part = (RetryPromptPart if retry else ToolReturnPart)(
        content="already handled", tool_name=call.tool_name, tool_call_id=call.tool_call_id
    )
    integrated = HarnessState.new(message_history=[*suspended.state.message_history, ModelRequest(parts=[result_part])])
    with pytest.raises(RunError) as error:
        await executable.run(
            previous_state=integrated,
            deferred_resume=DeferredToolResume(suspended.deferred, suspended.deferred.build_results(approve_all=True)),
        )
    assert error.value.code == "deferred_request_completed"
