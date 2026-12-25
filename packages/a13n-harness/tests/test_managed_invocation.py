from __future__ import annotations

import json
from collections.abc import AsyncIterator
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import pytest
from a13n_harness import (
    AgentContext,
    HarnessBuilder,
    RunBindings,
)
from a13n_harness.environment import EnvironmentFileRef
from a13n_harness.errors import DefinitionError
from a13n_harness.tools import (
    ClientToolsCapability,
    HarnessTool,
    HarnessToolMetadata,
    ToolOutputPolicy,
)
from a13n_harness.tools._output import _apply_result_policy
from a13n_harness.tools.invocation import ToolExecutionBoundaryCapability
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
    RunContext,
    TextContent,
    ToolReturn,
    UploadedFile,
    VideoUrl,
)
from pydantic_ai.agent.spec import AgentSpec
from pydantic_ai.capabilities import AbstractCapability, Capability, CapabilityOrdering, CombinedCapability
from pydantic_ai.messages import ModelMessage, ModelRequest, ToolCallPart, ToolReturnPart
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, DeltaToolCalls, FunctionModel

pytestmark = pytest.mark.anyio


def _metadata(tool_id: str = "math.add") -> HarnessToolMetadata:
    return HarnessToolMetadata(
        tool_id=tool_id,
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
class _HexPayload:
    data: bytes

    @field_validator("data", mode="before")
    @classmethod
    def decode(cls, value: str | bytes) -> bytes:
        return bytes.fromhex(value) if isinstance(value, str) else value

    @field_serializer("data", when_used="json")
    def encode(self, value: bytes) -> str:
        return value.hex()


@pytest.mark.parametrize("managed", [False, True])
async def test_tool_argument_projection_preserves_nested_dataclass_serializers(managed: bool) -> None:
    executed: list[bytes] = []

    def consume(payloads: list[_HexPayload]) -> str:
        executed.extend(payload.data for payload in payloads)
        return "accepted"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=_tool_model("consume", {"payloads": [{"data": "ff"}]}),
        capabilities=(
            Capability(
                tools=[HarnessTool(consume, harness_metadata=_metadata("consume")) if managed else consume],
                id="test-tools",
            ),
        ),
    )
    result = await executable.run("go", bindings=RunBindings.embedded())
    assert result.status == "completed"
    assert executed == [b"\xff"]
    assert "accepted" in result.output_or_raise()


async def test_managed_tool_dispatches_without_extra_configuration() -> None:
    executed = False

    def managed() -> str:
        nonlocal executed
        executed = True
        return "executed"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=_tool_model("managed", {}),
        capabilities=(
            Capability(
                tools=[HarnessTool(managed, harness_metadata=_metadata("managed"))],
                id="test-tools",
            ),
        ),
    )
    result = await executable.run("go", bindings=RunBindings.embedded())

    assert executed is True
    assert result.status == "completed"
    assert "executed" in result.output_or_raise()


async def test_programmatic_tool_manager_dispatch_crosses_the_same_boundary() -> None:
    executed: list[int] = []

    def target(value: int) -> int:
        executed.append(value)
        return value + 1

    async def proxy(ctx: RunContext[AgentContext]) -> Any:
        assert ctx.tool_manager is not None
        return await ctx.tool_manager.handle_call(
            ToolCallPart("target", {"value": 9}, tool_call_id="programmatic-1"),
            wrap_validation_errors=False,
        )

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=_tool_model("proxy", {}),
        capabilities=(
            Capability(
                tools=[HarnessTool(target, harness_metadata=_metadata("target")), proxy],
                id="test-tools",
            ),
        ),
    )
    result = await executable.run(
        "go",
        bindings=RunBindings.embedded(),
    )

    assert result.status == "completed"
    assert executed == [9]


@pytest.mark.parametrize(
    ("value", "error"),
    [(float("nan"), "invalid_argument"), ("é" * (32 * 1024), "arguments_too_large")],
    ids=["non-finite", "above-64-kib-utf8"],
)
async def test_managed_invocation_rejects_unsafe_programmatic_arguments(value: float | str, error: str) -> None:
    executed = False

    def target(value: float | str) -> float | str:
        nonlocal executed
        executed = True
        return value

    async def proxy(ctx: RunContext[AgentContext]) -> Any:
        assert ctx.tool_manager is not None
        result = await ctx.tool_manager.handle_call(
            ToolCallPart("target", {"value": value}, tool_call_id="programmatic-1"),
            wrap_validation_errors=False,
        )
        assert error in str(result.content)
        return result

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=_tool_model("proxy", {}),
        capabilities=(
            Capability(
                tools=[HarnessTool(target, harness_metadata=_metadata("target")), proxy],
                id="test-tools",
            ),
        ),
    )
    result = await executable.run(
        "go",
        bindings=RunBindings.embedded(),
    )

    assert result.status == "completed"
    assert executed is False


async def test_run_bindings_reject_feature_capabilities() -> None:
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


async def test_reserved_capabilities_are_rejected_inside_nested_combined_sources() -> None:
    with pytest.raises(DefinitionError) as definition_error:
        HarnessBuilder().build(
            AgentSpec(),
            output_type=str,
            model=_tool_model("unused", {}),
            capabilities=(CombinedCapability([ToolExecutionBoundaryCapability()]),),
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
class _RunBecomesClientOwner(AbstractCapability[Any]):
    async def for_run(self, ctx):
        del ctx
        return ClientToolsCapability()


async def test_for_run_replacements_cannot_change_reserved_capability_provenance() -> None:
    runtime_owner = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=_tool_model("unused", {}),
    )
    with pytest.raises(DefinitionError) as owner_error:
        await runtime_owner.run(
            "go",
            bindings=RunBindings.embedded(capabilities=(_RunBecomesClientOwner(),)),
        )
    assert owner_error.value.code == "capability_scope_invalid"


async def test_native_tool_return_policy_bounds_text_and_preserves_multimodal_values() -> None:
    metadata = HarnessToolMetadata(
        tool_id="native.read",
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
            tools=["get_weather"],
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
    assert projected.tools == ["get_weather"]


@pytest.mark.parametrize("configured", [True, False, "secret-value", {"api_key": "secret-value"}, [True], 1, None])
async def test_tool_result_preserves_only_boolean_credential_status(configured) -> None:
    body = {
        "credential_configured": configured,
        "credential": {"api_key": "private-key"},
        "api_key": "private-key",
        "authorization": "Bearer private-key",
        "password": "private-password",
        "token": "private-token",
        "nested": [{"credential_configured": False, "credential": True}],
    }
    projected = await _apply_result_policy({"status": 200, "body": body}, _metadata().output_policy)

    assert projected == {
        "status": 200,
        "body": {
            "credential_configured": configured if isinstance(configured, bool) else "[REDACTED]",
            "credential": "[REDACTED]",
            "api_key": "[REDACTED]",
            "authorization": "[REDACTED]",
            "password": "[REDACTED]",
            "token": "[REDACTED]",
            "nested": [{"credential_configured": False, "credential": "[REDACTED]"}],
        },
    }
    assert body["credential"] == {"api_key": "private-key"}


async def test_native_tool_return_text_overflow_is_explicit_without_filtering_media() -> None:
    policy = ToolOutputPolicy(max_inline_bytes=512, max_output_bytes=2048, overflow="truncate")
    image = ImageUrl("https://example.com/image.png?api_key=preserved")

    projected = await _apply_result_policy(ToolReturn("ok", content=[image, "x" * 1024]), policy)

    assert projected.return_value == "ok"
    assert projected.content[0] is image
    assert "output_file=unavailable]\n" in projected.content[1]
    assert len(json.dumps(projected.return_value).encode("utf-8")) + len(projected.content[1].encode("utf-8")) <= 512


@pytest.fixture
def native_tool_spill(tmp_path: Path):
    from types import SimpleNamespace

    writes = []

    async def spill(data: bytes, *, suffix: str) -> dict[str, str]:
        # An absolute path long enough to leave room for only one inline recovery reference.
        name_length = max(1, 170 - len(tmp_path.as_posix()) - len(suffix) - 1)
        path = tmp_path / f"{'r' * name_length}{suffix}"
        path.write_bytes(data)
        writes.append(path)
        return {"alias": "workspace", "path": path.as_posix()}

    return SimpleNamespace(_spill_tool_result=spill), writes


@pytest.mark.parametrize("overflow", ["truncate", "spill"])
async def test_native_tool_return_reserves_room_for_supplemental_text(native_tool_spill, overflow: str) -> None:
    value = "a" * 1022
    supplement = "important additional context"
    context, writes = native_tool_spill

    policy = ToolOutputPolicy(max_inline_bytes=1024, max_output_bytes=2048, overflow=overflow)
    native = ToolReturn(value, content=[supplement])
    projected = await _apply_result_policy(native, policy, context=context)

    assert projected.content == [supplement]
    assert len(tool_output_bytes(projected.return_value)) + len(supplement.encode("utf-8")) <= 1024
    assert projected.return_value["truncated"] is True
    ref = projected.return_value["output_file"]
    if overflow == "spill":
        assert ref["alias"] == "workspace"
        assert writes == [Path(ref["path"])]
        assert json.loads(writes[0].read_bytes()) == {"return_value": value, "content": [supplement]}
    else:
        assert ref is None and not writes


@pytest.mark.parametrize("overflow", ["truncate", "spill"])
async def test_native_tool_return_preserves_order_and_annotations_of_truncated_slots(native_tool_spill, overflow):
    value = "ok"
    texts = ["A" * 500, "B" * 500]
    image = ImageUrl("https://example.com/image.png")
    context, writes = native_tool_spill
    policy = ToolOutputPolicy(max_inline_bytes=512, max_output_bytes=2048, overflow=overflow)
    native = ToolReturn(
        value,
        content=[
            TextContent(texts[0], metadata={"source_id": "source-a"}),
            image,
            TextContent(texts[1], metadata={"source_id": "source-b"}),
        ],
    )
    projected = await _apply_result_policy(native, policy, context=context)

    first, retained_image, last = projected.content
    assert retained_image is image
    assert isinstance(first, TextContent) and isinstance(last, TextContent)
    assert first.metadata == {"source_id": "source-a"}
    assert last.metadata == {"source_id": "source-b"}
    before, marker, after = first.content.split("\n")
    assert set(before + after) == {"A"}
    assert marker.startswith("[tool result truncated; output_chars=1000; output_bytes=1000; output_file=")
    assert marker.endswith("]")
    assert set(last.content.replace("\n[truncated]", "")) == {"B"}
    assert "\n[truncated]" in last.content
    assert (
        len(json.dumps(projected.return_value).encode("utf-8")) + len((first.content + last.content).encode("utf-8"))
        <= 512
    )
    if overflow == "spill":
        ref = json.loads(marker.split("output_file=", 1)[1][:-1])
        assert writes == [Path(ref["path"])]
        assert json.loads(writes[0].read_bytes()) == {"return_value": value, "content": texts}
    else:
        assert marker.endswith("output_file=unavailable]") and not writes


async def test_native_tool_return_preserves_structured_result_with_a_long_recovery_marker(native_tool_spill) -> None:
    value, text = {"ok": False, "error": "x" * 380}, "y" * 400
    context, writes = native_tool_spill
    policy = ToolOutputPolicy(max_inline_bytes=512, max_output_bytes=2048)
    projected = await _apply_result_policy(ToolReturn(value, content=text), policy, context=context)

    assert isinstance(projected.return_value, dict)
    assert projected.return_value["result"]["ok"] is False
    assert projected.return_value["output_file"] is None  # It fits in the notice, not both places.
    assert "[tool result truncated;" in projected.content
    ref_json, _ = projected.content.split("output_file=", 1)[1].split("]\n", 1)
    ref = json.loads(ref_json)
    assert writes == [Path(ref["path"])]
    assert json.loads(writes[0].read_bytes()) == {"return_value": value, "content": [text]}
    assert len(tool_output_bytes(projected.return_value)) + len(projected.content.encode("utf-8")) <= 512


async def test_native_tool_return_does_not_advertise_a_result_only_spill_as_text_recovery(native_tool_spill) -> None:
    value, text = "x" * 1900, "y" * 360
    context, writes = native_tool_spill
    policy = ToolOutputPolicy(max_inline_bytes=512, max_output_bytes=2048)
    projected = await _apply_result_policy(ToolReturn(value, content=text), policy, context=context)

    ref = projected.return_value["output_file"]
    assert writes == [Path(ref["path"])]
    assert json.loads(writes[0].read_bytes()) == value
    assert "output_file=unavailable]" in projected.content
    assert len(tool_output_bytes(projected.return_value)) + len(projected.content.encode("utf-8")) <= 512


async def test_native_tool_return_keeps_intact_text_when_only_an_unfittable_result_reference_exists(
    native_tool_spill,
) -> None:
    value, texts = "x" * 1900, ["y" * 20] * 20
    context, _ = native_tool_spill
    policy = ToolOutputPolicy(max_inline_bytes=512, max_output_bytes=2048)
    projected = await _apply_result_policy(ToolReturn(value, content=texts), policy, context=context)

    assert projected.content == texts
    assert projected.return_value["truncated"] is True
    assert projected.return_value["output_file"] is None
    assert len(tool_output_bytes(projected.return_value)) + sum(len(text.encode("utf-8")) for text in texts) <= 512


async def test_native_tool_return_does_not_overreserve_marker_characters_for_short_multibyte_slots() -> None:
    texts = ["界" * 8] * 2000
    policy = ToolOutputPolicy(max_inline_bytes=65536, max_output_bytes=65536, overflow="truncate")
    projected = await _apply_result_policy(ToolReturn("ok", content=[*texts, "x" * 5000]), policy)

    assert len(projected.content) == len(texts) + 1
    assert projected.content[:-1] == texts
    assert "output_file=unavailable]" in projected.content[-1]
    body = json.dumps(projected.return_value) + "".join(projected.content)
    assert len(body) <= FINAL_TOOL_OUTPUT_HARD_CHARS
    assert len(body.encode("utf-8")) <= 65536


@pytest.mark.parametrize("overflow", ["truncate", "spill"])
async def test_native_tool_return_falls_back_to_single_notice_for_many_short_slots(
    overflow: str, native_tool_spill
) -> None:
    texts = [f"item-{index:02d}-" + "x" * 12 for index in range(40)]
    image = ImageUrl("https://example.com/image.png")
    content = [*texts[:20], image, *texts[20:]]
    context, writes = native_tool_spill
    policy = ToolOutputPolicy(max_inline_bytes=512, max_output_bytes=4096, overflow=overflow)
    projected = await _apply_result_policy(ToolReturn("ok", content=content), policy, context=context)

    assert projected.return_value == "ok"
    assert len(projected.content) == len(content)
    assert projected.content[20] is image
    assert projected.content[0] == texts[0]
    assert "[tool result truncated; output_chars=800; output_bytes=800; output_file=" in projected.content[-1]
    text_total = sum(len(item.encode("utf-8")) for item in projected.content if isinstance(item, str))
    assert len(json.dumps(projected.return_value).encode("utf-8")) + text_total <= 512
    if overflow == "spill":
        ref_json, _ = projected.content[-1].split("output_file=", 1)[1].split("]\n", 1)
        ref = json.loads(ref_json)
        assert writes == [Path(ref["path"])]
        assert json.loads(writes[0].read_bytes()) == {"return_value": "ok", "content": texts}
    else:
        assert "output_file=unavailable]\n" in projected.content[-1] and not writes


async def test_native_tool_return_fails_if_minimum_disclosure_would_not_fit() -> None:
    from pydantic_ai.exceptions import ToolFailed

    policy = ToolOutputPolicy(max_inline_bytes=512, max_output_bytes=2048, overflow="truncate")
    native = ToolReturn({"ok": False, "error": "x" * 380}, content="y" * 400, tools=["x" * 400])
    with pytest.raises(ToolFailed, match="output limit"):
        await _apply_result_policy(native, policy)


async def test_native_tool_return_reserves_deferred_tool_names_verbatim() -> None:
    from pydantic_ai.exceptions import ToolFailed

    policy = ToolOutputPolicy(max_inline_bytes=1024, max_output_bytes=2048)
    tools = ["get_weather"]
    projected = await _apply_result_policy(ToolReturn("a" * 1022, tools=tools), policy)
    assert projected.tools == tools
    assert len(tool_output_bytes(projected.return_value)) + len(tools[0].encode("utf-8")) <= 1024
    with pytest.raises(ToolFailed, match="output limit"):
        await _apply_result_policy(ToolReturn("ok", tools=["x" * 1025]), policy)
    with pytest.raises(ToolFailed, match="invalid native content"):
        await _apply_result_policy(ToolReturn("ok", tools=[123]), policy)


async def test_acknowledged_result_bypasses_only_generic_inline_projection() -> None:
    policy = ToolOutputPolicy(
        max_inline_bytes=512,
        max_output_bytes=2048,
        overflow="truncate",
        redact=True,
    )
    result = acknowledge_tool_output(
        {
            "content": "x" * 1_000,
            "authorization": "Bearer private-token",
        }
    )

    projected = await _apply_result_policy(result, policy)

    assert projected == {
        "content": "x" * 1_000,
        "authorization": "[REDACTED]",
    }


async def test_acknowledged_result_can_bypass_the_byte_inline_policy() -> None:
    policy = ToolOutputPolicy(
        max_inline_bytes=512,
        max_output_bytes=64 * 1024,
        overflow="truncate",
        redact=True,
    )
    result = acknowledge_tool_output({"content": "界" * 6_000})

    projected = await _apply_result_policy(result, policy)

    assert projected == {"content": "界" * 6_000}
    assert len(tool_output_bytes(projected)) > policy.max_inline_bytes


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
    assert projected["output_file"] is None
    assert projected["output_chars"] > FINAL_TOOL_OUTPUT_HARD_CHARS
    assert projected["output_bytes"] > FINAL_TOOL_OUTPUT_HARD_CHARS
    assert len(tool_output_text(projected)) <= FINAL_TOOL_OUTPUT_HARD_CHARS
    assert len(tool_output_bytes(projected)) <= policy.max_inline_bytes


async def test_unacknowledged_result_still_obeys_final_character_ceiling() -> None:
    policy = ToolOutputPolicy(
        max_inline_bytes=256 * 1024,
        max_output_bytes=256 * 1024,
        overflow="truncate",
        redact=True,
    )

    projected = await _apply_result_policy({"content": "x" * 25_000}, policy)

    assert isinstance(projected, dict)
    assert projected["truncated"] is True
    assert projected["output_chars"] > FINAL_TOOL_OUTPUT_HARD_CHARS
    assert len(tool_output_text(projected)) <= FINAL_TOOL_OUTPUT_HARD_CHARS
    assert len(tool_output_bytes(projected)) <= policy.max_inline_bytes


async def test_duplicate_managed_identity_fails_before_model_request() -> None:
    model_called = False

    async def model(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        nonlocal model_called
        del messages, info
        model_called = True
        yield "done"

    def one() -> str:
        return "one"

    def two() -> str:
        return "two"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=model),
        capabilities=(
            Capability(
                tools=[
                    HarnessTool(one, harness_metadata=_metadata("duplicate")),
                    HarnessTool(two, harness_metadata=_metadata("duplicate")),
                ],
                id="test-tools",
            ),
        ),
    )
    with pytest.raises(DefinitionError) as exc_info:
        await executable.run("go", bindings=RunBindings.embedded())
    assert exc_info.value.code == "managed_tool_id_duplicate"
    assert model_called is False


@dataclass
class _CompetingBoundary(AbstractCapability[Any]):
    def get_ordering(self) -> CapabilityOrdering:
        from a13n_harness.tools.invocation import ToolExecutionBoundaryCapability

        return CapabilityOrdering(position="outermost", wraps=(ToolExecutionBoundaryCapability,))


async def test_competing_outer_boundary_creates_a_fail_closed_ordering_cycle() -> None:
    with pytest.raises(DefinitionError) as exc_info:
        HarnessBuilder().build(
            AgentSpec(),
            output_type=str,
            model=_tool_model("unused", {}),
            capabilities=(_CompetingBoundary(),),
        )
    assert exc_info.value.code == "agent_build_failed"
    assert exc_info.value.__cause__ is not None
    assert "Circular ordering constraints" in str(exc_info.value.__cause__)


async def test_failed_delivery_after_write_does_not_replay_the_tool():
    writes = []

    def write() -> str:
        writes.append("committed")
        return "x" * 2048

    metadata = replace(
        _metadata("write"),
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
    [
        ("validator", "reference"),
        ("execution", "inline"),
        ("schema", "markerless"),
        ("execution", "unmapped"),
    ],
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
        bindings=RunBindings.embedded(
            instruction_reference_root=None
            if delivery == "inline"
            else EnvironmentFileRef(alias="builtin-skills", path="/release-guidance")
        ),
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
        hint = "Guidance: `alias=builtin-skills, path=/release-guidance/harness/files.md`. Read with view before deciding whether to retry."
        assert retry.content == "Choose another value" + ("\n" + hint if delivery == "reference" else "")
        if stage == "execution":
            assert len(observed) == 1
            assert replace(observed[0], content=retry.content) == retry
        assert calls == ([2] if stage == "validator" else [1, 2])


@pytest.mark.parametrize("failure", ["failed", "denied"])
async def test_guidance_does_not_change_terminal_failures(failure) -> None:
    from a13n_harness.tools import ToolPermissions, ToolPermissionsCapability
    from pydantic_ai import Tool
    from pydantic_ai.exceptions import ToolFailed

    def lookup() -> str:
        raise ToolFailed("Keep this terminal message")

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=_tool_model("lookup", {}),
        capabilities=(
            Capability(tools=[Tool(lookup, metadata={"a13n.guidance": "files"})]),
            ToolPermissionsCapability(ToolPermissions(default="deny" if failure == "denied" else "allow")),
        ),
    )
    result = await executable.run(
        "go",
        bindings=RunBindings.embedded(
            instruction_reference_root=EnvironmentFileRef(alias="builtin-skills", path="/release-guidance")
        ),
    )
    assert result.output_or_raise()
    part = next(
        part
        for message in result.all_messages()
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, ToolReturnPart)
    )
    assert part.outcome == "failed"
    assert "Guidance:" not in str(part.content)
    if failure == "failed":
        assert part.content == "Keep this terminal message"
    else:
        assert "Tool invocation is denied" in str(part.content)


@pytest.mark.parametrize("structured", [False, True])
async def test_guidance_rebuild_preserves_all_native_retry_fields(structured) -> None:
    from copy import deepcopy
    from datetime import UTC, datetime
    from types import SimpleNamespace

    from a13n_harness.tools.invocation import ToolExecutionBoundaryCapability
    from pydantic_ai import ToolDefinition
    from pydantic_ai.exceptions import ToolRetryError
    from pydantic_ai.messages import RetryInfo

    content = (
        [{"loc": ["value"], "type": "value_error", "msg": "Choose another value"}]
        if structured
        else "Choose another value"
    )
    original = ToolReturnPart(
        tool_name="actual_target",
        content=content,
        tool_call_id="original-call",
        tool_kind="tool_search",
        timestamp=datetime(2026, 1, 1, tzinfo=UTC),
        metadata={"retain": {"value": 1}},
        outcome="retried",
        retry=RetryInfo(cause="model_retry", attempt=2, max_retries=3),
    )
    error = ToolRetryError(original)

    async def handler(args):
        raise error

    ctx = SimpleNamespace(
        deps=SimpleNamespace(
            instruction_reference_root=EnvironmentFileRef(alias="builtin-skills", path="/release-guidance"),
            _run_capability=lambda _: None,
        ),
        tool_manager=None,
    )
    with pytest.raises(ToolRetryError) as raised:
        await ToolExecutionBoundaryCapability().wrap_tool_execute(
            ctx,
            call=ToolCallPart("envelope", {}, tool_call_id="envelope-call"),
            tool_def=ToolDefinition(name="envelope", metadata={"a13n.guidance": "files"}),
            args={},
            handler=handler,
        )
    part = raised.value.tool_retry
    expected = (
        content
        if structured
        else (
            "Choose another value\nGuidance: `alias=builtin-skills, path=/release-guidance/harness/files.md`. "
            "Read with view before deciding whether to retry."
        )
    )
    assert part == replace(original, content=expected)
    assert deepcopy(part) == part
    if structured:
        assert raised.value is error
    else:
        from a13n_harness.guidance import retry_guidance_page

        assert raised.value.__cause__ is error
        assert retry_guidance_page(ToolRetryError(deepcopy(part))) == "files"
