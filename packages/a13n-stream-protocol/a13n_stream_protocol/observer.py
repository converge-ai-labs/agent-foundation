"""Stateful observation of public Harness streams as AG-UI events."""

from __future__ import annotations

import json
from collections.abc import AsyncIterable, Callable, Sequence
from copy import deepcopy
from dataclasses import dataclass, field, replace
from functools import lru_cache
from typing import Any, Literal, Self

from a13n_harness import (
    AgentStreamEventProtocol,
    HarnessEvent,
    HarnessExtensionEvent,
    HarnessRunResult,
    HarnessRunResultEvent,
    HarnessStreamEvent,
)
from a13n_harness.capabilities.skills import SkillCatalogResolvedEvent
from a13n_harness.events import InlineDelegationPayload, InputMediaEvent, InputTextEvent, ToolExtraEventPayload
from a13n_harness.tools._output import tool_execution_value
from a13n_harness.tools.client import client_tool_name
from a13n_harness.tools.diagnostics import SYSTEM_FAILURE_METADATA_KEY
from ag_ui.core import Event, Interrupt, RunFinishedCancelledOutcome, RunFinishedInterruptOutcome
from ag_ui.core.events import (
    BaseEvent,
    CustomEvent,
    ReasoningEncryptedValueEvent,
    ReasoningMessageContentEvent,
    ReasoningMessageEndEvent,
    ReasoningMessageStartEvent,
    RunErrorEvent,
    RunFinishedEvent,
    RunFinishedSuccessOutcome,
    RunStartedEvent,
    SubagentErrorEvent,
    SubagentFinishedEvent,
    SubagentFinishedSuccessOutcome,
    SubagentStartedEvent,
    TextMessageContentEvent,
    TextMessageEndEvent,
    TextMessageStartEvent,
    TokenUsage,
    ToolCallArgsEvent,
    ToolCallEndEvent,
    ToolCallResultEvent,
    ToolCallStartEvent,
)
from pydantic import BaseModel, ConfigDict, Field, JsonValue, TypeAdapter, ValidationError
from pydantic_ai.messages import (
    CapabilityEvent,
    DeferredToolResultsEvent,
    EnqueuedMessagesEvent,
    FunctionToolResultEvent,
    ModelResponseRejectedEvent,
    NativeToolCallPart,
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
    ToolCallPartDelta,
    ToolReturnPart,
    UnknownCapabilityEvent,
)

from a13n_stream_protocol.citations import TEXT_CITATIONS_EVENT, Citation, project_citations
from a13n_stream_protocol.content import public_tool_value, tool_result_content
from a13n_stream_protocol.fragments import fragment_custom_event
from a13n_stream_protocol.realtime import speech_transcript, transcript_event

_AGUI_EVENT_ADAPTER = TypeAdapter(Event)
_ANY_ADAPTER = TypeAdapter(Any)
_SOURCE_CORRELATION_FIELDS = ("thread_id", "run_id", "sequence", "occurred_at")
_RESPONSES_RAW_REASONING_PROVIDERS = frozenset({"openai", "azure", "bedrock-mantle", "bedrock_mantle"})
_MUTABLE_FIELDS_BY_EVENT_TYPE: dict[object, frozenset[str]] = {
    TextMessageContentEvent.model_fields["type"].default: frozenset({"delta"}),
    ReasoningMessageContentEvent.model_fields["type"].default: frozenset({"delta"}),
    ReasoningEncryptedValueEvent.model_fields["type"].default: frozenset({"encrypted_value"}),
    ToolCallArgsEvent.model_fields["type"].default: frozenset({"delta"}),
    ToolCallResultEvent.model_fields["type"].default: frozenset({"content"}),
    RunFinishedEvent.model_fields["type"].default: frozenset({"result"}),
    RunErrorEvent.model_fields["type"].default: frozenset({"message"}),
    CustomEvent.model_fields["type"].default: frozenset(),
}

type AguiEventProcessor = Callable[[HarnessStreamEvent[Any], Event], Event | None]


TOOL_PROGRESS_EVENT = "a13n.harness.tool_progress"
DESKTOP_OVERLAY_EVENT = "a13n.desktop.overlay"
TRANSIENT_EVENT_NAMES = frozenset({TOOL_PROGRESS_EVENT, DESKTOP_OVERLAY_EVENT})


class AguiObservationError(ValueError):
    """A public Harness item could not be observed without changing its meaning."""


@dataclass(slots=True)
class _PartCursor:
    kind: Literal["text", "reasoning", "tool_call"]
    part_id: str
    tool_name: str | None = None
    emitted_content: bool = False
    emitted_signature: bool = False
    citations: tuple[Citation, ...] = ()
    # None means no evidence of raw streaming; empty slots still count as entries.
    raw_entry_lengths: list[int] | None = None
    # A part that emitted content without a raw entry is locked to summary text.
    last_raw_entry: int | None = None


@dataclass(slots=True)
class _ObserverState:
    request_index: int = 0
    request_attempt: int = 0
    parts_request_index: int | None = None
    parts: dict[int, _PartCursor] = field(default_factory=dict)
    text_message_ids: dict[int, str] = field(default_factory=dict)
    children: dict[str, _ObserverState] = field(default_factory=dict)
    threads: dict[str, str] = field(default_factory=dict)


class ObserverContinuation(BaseModel):
    """Native conversion cursors required to resume mid-part, without raw history."""

    model_config = ConfigDict(extra="forbid")
    thread_id: str | None = None
    run_id: str | None = None
    state: _ObserverState = Field(default_factory=_ObserverState)


class HarnessAguiObserver:
    """Convert and accumulate one public Harness run as typed AG-UI events."""

    def __init__(self, *, processor: AguiEventProcessor | None = None, retain_events: bool = True) -> None:
        self._processor = processor
        self._retain_events = retain_events
        self._thread_id: str | None = None
        self._run_id: str | None = None
        self._state = _ObserverState()
        self._events: list[Event] = []
        self._resuming = False
        self._resume_completed = False

    def export(self) -> ObserverContinuation:
        """Freeze conversion state; accumulated delivery frames are deliberately excluded."""
        if self._resuming:
            raise AguiObservationError("Cannot export while observer resumption is in progress")
        return ObserverContinuation(thread_id=self._thread_id, run_id=self._run_id, state=self._state).model_copy(
            deep=True
        )

    @classmethod
    def restore(cls, continuation: ObserverContinuation, *, processor: AguiEventProcessor | None = None) -> Self:
        """Continue conversion without reconstructing or retaining the old token journal."""
        saved = continuation.model_copy(deep=True)
        observer = cls(processor=processor, retain_events=False)
        observer._thread_id, observer._run_id = saved.thread_id, saved.run_id
        observer._state = saved.state
        observer._resume_completed = True
        return observer

    @property
    def thread_id(self) -> str | None:
        """Return the bound Harness Thread identity, if observation has begun."""
        return self._thread_id

    @property
    def run_id(self) -> str | None:
        """Return the bound Harness Run identity, if observation has begun."""
        return self._run_id

    async def resume(self, history: AsyncIterable[HarnessStreamEvent[Any]]) -> None:
        """Atomically rebuild this fresh observer from finite source history.

        Historical events are accumulated but not returned. Observation and
        another resumption are rejected until the history iterable finishes.
        """
        if not isinstance(history, AsyncIterable):
            raise TypeError("history must be an async iterable of Harness stream events")
        if self._resuming:
            raise AguiObservationError("Observer resumption is already in progress")
        if self._resume_completed or self._thread_id is not None or self._run_id is not None:
            raise AguiObservationError("Observer resumption requires a fresh observer")

        staged = type(self)(processor=self._processor, retain_events=self._retain_events)
        self._resuming = True
        try:
            async for item in history:
                staged.observe(item)
            self._thread_id = staged._thread_id
            self._run_id = staged._run_id
            self._state = staged._state
            self._events = staged._events
            self._resume_completed = True
        finally:
            self._resuming = False

    def observe(self, item: HarnessStreamEvent[Any]) -> tuple[Event, ...]:
        """Convert and atomically accumulate one source item."""
        if self._resuming:
            raise AguiObservationError("Cannot observe while observer resumption is in progress")
        if not isinstance(item, HarnessEvent | HarnessRunResultEvent):
            raise TypeError("item must be a HarnessEvent or HarnessRunResultEvent")
        self._validate_correlation(item)

        staged_state = deepcopy(self._state)
        converted = self._convert(item, staged_state)
        processed: list[Event] = []
        for event in converted:
            candidate = event if self._processor is None else self._processor(item, event.model_copy(deep=True))
            if candidate is None:
                continue
            validated = self._validate_processor_result(event, candidate)
            processed.append(validated)

        # Visibility decisions operate on complete domain events, independently of size.
        framed: list[Event] = []
        retained: list[Event] = []
        for index, event in enumerate(processed):
            transient = isinstance(event, CustomEvent) and event.name in TRANSIENT_EVENT_NAMES
            frames = (
                fragment_custom_event(event, identity=f"{item.thread_id}:{item.run_id}:{item.sequence}:{index}")
                if isinstance(event, CustomEvent)
                else [event]
            )
            framed.extend(frames)
            if self._retain_events and not transient:
                retained.extend(frames)
        self._thread_id = self._thread_id or item.thread_id
        self._run_id = self._run_id or item.run_id
        self._state = staged_state
        self._events.extend(_copy_events(retained))
        return _copy_events(framed)

    @property
    def event_count(self) -> int:
        """Number of accumulated frames, usable as a finite snapshot boundary."""
        return len(self._events)

    def snapshot(self, *, start: int = 0, stop: int | None = None) -> tuple[Event, ...]:
        """Return detached accumulated frames in the requested half-open range.

        Capture ``event_count`` once and use it as ``stop`` when reading a
        growing observer in batches. Positions are observer-local, not transport
        sequence numbers. The no-argument form retains the complete snapshot.
        """
        if not self._retain_events:
            raise AguiObservationError("Snapshots require retain_events=True")
        end = len(self._events) if stop is None else stop
        if start < 0 or end < start or end > len(self._events):
            raise ValueError("snapshot range is outside the accumulated events")
        return _copy_events(self._events[start:end])

    def _validate_correlation(self, item: HarnessStreamEvent[Any]) -> None:
        if self._thread_id is not None and item.thread_id != self._thread_id:
            raise AguiObservationError("Harness Thread correlation changed within one observer")
        if self._run_id is not None and item.run_id != self._run_id:
            raise AguiObservationError("Harness Run correlation changed within one observer")

    def _convert(self, item: HarnessStreamEvent[Any], state: _ObserverState) -> list[Event]:
        if isinstance(item, HarnessRunResultEvent):
            return [*_close_parts(item, state), self._convert_terminal(item)]

        source = item.event
        if (isinstance(source, PartDeltaEvent) and isinstance(source.delta, SpeechPartDelta)) or (
            isinstance(source, PartStartEvent | PartEndEvent) and isinstance(source.part, SpeechPart)
        ):
            transcript = speech_transcript(item)
            return [transcript_event(item, transcript)] if transcript is not None else []

        events: list[Event]
        if isinstance(source, HarnessExtensionEvent):
            if (
                source.kind == "lifecycle"
                and isinstance(source.payload, dict)
                and source.payload.get("type") == "run_started"
            ):
                return [
                    RunStartedEvent(
                        timestamp=_timestamp_ms(item),
                        thread_id=item.thread_id,
                        run_id=item.run_id,
                        protocol_version="1.0",
                    )
                ]
            _observe_request_lifecycle(source, state)
            return [_custom_harness_event(item, source)]
        if isinstance(source, InputTextEvent | InputMediaEvent):
            return [_convert_input(item, source)]
        elif isinstance(source, EnqueuedMessagesEvent):
            # Native delivery is authoritative. Never send its raw messages
            # through the generic serializer: they may contain binary payloads.
            return [
                CustomEvent(
                    timestamp=_timestamp_ms(item),
                    name="a13n.pydantic_ai.enqueued_messages",
                    value=_source_value(item, {"event_kind": source.event_kind, "enqueue_id": source.enqueue_id}),
                ),
            ]
        elif isinstance(source, DeferredToolResultsEvent):
            # Each resolved value is emitted separately as a readable tool result.
            # The batch lifecycle event must never serialize supplemental media.
            return [
                CustomEvent(
                    timestamp=_timestamp_ms(item),
                    name="a13n.pydantic_ai.deferred_tool_results",
                    value=_source_value(
                        item,
                        {
                            "event_kind": source.event_kind,
                            "call_ids": list(source.results.calls),
                            "approval_ids": list(source.results.approvals),
                        },
                    ),
                )
            ]
        elif isinstance(source, SkillCatalogResolvedEvent):
            # Hosts retain the typed catalog at production. Display streams keep
            # the existing small skills_catalog_resolved diagnostic instead.
            return []
        elif isinstance(source, CapabilityEvent):
            # Preserve the native kind and payload, including user-defined capabilities.
            custom = CustomEvent(
                timestamp=_timestamp_ms(item),
                name=source.kind,
                value=_source_value(
                    item,
                    (
                        _event_adapter(CapabilityEvent if isinstance(source, UnknownCapabilityEvent) else type(source))
                    ).dump_python(source, mode="json", by_alias=True, warnings="error"),
                ),
            )
            events = [custom]
        elif isinstance(source, ModelResponseRejectedEvent):
            events = _close_parts(item, state)
            state.request_attempt += 1
            events.append(_custom_pydantic_event(item, source))
        elif isinstance(source, PartStartEvent):
            events = _convert_part_start(item, source, state)
        elif isinstance(source, PartDeltaEvent):
            events = _convert_part_delta(item, source, state)
        elif isinstance(source, PartEndEvent):
            events = _convert_part_end(item, source, state)
        elif isinstance(source, FunctionToolResultEvent | OutputToolResultEvent):
            events = _convert_tool_result(item, source)
        else:
            events = []
        return events or [_custom_pydantic_event(item, source)]

    def _convert_terminal(self, item: HarnessRunResultEvent[Any]) -> Event:
        result = item.result
        timestamp = _timestamp_ms(item)
        usage = _agui_usage(result.usage)
        raw_event: dict[str, Any] = {
            "thread_id": item.thread_id,
            "run_id": item.run_id,
            "sequence": item.sequence,
            "occurred_at": item.occurred_at.isoformat(),
            "status": result.status,
        }
        if result.status == "completed":
            output, omitted = _json_safe_output(result)
            if omitted:
                raw_event["result_omitted"] = True
            return RunFinishedEvent(
                timestamp=timestamp,
                raw_event=raw_event,
                thread_id=item.thread_id,
                run_id=item.run_id,
                result=output,
                outcome=RunFinishedSuccessOutcome(),
                usage=usage,
            )
        if result.status == "suspended":
            deferred = result.deferred
            assert deferred is not None
            return RunFinishedEvent(
                timestamp=timestamp,
                raw_event=raw_event,
                thread_id=item.thread_id,
                run_id=item.run_id,
                outcome=RunFinishedInterruptOutcome(
                    interrupts=[
                        Interrupt(
                            id=entry.target_call.tool_call_id,
                            tool_call_id=entry.model_call.tool_call_id,
                            reason=reason,
                            metadata={
                                "tool_name": (
                                    client_tool_name(
                                        entry.target_call, deferred.metadata.get(entry.target_call.tool_call_id, {})
                                    )
                                    if reason == "external"
                                    else entry.target_call.tool_name
                                ),
                                "args": entry.target_call.args,
                                "tool_metadata": deferred.metadata.get(entry.target_call.tool_call_id),
                                **({"terminal": True} if entry.terminal else {}),
                            },
                        )
                        for reason, calls in (("approval", deferred.approvals), ("external", deferred.calls))
                        for entry in calls
                    ]
                ),
                usage=usage,
            )
        if result.status == "failed":
            failure = result.failure
            assert failure is not None
            raw_event["failure"] = failure.model_dump(mode="json", by_alias=True)
            return RunErrorEvent(
                timestamp=timestamp,
                raw_event=raw_event,
                message=failure.message,
                code=failure.code,
                usage=usage,
            )
        return RunFinishedEvent(
            timestamp=timestamp,
            raw_event=raw_event,
            thread_id=item.thread_id,
            run_id=item.run_id,
            outcome=RunFinishedCancelledOutcome(),
            usage=usage,
        )

    def _validate_processor_result(self, original: Event, candidate: object) -> Event:
        if not isinstance(candidate, BaseEvent):
            raise AguiObservationError("The event processor returned a non-AG-UI value")
        try:
            replacement = _AGUI_EVENT_ADAPTER.validate_python(candidate.model_dump(mode="python"), strict=True)
        except ValueError as exc:
            raise AguiObservationError("The event processor returned an invalid AG-UI event") from exc
        if replacement.type != original.type:
            raise AguiObservationError("The event processor changed the AG-UI event type")

        original_data = original.model_dump(mode="python")
        replacement_data = replacement.model_dump(mode="python")
        mutable_fields = _MUTABLE_FIELDS_BY_EVENT_TYPE.get(original.type, frozenset())
        for field_name in original_data.keys() | replacement_data.keys():
            if field_name not in mutable_fields and (
                field_name not in original_data
                or field_name not in replacement_data
                or replacement_data[field_name] != original_data[field_name]
            ):
                raise AguiObservationError(f"The event processor changed structural field {field_name}")
        _validate_nested_source_correlation(original, replacement)
        return replacement.model_copy(deep=True)


class HarnessAguiStreamObserver(HarnessAguiObserver):
    """Observe a Host's root stream and its forwarded inline children in source order.

    Each Run has independent multipart state. Only the root owns RUN_* events;
    inline delegation observations own child lifecycle, after child retention.
    Asynchronous Host executions use their own stream observer.
    """

    def _validate_correlation(self, item: HarnessStreamEvent[Any]) -> None:
        expected = self._state.threads.get(item.run_id)
        if expected is not None and item.thread_id != expected:
            raise AguiObservationError("Harness Thread correlation changed for a Run")

    def _convert(self, item: HarnessStreamEvent[Any], state: _ObserverState) -> list[Event]:
        root_run_id = self.run_id or item.run_id
        state.threads[item.run_id] = item.thread_id
        is_child = item.run_id != root_run_id
        cursor = state.children.setdefault(item.run_id, _ObserverState()) if is_child else state
        source = item.event if isinstance(item, HarnessEvent) else None
        if (
            isinstance(item, HarnessEvent)
            and isinstance(source, HarnessExtensionEvent)
            and source.kind == "delegation"
            and isinstance(source.payload, dict)
            and source.payload.get("type") == "inline_delegation"
        ):
            payload = InlineDelegationPayload.model_validate(source.payload)
            child_id = payload.child_run_id
            # Preparation may fail before a child Run exists. Preserve that
            # observation, but do not fabricate a standard child identity.
            if child_id is None:
                return [_custom_harness_event(item, source)]
            child = state.children.setdefault(child_id, _ObserverState())
            events: list[Event] = []
            if payload.action == "started":
                events.append(
                    SubagentStartedEvent(
                        timestamp=_timestamp_ms(item),
                        subagent_run_id=child_id,
                        name=payload.subagent,
                        parent_tool_call_id=payload.parent_tool_call_id,
                        parent_subagent_run_id=payload.parent_run_id if payload.parent_run_id != root_run_id else None,
                    )
                )
            else:
                events.extend(_attribute(_close_parts(item, child), child_id))
                if payload.action == "completed":
                    events.append(
                        SubagentFinishedEvent(
                            timestamp=_timestamp_ms(item),
                            subagent_run_id=child_id,
                            outcome=SubagentFinishedSuccessOutcome(),
                        )
                    )
                else:
                    events.append(
                        SubagentErrorEvent(
                            timestamp=_timestamp_ms(item),
                            subagent_run_id=child_id,
                            message=f"Inline delegation {payload.status}.",
                            code=payload.status,
                        )
                    )
            if payload.action != "started":
                # The parent emits completion only after accepting the child outcome.
                # Keep correlation, but release the child's multipart converter.
                state.children.pop(child_id, None)
            # The custom fact retains Harness invocation/ownership details.
            custom = _custom_harness_event(item, source)
            events.extend(_attribute([custom], item.run_id) if is_child else [custom])
            return events
        events = super()._convert(item, cursor)
        if not is_child:
            return events
        return _attribute(
            [event for event in events if not isinstance(event, RunStartedEvent | RunFinishedEvent | RunErrorEvent)],
            item.run_id,
        )


def _attribute(events: list[Event], run_id: str) -> list[Event]:
    return [
        event.model_copy(update={"subagent_run_id": run_id}) if "subagent_run_id" in type(event).model_fields else event
        for event in events
    ]


def _close_parts(item: HarnessStreamEvent[Any], state: _ObserverState, *, text_only: bool = False) -> list[Event]:
    """Settle presentation parts only at an authoritative execution boundary."""
    events: list[Event] = []
    for index, cursor in tuple(state.parts.items()):
        if cursor.kind == "text":
            del state.parts[index]
            events.append(TextMessageEndEvent(timestamp=_timestamp_ms(item), message_id=cursor.part_id))
            if cursor.citations:
                events.append(_text_citations(item, cursor.part_id, cursor.citations))
        elif not text_only and cursor.kind == "reasoning":
            events.append(ReasoningMessageEndEvent(timestamp=_timestamp_ms(item), message_id=cursor.part_id))
    if not text_only:
        state.parts.clear()
    state.text_message_ids.clear()
    return events


def _convert_input(item: HarnessEvent, source: InputTextEvent | InputMediaEvent) -> Event:
    return CustomEvent.model_validate(
        {
            "type": "CUSTOM",
            "timestamp": _timestamp_ms(item),
            "name": "a13n.input.media" if isinstance(source, InputMediaEvent) else f"a13n.input.{source.source}",
            "metadata": source.metadata.model_dump(mode="json"),
            "value": _source_value(
                item,
                {
                    "input_id": source.input_id,
                    "source": source.source,
                    "content": source.content,
                    "message_id": f"{item.run_id}:input:{item.sequence}",
                    "role": "user" if source.source in {"user", "steering"} else "system",
                },
            ),
        }
    )


def _text_part_id(item: HarnessEvent, state: _ObserverState, index: int, provider_id: str | None) -> str:
    # Responses can reuse a provider message ID across parts and fallback attempts.
    if (
        state.request_attempt == 0
        and provider_id
        and all(key == index or value != provider_id for key, value in state.text_message_ids.items())
    ):
        return provider_id
    return _part_id(item.run_id, state, index, "text")


def _convert_part_start(item: HarnessEvent, event: PartStartEvent, state: _ObserverState) -> list[Event]:
    previous: list[Event] = []
    if state.parts_request_index is not None and state.parts_request_index != state.request_index:
        # A retry may reuse indices after a provider failed before sending PartEnd.
        previous = _close_parts(item, state, text_only=True)
    state.parts_request_index = state.request_index
    started = _start_part(item, event, state)
    return [*previous, *(started or [_custom_pydantic_event(item, event)])]


def _raw_content_entries(details: object) -> list[str] | None:
    if isinstance(details, dict) and isinstance(raw := details.get("raw_content"), list):
        return [entry if isinstance(entry, str) else "" for entry in raw]
    return None


def _take_raw_reasoning(cursor: _PartCursor, details: object) -> str:
    lengths = cursor.raw_entry_lengths
    if incremental := callable(details):
        if lengths is None:
            return ""
        # Responses updaters append to one slot. Empty strings recover the delta
        # without retaining earlier reasoning or passing SDK state to the callback.
        details = details({"raw_content": [""] * len(lengths)})
    entries = _raw_content_entries(details)
    if entries is None:
        return ""
    if lengths is None:
        lengths = cursor.raw_entry_lengths = []
    lengths.extend([0] * (len(entries) - len(lengths)))
    chunks: list[str] = []
    for index, text in enumerate(entries):
        chunk = text if incremental else text[lengths[index] :]
        if not chunk:
            continue
        lengths[index] += len(chunk)
        if cursor.last_raw_entry is not None and cursor.last_raw_entry != index:
            chunks.append("\n\n")
        chunks.append(chunk)
        cursor.last_raw_entry = index
    return "".join(chunks)


def _start_part(item: HarnessEvent, event: PartStartEvent, state: _ObserverState) -> list[Event]:
    timestamp = _timestamp_ms(item)
    part = event.part
    if isinstance(part, TextPart):
        message_id = _text_part_id(item, state, event.index, part.id)
        cursor = _PartCursor(
            kind="text",
            part_id=message_id,
            emitted_content=bool(part.content),
            citations=project_citations(part.citations),
        )
        state.parts[event.index] = cursor
        state.text_message_ids[event.index] = message_id
        events: list[Event] = [TextMessageStartEvent(timestamp=timestamp, message_id=message_id, role="assistant")]
        if part.content:
            events.append(TextMessageContentEvent(timestamp=timestamp, message_id=message_id, delta=part.content))
        return events
    if isinstance(part, ThinkingPart):
        # A provider reasoning item can contain several summary parts with the same id.
        message_id = _part_id(item.run_id, state, event.index, "reasoning")
        cursor = _PartCursor(
            kind="reasoning",
            part_id=message_id,
            emitted_signature=bool(part.signature),
        )
        state.parts[event.index] = cursor
        events = [ReasoningMessageStartEvent(timestamp=timestamp, message_id=message_id, role="reasoning")]
        content = part.content
        if not content:
            content = _take_raw_reasoning(cursor, part.provider_details)
            if cursor.raw_entry_lengths is None and part.provider_name in _RESPONSES_RAW_REASONING_PROVIDERS:
                cursor.raw_entry_lengths = []
        if content:
            events.append(ReasoningMessageContentEvent(timestamp=timestamp, message_id=message_id, delta=content))
            cursor.emitted_content = True
        if part.signature:
            events.append(
                ReasoningEncryptedValueEvent(
                    timestamp=timestamp,
                    subtype="message",
                    entity_id=message_id,
                    encrypted_value=part.signature,
                )
            )
        return events
    if isinstance(part, ToolCallPart | NativeToolCallPart):
        # Both kinds emit ToolCallPartDelta. A native start must replace any
        # previous request's cursor too, even though its events stay CUSTOM.
        state.parts[event.index] = _PartCursor(
            kind="tool_call",
            part_id=part.tool_call_id,
            tool_name=part.tool_name,
        )
        return []
    return []


def _convert_part_delta(item: HarnessEvent, event: PartDeltaEvent, state: _ObserverState) -> list[Event]:
    timestamp = _timestamp_ms(item)
    delta = event.delta
    if isinstance(delta, TextPartDelta):
        citations = project_citations(delta.citations_delta) if delta.citations_delta is not None else None
        if not delta.content_delta:
            if (cursor := state.parts.get(event.index)) is not None and cursor.kind == "text":
                if citations is not None:
                    cursor.citations = citations
            elif citations is not None and (message_id := state.text_message_ids.get(event.index)) is not None:
                return [_custom_pydantic_event(item, event), _text_citations(item, message_id, citations, replace=True)]
            return []
        cursor, opened = _ensure_part_cursor(item, state, event.index, "text")
        state.text_message_ids[event.index] = cursor.part_id
        if citations is not None:
            cursor.citations = citations
        events: list[Event] = []
        if opened:
            events.append(TextMessageStartEvent(timestamp=timestamp, message_id=cursor.part_id, role="assistant"))
        events.append(
            TextMessageContentEvent(timestamp=timestamp, message_id=cursor.part_id, delta=delta.content_delta)
        )
        cursor.emitted_content = True
        return events
    if isinstance(delta, ThinkingPartDelta):
        cursor, opened = _ensure_part_cursor(item, state, event.index, "reasoning")
        events = []
        if opened:
            events.append(ReasoningMessageStartEvent(timestamp=timestamp, message_id=cursor.part_id, role="reasoning"))
            if delta.provider_name in _RESPONSES_RAW_REASONING_PROVIDERS:
                cursor.raw_entry_lengths = []
        content = ""
        if delta.content_delta:
            if cursor.last_raw_entry is None:
                content = delta.content_delta
                cursor.raw_entry_lengths = None
        elif not cursor.emitted_content or cursor.last_raw_entry is not None:
            content = _take_raw_reasoning(cursor, delta.provider_details)
        if content:
            events.append(ReasoningMessageContentEvent(timestamp=timestamp, message_id=cursor.part_id, delta=content))
            cursor.emitted_content = True
        if delta.signature_delta:
            events.append(
                ReasoningEncryptedValueEvent(
                    timestamp=timestamp,
                    subtype="message",
                    entity_id=cursor.part_id,
                    encrypted_value=delta.signature_delta,
                )
            )
            cursor.emitted_signature = True
        return events
    if isinstance(delta, ToolCallPartDelta):
        cursor, _ = _ensure_tool_cursor(item, state, event.index, delta)
        if delta.tool_name_delta:
            cursor.tool_name = f"{cursor.tool_name or ''}{delta.tool_name_delta}"
        return []
    return []


def _convert_part_end(item: HarnessEvent, event: PartEndEvent, state: _ObserverState) -> list[Event]:
    timestamp = _timestamp_ms(item)
    part = event.part
    existing = state.parts.pop(event.index, None)
    if isinstance(part, TextPart):
        message_id = existing.part_id if existing is not None else _text_part_id(item, state, event.index, part.id)
        cursor, opened = _ending_cursor(existing, "text", message_id)
        state.text_message_ids[event.index] = message_id
        events: list[Event] = []
        if opened:
            events.append(TextMessageStartEvent(timestamp=timestamp, message_id=message_id, role="assistant"))
        if part.content and not cursor.emitted_content:
            events.append(TextMessageContentEvent(timestamp=timestamp, message_id=message_id, delta=part.content))
        events.append(TextMessageEndEvent(timestamp=timestamp, message_id=message_id))
        citations = project_citations(
            part.citations if part.citations is not None else cursor.citations, text_length=len(part.content)
        )
        if citations:
            events.append(_text_citations(item, message_id, citations))
        return events
    if isinstance(part, ThinkingPart):
        message_id = (
            existing.part_id if existing is not None else _part_id(item.run_id, state, event.index, "reasoning")
        )
        cursor, opened = _ending_cursor(existing, "reasoning", message_id)
        events = []
        if opened:
            events.append(ReasoningMessageStartEvent(timestamp=timestamp, message_id=message_id, role="reasoning"))
        content = ""
        if cursor.last_raw_entry is not None:
            content = _take_raw_reasoning(cursor, part.provider_details)
        elif not cursor.emitted_content:
            content = part.content or _take_raw_reasoning(cursor, part.provider_details)
        if content:
            events.append(ReasoningMessageContentEvent(timestamp=timestamp, message_id=message_id, delta=content))
        if part.signature and not cursor.emitted_signature:
            events.append(
                ReasoningEncryptedValueEvent(
                    timestamp=timestamp,
                    subtype="message",
                    entity_id=message_id,
                    encrypted_value=part.signature,
                )
            )
        events.append(ReasoningMessageEndEvent(timestamp=timestamp, message_id=message_id))
        return events
    if isinstance(part, ToolCallPart):
        tool_call_id = existing.part_id if existing is not None else part.tool_call_id
        _ending_cursor(existing, "tool_call", tool_call_id)
        events = [
            ToolCallStartEvent(
                timestamp=timestamp,
                tool_call_id=tool_call_id,
                tool_call_name=part.tool_name,
            )
        ]
        if part.args is not None:
            events.append(
                ToolCallArgsEvent(
                    timestamp=timestamp,
                    tool_call_id=tool_call_id,
                    delta=_tool_args_text(part.args),
                )
            )
        events.append(ToolCallEndEvent(timestamp=timestamp, tool_call_id=tool_call_id))
        return events
    return []


def _convert_tool_result(
    item: HarnessEvent,
    event: FunctionToolResultEvent | OutputToolResultEvent,
) -> list[Event]:
    part = event.part
    if not isinstance(part, ToolReturnPart) or part.outcome != "success":
        # Preserve native failure/retry correlation, but not model-only media.
        projected_part = (
            replace(part, content=public_tool_value(tool_execution_value(part.content, part.metadata)))
            if isinstance(part, ToolReturnPart)
            else part
        )
        projected = replace(event, part=projected_part)
        if isinstance(projected, FunctionToolResultEvent):
            projected = replace(projected, content=None)
        return [_custom_pydantic_event(item, projected)]
    # Supplemental native tool content can contain binary media. Only the
    # explicitly marked execution value is readable presentation content.
    return [
        ToolCallResultEvent(
            timestamp=_timestamp_ms(item),
            message_id=f"{part.tool_call_id}:result",
            tool_call_id=part.tool_call_id,
            content=tool_result_content(tool_execution_value(part.content, part.metadata)),
            metadata=(
                {SYSTEM_FAILURE_METADATA_KEY: True}
                if isinstance(part.metadata, dict) and part.metadata.get(SYSTEM_FAILURE_METADATA_KEY) is True
                else None
            ),
            role="tool",
        )
    ]


def _observe_request_lifecycle(event: HarnessExtensionEvent, state: _ObserverState) -> None:
    payload = event.payload
    if event.kind != "lifecycle" or not isinstance(payload, dict):
        return
    if payload.get("type") != "model_request_started":
        return
    request_index = payload.get("request_index")
    if isinstance(request_index, int) and request_index >= 0 and request_index != state.request_index:
        state.request_attempt = 0
        # Steering can announce the next request before the previous stream drains.
        # Text indices reset at the next native PartStart, not at its announcement.
        state.request_index = request_index


def _custom_harness_event(item: HarnessEvent, event: HarnessExtensionEvent) -> CustomEvent:
    name = f"a13n.harness.{event.kind}"
    if event.kind == "tool":
        try:
            tool_event = ToolExtraEventPayload.model_validate(event.payload)
        except ValidationError:
            pass
        else:
            name = f"{name}.{tool_event.name}"
    return CustomEvent(
        timestamp=_timestamp_ms(item),
        name=name,
        value=_source_value(item, event.model_dump(mode="json", by_alias=True)),
    )


@lru_cache(maxsize=128)
def _event_adapter(event_type: type[Any]) -> TypeAdapter[Any]:
    # Any-mode serialization skips field serializers on standard dataclasses,
    # including Pydantic AI's transient provider-details callbacks.
    return TypeAdapter(event_type)


def _custom_pydantic_event(item: HarnessEvent, event: AgentStreamEventProtocol) -> CustomEvent:
    source = _event_adapter(type(event)).dump_python(event, mode="json", by_alias=True, warnings="error")
    return CustomEvent(
        timestamp=_timestamp_ms(item),
        name=f"a13n.pydantic_ai.{event.event_kind}",
        value=_source_value(item, source),
    )


def _text_citations(
    item: HarnessStreamEvent[Any], message_id: str, citations: tuple[Citation, ...], *, replace: bool = False
) -> CustomEvent:
    payload: dict[str, object] = {"message_id": message_id, "citations": [c.model_dump(mode="json") for c in citations]}
    if replace:
        payload["replace"] = True
    return CustomEvent(
        timestamp=_timestamp_ms(item),
        name=TEXT_CITATIONS_EVENT,
        value=_source_value(item, payload),
    )


def _source_value(item: HarnessStreamEvent[Any], event: object) -> dict[str, object]:
    return {
        "thread_id": item.thread_id,
        "run_id": item.run_id,
        "sequence": item.sequence,
        "occurred_at": item.occurred_at.isoformat(),
        "event": event,
    }


def _ensure_part_cursor(
    item: HarnessEvent,
    state: _ObserverState,
    index: int,
    kind: Literal["text", "reasoning"],
) -> tuple[_PartCursor, bool]:
    existing = state.parts.get(index)
    if existing is not None:
        if existing.kind != kind:
            raise AguiObservationError("Pydantic part kind changed before its end event")
        return existing, False
    cursor = _PartCursor(
        kind=kind,
        part_id=_part_id(item.run_id, state, index, kind),
    )
    state.parts[index] = cursor
    return cursor, True


def _ensure_tool_cursor(
    item: HarnessEvent,
    state: _ObserverState,
    index: int,
    delta: ToolCallPartDelta,
) -> tuple[_PartCursor, bool]:
    existing = state.parts.get(index)
    if existing is not None:
        if existing.kind != "tool_call":
            raise AguiObservationError("Pydantic part kind changed before its end event")
        if delta.tool_call_id and delta.tool_call_id != existing.part_id:
            raise AguiObservationError("Pydantic tool-call identity changed before its end event")
        return existing, False
    cursor = _PartCursor(
        kind="tool_call",
        part_id=delta.tool_call_id or _part_id(item.run_id, state, index, "tool"),
        tool_name=None,
    )
    state.parts[index] = cursor
    return cursor, True


def _ending_cursor(
    existing: _PartCursor | None,
    expected_kind: Literal["text", "reasoning", "tool_call"],
    part_id: str,
) -> tuple[_PartCursor, bool]:
    if existing is None:
        return _PartCursor(kind=expected_kind, part_id=part_id), True
    if existing.kind != expected_kind:
        raise AguiObservationError("Pydantic part kind changed before its end event")
    if existing.part_id != part_id:
        raise AguiObservationError("Pydantic part identity changed before its end event")
    return existing, False


def _part_id(run_id: str, state: _ObserverState, part_index: int, kind: str) -> str:
    attempt = f":attempt-{state.request_attempt}" if state.request_attempt else ""
    return f"{run_id}:request-{state.request_index}{attempt}:part-{part_index}:{kind}"


def _tool_args_text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    serialized = _ANY_ADAPTER.dump_python(value, mode="json")
    return json.dumps(serialized, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def _json_safe_output(result: HarnessRunResult[Any]) -> tuple[JsonValue, bool]:
    try:
        return result.output_json(), False
    except (TypeError, ValueError):
        return None, True


def _agui_usage(usage: Any) -> list[TokenUsage] | None:
    total_tokens = usage.input_tokens + usage.output_tokens
    if total_tokens == 0 and usage.cache_read_tokens == 0 and usage.cache_write_tokens == 0:
        return None
    reasoning_tokens = usage.details.get("reasoning_tokens")
    return [
        TokenUsage(
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            total_tokens=total_tokens,
            reasoning_tokens=reasoning_tokens if isinstance(reasoning_tokens, int) else None,
            cached_input_tokens=usage.cache_read_tokens,
            cache_write_input_tokens=usage.cache_write_tokens,
        )
    ]


def _timestamp_ms(item: HarnessStreamEvent[Any]) -> int:
    return int(item.occurred_at.timestamp() * 1000)


def _validate_nested_source_correlation(original: Event, replacement: Event) -> None:
    original_payload: object | None = None
    replacement_payload: object | None = None
    if isinstance(original, CustomEvent) and isinstance(replacement, CustomEvent):
        original_payload = original.value
        replacement_payload = replacement.value
    elif original.raw_event is not None:
        original_payload = original.raw_event
        replacement_payload = replacement.raw_event
    if not isinstance(original_payload, dict) or not isinstance(replacement_payload, dict):
        return
    for field_name in _SOURCE_CORRELATION_FIELDS:
        if field_name in original_payload and replacement_payload.get(field_name) != original_payload[field_name]:
            raise AguiObservationError(f"The event processor changed {field_name} source correlation")


def _copy_events(events: Sequence[Event]) -> tuple[Event, ...]:
    return tuple(event.model_copy(deep=True) for event in events)


__all__ = ["AguiEventProcessor", "AguiObservationError", "HarnessAguiObserver", "HarnessAguiStreamObserver"]
