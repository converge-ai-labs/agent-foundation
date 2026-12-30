"""Bounded process-local live and summary streams for Harness UI surfaces."""

from __future__ import annotations

import json
from collections import ChainMap, OrderedDict, deque
from collections.abc import AsyncGenerator, AsyncIterator, Iterator, Sequence
from contextlib import asynccontextmanager
from copy import deepcopy
from dataclasses import dataclass, field, replace
from itertools import chain
from typing import Literal, cast
from uuid import uuid4

from a13n_harness.usage import ModelUsageRecord
from a13n_stream_protocol.display import Item, ItemPatch, ItemUpdate, StreamPosition
from a13n_stream_protocol.fragments import fragment_custom_event
from a13n_stream_protocol.observer import TOOL_PROGRESS_EVENT
from ag_ui.core import (
    CustomEvent,
    ReasoningMessageContentEvent,
    TextMessageContentEvent,
    ToolCallArgsEvent,
)
from ag_ui.core import Event as AguiEvent
from anyio import (
    BrokenResourceError,
    CancelScope,
    ClosedResourceError,
    EndOfStream,
    Lock,
    WouldBlock,
    create_memory_object_stream,
    to_thread,
)
from anyio.lowlevel import checkpoint
from anyio.streams.memory import MemoryObjectReceiveStream, MemoryObjectSendStream
from pydantic import BaseModel, ConfigDict, Field, JsonValue, PrivateAttr, TypeAdapter, ValidationError

from a13n_harness_ui.app_cards import APP_CARD_EVENT, AppCard, parse_app_card
from a13n_harness_ui.display_history import DisplayPublication
from a13n_harness_ui.errors import LivePresentationError
from a13n_harness_ui.guest_tool_privacy import guest_append_patch, guest_changes, guest_item
from a13n_harness_ui.mcp_apps.models import AppReference
from a13n_harness_ui.notification_origin import BrowserId
from a13n_harness_ui.retained_size import retained_size
from a13n_harness_ui.schedules.models import ScheduleOrigin

_LIVE_PAYLOAD_ADAPTER = TypeAdapter(dict[str, JsonValue])
_AGUI_ADAPTER = TypeAdapter(AguiEvent)
_DEFAULT_RING_SIZE = 1024
_DEFAULT_SUBSCRIBER_BUFFER_SIZE = 512
_MAX_EVENT_BYTES = 64 * 1024
_IDLE_ROOT_BYTES = 2 * 1024 * 1024
_ACTIVE_ROOT_RING_BYTES = 8 * 1024 * 1024
_TERMINAL_STREAM_BYTES = 24 * 1024 * 1024
_SIMPLE_DELTA_TYPES = frozenset({"TEXT_MESSAGE_CONTENT", "REASONING_MESSAGE_CONTENT", "TOOL_CALL_ARGS"})
_SIMPLE_DELTA_KEYS = {
    "TEXT_MESSAGE_CONTENT": frozenset({"type", "messageId", "delta", "timestamp"}),
    "REASONING_MESSAGE_CONTENT": frozenset({"type", "messageId", "delta", "timestamp"}),
    "TOOL_CALL_ARGS": frozenset({"type", "toolCallId", "delta", "timestamp"}),
}


class _StreamModel(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)


class LiveCursor(_StreamModel):
    epoch: str = Field(min_length=1, max_length=80)
    sequence: int = Field(ge=0)


@dataclass(frozen=True, slots=True)
class ChildLiveOrigin:
    """Process-local attribution of a child segment to its admitting parent Run."""

    parent_run_id: str
    tool_call_id: str | None
    tool_name: str | None


class LiveEvent(_StreamModel):
    """Detached bounded AG-UI event correlated to one complete root lineage."""

    epoch: str = Field(min_length=1, max_length=80)
    sequence: int = Field(ge=1)
    run_kind: Literal["root", "child"]
    root_thread_id: str = Field(min_length=1, max_length=80)
    parent_thread_id: str | None = Field(default=None, min_length=1, max_length=80)
    thread_id: str = Field(min_length=1, max_length=80)
    run_id: str = Field(min_length=1, max_length=80)
    execution_id: str | None = Field(default=None, min_length=1, max_length=80)
    event_type: str = Field(min_length=1, max_length=128)
    payload: dict[str, JsonValue] | None
    payload_omitted: bool
    display_position: StreamPosition | None = None
    item: ItemPatch | None = None
    app_card: AppCard | None = None
    _retained_bytes: int = PrivateAttr(default=0)
    _guest_item: ItemPatch | None = PrivateAttr(default=None)
    _child_origin: ChildLiveOrigin | None = PrivateAttr(default=None)

    @property
    def child_origin(self) -> ChildLiveOrigin | None:
        return self._child_origin

    def detached(self) -> LiveEvent:
        if self.payload is None and self.item is None:
            return self.model_copy()
        return self.model_copy(
            update={
                "payload": deepcopy(self.payload),
                "item": self.item.model_copy(deep=True) if self.item else None,
                "app_card": self.app_card.model_copy(deep=True) if self.app_card else None,
            }
        )


_LIVE_EVENT = TypeAdapter(LiveEvent)


def _snapshot_events(
    ring: tuple[LiveEvent, ...], through_sequence: int | None, max_bytes: int | None
) -> tuple[LiveEvent, ...]:
    selected: list[LiveEvent] = []
    for event in reversed(ring):
        if through_sequence is not None and event.sequence > through_sequence:
            continue
        if max_bytes is not None:
            max_bytes -= len(_LIVE_EVENT.dump_json(event))
            if max_bytes < 0:
                break
        selected.append(event.detached())
    return tuple(reversed(selected))


class RootStreamSummary(_StreamModel):
    """Finite observer prefix covered by a focused watch's cutover."""

    thread_id: str
    run_id: str
    base_continuation_id: str | None
    event_count: int = Field(ge=0)


class RootStreamEvent(_StreamModel):
    index: int = Field(ge=0)
    event_type: str
    payload: dict[str, JsonValue] | None
    payload_omitted: bool


@dataclass(frozen=True, slots=True)
class RootStreamReplay:
    summary: RootStreamSummary
    events: tuple[AguiEvent, ...]
    checkpoints: frozenset[str] = frozenset()

    def includes_continuation(self, continuation_id: str | None) -> bool:
        return continuation_id == self.summary.base_continuation_id or continuation_id in self.checkpoints

    def batches(self) -> Iterator[tuple[RootStreamEvent, ...]]:
        for start in range(0, len(self.events), 16):
            yield tuple(
                RootStreamEvent(
                    index=index,
                    event_type=event.type.value,
                    payload=event.model_dump(mode="json", by_alias=True),
                    payload_omitted=False,
                )
                for index, event in enumerate(self.events[start : start + 16], start)
            )


@dataclass(frozen=True, slots=True)
class LiveRecovery:
    root_stream: RootStreamReplay
    pending: tuple[LiveEvent, ...]
    incomplete: bool


@dataclass(slots=True)
class _RootStream:
    thread_id: str
    run_id: str
    base_continuation_id: str | None
    items: dict[str, Item] = field(default_factory=dict)
    apps: dict[str, AppReference] = field(default_factory=dict)
    position: StreamPosition | None = None
    _pending_appends: dict[tuple[str, str], list[str]] = field(default_factory=dict)
    _pending_stream_id: dict[str, str] = field(default_factory=dict)

    def clear(self) -> None:
        self.items.clear()
        self.apps.clear()
        self._pending_appends.clear()
        self._pending_stream_id.clear()

    def set_item(self, item: Item) -> None:
        self._pending_stream_id.pop(item.id, None)
        self._pending_appends.pop((item.id, "text"), None)
        self._pending_appends.pop((item.id, "arguments"), None)
        self.items[item.id] = item

    def append_fast(self, update: ItemUpdate) -> None:
        key = update.id
        if "last_stream_id" in update.fields:
            self._pending_stream_id[key] = update.fields["last_stream_id"]
        for suffix in update.append:
            field_name = suffix.path[0]
            buf_key = (key, field_name)
            chunks = self._pending_appends.get(buf_key)
            if chunks is None:
                base = self.items[key].content.get(field_name)
                chunks = [base, suffix.text] if isinstance(base, str) and base else [suffix.text]
                self._pending_appends[buf_key] = chunks
            else:
                chunks.append(suffix.text)

    def materialize_item(self, key: str) -> None:
        pending_stream_id = self._pending_stream_id.pop(key, None)
        updates: dict[str, JsonValue] = {}
        for field_name in ("text", "arguments"):
            chunks = self._pending_appends.pop((key, field_name), None)
            if chunks is not None:
                updates[field_name] = "".join(chunks)
        if not updates and pending_stream_id is None:
            return
        item = self.items.get(key)
        if item is None:
            return
        patch: dict[str, object] = {}
        if pending_stream_id is not None:
            patch["last_stream_id"] = pending_stream_id
        if updates:
            patch["content"] = {**item.content, **updates}
        self.items[key] = item.model_copy(update=patch)

    def materialize_all(self) -> None:
        if not self._pending_stream_id and not self._pending_appends:
            return
        keys = set(self._pending_stream_id)
        keys.update(key for key, _ in self._pending_appends)
        for key in keys:
            self.materialize_item(key)

    def snapshot_items(self) -> dict[str, Item]:
        self.materialize_all()
        return self.items.copy()

    def capture(self, guest: bool = False) -> RootStreamReplay:
        self.materialize_all()
        events = []
        checkpoints = set()
        for original in self.items.values():
            item = guest_item(original) if guest else original
            if item is None:
                continue
            value = item.content.get("value")
            source = value.get("event") if isinstance(value, dict) else None
            if item.content.get("name") == "a13n.harness_ui.checkpoint" and isinstance(source, dict):
                if isinstance(continuation := source.get("continuation_id"), str):
                    checkpoints.add(continuation)
            # Frame rows separately: the accumulated prefix must not share one
            # custom-event assembly budget or require one giant JSON document.
            events.extend(
                fragment_custom_event(
                    CustomEvent(
                        name="a13n.display.snapshot",
                        value={
                            "items": [item.model_dump(mode="json")],
                            "position": None,
                        },
                    ),
                    identity=f"{self.run_id}:{item.id}:{item.last_stream_id}",
                )
            )
        events.extend(
            fragment_custom_event(
                CustomEvent(
                    name="a13n.display.snapshot",
                    value={
                        "items": [],
                        "position": self.position.model_dump(mode="json") if self.position else None,
                    },
                ),
                identity=f"{self.run_id}:snapshot:{self.position or '0-0'}",
            )
        )
        return RootStreamReplay(
            summary=RootStreamSummary(
                thread_id=self.thread_id,
                run_id=self.run_id,
                base_continuation_id=self.base_continuation_id,
                event_count=len(events),
            ),
            events=tuple(events),
            checkpoints=frozenset(checkpoints),
        )


class RequestContextSample(_StreamModel):
    run_id: str
    response_ordinal: int
    tokens: int


def _compact_observations(event: LiveEvent) -> tuple[LiveEvent, ...] | None:
    payload = event.payload or {}
    if payload.get("name") != "a13n.display.snapshot":
        return None
    value = payload.get("value")
    items = value.get("items", []) if isinstance(value, dict) else []
    observations = []
    if not isinstance(items, list):
        return ()
    for item in items:
        if isinstance(item, dict) and item.get("kind") == "observation":
            content = item.get("content")
            if isinstance(content, dict):
                observations.append(event.model_copy(update={"payload": {"type": "CUSTOM", **content}}))
    return tuple(observations)


def model_usage(event: LiveEvent) -> tuple[ModelUsageRecord, ...]:
    """Read canonical model records for any agent/source in the subscribed family."""
    if event.event_type != "CUSTOM" or event.payload is None:
        return ()
    if (observations := _compact_observations(event)) is not None:
        return tuple(record for observation in observations for record in model_usage(observation))
    value = event.payload.get("value")
    source = value.get("event") if isinstance(value, dict) else None
    payload = source.get("payload") if isinstance(source, dict) else None
    if not isinstance(payload, dict) or payload.get("type") != "usage_report":
        return ()
    records = payload.get("records")
    if not isinstance(records, list):
        return ()
    samples = []
    for record in records:
        try:
            model = ModelUsageRecord.model_validate(record)
        except ValidationError:
            continue
        samples.append(model)
    return tuple(samples)


def root_model_usage(event: LiveEvent) -> tuple[ModelUsageRecord, ...]:
    """Read primary root responses, retaining their original attribution after accounting resume."""
    if (observations := _compact_observations(event)) is not None:
        return tuple(record for observation in observations for record in root_model_usage(observation))
    value = event.payload.get("value") if event.payload is not None else None
    source = value.get("event") if isinstance(value, dict) else None
    payload = source.get("payload") if isinstance(source, dict) else None
    resumed_scope = (
        isinstance(value, dict)
        and value.get("run_id") == event.run_id
        and isinstance(payload, dict)
        and isinstance(payload.get("usage_id"), str)
    )
    return tuple(
        model
        for model in model_usage(event)
        if event.run_kind == "root"
        and (model.run_id == event.run_id or resumed_scope)
        and model.parent_agent_instance_id is None
        and model.delegation_id is None
        and model.source == "agent"
    )


def root_context_samples(event: LiveEvent) -> tuple[RequestContextSample, ...]:
    """Project request-local root usage, not cumulative Run usage."""
    return tuple(
        RequestContextSample(
            run_id=event.run_id,
            response_ordinal=model.response_ordinal,
            tokens=model.request_usage.input_tokens + model.request_usage.output_tokens,
        )
        for model in root_model_usage(event)
        if model.usage_status != "unavailable"
    )


class _LiveSubscriber:
    def __init__(
        self,
        *,
        send: MemoryObjectSendStream[LiveEvent],
        receive: MemoryObjectReceiveStream[LiveEvent],
        root_thread_id: str | None,
    ) -> None:
        self.send = send
        self.receive = receive
        self.root_thread_id = root_thread_id
        self.root_stream: _RootStream | None = None
        self.in_place_recovery = True
        self.gap = False
        self.uncovered_gap = False


class LiveSubscription:
    """One App-owned best-effort detailed stream with an explicit cutover."""

    def __init__(
        self,
        subscriber: _LiveSubscriber,
        cursor: LiveCursor,
        root_stream: RootStreamReplay | None = None,
        *,
        guest: bool = False,
    ) -> None:
        self._subscriber = subscriber
        self._guest = guest
        self._cursor = cursor
        self.root_stream = root_stream
        self._interrupted_event: LiveEvent | None = None

    @property
    def cursor(self) -> LiveCursor:
        return self._cursor

    def take_root_stream(self) -> RootStreamReplay | None:
        """Transfer the one-time bootstrap; later captures use shared compact state."""
        replay, self.root_stream = self.root_stream, None
        return replay

    def use_reconnect_recovery(self) -> None:
        """Keep the bootstrap and event queue, but do not pin the producer's mutable Run state."""
        self._subscriber.in_place_recovery = False
        self._subscriber.root_stream = None

    def capture_root_stream(self, run_id: str) -> RootStreamReplay | None:
        """Refresh this scoped observer's baseline without dropping queued child events.

        The shared compact state stays reachable until unsubscribe, including
        the terminal cut after the hub releases a saved Run. Capturing is
        synchronous with publication on the owning event loop.
        """
        stream = self._subscriber.root_stream
        return stream.capture(self._guest) if stream is not None and stream.run_id == run_id else None

    def recover_root_stream(self, run_id: str | None) -> LiveRecovery | None:
        """Resume overflowed delivery at a compact cut, preserving queued events.

        Capture, drain, and rearm are synchronous on the publication event loop.
        The caller must reconcile the returned prefix before awaiting again.
        Missing child or non-display events remain explicitly incomplete.
        """
        subscriber = self._subscriber
        stream = subscriber.root_stream
        if not subscriber.gap or stream is None or (run_id is not None and stream.run_id != run_id):
            return None
        replay = stream.capture(self._guest)
        incomplete = subscriber.uncovered_gap
        subscriber.gap = False
        subscriber.uncovered_gap = False
        return LiveRecovery(replay, self.drain_pending(), incomplete)

    def __aiter__(self) -> AsyncIterator[LiveEvent]:
        return self

    async def __anext__(self) -> LiveEvent:
        try:
            return await self.receive()
        except (ClosedResourceError, EndOfStream):
            raise StopAsyncIteration from None

    async def receive(self) -> LiveEvent:
        if self._subscriber.gap:
            raise LivePresentationError(
                "The detailed live subscriber fell behind its bounded buffer.",
                code="live_cursor_expired",
            )
        event = await self._subscriber.receive.receive()
        if self._subscriber.gap:
            self._interrupted_event = event
            raise LivePresentationError(
                "The detailed live subscriber fell behind its bounded buffer.",
                code="live_cursor_expired",
            )
        return event.detached()

    def drain_pending(self) -> tuple[LiveEvent, ...]:
        """Drain already delivered events after the producer has completed."""
        if self._subscriber.gap:
            raise LivePresentationError("Detailed events were dropped.", code="live_cursor_expired")
        events: list[LiveEvent] = []
        if self._interrupted_event is not None:
            events.append(self._interrupted_event.detached())
            self._interrupted_event = None
        while True:
            try:
                events.append(self._subscriber.receive.receive_nowait().detached())
            except (WouldBlock, EndOfStream, ClosedResourceError):
                return tuple(events)


class HarnessUiLiveHub:
    """Keep a small detailed ring and fan out complete root lineages without waiting."""

    def __init__(
        self,
        *,
        epoch: str | None = None,
        ring_size: int = _DEFAULT_RING_SIZE,
        subscriber_buffer_size: int = _DEFAULT_SUBSCRIBER_BUFFER_SIZE,
        idle_root_bytes: int = _IDLE_ROOT_BYTES,
        active_root_ring_bytes: int = _ACTIVE_ROOT_RING_BYTES,
        terminal_stream_bytes: int = _TERMINAL_STREAM_BYTES,
    ) -> None:
        if min(ring_size, subscriber_buffer_size, idle_root_bytes, active_root_ring_bytes, terminal_stream_bytes) < 1:
            raise ValueError("live hub bounds must be positive")
        self._epoch = epoch or f"live-{uuid4().hex}"
        self._ring: deque[LiveEvent] = deque(maxlen=ring_size)
        self._ring_bytes = 0
        # Independent lineage retention: noisy roots cannot evict quiet roots.
        # The global ring remains for unscoped native observers. Both reference
        # the same detached events. Running/observed roots are pinned, with at
        # most sixteen additional idle roots retained for short reconnects.
        self._root_rings: OrderedDict[str, deque[LiveEvent]] = OrderedDict()
        self._root_floors: dict[str, int] = {}
        self._root_ring_bytes: dict[str, int] = {}
        self._evicted_root_floor = 0
        self._idle_root_bytes = idle_root_bytes
        self._active_root_ring_bytes = active_root_ring_bytes
        self._terminal_stream_bytes = terminal_stream_bytes
        self._ring_size = ring_size
        self._subscriber_buffer_size = subscriber_buffer_size
        self._subscribers: dict[str | None, set[_LiveSubscriber]] = {}
        self._sequence = 0
        self._closed = False
        self._lock = Lock()
        self._root_streams: dict[str, _RootStream] = {}
        self._terminal_streams: OrderedDict[str, int] = OrderedDict()

    @property
    def epoch(self) -> str:
        return self._epoch

    async def publish(
        self,
        *,
        run_kind: Literal["root", "child"],
        root_thread_id: str,
        parent_thread_id: str | None,
        thread_id: str,
        run_id: str,
        events: Sequence[AguiEvent],
        execution_id: str | None = None,
        child_origin: ChildLiveOrigin | None = None,
        display: DisplayPublication | None = None,
        base_continuation_id: str | None = None,
        supplements: Sequence[AguiEvent] = (),
    ) -> None:
        """Install a producer cut atomically with its bounded raw suffix.

        A discarded suffix asks consumers to reconnect to the compact baseline.
        Child observations keep per-frame scheduling for large framed payloads.
        """
        if display is not None:
            if run_kind != "root":
                raise ValueError("Compact baseline publication requires a root Run")
            frames: list[
                tuple[str, bool, StreamPosition | None, ItemPatch | None, tuple[dict[str, JsonValue] | None, bool]]
            ] = []
            for observation in display.observations:
                event_type, is_progress, bounded = _prepare_display_event(observation.event)
                frames.append(
                    (
                        event_type,
                        is_progress,
                        StreamPosition(attempt=display.position.attempt, sequence=observation.sequence),
                        observation.item,
                        bounded,
                    )
                )
            for observation in display.progress:
                event_type, is_progress, bounded = _prepare_display_event(observation.event)
                frames.append((event_type, is_progress, None, observation.item, bounded))
            batches = [frames]
        else:
            batches = [
                [
                    (
                        source.type.value,
                        isinstance(source, CustomEvent) and source.name == TOOL_PROGRESS_EVENT,
                        None,
                        None,
                        _bounded_payload(source),
                    )
                ]
                for source in (*events, *supplements)
            ]
        for batch in batches:
            prepared = batch
            async with self._lock:
                if self._closed:
                    return
                publishing: _RootStream | None = None
                prior: ChainMap[str, Item] | None = None
                if display is not None:
                    current = self._root_streams.get(thread_id)
                    if current is None or current.run_id != run_id:
                        current = _RootStream(thread_id, run_id, base_continuation_id)
                        self._root_streams[thread_id] = current
                        self._terminal_streams.pop(thread_id, None)
                    previous = current.position
                    expected = (
                        previous.sequence + 1
                        if previous is not None and previous.attempt == display.position.attempt
                        else 1
                    )
                    if display.reset:
                        current.clear()
                    if display.reset or (display.observations and display.observations[0].sequence != expected):
                        # Without the preceding cut, discard the raw suffix and resume from the snapshot.
                        reset = CustomEvent(name="a13n.display.reset", value={})
                        prepared = [(reset.type.value, False, None, None, _bounded_payload(reset))]
                    publishing = current
                    prior = ChainMap({}, current.items)
                    current.position = display.position
                    for subscriber in self._subscribers.get(thread_id, ()):
                        if not subscriber.in_place_recovery:
                            continue
                        if subscriber.gap and subscriber.root_stream is not current:
                            subscriber.uncovered_gap = True
                        subscriber.root_stream = current
                    for item in display.items:
                        apps = item.content.get("mcp_apps")
                        if isinstance(apps, list):
                            for value in apps:
                                reference = AppReference.model_validate(value, strict=False)
                                current.apps[reference.app_id] = reference
                for event_type, is_progress, position, reference, (payload, omitted) in prepared:
                    stale: list[_LiveSubscriber] = []
                    self._sequence += 1
                    event = LiveEvent(
                        epoch=self._epoch,
                        sequence=self._sequence,
                        run_kind=run_kind,
                        root_thread_id=root_thread_id,
                        parent_thread_id=parent_thread_id,
                        thread_id=thread_id,
                        run_id=run_id,
                        execution_id=execution_id,
                        event_type=event_type,
                        payload=payload,
                        payload_omitted=omitted,
                        display_position=position,
                        item=reference,
                        app_card=parse_app_card(payload.get("value"))
                        if payload is not None and payload.get("name") == APP_CARD_EVENT
                        else None,
                    )
                    event._child_origin = child_origin
                    if prior is not None and reference is not None:
                        assert publishing is not None
                        fast_handled = False
                        if not is_progress and len(reference.changes) == 1:
                            only_change = reference.changes[0]
                            if isinstance(only_change, ItemUpdate) and only_change.id not in prior.maps[0]:
                                base_item = publishing.items.get(only_change.id)
                                fast_handled, fast_guest = guest_append_patch(base_item, reference)
                                if fast_handled:
                                    publishing.append_fast(only_change)
                                    event._guest_item = fast_guest
                        if not fast_handled:
                            for change in reference.changes:
                                if isinstance(change, ItemUpdate):
                                    publishing.materialize_item(change.id)
                            changed, event._guest_item = guest_changes(prior, reference)
                            if not is_progress:
                                prior.update((item.id, item) for item in changed)
                            if event._guest_item == reference:
                                event._guest_item = reference
                    if not is_progress:
                        event._retained_bytes = retained_size(event)
                        if event._guest_item is not None and event._guest_item is not reference:
                            event._retained_bytes += retained_size(event._guest_item)
                        if len(self._ring) == self._ring_size:
                            self._ring_bytes -= self._ring[0]._retained_bytes
                        self._ring.append(event)
                        self._ring_bytes += event._retained_bytes
                        while self._ring_bytes > self._active_root_ring_bytes and len(self._ring) > 1:
                            self._ring_bytes -= self._ring.popleft()._retained_bytes
                        ring = self._root_rings.get(root_thread_id)
                        if ring is None:
                            ring = deque(maxlen=self._ring_size)
                            self._root_rings[root_thread_id] = ring
                            self._root_floors[root_thread_id] = self._evicted_root_floor
                            self._root_ring_bytes[root_thread_id] = 0
                        if len(ring) == self._ring_size:
                            self._root_floors[root_thread_id] = ring[0].sequence
                            self._root_ring_bytes[root_thread_id] -= ring[0]._retained_bytes
                        ring.append(event)
                        self._root_ring_bytes[root_thread_id] += event._retained_bytes
                        while self._root_ring_bytes[root_thread_id] > self._active_root_ring_bytes and len(ring) > 1:
                            dropped = ring.popleft()
                            self._root_floors[root_thread_id] = dropped.sequence
                            self._root_ring_bytes[root_thread_id] -= dropped._retained_bytes
                        self._root_rings.move_to_end(root_thread_id)
                    for subscriber in chain(self._subscribers.get(None, ()), self._subscribers.get(root_thread_id, ())):
                        if is_progress:
                            stats = subscriber.send.statistics()
                            if subscriber.gap or stats.current_buffer_used >= stats.max_buffer_size // 2:
                                continue
                        if not subscriber.gap:
                            try:
                                # Queues share the hub-owned event; receive/drain detach it.
                                subscriber.send.send_nowait(event)
                                continue
                            except WouldBlock:
                                if is_progress:
                                    continue
                                subscriber.gap = True
                            except (BrokenResourceError, ClosedResourceError):
                                stale.append(subscriber)
                                continue
                        # Only compact root publications are covered by a root snapshot.
                        subscriber.uncovered_gap |= display is None
                    for subscriber in stale:
                        self._discard_subscriber(subscriber)
                if display is not None:
                    assert publishing is not None
                    for item in display.items:
                        publishing.set_item(item)
                    if thread_id in self._terminal_streams:
                        self._retain_terminal(thread_id, publishing)
                self._trim_root_rings()
            await checkpoint()

    async def retains_mcp_app(self, reference: AppReference) -> bool:
        async with self._lock:
            current = self._root_streams.get(reference.thread_id)
            return current is not None and current.apps.get(reference.app_id) == reference

    async def finish_root(self, *, thread_id: str, run_id: str, saved_continuation_id: str | None) -> None:
        """Release saved Runs; bound inspection of terminal unsaved output."""
        async with self._lock:
            current = self._root_streams.get(thread_id)
            if current is None or current.run_id != run_id:
                return
            if saved_continuation_id is not None:
                self._root_streams.pop(thread_id, None)
                self._terminal_streams.pop(thread_id, None)
                self._trim_root_rings()
                return
            self._retain_terminal(thread_id, current)
            self._trim_root_rings()

    def _retain_terminal(self, thread_id: str, stream: _RootStream) -> None:
        stream.materialize_all()
        self._terminal_streams[thread_id] = retained_size((stream.items, stream.apps, stream.position))
        self._terminal_streams.move_to_end(thread_id)
        size = sum(self._terminal_streams.values())
        while len(self._terminal_streams) > 256 or size > self._terminal_stream_bytes:
            expired, released = self._terminal_streams.popitem(last=False)
            size -= released
            self._root_streams.pop(expired, None)
            if expired not in self._subscribers:
                self._evict_root_ring(expired)

    def _evict_root_ring(self, root: str) -> None:
        ring = self._root_rings.pop(root, None)
        if ring is not None:
            floor = ring[-1].sequence if ring else self._root_floors[root]
            self._evicted_root_floor = max(self._evicted_root_floor, floor)
            self._root_floors.pop(root)
            self._root_ring_bytes.pop(root)

    def _trim_root_rings(self) -> None:
        pinned = self._root_streams.keys() - self._terminal_streams.keys()
        pinned.update(root for root in self._subscribers if root is not None)
        idle = [root for root in self._root_rings if root not in pinned]
        size = sum(self._root_ring_bytes[root] for root in idle)
        for removed, root in enumerate(idle):
            if len(idle) - removed <= 16 and size <= self._idle_root_bytes:
                break
            size -= self._root_ring_bytes[root]
            self._evict_root_ring(root)

    async def snapshot(
        self,
        *,
        root_thread_id: str | None = None,
        through_sequence: int | None = None,
        max_bytes: int | None = None,
    ) -> tuple[LiveEvent, ...]:
        """Detach only the requested suffix, filtering before copying payloads."""
        async with self._lock:
            ring = tuple(self._ring if root_thread_id is None else self._root_rings.get(root_thread_id, ()))
        return await to_thread.run_sync(_snapshot_events, ring, through_sequence, max_bytes) if ring else ()

    @asynccontextmanager
    async def subscribe(
        self,
        *,
        root_thread_id: str | None = None,
        after: LiveCursor | None = None,
        guest: bool = False,
    ) -> AsyncGenerator[LiveSubscription]:
        """Install a subscriber atomically at the current or supplied sequence cutover."""

        async with self._lock:
            if self._closed:
                raise LivePresentationError("The detailed live hub is closed.", code="live_unavailable")
            start_sequence = self._validate_cursor(after, root_thread_id)
            ring = self._ring if root_thread_id is None else self._root_rings.get(root_thread_id, ())
            replay = [event for event in ring if event.sequence > start_sequence]
            capacity = max(len(replay), self._subscriber_buffer_size)
            send, receive = create_memory_object_stream[LiveEvent](capacity)
            subscriber = _LiveSubscriber(
                send=send,
                receive=receive,
                root_thread_id=root_thread_id,
            )
            for event in replay:
                send.send_nowait(event)
                del event
            replay.clear()
            self._subscribers.setdefault(root_thread_id, set()).add(subscriber)
            if root_thread_id is not None and root_thread_id not in self._root_rings:
                self._root_rings[root_thread_id] = deque(maxlen=self._ring_size)
                self._root_floors[root_thread_id] = start_sequence
                self._root_ring_bytes[root_thread_id] = 0
            root_stream = self._root_streams.get(root_thread_id or "")
            subscriber.root_stream = root_stream
            subscription = LiveSubscription(
                subscriber,
                LiveCursor(epoch=self._epoch, sequence=start_sequence),
                None,
                guest=guest,
            )
            # Items and parser continuations are replaced on publication. Freeze
            # their membership at the same cut as the queue, then encode off-loop.
            baseline = (
                replace(
                    root_stream,
                    items=root_stream.snapshot_items(),
                    apps={},
                    _pending_appends={},
                    _pending_stream_id={},
                )
                if root_stream and after is None
                else None
            )
            del root_stream
        try:
            if baseline is not None:
                subscription.root_stream = await to_thread.run_sync(baseline.capture, guest)
                del baseline
            yield subscription
        finally:
            # Delivery consumers can be cancelled while the producer continues.
            # Unsubscribe is bounded local cleanup and must survive that scope.
            with CancelScope(shield=True):
                async with self._lock:
                    self._discard_subscriber(subscriber)

    def _validate_cursor(self, after: LiveCursor | None, root_thread_id: str | None) -> int:
        if after is None:
            return self._sequence
        if after.epoch != self._epoch:
            raise LivePresentationError("The detailed live epoch changed.", code="live_epoch_changed")
        if after.sequence > self._sequence:
            raise LivePresentationError("The detailed live cursor is invalid.", code="live_cursor_invalid")
        floor = (
            self._root_floors.get(root_thread_id, self._evicted_root_floor)
            if root_thread_id is not None
            else self._ring[0].sequence - 1
            if self._ring
            else self._sequence
        )
        if after.sequence < floor:
            raise LivePresentationError("The detailed live cursor is no longer retained.", code="live_cursor_expired")
        return after.sequence

    def _discard_subscriber(self, subscriber: _LiveSubscriber) -> None:
        subscriber.root_stream = None
        scoped = self._subscribers.get(subscriber.root_thread_id)
        if scoped is not None:
            scoped.discard(subscriber)
            if not scoped:
                self._subscribers.pop(subscriber.root_thread_id)
        subscriber.send.close()
        subscriber.receive.close()
        self._trim_root_rings()

    async def close(self) -> None:
        async with self._lock:
            if self._closed:
                return
            self._closed = True
            subscribers = tuple(chain.from_iterable(self._subscribers.values()))
            self._subscribers.clear()
            self._ring.clear()
            self._root_streams.clear()
            self._root_rings.clear()
            self._root_floors.clear()
            self._root_ring_bytes.clear()
            self._terminal_streams.clear()
            for subscriber in subscribers:
                subscriber.root_stream = None
                subscriber.send.close()
                subscriber.receive.close()


SummaryKind = Literal[
    "configuration",
    "catalog",
    "project",
    "thread",
    "root_operation",
    "child_execution",
    "tool_execution",
    "thread_work",
    "thread_links",
    "acp_commands",
    "acp_options",
    "acp_catalog_reset",
    "acp_background_ready",
    "connector_offers",
    "draft",
    "inbox",
    "schedule",
]


class SummaryCursor(_StreamModel):
    epoch: str = Field(min_length=1, max_length=80)
    sequence: int = Field(ge=0)


class RootOperationNotice(_StreamModel):
    schedule_origin: ScheduleOrigin | None = None
    project_id: str | None = None
    origin_browser_id: BrowserId | None = None
    receipt_id: str = Field(min_length=1, max_length=128)
    message_id: str | None = Field(default=None, min_length=1, max_length=256)
    status: Literal["completed", "failed", "suspended", "goal_verified", "goal_incomplete"]
    brief: str = Field(min_length=1, max_length=320)


class InboxNotice(_StreamModel):
    project_id: str | None = None
    origin_browser_id: BrowserId | None = None
    item_id: str = Field(min_length=1, max_length=80)
    kind: Literal["result", "needs_human", "milestone"]
    title: str = Field(min_length=1, max_length=120)
    brief: str = Field(min_length=1, max_length=320)


class SummaryInvalidation(_StreamModel):
    epoch: str = Field(min_length=1, max_length=80)
    sequence: int = Field(ge=1)
    kind: SummaryKind
    schedule_id: str | None = None
    occurrence_id: str | None = None
    root_thread_id: str | None = Field(default=None, min_length=1, max_length=80)
    thread_id: str | None = Field(default=None, min_length=1, max_length=80)
    draft_id: str | None = Field(default=None, min_length=1, max_length=100)
    execution_id: str | None = Field(default=None, min_length=1, max_length=80)
    notice: RootOperationNotice | None = None
    inbox: InboxNotice | None = None
    work_sections: tuple[Literal["tasks", "notes", "children"], ...] = ()
    work_revision: int | None = None
    run_id: str | None = None


class _SummarySubscriber:
    def __init__(
        self,
        send: MemoryObjectSendStream[SummaryInvalidation],
        receive: MemoryObjectReceiveStream[SummaryInvalidation],
    ) -> None:
        self.send = send
        self.receive = receive
        self.gap = False


class SummarySubscription:
    def __init__(self, subscriber: _SummarySubscriber, cursor: SummaryCursor) -> None:
        self._subscriber = subscriber
        self._cursor = cursor

    @property
    def cursor(self) -> SummaryCursor:
        return self._cursor

    def __aiter__(self) -> AsyncIterator[SummaryInvalidation]:
        return self

    async def __anext__(self) -> SummaryInvalidation:
        try:
            return await self.receive()
        except (ClosedResourceError, EndOfStream):
            raise StopAsyncIteration from None

    async def receive(self) -> SummaryInvalidation:
        if self._subscriber.gap:
            raise LivePresentationError(
                "The summary subscriber fell behind its bounded buffer.",
                code="summary_cursor_expired",
            )
        event = await self._subscriber.receive.receive()
        if self._subscriber.gap:
            raise LivePresentationError(
                "The summary subscriber fell behind its bounded buffer.",
                code="summary_cursor_expired",
            )
        return event.model_copy(deep=True)


class HarnessUiSummaryHub:
    """Fan out lightweight App-wide refetch hints independently from detailed live payloads."""

    def __init__(
        self,
        *,
        epoch: str,
        ring_size: int = _DEFAULT_RING_SIZE,
        subscriber_buffer_size: int = _DEFAULT_SUBSCRIBER_BUFFER_SIZE,
    ) -> None:
        if ring_size < 1 or subscriber_buffer_size < 1:
            raise ValueError("summary hub bounds must be positive")
        self._epoch = epoch
        self._ring: deque[SummaryInvalidation] = deque(maxlen=ring_size)
        self._subscriber_buffer_size = subscriber_buffer_size
        self._subscribers: set[_SummarySubscriber] = set()
        self._sequence = 0
        self._closed = False
        self._lock = Lock()

    @property
    def cursor(self) -> SummaryCursor:
        """Current invalidation boundary; not an atomic cross-owner snapshot."""
        return SummaryCursor(epoch=self._epoch, sequence=self._sequence)

    async def publish(
        self,
        *,
        kind: SummaryKind,
        schedule_id: str | None = None,
        occurrence_id: str | None = None,
        root_thread_id: str | None = None,
        thread_id: str | None = None,
        draft_id: str | None = None,
        execution_id: str | None = None,
        notice: RootOperationNotice | None = None,
        inbox: InboxNotice | None = None,
        work_sections: tuple[Literal["tasks", "notes", "children"], ...] = (),
        work_revision: int | None = None,
        run_id: str | None = None,
    ) -> None:
        self.publish_nowait(
            kind=kind,
            schedule_id=schedule_id,
            occurrence_id=occurrence_id,
            root_thread_id=root_thread_id,
            thread_id=thread_id,
            draft_id=draft_id,
            execution_id=execution_id,
            notice=notice,
            inbox=inbox,
            work_sections=work_sections,
            work_revision=work_revision,
            run_id=run_id,
        )

    def publish_nowait(
        self,
        *,
        kind: SummaryKind,
        schedule_id: str | None = None,
        occurrence_id: str | None = None,
        root_thread_id: str | None = None,
        thread_id: str | None = None,
        draft_id: str | None = None,
        execution_id: str | None = None,
        notice: RootOperationNotice | None = None,
        inbox: InboxNotice | None = None,
        work_sections: tuple[Literal["tasks", "notes", "children"], ...] = (),
        work_revision: int | None = None,
        run_id: str | None = None,
    ) -> None:
        if self._closed:
            return
        self._sequence += 1
        event = SummaryInvalidation(
            epoch=self._epoch,
            sequence=self._sequence,
            kind=kind,
            schedule_id=schedule_id,
            occurrence_id=occurrence_id,
            root_thread_id=root_thread_id,
            thread_id=thread_id,
            draft_id=draft_id,
            execution_id=execution_id,
            notice=notice,
            inbox=inbox,
            work_sections=work_sections,
            work_revision=work_revision,
            run_id=run_id,
        )
        self._ring.append(event)
        stale: list[_SummarySubscriber] = []
        for subscriber in self._subscribers:
            if subscriber.gap:
                continue
            try:
                subscriber.send.send_nowait(event)
            except WouldBlock:
                subscriber.gap = True
            except (BrokenResourceError, ClosedResourceError):
                stale.append(subscriber)
        for subscriber in stale:
            self._discard_subscriber(subscriber)

    @asynccontextmanager
    async def subscribe(self, *, after: SummaryCursor | None = None) -> AsyncGenerator[SummarySubscription]:
        async with self._lock:
            if self._closed:
                raise LivePresentationError("The summary hub is closed.", code="summary_unavailable")
            start_sequence = self._validate_cursor(after)
            replay = [event for event in self._ring if event.sequence > start_sequence]
            capacity = max(len(replay), self._subscriber_buffer_size)
            send, receive = create_memory_object_stream[SummaryInvalidation](capacity)
            subscriber = _SummarySubscriber(send, receive)
            for event in replay:
                send.send_nowait(event)
            self._subscribers.add(subscriber)
            subscription = SummarySubscription(
                subscriber,
                SummaryCursor(epoch=self._epoch, sequence=start_sequence),
            )
        try:
            yield subscription
        finally:
            # Delivery consumers can be cancelled while the producer continues.
            # Unsubscribe is bounded local cleanup and must survive that scope.
            with CancelScope(shield=True):
                async with self._lock:
                    self._discard_subscriber(subscriber)

    def _validate_cursor(self, after: SummaryCursor | None) -> int:
        if after is None:
            return self._sequence
        if after.epoch != self._epoch:
            raise LivePresentationError("The summary epoch changed.", code="summary_epoch_changed")
        if after.sequence > self._sequence:
            raise LivePresentationError("The summary cursor is invalid.", code="summary_cursor_invalid")
        if self._ring and after.sequence < self._ring[0].sequence - 1:
            raise LivePresentationError("The summary cursor is no longer retained.", code="summary_cursor_expired")
        return after.sequence

    def _discard_subscriber(self, subscriber: _SummarySubscriber) -> None:
        self._subscribers.discard(subscriber)
        subscriber.send.close()
        subscriber.receive.close()

    async def close(self) -> None:
        async with self._lock:
            if self._closed:
                return
            self._closed = True
            subscribers = tuple(self._subscribers)
            self._subscribers.clear()
            self._ring.clear()
            for subscriber in subscribers:
                subscriber.send.close()
                subscriber.receive.close()


def _prepare_display_event(
    event: dict[str, object],
) -> tuple[str, bool, tuple[dict[str, JsonValue] | None, bool]]:
    event_type = event.get("type")
    if (
        isinstance(event_type, str)
        and event_type in _SIMPLE_DELTA_TYPES
        and event.keys() <= _SIMPLE_DELTA_KEYS[event_type]
        and isinstance(delta := event.get("delta"), str)
    ):
        id_key = "toolCallId" if event_type == "TOOL_CALL_ARGS" else "messageId"
        identity = event.get(id_key)
        if isinstance(identity, str) and _small_delta_payload(delta, identity):
            ts = event.get("timestamp")
            if ts is None or isinstance(ts, int):
                # The fast path checked every permitted key and value.
                return event_type, False, (cast(dict[str, JsonValue], dict(event)), False)
    source = _AGUI_ADAPTER.validate_python(event)
    return (
        source.type.value,
        isinstance(source, CustomEvent) and source.name == TOOL_PROGRESS_EVENT,
        _bounded_payload(source),
    )


def _small_delta_payload(delta: str, identity: str) -> bool:
    # A JSON code point takes at most six bytes (a control character escape).
    return 6 * (len(delta) + len(identity)) + 256 <= _MAX_EVENT_BYTES


def _bounded_payload(event: AguiEvent) -> tuple[dict[str, JsonValue] | None, bool]:
    if (
        isinstance(event, (TextMessageContentEvent, ReasoningMessageContentEvent, ToolCallArgsEvent))
        and event.raw_event is None
        and getattr(event, "metadata", None) is None
        and not event.model_extra
        and _small_delta_payload(
            event.delta, event.tool_call_id if isinstance(event, ToolCallArgsEvent) else event.message_id
        )
    ):
        return event.model_dump(mode="json", by_alias=True), False
    try:
        payload = _LIVE_PAYLOAD_ADAPTER.validate_python(event.model_dump(mode="json", by_alias=True))
        encoded = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
    except (TypeError, ValueError, ValidationError):
        return None, True
    if len(encoded) > _MAX_EVENT_BYTES:
        return None, True
    return payload, False


__all__ = [
    "HarnessUiLiveHub",
    "HarnessUiSummaryHub",
    "LiveCursor",
    "LiveEvent",
    "LiveSubscription",
    "SummaryCursor",
    "SummaryInvalidation",
    "SummarySubscription",
]
