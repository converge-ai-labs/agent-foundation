from __future__ import annotations

import json
from collections.abc import AsyncIterator
from dataclasses import dataclass, replace
from typing import Any

import pytest
from a13n_harness import (
    HarnessBuilder,
    HarnessEvent,
    RunBindings,
)
from a13n_harness.errors import DefinitionError
from a13n_harness.tools import (
    ClientToolsCapability,
    HarnessTool,
    HarnessToolMetadata,
    InvocationPolicyCapability,
    InvocationPolicyDecision,
    ToolOutputPolicy,
)
from a13n_harness.tools._output import _apply_result_policy
from a13n_harness.toolsets import (
    FINAL_TOOL_OUTPUT_HARD_CHARS,
    acknowledge_tool_output,
    tool_output_bytes,
    tool_output_text,
)
from pydantic import field_serializer, field_validator
from pydantic_ai import (
    AudioUrl,
    BinaryContent,
    CachePoint,
    DocumentUrl,
    ImageUrl,
    TextContent,
    ToolReturn,
    UploadedFile,
    VideoUrl,
)
from pydantic_ai.agent.spec import AgentSpec
from pydantic_ai.capabilities import AbstractCapability, Capability, CapabilityOrdering, CombinedCapability
from pydantic_ai.messages import ModelMessage, ModelRequest, ToolReturnPart
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, DeltaToolCalls, FunctionModel

pytestmark = pytest.mark.anyio


def _metadata(tool_id: str = "math.add") -> HarnessToolMetadata:
    return HarnessToolMetadata(
        tool_id=tool_id,
        effects=frozenset({"read"}),
        credential_audiences=(),
        idempotency="read_only",
        output_policy=ToolOutputPolicy(max_inline_bytes=1024, max_output_bytes=4096),
    )


def _tool_model(tool_name: str, args: dict[str, Any]) -> FunctionModel:
    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str | DeltaToolCalls]:
        del info
        returned = [
            part
            for message in messages
            if isinstance(message, ModelRequest)
            for part in message.parts
            if isinstance(part, ToolReturnPart)
        ]
        if not returned:
            yield {
                0: DeltaToolCall(
                    name=tool_name,
                    json_args=json.dumps(args),
                    tool_call_id="call-1",
                )
            }
        else:
            yield f"result={returned[-1].content}"

    return FunctionModel(stream_function=stream)


@dataclass
class _Policy:
    decision: InvocationPolicyDecision
    calls: list[tuple[str, dict[str, Any]]]

    async def __call__(self, invocation, metadata, *, context):
        del context
        self.calls.append((metadata.tool_id, dict(invocation.normalized_arguments)))
        return self.decision


@dataclass
class _InvocationPolicySubclass(InvocationPolicyCapability):
    pass


@dataclass
class _HexPayload:
    data: bytes

    @field_validator("data", mode="before")
    @classmethod
    def decode(cls, value: str | bytes) -> bytes:
        return bytes.fromhex(value) if isinstance(value, str) else value

    @field_serializer("data", when_used="json")
    def encode(self, value: bytes) -> str:
        return value.hex()


async def test_managed_tool_is_authorized_after_native_argument_validation() -> None:
    executed: list[int] = []

    def add(value: int) -> dict[str, int]:
        executed.append(value)
        return {"value": value + 1}

    policy = _Policy(InvocationPolicyDecision.allow(), [])
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=_tool_model("add", {"value": "2"}),
        capabilities=(Capability(tools=[HarnessTool(add, harness_metadata=_metadata())], id="test-tools"),),
    )

    async with executable.stream(
        "go",
        bindings=RunBindings.embedded(capabilities=(InvocationPolicyCapability(evaluator=policy),)),
    ) as stream:
        items = [item async for item in stream]

    assert executed == [2]
    assert policy.calls == [("math.add", {"value": 2})]
    phases = [
        item.event.payload["phase"]
        for item in items
        if isinstance(item, HarnessEvent) and hasattr(item.event, "kind") and item.event.kind == "invocation"
    ]
    assert phases == ["prepared", "authorized", "dispatching", "completed"]
    assert items[-1].result.status == "completed"


async def test_explicit_invocation_policy_can_deny_managed_tool_dispatch() -> None:
    executed = False

    def dangerous() -> str:
        nonlocal executed
        executed = True
        return "should not run"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=_tool_model("dangerous", {}),
        capabilities=(
            Capability(
                tools=[HarnessTool(dangerous, harness_metadata=_metadata("dangerous"))],
                id="test-tools",
            ),
        ),
    )
    result = await executable.run(
        "go",
        bindings=RunBindings.embedded(
            capabilities=(
                InvocationPolicyCapability(
                    evaluator=_Policy(InvocationPolicyDecision.deny("blocked"), []),
                ),
            ),
        ),
    )

    assert executed is False
    assert result.status == "completed"
    error = json.loads(result.output_or_raise().removeprefix("result="))["error"]
    assert error == {
        "source": "system",
        "code": "tool_denied",
        "message": "Managed tool invocation was denied.",
        "details": {},
    }


async def test_strict_policy_rejects_unmanaged_final_function_surface() -> None:
    def native() -> str:
        return "unsafe"

    policy = _Policy(InvocationPolicyDecision.allow(), [])
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=_tool_model("native", {}),
        capabilities=(Capability(tools=[native], id="test-tools"),),
    )
    with pytest.raises(DefinitionError) as exc_info:
        await executable.run(
            "go",
            bindings=RunBindings.embedded(
                capabilities=(InvocationPolicyCapability(evaluator=policy, strict_managed_tools=True),)
            ),
        )
    assert exc_info.value.code == "unmanaged_tool_rejected"


async def test_run_bindings_reject_feature_capabilities_and_reserved_subclasses() -> None:
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=_tool_model("unused", {}),
    )

    with pytest.raises(DefinitionError) as feature_error:
        executable.stream(
            "go",
            bindings=RunBindings.embedded(capabilities=(Capability(tools=[lambda: "injected"], id="injected"),)),
        )
    assert feature_error.value.code == "capability_scope_invalid"

    subclass = _InvocationPolicySubclass(
        evaluator=_Policy(InvocationPolicyDecision.allow(), []),
    )
    with pytest.raises(DefinitionError) as subclass_error:
        executable.stream(
            "go",
            bindings=RunBindings.embedded(capabilities=(subclass,)),
        )
    assert subclass_error.value.code == "capability_scope_invalid"

    with pytest.raises(DefinitionError) as definition_subclass_error:
        HarnessBuilder().build(
            AgentSpec(),
            output_type=str,
            model=_tool_model("unused", {}),
            capabilities=(subclass,),
        )
    assert definition_subclass_error.value.code == "capability_scope_invalid"


async def test_run_policy_cannot_be_installed_as_stale_definition_authority() -> None:
    with pytest.raises(DefinitionError) as exc_info:
        HarnessBuilder().build(
            AgentSpec(),
            output_type=str,
            model=_tool_model("unused", {}),
            capabilities=(InvocationPolicyCapability(evaluator=_Policy(InvocationPolicyDecision.allow(), [])),),
        )
    assert exc_info.value.code == "capability_scope_invalid"


async def test_reserved_capabilities_are_rejected_inside_nested_combined_sources() -> None:
    with pytest.raises(DefinitionError) as definition_error:
        HarnessBuilder().build(
            AgentSpec(),
            output_type=str,
            model=_tool_model("unused", {}),
            capabilities=(
                CombinedCapability(
                    [InvocationPolicyCapability(evaluator=_Policy(InvocationPolicyDecision.allow(), []))]
                ),
            ),
        )
    assert definition_error.value.code == "capability_scope_invalid"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=_tool_model("unused", {}),
    )
    with pytest.raises(DefinitionError) as run_error:
        executable.stream(
            "go",
            bindings=RunBindings.embedded(capabilities=(CombinedCapability([ClientToolsCapability()]),)),
        )
    assert run_error.value.code == "capability_scope_invalid"


@dataclass
class _DefinitionBecomesRunPolicy(AbstractCapability[Any]):
    async def for_run(self, ctx):
        del ctx
        return InvocationPolicyCapability(evaluator=_Policy(InvocationPolicyDecision.allow(), []))


@dataclass
class _DefinitionBecomesRunPolicySubclass(AbstractCapability[Any]):
    async def for_run(self, ctx):
        del ctx
        return _InvocationPolicySubclass(
            evaluator=_Policy(InvocationPolicyDecision.allow(), []),
        )


@dataclass
class _RunBecomesClientOwner(AbstractCapability[Any]):
    async def for_run(self, ctx):
        del ctx
        return ClientToolsCapability()


async def test_native_tool_return_policy_bounds_text_and_preserves_multimodal_values() -> None:
    metadata = HarnessToolMetadata(
        tool_id="native.read",
        effects=frozenset({"read"}),
        credential_audiences=(),
        idempotency="read_only",
        output_policy=ToolOutputPolicy(max_inline_bytes=2048, max_output_bytes=4096),
    )
    binary = BinaryContent(
        b"x" * 2048,
        media_type="image/png",
        identifier="Bearer binary-secret",
        vendor_metadata={"access_token": "binary-secret"},
    )
    image = ImageUrl(
        "https://example.com/image.png?api_key=unchanged",
        vendor_metadata={"api_key": "image-secret"},
    )
    uploaded = UploadedFile(
        "file-1",
        "openai",
        media_type="image/png",
        vendor_metadata={"authorization": "Bearer uploaded-secret"},
    )
    native_items = [
        binary,
        image,
        AudioUrl("https://example.com/audio.mp3"),
        DocumentUrl("https://example.com/document.pdf"),
        VideoUrl("https://example.com/video.mp4?variant=large"),
        uploaded,
        CachePoint(ttl="1h"),
    ]
    projected = await _apply_result_policy(
        ToolReturn(
            return_value={"authorization": "Bearer return-secret"},
            content=[
                "Bearer raw-secret",
                TextContent("Bearer text-secret", metadata={"api_key": "text-secret"}),
                *native_items,
            ],
            metadata={"secret": "application-secret"},
            tools=["Bearer tool-secret"],
        ),
        metadata.output_policy,
    )

    assert isinstance(projected, ToolReturn)
    assert projected.return_value == {"authorization": "[REDACTED]"}
    assert isinstance(projected.content, list)
    assert projected.content[0] == "Bearer [REDACTED]"
    text = projected.content[1]
    assert isinstance(text, TextContent)
    assert text.content == "Bearer [REDACTED]"
    assert text.metadata == {"api_key": "[REDACTED]"}
    for original, detached in zip(native_items[:-1], projected.content[2:-1], strict=True):
        assert detached is original
        assert detached.vendor_metadata == original.vendor_metadata
    assert projected.content[-1] is native_items[-1]
    assert projected.content[2].data is binary.data
    assert projected.content[3].url == image.url
    assert binary._identifier == "Bearer binary-secret"
    assert image.url.endswith("api_key=unchanged")
    assert uploaded.vendor_metadata == {"authorization": "Bearer uploaded-secret"}
    assert projected.metadata == {"secret": "[REDACTED]"}
    assert projected.tools == ["Bearer [REDACTED]"]


async def test_acknowledged_result_still_obeys_final_hard_ceiling() -> None:
    policy = ToolOutputPolicy(
        max_inline_bytes=512,
        max_output_bytes=64 * 1024,
        overflow="truncate",
        redact=True,
    )

    projected = await _apply_result_policy(
        acknowledge_tool_output({"content": "x" * 25_000}),
        policy,
    )

    assert isinstance(projected, dict)
    assert projected["truncated"] is True
    assert projected["output_file_path"] is None
    assert projected["output_chars"] > FINAL_TOOL_OUTPUT_HARD_CHARS
    assert projected["output_bytes"] > FINAL_TOOL_OUTPUT_HARD_CHARS
    assert len(tool_output_text(projected)) <= FINAL_TOOL_OUTPUT_HARD_CHARS
    assert len(tool_output_bytes(projected)) <= policy.max_inline_bytes


@dataclass
class _CompetingBoundary(AbstractCapability[Any]):
    def get_ordering(self) -> CapabilityOrdering:
        from a13n_harness.tools.invocation import ToolExecutionBoundaryCapability

        return CapabilityOrdering(position="outermost", wraps=(ToolExecutionBoundaryCapability,))


async def test_failed_delivery_after_write_does_not_replay_the_tool():
    writes = []

    def write() -> str:
        writes.append("committed")
        return "x" * 2048

    metadata = replace(
        _metadata("write"),
        effects=frozenset({"write"}),
        idempotency="none",
        output_policy=ToolOutputPolicy(max_inline_bytes=512, max_output_bytes=4096, overflow="fail"),
    )
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=_tool_model("write", {}),
        capabilities=(Capability(tools=[HarnessTool(write, harness_metadata=metadata)], id="test-tools"),),
    )
    result = await executable.run("go", bindings=RunBindings.embedded())
    assert writes == ["committed"]
    error = json.loads(result.output_or_raise().removeprefix("result="))["error"]
    assert error["source"] == "system"
    assert error["code"] == "tool_result_too_large"
    assert "512 inline bytes" in error["message"]
    assert "before repeating" in error["details"]["hint"]


@pytest.mark.parametrize(
    ("stage", "delivery"),
    [("validator", "reference"), ("execution", "inline")],
)
async def test_model_retry_guidance_preserves_native_results_and_retry_budget(stage, delivery) -> None:
    from pydantic_ai import ModelRetry, Tool
    from pydantic_ai.exceptions import ToolRetryError

    observed = []
    calls = []

    def validate(ctx, value: int) -> None:
        if stage == "validator" and value == 1:
            raise ModelRetry("Choose another value")

    def lookup(value: int) -> int:
        calls.append(value)
        if stage == "execution" and value == 1:
            raise ModelRetry("Choose another value")
        return value

    class Observe(AbstractCapability):
        async def wrap_tool_execute(self, ctx, *, call, tool_def, args, handler):
            try:
                return await handler(args)
            except ToolRetryError as error:
                observed.append(error.tool_retry)
                raise

    async def model(messages, info):
        returns = [
            part
            for message in messages
            if isinstance(message, ModelRequest)
            for part in message.parts
            if isinstance(part, ToolReturnPart)
        ]
        if returns and returns[-1].outcome == "success":
            yield "done"
        else:
            value = 2 if returns else ("invalid" if stage == "schema" else 1)
            yield {
                0: DeltaToolCall(
                    name="lookup", json_args=json.dumps({"value": value}), tool_call_id=f"lookup-{len(returns)}"
                )
            }

    page = "web" if delivery == "markerless" else "files"
    metadata = {} if delivery == "unmapped" else {"a13n.guidance": page}
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=model),
        capabilities=(
            Capability(tools=[Tool(lookup, args_validator=validate, max_retries=1, metadata=metadata)]),
            Observe(),
        ),
    )
    result = await executable.run(
        "go",
        bindings=RunBindings.embedded(instruction_reference_root=None if delivery == "inline" else "/release-guidance"),
    )
    assert result.output_or_raise() == "done"
    retry = next(
        part
        for message in result.all_messages()
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, ToolReturnPart) and part.outcome == "retried"
    )
    assert retry.tool_call_id == "lookup-0" and retry.tool_name == "lookup"
    assert retry.retry.attempt == 1 and retry.retry.max_retries == 1
    if stage == "schema":
        assert retry.retry.cause == "validation_error"
        assert isinstance(retry.content, list)
        assert retry.content == [
            {
                "type": "int_parsing",
                "loc": ["value"],
                "msg": "Input should be a valid integer, unable to parse string as an integer",
                "input": "invalid",
            }
        ]
        assert calls == [2]
    else:
        assert retry.retry.cause == "model_retry"
        hint = "Guidance: `/release-guidance/harness/files.md`. Read with view before deciding whether to retry."
        assert retry.content == "Choose another value" + ("\n" + hint if delivery == "reference" else "")
        if stage == "execution":
            assert len(observed) == 1
            assert replace(observed[0], content=retry.content) == retry
        assert calls == ([2] if stage == "validator" else [1, 2])
