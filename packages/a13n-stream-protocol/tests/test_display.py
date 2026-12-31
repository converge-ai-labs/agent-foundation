"""Compact snapshots preserve raw-event continuation at every semantic cut."""

import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime

import httpx2
import pytest
from a13n_harness import HarnessBuilder, HarnessEvent, HarnessExtensionEvent, RunBindings
from a13n_stream_protocol import DESKTOP_OVERLAY_EVENT, AguiObservationError, HarnessAguiObserver
from a13n_stream_protocol.acp import AcpRunStream
from a13n_stream_protocol.display import (
    MAX_FIELD_CHARS,
    MAX_OBSERVATION_BYTES,
    DisplayFold,
    DisplaySnapshot,
    ItemPatch,
    ItemUpdate,
    apply_item_patch,
    bounded_live_item,
)
from a13n_stream_protocol.observer import ObserverContinuation
from acp import schema
from pydantic_ai.agent.spec import AgentSpec
from pydantic_ai.capabilities import Capability, ModelFallback
from pydantic_ai.messages import (
    FunctionToolResultEvent,
    ModelMessage,
    ModelRequest,
    ModelResponse,
    ModelResponseRejectedEvent,
    OutputToolResultEvent,
    PartDeltaEvent,
    PartEndEvent,
    PartStartEvent,
    SpeechPart,
    SpeechPartDelta,
    TextPart,
    TextPartDelta,
    ThinkingPart,
    ThinkingPartDelta,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models import ModelRequestParameters
from pydantic_ai.models.bedrock_mantle import BedrockMantleResponsesModel
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, DeltaToolCalls, FunctionModel
from pydantic_ai.models.openai import OpenAIResponsesModel
from pydantic_ai.providers.bedrock_mantle import BedrockMantleProvider
from pydantic_ai.providers.openai import OpenAIProvider


def _argument_delta(text: str) -> dict:
    return {
        "type": "CUSTOM",
        "name": "a13n.pydantic_ai.part_delta",
        "timestamp": 1700000000000,
        "value": {
            "thread_id": "thread",
            "run_id": "run",
            "event": {"index": 1, "delta": {"part_delta_kind": "tool_call", "args_delta": text}},
        },
    }


@pytest.mark.anyio
@pytest.mark.parametrize("call_ids", [("call_0", "call_0"), ("call_0", "call_1"), ("call_0", "call_0", "call_0")])
async def test_streaming_fallback_interrupts_rejected_tools_and_restarts_reused_ids(call_ids):
    executed = []
    accepted = len(call_ids) - 1

    def lookup(number: int) -> int:
        executed.append(number)
        return number

    def model(number: int, call_id: str) -> FunctionModel:
        async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str | DeltaToolCalls]:
            if any(
                isinstance(part, ToolReturnPart)
                for msg in messages
                if isinstance(msg, ModelRequest)
                for part in msg.parts
            ):
                yield "done"
            else:
                args = json.dumps({"number": number}, separators=(",", ":"))
                yield {0: DeltaToolCall(name="lookup", json_args=args, tool_call_id=call_id)}

        return FunctionModel(stream_function=stream)

    def rejects(response: ModelResponse) -> bool:
        return any(part.args_as_dict().get("number") != accepted for part in response.tool_calls)

    primary, *secondary = [model(index, call_id) for index, call_id in enumerate(call_ids)]
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=primary,
        capabilities=(Capability(tools=[lookup]), ModelFallback(*secondary, fallback_on=rejects)),
    )
    rejection_count = 0
    async with executable.stream("start", bindings=RunBindings.embedded()) as stream:
        fold = DisplayFold(stream.run_id)
        restored = None
        async for source in stream:
            rejection = isinstance(source, HarnessEvent) and isinstance(source.event, ModelResponseRejectedEvent)
            if rejection:
                # Cut just before the rejection so the restored suffix must settle the persisted key.
                snapshot = DisplaySnapshot.model_validate_json(fold.export().model_dump_json())
                restored = DisplayFold.restore(snapshot)
                [current] = [
                    item for item in fold.items.values() if item.kind == "tool_call" and item.state == "in_progress"
                ]
                assert current.content["toolCallId"] == call_ids[rejection_count]
            fold.fold(fold.events(source), source)
            if restored is not None:
                restored.fold(restored.events(source), source)
                assert restored.export() == fold.export()
            if rejection:
                assert fold.items[current.id].state == "interrupted"
                rejection_count += 1

    assert rejection_count == accepted
    assert executed == [accepted]
    calls = {item.content["toolCallId"]: item for item in fold.items.values() if item.kind == "tool_call"}
    result = calls.pop(call_ids[-1])
    assert result.state == "completed"
    assert result.content["arguments"] == json.dumps({"number": accepted}, separators=(",", ":"))
    assert result.content["result"] == str(accepted)
    assert all(item.state == "interrupted" for item in calls.values())


def test_rejection_interrupts_only_the_current_requests_tools_and_clears_progress():
    fold = DisplayFold("run")
    fold.fold(
        [
            {"type": "TOOL_CALL_START", "toolCallId": "earlier"},
            {
                "type": "CUSTOM",
                "name": "a13n.harness.lifecycle",
                "value": {"event": {"payload": {"type": "model_request_completed"}}},
            },
            {"type": "TOOL_CALL_START", "toolCallId": "current"},
            {"type": "TOOL_CALL_START", "toolCallId": "current", "subagentRunId": "child"},
        ]
    )
    progress_source = HarnessEvent(
        thread_id="thread",
        run_id="run",
        sequence=1,
        occurred_at=datetime.now(UTC),
        event=HarnessExtensionEvent(kind="tool_progress", payload={"tool_call_id": "current", "message": "working"}),
    )
    fold.fold(fold.events(progress_source), progress_source)
    earlier, current, child = (item for item in fold.items.values() if item.kind == "tool_call")
    assert "progress" in fold.live_item(current.id).content
    fold.fold([{"type": "CUSTOM", "name": "a13n.pydantic_ai.model_response_rejected", "value": {}}])
    assert fold.items[earlier.id] == earlier
    assert fold.items[child.id] == child
    assert fold.items[current.id].state == "interrupted"
    assert "progress" not in fold.live_item(current.id).content
    assert fold.export_continuation().open_request_tools == {"child": [child.id]}


def test_older_display_continuation_can_restore_an_open_tool_without_request_keys():
    fold = DisplayFold("run")
    fold.fold(
        [
            {"type": "TOOL_CALL_START", "toolCallId": "call_0", "toolCallName": "lookup"},
            {"type": "TOOL_CALL_ARGS", "toolCallId": "call_0", "delta": '{"number":1}'},
        ]
    )
    snapshot = fold.export().model_dump(mode="json")
    snapshot["continuation"].pop("open_request_tools")
    restored = DisplayFold.restore(DisplaySnapshot.model_validate(snapshot))
    restored.fold([{"type": "TOOL_CALL_RESULT", "toolCallId": "call_0", "content": "1"}])
    [result] = restored.items.values()
    assert result.state == "completed"
    assert result.content["arguments"] == '{"number":1}'
    assert result.content["result"] == "1"


@pytest.mark.anyio
@pytest.mark.parametrize("owned", [True, False])
async def test_debug_state_uses_invocation_evidence_even_for_identical_json(owned):
    from a13n_harness.tools._output import _apply_result_policy
    from a13n_harness.tools.diagnostics import reported_failure, system_error
    from a13n_harness.tools.metadata import ToolOutputPolicy
    from pydantic_ai import ToolReturn
    from pydantic_ai.messages import FunctionToolResultEvent, ToolReturnPart

    failure = reported_failure(system_error("tool_unavailable", "The tool is unavailable."))
    result = await _apply_result_policy(
        failure if owned else dict(failure), ToolOutputPolicy(max_inline_bytes=1024, max_output_bytes=4096)
    )
    value, metadata = (result.return_value, result.metadata) if isinstance(result, ToolReturn) else (result, None)
    part = ToolReturnPart("lookup", value, "call", metadata=metadata)
    event = HarnessEvent(
        thread_id="thread", run_id="run", sequence=1, occurred_at=datetime.now(UTC), event=FunctionToolResultEvent(part)
    )
    raw = HarnessAguiObserver().observe(event)
    fold = DisplayFold("run")
    fold.fold([e.model_dump(mode="json", by_alias=True) for e in raw])
    (item,) = fold.items.values()
    assert item.state == ("failed" if owned else "completed")
    assert part.outcome == "success"
    assert "The tool is unavailable." in item.content["result"]
    assert "hint" not in item.content["result"]
    assert DisplayFold.restore(fold.export()).items == fold.items


@pytest.mark.parametrize(
    ("result_type", "outcome", "expected_state"),
    [
        (FunctionToolResultEvent, "failed", "failed"),
        (FunctionToolResultEvent, "denied", "failed"),
        (FunctionToolResultEvent, "interrupted", "failed"),
        (OutputToolResultEvent, "retried", "failed"),
        (OutputToolResultEvent, "skipped", "completed"),
    ],
)
def test_tool_outcome_matches_live_raw_replay_and_checkpoint(result_type, outcome, expected_state) -> None:
    at = datetime(2026, 1, 1, tzinfo=UTC)
    start = HarnessEvent(
        thread_id="thread",
        run_id="run",
        sequence=1,
        occurred_at=at,
        event=PartEndEvent(index=0, part=ToolCallPart("lookup", {}, "same_call")),
    )
    live, replay = DisplayFold("run"), DisplayFold("run")
    # The root and inline child reuse a provider call ID.
    child_start = HarnessEvent(thread_id="thread", run_id="child", sequence=2, occurred_at=at, event=start.event)
    for source in (start, child_start):
        raw = live.events(source)
        replay.fold(raw)
        live.fold(raw, source)
    root, child = live.items.values()
    prefix = replay.export()

    # Force framing for one case; raw replay must settle the item only after reassembly.
    detail = "x" * 50_000 if outcome == "failed" else "Not executed"
    part = ToolReturnPart("lookup", detail, "same_call", outcome=outcome)
    source = HarnessEvent(thread_id="thread", run_id="child", sequence=3, occurred_at=at, event=result_type(part))
    raw = live.events(source)
    assert (len(raw) > 1) == (outcome == "failed")
    expected = live.fold(raw, source)
    assert replay.fold(raw) == expected
    patch = expected[-1].item
    assert patch is not None and len(patch.changes) == 1
    assert replay.items == live.items
    assert live.items[root.id] == root
    item = live.items[child.id]
    assert item.state == expected_state
    assert item.content["outcome"] == outcome
    assert item.content["retry"] is (outcome == "retried")
    if expected_state == "failed":
        assert item.content["failure"] == {"code": "tool_failed", "message": detail[:4096]}
    else:
        assert "failure" not in item.content

    for attached_source in (None, source):
        for cut in range(len(raw) + 1):
            restored = DisplayFold.restore(prefix)
            assert restored.fold(raw[:cut], attached_source) == expected[:cut]
            snapshot = DisplaySnapshot.model_validate_json(restored.export().model_dump_json())
            restored = DisplayFold.restore(snapshot)
            assert restored.fold(raw[cut:], attached_source) == expected[cut:]
            assert restored.export() == replay.export()

    if len(raw) > 1:
        for attached_source in (None, source):
            rejected = DisplayFold.restore(prefix)
            rejected.assembler.max_bytes = len(raw[0]["value"]["data"])
            assert all(entry.item is None for entry in rejected.fold(raw, attached_source))
            assert rejected.assembler.gap
            assert rejected.items[child.id] == child


def test_tool_failure_uses_only_the_public_result_content() -> None:
    from a13n_harness.tools._output import _render_tool_return
    from pydantic_ai import BinaryContent, ToolReturn

    image = BinaryContent(b"private binary", media_type="image/png")
    rendered = _render_tool_return(ToolReturn({"detail": "Not available"}, content=[image]))
    part = ToolReturnPart("lookup", rendered.return_value, "call", metadata=rendered.metadata, outcome="failed")
    source = HarnessEvent(
        thread_id="thread",
        run_id="run",
        sequence=1,
        occurred_at=datetime.now(UTC),
        event=FunctionToolResultEvent(part, content="model-only extra"),
    )
    live, replay = DisplayFold("run"), DisplayFold("run")
    raw = live.events(source)
    assert replay.fold(raw) == live.fold(raw, source)
    (item,) = live.items.values()
    assert item.content["value"] == {"detail": "Not available"}
    assert item.content["failure"] == {"code": "tool_failed", "message": '{"detail":"Not available"}'}
    assert "model-only extra" not in item.model_dump_json()


@pytest.mark.parametrize(("wire_outcome", "wire_sequence"), [("skipped", 1), (None, 1), (None, 2)])
def test_source_tool_outcome_only_fills_missing_wire_evidence(wire_outcome: str | None, wire_sequence: int) -> None:
    source = HarnessEvent(
        thread_id="thread",
        run_id="run",
        sequence=1,
        occurred_at=datetime.now(UTC),
        event=FunctionToolResultEvent(ToolReturnPart("lookup", "Source-only detail", "call", outcome="failed")),
    )
    fold = DisplayFold("run")
    raw = fold.events(source)
    # Simulate retained public evidence differing from the extra process-local source.
    envelope = raw[0]["value"]
    envelope["sequence"] = wire_sequence
    part = envelope["event"]["part"]
    part["outcome"], part["content"] = wire_outcome, "Public detail"
    fold.fold(raw, source)
    (item,) = fold.items.values()
    assert item.content["value"] == "Public detail"
    if wire_outcome is None and wire_sequence == source.sequence:
        assert item.state == "failed"
        assert item.content["outcome"] == "failed"
        assert item.content["failure"] == {"code": "tool_failed", "message": "Public detail"}
    else:
        assert item.state == "completed"
        assert item.content["outcome"] == wire_outcome
        assert "failure" not in item.content


@pytest.mark.parametrize("legacy", [False, True])
def test_native_retry_result_remains_failed_across_snapshot_restore(legacy: bool) -> None:
    events = HarnessAguiObserver().observe(
        HarnessEvent(
            thread_id="thread",
            run_id="run",
            sequence=1,
            occurred_at=datetime.now(UTC),
            event=FunctionToolResultEvent(ToolReturnPart("lookup", "Invalid arguments", "call", outcome="retried")),
        )
    )
    raw = [event.model_dump(mode="json", by_alias=True) for event in events]
    if legacy:
        # Older persisted wire events retain their original retry-prompt shape.
        raw[-1]["value"]["event"]["part"]["part_kind"] = "retry-prompt"
        raw[-1]["value"]["event"]["part"].pop("outcome")
    fold = DisplayFold("run")
    fold.fold(raw)
    (item,) = fold.items.values()
    assert item.content["retry"] is True
    assert item.state == "failed"
    assert item.content["value"] == "Invalid arguments"
    assert item.content["failure"] == {"code": "tool_failed", "message": "Invalid arguments"}
    assert item.content["outcome"] == (None if legacy else "retried")
    assert DisplayFold.restore(fold.export()).items == fold.items


def test_nonretaining_conversion_has_identical_output_without_journal() -> None:
    retained = HarnessAguiObserver()
    compact = HarnessAguiObserver(retain_events=False)
    fragments = ["start", "é", "x" * 10_000, "終", "\nend"]
    source = [PartStartEvent(index=0, part=TextPart(""))]
    source.extend(PartDeltaEvent(index=0, delta=TextPartDelta(fragment)) for fragment in fragments)
    source.append(PartEndEvent(index=0, part=TextPart("".join(fragments))))
    for sequence, event in enumerate(source, 1):
        wrapped = HarnessEvent(
            thread_id="thread", run_id="run", sequence=sequence, occurred_at=datetime.now(UTC), event=event
        )
        assert compact.observe(wrapped) == retained.observe(wrapped)
    assert retained.event_count >= len(fragments)
    assert compact.event_count == 0
    assert not compact._state.parts
    with pytest.raises(AguiObservationError, match="retain_events"):
        compact.snapshot()


def test_inline_scopes_do_not_collide() -> None:
    fold = DisplayFold("run")
    for scope in ("first", "second"):
        fold.fold([{"type": "TEXT_MESSAGE_CONTENT", "messageId": "same", "subagentRunId": scope, "delta": scope}])
    assert len(fold.items) == 2
    assert {item.content["text"] for item in fold.items.values()} == {"first", "second"}


@pytest.mark.parametrize("full_content", [False, True])
def test_every_event_cut_roundtrips_normalized_state(full_content: bool) -> None:
    from a13n_stream_protocol.fragments import fragment_custom_event
    from ag_ui.core.events import CustomEvent

    events = [
        {
            "type": "CUSTOM",
            "name": "a13n.harness.lifecycle",
            "value": {"event": {"payload": {"type": "model_request_started"}}},
        },
        {"type": "TEXT_MESSAGE_START", "messageId": "m", "role": "assistant"},
        {"type": "TEXT_MESSAGE_CONTENT", "messageId": "m", "delta": "hello"},
        {"type": "REASONING_MESSAGE_START", "messageId": "r", "subagentRunId": "child"},
        {"type": "REASONING_MESSAGE_CONTENT", "messageId": "r", "subagentRunId": "child", "delta": "think"},
        {"type": "TOOL_CALL_START", "toolCallId": "t", "toolCallName": "search"},
        {"type": "TOOL_CALL_ARGS", "toolCallId": "t", "delta": '{"query":'},
    ]
    events.extend(
        frame.model_dump(mode="json", by_alias=True)
        for frame in fragment_custom_event(CustomEvent(name="large", value={"data": "x" * 60000}), identity="fragment")
    )
    events.extend(_argument_delta(text) for text in ('{"a":', "1}"))
    events.extend(
        [
            {"type": "TEXT_MESSAGE_CONTENT", "messageId": "m", "delta": " world"},
            {"type": "TEXT_MESSAGE_END", "messageId": "m"},
            {"type": "REASONING_MESSAGE_END", "messageId": "r", "subagentRunId": "child"},
            {"type": "TOOL_CALL_ARGS", "toolCallId": "t", "delta": '"a"}'},
            {"type": "TOOL_CALL_END", "toolCallId": "t"},
            {"type": "TOOL_CALL_RESULT", "toolCallId": "t", "content": "found"},
        ]
    )
    for index, event in enumerate(events):
        event["timestamp"] = 1700000000000 + index
    uninterrupted = DisplayFold("run", attempt=2, full_content=full_content)
    for event in events:
        uninterrupted.fold([event])
    expected = uninterrupted.export()
    for cut in range(len(events) + 1):
        fold = DisplayFold("run", attempt=2, full_content=full_content)
        fold.fold(events[:cut])
        frozen = fold.export()
        encoded = frozen.model_dump_json()
        restored = DisplayFold.restore(DisplaySnapshot.model_validate_json(encoded))
        assert fold.export() == frozen  # Export does not synthesize an END.
        held = {item.id: item for item in frozen.items}
        for event in events[cut:]:
            [frame] = restored.fold([event])
            patch = ItemPatch.model_validate_json(frame.item.model_dump_json()) if frame.item is not None else None
            held.update((item.id, item) for item in apply_item_patch(held, patch))
            assert held == restored.items, cut
        fold.fold(events[cut:])
        assert restored.export() == fold.export() == expected, cut
        assert frozen.model_dump_json() == encoded  # No mutable aliases in export or restore.


@pytest.mark.parametrize("reasoning", [False, True])
def test_native_converter_continues_after_each_serialized_cut(reasoning: bool) -> None:
    from a13n_stream_protocol.display import DisplaySnapshot

    sources = [
        PartStartEvent(index=0, part=TextPart("hello")),
        PartDeltaEvent(index=0, delta=TextPartDelta(" world")),
        PartEndEvent(index=0, part=TextPart("hello world")),
    ]
    if reasoning:
        sources = [
            PartStartEvent(index=0, part=ThinkingPart("**First", id="rs_shared")),
            PartDeltaEvent(index=0, delta=ThinkingPartDelta(content_delta=" plan**", signature_delta="signature-0")),
            PartEndEvent(index=0, part=ThinkingPart("**First plan**", id="rs_shared", signature="signature-0")),
            PartStartEvent(index=1, part=ThinkingPart("**Second", id="rs_shared")),
            PartDeltaEvent(index=1, delta=ThinkingPartDelta(content_delta=" plan**", signature_delta="signature-1")),
            PartEndEvent(index=1, part=ThinkingPart("**Second plan**", id="rs_shared", signature="signature-1")),
        ]
    wrapped = [
        HarnessEvent(
            thread_id="thread",
            run_id="run",
            sequence=index + 1,
            occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
            event=event,
        )
        for index, event in enumerate(sources)
    ]
    expected = DisplayFold("run")
    for source in wrapped:
        expected.fold(expected.events(source), source)
    if reasoning:
        items = list(expected.items.values())
        assert [item.content["text"] for item in items] == ["**First plan**", "**Second plan**"]
        assert all(item.state == "completed" for item in items)
    for cut in range(len(wrapped) + 1):
        fold = DisplayFold("run")
        for source in wrapped[:cut]:
            fold.fold(fold.events(source), source)
        restored = DisplayFold.restore(DisplaySnapshot.model_validate_json(fold.export().model_dump_json()))
        for source in wrapped[cut:]:
            restored.fold(restored.events(source), source)
        assert restored.export() == expected.export()
        assert restored.observer.event_count == 0


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("provider_name", "empty_summary"), [("openai", False), ("openai", True), ("bedrock-mantle", True)]
)
async def test_responses_raw_reasoning_stream_and_serialized_cuts(provider_name: str, empty_summary: bool) -> None:
    model_name = "openai.gpt-oss-20b" if provider_name == "bedrock-mantle" else "gpt-oss-20b"
    response = {"id": "resp_test", "object": "response", "model": model_name, "created_at": 1, "output": []}
    reasoning = {"id": "rs_test", "type": "reasoning", "summary": []}
    scope = {"item_id": reasoning["id"], "output_index": 0}
    sse = [
        {"type": "response.created", "response": {**response, "status": "in_progress"}},
        {"type": "response.output_item.added", "output_index": 0, "item": reasoning},
    ]
    if empty_summary:
        sse.append(
            {
                "type": "response.reasoning_summary_part.added",
                **scope,
                "summary_index": 0,
                "part": {"type": "summary_text", "text": ""},
            }
        )
    chunks = [f"raw-{i:02d}-λ;" for i in range(70)]
    entries = [int(i % 5 in (2, 3)) for i in range(len(chunks))]
    for entry, chunk in zip(entries, chunks, strict=True):
        sse.append({"type": "response.reasoning_text.delta", **scope, "content_index": entry, "delta": chunk})
    sse.extend(
        [
            {"type": "response.output_item.done", "output_index": 0, "item": reasoning},
            {"type": "response.completed", "response": {**response, "output": [reasoning], "status": "completed"}},
        ]
    )
    body = "".join(f"data: {json.dumps({**event, 'sequence_number': i})}\n\n" for i, event in enumerate(sse))
    transport = httpx2.MockTransport(
        lambda _: httpx2.Response(200, headers={"content-type": "text/event-stream"}, content=body)
    )
    display = DisplayFold("run")
    sources: list[HarnessEvent] = []
    batches: list[list[dict]] = []
    expected_deltas = [
        f"\n\n{chunk}" if i and entry != entries[i - 1] else chunk
        for i, (entry, chunk) in enumerate(zip(entries, chunks, strict=True))
    ]
    async with httpx2.AsyncClient(transport=transport) as client:
        model: OpenAIResponsesModel
        if provider_name == "bedrock-mantle":
            model = BedrockMantleResponsesModel(
                model_name,
                provider=BedrockMantleProvider(
                    base_url="https://bedrock.example.test", api_key="synthetic", http_client=client
                ),
            )
        else:
            model = OpenAIResponsesModel(model_name, provider=OpenAIProvider(api_key="synthetic", http_client=client))
        async with (
            model,
            model.request_stream(
                [ModelRequest(parts=[UserPromptPart("hello")])], {"openai_transport": "http"}, ModelRequestParameters()
            ) as stream,
        ):
            async for event in stream:
                source = HarnessEvent(
                    thread_id="thread",
                    run_id="run",
                    sequence=len(sources) + 1,
                    occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
                    event=event,
                )
                sources.append(source)
                batch = display.events(source)
                batches.append(batch)
                display.fold(batch, source)
                if isinstance(event, PartEndEvent):
                    assert isinstance(event.part, ThinkingPart)
                    assert event.part.provider_name == provider_name
                    assert event.part.content == ""
                    assert event.part.provider_details == {
                        "raw_content": [
                            "".join(chunk for entry, chunk in zip(entries, chunks, strict=True) if entry == slot)
                            for slot in (0, 1)
                        ]
                    }
                    assert [item["type"] for item in batch] == ["REASONING_MESSAGE_END"]

    first_batch = [event["type"] for event in batches[0]]
    assert first_batch == (
        ["REASONING_MESSAGE_START"] if empty_summary else ["REASONING_MESSAGE_START", "REASONING_MESSAGE_CONTENT"]
    )
    events = [event for batch in batches for event in batch]
    assert [event["type"] for event in events] == [
        "REASONING_MESSAGE_START",
        *(["REASONING_MESSAGE_CONTENT"] * len(chunks)),
        "REASONING_MESSAGE_END",
    ]
    assert [event["delta"] for event in events[1:-1]] == expected_deltas
    expected = display.export()
    [item] = expected.items
    assert item.kind == "reasoning_message"
    assert item.state == "completed"
    assert item.content == {"messageId": events[0]["messageId"], "role": "reasoning", "text": "".join(expected_deltas)}

    prefix = DisplayFold("run")
    for cut in range(len(sources) + 1):
        frozen = prefix.export()
        encoded_observer = frozen.continuation.observer.model_dump_json()
        assert "raw-" not in encoded_observer
        observer = HarnessAguiObserver.restore(ObserverContinuation.model_validate_json(encoded_observer))
        restored = DisplayFold.restore(DisplaySnapshot.model_validate_json(frozen.model_dump_json()))
        for source, batch in zip(sources[cut:], batches[cut:], strict=True):
            assert [event.model_dump(mode="json", by_alias=True) for event in observer.observe(source)] == batch
            replayed = restored.events(source)
            assert replayed == batch
            restored.fold(replayed, source)
        assert restored.export() == expected, cut
        if cut < len(sources):
            source = sources[cut]
            prefix.fold(prefix.events(source), source)


def test_cross_language_item_patch_fixture() -> None:
    """The TypeScript consumer applies these same serialized producer patches at every cut."""
    import json
    from pathlib import Path

    cases = json.loads((Path(__file__).parent / "fixtures/item-patches.json").read_text())
    for case in cases:
        fold = DisplayFold(case["run_id"], attempt=case["attempt"], full_content=case["full_content"])
        for step in case["steps"]:
            [observed] = fold.fold([step["event"]])
            patch = observed.item.model_dump(mode="json") if observed.item is not None else None
            assert patch == step["patch"]
        assert [item.model_dump(mode="json") for item in fold.items.values()] == case["items"]


def test_host_processor_is_shared_by_live_display_and_restored_continuation() -> None:
    from ag_ui.core import CustomEvent, TextMessageContentEvent

    def process(source, event):
        if isinstance(event, TextMessageContentEvent):
            return event.model_copy(update={"delta": event.delta.upper()})
        if isinstance(event, CustomEvent):
            return None
        return event

    fold = DisplayFold("run", processor=process)
    sources = [
        PartStartEvent(index=0, part=TextPart("hello")),
        PartDeltaEvent(index=0, delta=TextPartDelta(" world")),
        PartEndEvent(index=0, part=TextPart("hello world")),
    ]
    live: list[dict] = []
    for sequence, event in enumerate(sources):
        source = HarnessEvent(
            thread_id="thread", run_id="run", sequence=sequence, occurred_at=datetime.now(UTC), event=event
        )
        restored = DisplayFold.restore(fold.export(), processor=process)
        converted = fold.events(source)
        assert restored.events(source) == converted
        live.extend(converted)
        fold.fold(converted, source)
        restored.fold(converted, source)
        assert restored.export() == fold.export()
    assert "".join(event["delta"] for event in live if event["type"] == "TEXT_MESSAGE_CONTENT") == "HELLO WORLD"
    assert next(item for item in fold.items.values() if item.kind == "text_message").content["text"] == "HELLO WORLD"
    assert not any(event["type"] == "CUSTOM" for event in live)


def _recall(memory: str, record: str, *, scope: str | None = None) -> dict:
    event = {
        "type": "CUSTOM",
        "name": "a13n.harness.context",
        "value": {
            "event": {
                "payload": {
                    "type": "memory_recall",
                    "memories": [
                        {"memory": memory, "recall": "recalled", "records": [{"id": record, "sha256": "a" * 64}]}
                    ],
                }
            }
        },
    }
    if scope:
        event["subagentRunId"] = scope
    return event


def test_memory_sources_survive_cuts_and_are_scoped_to_replies() -> None:
    from a13n_stream_protocol.display import DisplaySnapshot

    fold = DisplayFold("run", attempt=1)
    fold.fold([_recall("facts", "record-1")])
    frozen = fold.export().model_dump_json()
    fold = DisplayFold.restore(DisplaySnapshot.model_validate_json(frozen))
    for message, scope in (("answer", None), ("child-answer", "child")):
        events = [
            {"type": "TEXT_MESSAGE_START", "messageId": message, "role": "assistant"},
            {"type": "TEXT_MESSAGE_CONTENT", "messageId": message, "delta": "hello"},
            {"type": "TEXT_MESSAGE_END", "messageId": message},
        ]
        if scope:
            for event in events:
                event["subagentRunId"] = scope
        for event in events:
            event["timestamp"] = 1000
            restored = DisplayFold.restore(fold.export())
            [observed] = fold.fold([event])
            restored.fold([event])
            assert restored.export() == fold.export()
            [item] = apply_item_patch(restored.items, observed.item)
            if not scope and event["type"] == "TEXT_MESSAGE_END":
                assert observed.item is not None
                [change] = observed.item.changes
                assert isinstance(change, ItemUpdate) and change.set["memory_sources"] == item.content["memory_sources"]
                assert item.content["memory_sources"][0]["records"][0]["id"] == "record-1"
            else:
                assert "memory_sources" not in item.content
    # Later deliveries do not rewrite already completed replies.
    saved = [item.model_dump_json() for item in fold.items.values() if item.kind == "text_message"]
    fold.fold([_recall("facts", "record-2")])
    assert saved == [item.model_dump_json() for item in fold.items.values() if item.kind == "text_message"]


def test_old_memory_observations_do_not_invent_empty_evidence() -> None:
    fold = DisplayFold("run")
    event = _recall("facts", "record")
    del event["value"]["event"]["payload"]["memories"][0]["records"]
    fold.fold(
        [
            event,
            {"type": "TEXT_MESSAGE_START", "messageId": "m", "role": "assistant"},
            {"type": "TEXT_MESSAGE_END", "messageId": "m"},
        ]
    )
    assert "memory_sources" not in list(fold.items.values())[-1].content


@pytest.mark.parametrize("status", [[], "future-status", "recalled"])
def test_unknown_context_payloads_remain_observations(status) -> None:
    event = _recall("facts", "record")
    memory = event["value"]["event"]["payload"]["memories"][0]
    memory["recall"] = status
    memory["records"] = ["future-format"]
    fold = DisplayFold("run")
    fold.fold([event])
    assert fold.memory_sources == {}
    assert next(iter(fold.items.values())).content["name"] == "a13n.harness.context"


def test_checkpoint_delta_is_detached_and_independent_of_live_drain():
    fold = DisplayFold("run")
    fold.fold([{"type": "TEXT_MESSAGE_CONTENT", "messageId": "first", "delta": "a"}])
    first = fold.capture_delta()
    frozen = first.model_dump_json()
    fold.changed.clear()
    fold.fold([{"type": "TEXT_MESSAGE_CONTENT", "messageId": "second", "delta": "b"}])
    fold.changed.clear()
    second = fold.capture_delta()
    assert len(second.items) == 1
    assert second.items[0].content["text"] == "b"
    fold.fold([{"type": "TEXT_MESSAGE_CONTENT", "messageId": "first", "delta": " correction"}])
    corrected = fold.capture_delta()
    assert len(corrected.items) == 1
    assert corrected.items[0].id == first.items[0].id
    assert corrected.items[0].content["text"] == "a correction"
    assert first.model_dump_json() == frozen
    corrected.items[0].content["text"] = "caller mutation"
    assert next(iter(fold.items.values())).content["text"] == "a correction"
    assert fold.capture_delta().items == []


@pytest.mark.parametrize(("character", "json_bytes"), [("a", 1), ("é", 2), ('"', 2)])
def test_live_argument_observation_enforces_exact_json_byte_limit(character, json_bytes):
    def size(value):
        return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))

    available = MAX_OBSERVATION_BYTES - size(_argument_delta("")["value"])
    count, padding = divmod(available, json_bytes)
    text = character * count + "a" * padding
    fold = DisplayFold("run", retain_content=True)
    fold.fold([_argument_delta(text)])
    (item,) = fold.items.values()
    assert size(item.content["value"]) == MAX_OBSERVATION_BYTES
    assert bounded_live_item(item).content["value"] == _argument_delta(text)["value"]

    fold.fold([_argument_delta("a")])
    (item,) = fold.items.values()
    assert size(item.content["value"]) == MAX_OBSERVATION_BYTES + 1
    assert bounded_live_item(item).content["value"] == {"omitted": True}
    assert item.content["value"] == _argument_delta(text + "a")["value"]


def test_live_argument_observation_skips_json_sizing_for_oversized_text(monkeypatch):
    fold = DisplayFold("run", retain_content=True)
    text = "x" * (4 * MAX_OBSERVATION_BYTES)
    fold.fold([_argument_delta(text)])
    (item,) = fold.items.values()

    def unexpected_sizing(_value):
        pytest.fail("The argument text alone is already over the byte limit")

    monkeypatch.setattr("a13n_stream_protocol.display._json_size", unexpected_sizing)
    assert bounded_live_item(item).content["value"] == {"omitted": True}
    assert item.content["value"] == _argument_delta(text)["value"]


@pytest.mark.parametrize("with_progress", [False, True])
def test_argument_deltas_continue_across_checkpoint(with_progress):
    fold = DisplayFold("run")
    fold.fold([{"type": "TOOL_CALL_START", "toolCallId": "call"}, _argument_delta("first")])
    snapshot = DisplaySnapshot.model_validate_json(fold.export().model_dump_json())
    (argument,) = (item for item in snapshot.items if item.kind == "observation")
    restored = DisplayFold.restore(snapshot)
    if with_progress:
        source = HarnessEvent(
            thread_id="thread",
            run_id="run",
            sequence=1,
            occurred_at=datetime.now(UTC),
            event=HarnessExtensionEvent(kind="tool_progress", payload={"tool_call_id": "call", "message": "Working"}),
        )
        [progress] = restored.fold(restored.events(source), source, sequence_progress=False)
        assert progress.sequence == snapshot.continuation.position.sequence
        assert progress.item is not None
        assert restored.export_continuation().arguments == snapshot.continuation.arguments

    restored.fold([_argument_delta(" second")])
    assert len(restored.items) == 2
    assert restored.items[argument.id].content["value"] == _argument_delta("first second")["value"]


@pytest.mark.parametrize(
    "next_event",
    [
        {"type": "TEXT_MESSAGE_CONTENT", "messageId": "m", "delta": "more"},
        {"type": "RUN_FINISHED", "threadId": "thread", "runId": "run"},
    ],
    ids=["fast-append", "run-finished"],
)
def test_advancing_past_argument_delta_releases_continuation(next_event):
    fold = DisplayFold("run", retain_content=True)
    text = "x" * (2 * MAX_OBSERVATION_BYTES)
    fold.fold([{"type": "TEXT_MESSAGE_CONTENT", "messageId": "m", "delta": "start"}, _argument_delta(text)])
    assert text in fold.export_continuation().model_dump_json()

    fold.fold([next_event])
    frozen = fold.export()
    (argument,) = (item for item in frozen.items if item.content.get("name") == "a13n.pydantic_ai.part_delta")
    assert argument.content["value"] == _argument_delta(text)["value"]
    # Once the Host retires the immutable argument item, the tail should not duplicate its value.
    tail = frozen.model_copy(update={"items": [item for item in frozen.items if item.ordinal > argument.ordinal]})
    assert tail.continuation.arguments is None
    assert text not in tail.model_dump_json()


def test_restore_preserves_retaining_policy_over_display_limits():
    continuous = DisplayFold("run", retain_content=True)
    continuous.fold([_argument_delta("prefix")])
    snapshot = DisplaySnapshot.model_validate_json(continuous.export().model_dump_json())
    restored = DisplayFold.restore(snapshot, retain_content=True)

    text = "x" * (MAX_FIELD_CHARS + 10)
    tool_end = HarnessEvent(
        thread_id="thread",
        run_id="run",
        sequence=1,
        occurred_at=datetime.now(UTC),
        event=PartEndEvent(index=1, part=ToolCallPart("lookup", text, tool_call_id="call")),
    )
    for fold in (continuous, restored):
        fold.fold([_argument_delta(text)])
        (argument,) = fold.items.values()
        assert argument.content["value"] == _argument_delta("prefix" + text)["value"]
        fold.fold(fold.events(tool_end), tool_end)
        (tool,) = (item for item in fold.items.values() if item.kind == "tool_call")
        assert tool.content["arguments"] == text

    assert restored.export() == continuous.export()


@pytest.mark.parametrize("finish", ["completed", "failed", "interrupted"])
def test_tool_progress_is_scoped_live_only_and_cleared_at_terminal(finish):
    fold = DisplayFold("run")
    fold.fold([{"type": "TOOL_CALL_START", "toolCallId": "call", "toolCallName": "index"}])
    item_id = next(iter(fold.items))
    committed = fold.capture_delta().items

    def report(call_id, message):
        source = HarnessEvent(
            thread_id="thread",
            run_id="run",
            sequence=1,
            occurred_at=datetime.now(UTC),
            event=HarnessExtensionEvent(kind="tool_progress", payload={"tool_call_id": call_id, "message": message}),
        )
        return fold.fold(fold.events(source), source)[0]

    assert report("other", "not ours").item is None
    observation = report("call", "Indexing")
    assert observation.event["name"] == "a13n.harness.tool_progress"
    assert observation.item is not None
    [change] = observation.item.changes
    assert isinstance(change, ItemUpdate) and change.id == item_id
    assert fold.live_item(item_id).content["progress"]["message"] == "Indexing"
    assert fold.export().items == committed
    assert fold.capture_delta().items == []
    assert "Indexing" not in fold.export().model_dump_json()
    if finish == "interrupted":
        fold.fold([{"type": "RUN_ERROR", "message": "Cancelled"}])
    else:
        fold.fold(
            [
                {
                    "type": "TOOL_CALL_RESULT",
                    "toolCallId": "call",
                    "content": "ok",
                    "metadata": {"a13n.system-failure": finish == "failed"},
                }
            ]
        )
        assert fold.items[item_id].state == finish
        assert report("call", "late update").item is None
    assert "progress" not in fold.live_item(item_id).content


def test_realtime_transcripts_replace_text_per_spoken_part() -> None:
    fold = DisplayFold("run")
    events = [
        PartStartEvent(index=1, part=SpeechPart(speaker="user", transcript="")),
        PartDeltaEvent(index=1, delta=SpeechPartDelta(speaker="user", transcript="Find elm")),
        PartDeltaEvent(index=2, delta=SpeechPartDelta(speaker="assistant", transcript="I found")),
        PartDeltaEvent(index=1, delta=SpeechPartDelta(speaker="user", transcript="Find film")),
        PartEndEvent(index=1, part=SpeechPart(speaker="user", transcript="Find film.")),
        PartEndEvent(index=2, part=SpeechPart(speaker="assistant", transcript="I found it.")),
        PartEndEvent(index=3, part=SpeechPart(speaker="user", transcript="Thanks.")),
        PartEndEvent(index=4, part=SpeechPart(speaker="user", transcript=None)),
    ]
    for sequence, event in enumerate(events, 1):
        source = HarnessEvent(
            thread_id="thread", run_id="native", sequence=sequence, occurred_at=datetime.now(UTC), event=event
        )
        fold.fold(fold.events(source), source)
        if sequence == 4:
            assert [(item.content["text"], item.state) for item in fold.items.values()] == [
                ("Find film", "in_progress"),
                ("I found", "in_progress"),
            ]
            fold = DisplayFold.restore(fold.export())

    assert [(item.content["role"], item.content["text"], item.state) for item in fold.items.values()] == [
        ("user", "Find film.", "completed"),
        ("assistant", "I found it.", "completed"),
        ("user", "Thanks.", "completed"),
    ]


@pytest.mark.parametrize("full_content", [False, True])
@pytest.mark.parametrize("terminal", ["waiting", "interrupted"])
def test_terminal_items_and_byte_boundary_patches_match_every_cut(full_content, terminal):
    # The target ID is public in Pending; the caller's model ID identifies the display item.
    terminal_event = (
        {
            "type": "RUN_FINISHED",
            "outcome": {
                "type": "interrupt",
                "interrupts": [{"id": "target-approval", "toolCallId": "model-approval", "reason": "approval"}],
            },
        }
        if terminal == "waiting"
        else {"type": "RUN_ERROR", "message": "Cancelled"}
    )
    events = [
        {"type": "TEXT_MESSAGE_START", "messageId": "m", "role": "assistant"},
        {"type": "TEXT_MESSAGE_CONTENT", "messageId": "m", "delta": "è" * (MAX_FIELD_CHARS - 1)},
        {"type": "TEXT_MESSAGE_CONTENT", "messageId": "m", "delta": "èab"},
        {"type": "TEXT_MESSAGE_END", "messageId": "m"},
        {
            "type": "CUSTOM",
            "name": "a13n.pydantic_ai.part_start",
            "value": {
                "event": {
                    "part": {
                        "part_kind": "builtin-tool-call",
                        "tool_call_id": "model-approval",
                        "tool_name": "provider-search",
                        "provider_name": "provider",
                        "args": {},
                    }
                }
            },
        },
        {"type": "TOOL_CALL_START", "toolCallId": "model-approval", "toolCallName": "dispatch"},
        {"type": "TOOL_CALL_START", "toolCallId": "target-approval", "toolCallName": "unrelated"},
        {"type": "TOOL_CALL_START", "toolCallId": "tool-complete", "toolCallName": "lookup"},
        {"type": "TOOL_CALL_RESULT", "toolCallId": "tool-complete", "content": "ok"},
        {"type": "TOOL_CALL_START", "toolCallId": "tool-failed", "toolCallName": "lookup"},
        {
            "type": "TOOL_CALL_RESULT",
            "toolCallId": "tool-failed",
            "content": "bad",
            "metadata": {"a13n.system-failure": True},
        },
        {**terminal_event, "timestamp": 1700000000010},
    ]
    for seq, event in enumerate(events):
        event.setdefault("timestamp", 1700000000000 + seq)
    for cut in range(len(events)):
        fold = DisplayFold("run", full_content=full_content)
        fold.fold(events[:cut])
        held = {item.id: item for item in fold.export().items}
        for event in events[cut:]:
            [frame] = fold.fold([event])
            assert frame.item is not None
            patch = ItemPatch.model_validate_json(frame.item.model_dump_json())
            held.update((item.id, item) for item in apply_item_patch(held, patch))
            assert held == fold.items
        calls = {item.content["toolCallId"]: item for item in held.values() if item.kind == "tool_call"}
        assert calls["model-approval"].state == terminal and calls["model-approval"].ended_at is None
        assert calls["target-approval"].state == "interrupted"
        assert calls["tool-complete"].state == "completed"
        assert calls["tool-failed"].state == "failed"
        assert next(item for item in held.values() if item.content.get("provider")).state == "interrupted"
        assert len(patch.changes) == 4  # Three open tools and the terminal observation.


@pytest.mark.anyio
async def test_desktop_overlay_is_live_only_across_observer_and_display():
    from a13n_harness.capabilities.overlay import OverlayItem, OverlayTarget, _OverlayRunCapability
    from pydantic import TypeAdapter

    events = []

    class Emitter:
        async def emit(self, event):
            events.append(
                HarnessEvent(
                    thread_id="thread",
                    run_id="run",
                    sequence=len(events) + 1,
                    occurred_at=datetime.now(UTC),
                    event=event,
                )
            )

    class Context:
        events = Emitter()

    overlay = _OverlayRunCapability(Context())
    point = TypeAdapter(OverlayItem).validate_python({"kind": "point", "id": "guide", "x": 250, "y": 500})
    await overlay.set_target(OverlayTarget("desktop", "display-one", 2))
    await overlay.overlay_set(upsert=[point], ttl_ms=4000)
    await overlay.set_cursor(250, 500, "click")
    await overlay.overlay_set(remove=["guide"])
    await overlay.clear()

    observer = HarnessAguiObserver()
    fold = DisplayFold("run")
    baseline = fold.export()
    for index, item in enumerate(events, start=1):
        (event,) = observer.observe(item)
        assert event.name == DESKTOP_OVERLAY_EVENT
        assert event.value["event"]["source"] == "a13n.overlay"
        payload = event.value["event"]["payload"]
        assert payload["revision"] == index
        assert payload["target"] == {"mount": "desktop", "target_id": "display-one", "share_epoch": 2}
        if index == 2:
            assert payload["items"][0]["id"] == "guide"
            assert payload["ttl_ms"] == 4000
        if index == 3:
            assert payload["virtual_cursor"] == {"x": 250, "y": 500, "action": "click"}
        if index == 5:
            assert payload["items"] == [] and payload["virtual_cursor"] is None
        (observed,) = fold.fold(fold.events(item), item, sequence_progress=False)
        assert observed.item is None
        assert observed.event["name"] == DESKTOP_OVERLAY_EVENT
    assert len(events) == 5
    assert observer.event_count == 0 and observer.snapshot() == ()
    assert fold.export().items == baseline.items
    assert fold.capture_delta().items == []
    assert "display-one" not in fold.export().model_dump_json()


def _codeact_event(execution_id, diagnostic, *, scope=None, **fields):
    return {
        "type": "CUSTOM",
        "name": "a13n.harness.diagnostic",
        "timestamp": 1700000000001,
        "value": {"event": {"payload": {"type": f"codeact_{diagnostic}", "execution_id": execution_id, **fields}}},
        **(scope or {}),
    }


def _codeact_start(execution_id, call_id, scope=None, **fields):
    return _codeact_event(
        execution_id,
        "execution_started",
        scope=scope,
        outer_tool_call_id=call_id,
        kind="inline",
        source_digest="a" * 64,
        catalog_fingerprint="b" * 64,
        **fields,
    )


@pytest.mark.parametrize("delayed", [False, True], ids=["start", "progress"])
def test_acp_wrapped_runner_attaches_codeact_to_the_peer_row(delayed):
    events = []
    stream = AcpRunStream("thread", "run", events.append)
    call_id = "call_1234"
    execution_id = "codeact-" + "a" * 32
    args = {"code": "await browser_observe()"}
    envelope = {"ServerName": "harness-host", "ToolName": "run_code", "Arguments": args}
    stream.update(
        schema.ToolCallStart(
            tool_call_id=call_id,
            title="MCP Tool run_code",
            name="call_mcp_tool",
            kind="execute",
            status="in_progress",
            raw_input=None if delayed else envelope,
        )
    )
    events.append(_codeact_start(execution_id, call_id))
    events.append(
        _codeact_event(
            execution_id,
            "tool_call_started",
            nested_tool_call_id="one",
            ordinal=1,
            canonical_tool_name="browser_observe",
            sandbox_tool_name="browser_observe",
        )
    )
    if delayed:
        stream.update(schema.ToolCallProgress(tool_call_id=call_id, raw_input=envelope))
    stream.update(schema.ToolCallProgress(tool_call_id=call_id, name="call_mcp_tool", status="completed"))
    stream.finish()
    (start,) = [event for event in events if event["type"] == "TOOL_CALL_START"]
    assert start["toolCallName"] == ("call_mcp_tool" if delayed else "run_code")
    assert [json.loads(event["delta"]) for event in events if event["type"] == "TOOL_CALL_ARGS"] == [args]
    fold = DisplayFold("run")
    fold.fold(events)
    (item,) = [item for item in fold.items.values() if item.kind == "tool_call"]
    content = item.model_dump(mode="json")["content"]
    assert content["toolCallId"] == call_id
    assert content["toolCallName"] == content["acp"]["name"] == "run_code"
    assert content["acp"]["hostTool"] is True
    assert json.loads(content["arguments"]) == args
    assert content["codeact"]["calls"][0]["tool"] == "browser_observe"


@pytest.mark.parametrize("acp", [False, True], ids=["native", "acp"])
@pytest.mark.parametrize("pending", [False, True], ids=["existing-row", "pending-row"])
def test_codeact_diagnostics_fold_into_existing_or_pending_tool_rows(acp, pending):
    execution_id = "codeact-" + "a" * 32
    call_id = "outer-call"
    scope = {"acpSessionId": "child-session"} if acp else {"subagentRunId": "subagent-run"}
    start = {
        "type": "TOOL_CALL_START",
        "toolCallId": call_id,
        "toolCallName": "run_code",
        "timestamp": 1700000000000,
        **({"acpPeerTool": True} if acp else {}),
        **scope,
    }
    fold = DisplayFold("test-run")
    other_scope = {"acpSessionId": "another-session"} if acp else {"subagentRunId": "another-run"}
    fold.fold([{**start, **other_scope}])  # An equal call ID in another scope is independent.
    if not pending:
        fold.fold([start])
    diagnostics = [
        _codeact_start(execution_id, call_id, scope),
        _codeact_event(
            execution_id,
            "tool_call_started",
            scope=scope,
            nested_tool_call_id="two",
            ordinal=2,
            canonical_tool_name="browser_screenshot",
            sandbox_tool_name="browser_screenshot",
        ),
        _codeact_event(
            execution_id,
            "tool_call_started",
            scope=scope,
            nested_tool_call_id="one",
            ordinal=1,
            canonical_tool_name="browser_observe",
            sandbox_tool_name="browser_observe",
        ),
        _codeact_event(
            execution_id,
            "tool_call_completed",
            scope=scope,
            nested_tool_call_id="one",
            outcome="completed",
            duration_ms=4,
            side_effect_uncertain=False,
        ),
        _codeact_event(
            execution_id,
            "tool_call_completed",
            scope=scope,
            nested_tool_call_id="two",
            outcome="failed",
            duration_ms=12,
            error_type="TestError",
            side_effect_uncertain=True,
        ),
        _codeact_event(
            execution_id,
            "execution_completed",
            scope=scope,
            status="failed",
            duration_ms=18,
            call_count=2,
            error_type="MontyRuntimeError",
            side_effect_uncertain=True,
            cumulative_bytes=10,
        ),
    ]
    observed = fold.fold(diagnostics[:3])
    assert observed[0].event == diagnostics[0]
    snapshot = DisplaySnapshot.model_validate_json(fold.export().model_dump_json())
    fold = DisplayFold.restore(snapshot)
    fold.fold(diagnostics[3:])
    if pending:
        assert len([item for item in fold.items.values() if item.kind == "tool_call"]) == 1
    fold.fold([start, start])  # Late start and reconciliation retain the same metadata.
    if acp:
        fold.fold(
            [
                {
                    "type": "CUSTOM",
                    "name": "a13n.acp.tool",
                    "timestamp": 1700000000002,
                    "value": {"toolCallId": call_id, "name": "mcp__harness-host__run_code", "status": "failed"},
                    **scope,
                }
            ]
        )
    fold.fold(
        [{"type": "TOOL_CALL_RESULT", "toolCallId": call_id, "content": "done", "timestamp": 1700000000003, **scope}]
    )
    raw = [item for item in fold.items.values() if item.content.get("name") == "a13n.harness.diagnostic"]
    assert [item.content["value"] for item in raw] == [event["value"] for event in diagnostics]
    first, second = [item for item in fold.items.values() if item.kind == "tool_call"]
    assert "codeact" not in first.content
    assert second.content["codeact"] == {
        "execution_id": execution_id,
        "kind": "inline",
        "status": "failed",
        "duration_ms": 18,
        "call_count": 2,
        "side_effect_uncertain": True,
        "error_type": "MontyRuntimeError",
        "calls": [
            {"ordinal": 1, "tool": "browser_observe", "outcome": "completed", "duration_ms": 4},
            {
                "ordinal": 2,
                "tool": "browser_screenshot",
                "outcome": "failed",
                "duration_ms": 12,
                "error_type": "TestError",
            },
        ],
    }
    assert not fold.export_continuation().codeact_executions


def test_codeact_calls_are_capped_and_byte_bounded_even_with_long_labels():
    fold = DisplayFold("test-run", retain_content=True)
    execution_id = "codeact-" + "c" * 32
    call_id = "long-labels"
    fold.fold([_codeact_start(execution_id, call_id)])
    for ordinal in range(67, 0, -1):
        nested = str(ordinal)
        fold.fold(
            [
                _codeact_event(
                    execution_id,
                    "tool_call_started",
                    nested_tool_call_id=nested,
                    ordinal=ordinal,
                    canonical_tool_name="🦋\x01" * 128,
                    sandbox_tool_name="long",
                ),
                _codeact_event(
                    execution_id,
                    "tool_call_completed",
                    nested_tool_call_id=nested,
                    outcome="failed",
                    duration_ms=300_000,
                    error_type="🦋\x01" * 64,
                    side_effect_uncertain=False,
                ),
            ]
        )
    fold.fold(
        [
            _codeact_event(
                execution_id,
                "execution_completed",
                status="completed",
                duration_ms=300_000,
                call_count=67,
                side_effect_uncertain=False,
                cumulative_bytes=10,
            ),
            {"type": "TOOL_CALL_START", "toolCallId": call_id, "toolCallName": "run_code", "timestamp": 1700000000000},
        ]
    )
    summary = next(item.content["codeact"] for item in fold.items.values() if item.kind == "tool_call")
    assert isinstance(summary, dict) and summary["omitted_calls"] == 3 and summary["call_count"] == 67
    assert summary["side_effect_uncertain"] is False
    calls = summary["calls"]
    assert isinstance(calls, list) and len(calls) == 64
    assert [call["ordinal"] for call in calls if isinstance(call, dict)] == list(range(1, 65))
    assert len(json.dumps(summary).encode()) < 16 * 1024


def test_codeact_unanchored_calls_leave_no_pending_display_state():
    fold = DisplayFold("test-run")
    execution_id = "codeact-" + "f" * 32
    fold.fold(
        [
            _codeact_start(execution_id, execution_id),
            _codeact_start(execution_id, "acp-host:run-test:0123456789abcdef"),
        ]
    )
    assert all(item.kind == "observation" for item in fold.items.values())
    assert not fold.export_continuation().codeact_executions


@pytest.mark.parametrize("pending", [True, False], ids=["pending-row", "existing-row"])
def test_codeact_preserves_long_acp_peer_anchor_without_changing_row_identity(pending):
    from hashlib import sha256

    fold = DisplayFold("test-run")
    execution_id = "codeact-" + "9" * 32
    call_id = "peer-call-" + "x" * 300
    digest = sha256(call_id.encode()).hexdigest()
    start = {"type": "TOOL_CALL_START", "toolCallId": call_id, "toolCallName": "run_code", "acpPeerTool": True}
    # A real call with a short ID equal to the digest must stay independent.
    fold.fold([{**start, "toolCallId": digest}])
    if not pending:
        fold.fold([start])
    fold.fold([_codeact_start(execution_id, digest, outer_tool_call_id_hashed=True)])
    if pending:
        fold.fold([start])
    short, long = [item for item in fold.items.values() if item.kind == "tool_call"]
    assert "codeact" not in short.content
    summary = long.content["codeact"]
    assert (
        long.content["toolCallId"] == call_id and isinstance(summary, dict) and summary["execution_id"] == execution_id
    )


def test_codeact_diagnostics_do_not_relabel_unrelated_rows_or_move_tool_end_time():
    folder = DisplayFold("test-run")
    execution_id = "codeact-" + "7" * 32
    start = {"type": "TOOL_CALL_START", "toolCallId": "peer", "toolCallName": "unrelated"}
    folder.fold([start, {"type": "TOOL_CALL_RESULT", "toolCallId": "peer", "timestamp": 1700000000000}])
    item = next(item for item in folder.items.values() if item.kind == "tool_call")
    folder.fold([_codeact_start(execution_id, "peer")])
    assert folder.items[item.id] == item
    # Missing programmatic names can be supplied after the peer's terminal update.
    folder.fold(
        [
            {
                "type": "CUSTOM",
                "name": "a13n.acp.tool",
                "value": {"toolCallId": "peer", "name": "harness-host/run_code"},
                "timestamp": 1700000000002,
            }
        ]
    )
    end = folder.items[item.id].ended_at
    folder.fold(
        [
            _codeact_event(
                execution_id,
                "execution_completed",
                status="completed",
                duration_ms=5,
                call_count=0,
                cumulative_bytes=0,
                side_effect_uncertain=False,
            )
        ]
    )
    summary = folder.items[item.id].content["codeact"]
    assert isinstance(summary, dict) and summary["status"] == "completed"
    assert folder.items[item.id].ended_at == end

    # A new native model response that reuses an ID doesn't inherit an old execution.
    folder.fold(
        [
            {
                "type": "CUSTOM",
                "name": "a13n.harness.lifecycle",
                "value": {"event": {"payload": {"type": "model_request_started"}}},
            },
            {**start, "toolCallName": "run_code"},
        ]
    )
    assert "codeact" not in folder.items[item.id].content
