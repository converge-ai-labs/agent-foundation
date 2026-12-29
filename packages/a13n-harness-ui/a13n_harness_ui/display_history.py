"""UI-owned compact display snapshots, independent of replaceable model context."""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from typing import Any, Literal, cast

from a13n_harness import HarnessEvent, HarnessStreamEvent
from a13n_harness.state import AgentContextStateSnapshot, CapabilityState, HarnessState, decode_messages
from a13n_stream_protocol.display import DisplayContinuation, DisplayFold, Item, ItemUpdate, Observed, StreamPosition
from a13n_stream_protocol.observer import TOOL_PROGRESS_EVENT
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter
from pydantic_ai.messages import CapabilityEvent, ModelMessage, ModelResponse, TextPart

from a13n_harness_ui.background_input import BACKGROUND_NOTICE_SOURCES
from a13n_harness_ui.schedules.models import ScheduleOrigin

_STATE_KEY = "a13n.harness-ui.display-history"
_COMPLETED_KEY = "a13n.harness-ui.completed"
_OBSERVATION_JSON = TypeAdapter(dict[str, Any])
_SIMPLE_DELTA_TYPES = frozenset({"TEXT_MESSAGE_CONTENT", "REASONING_MESSAGE_CONTENT", "TOOL_CALL_ARGS"})
_LIVE_TELEMETRY = frozenset(
    {
        "a13n.shell.status",
        "a13n.harness.usage",
        "a13n.harness.invocation",
        "a13n.harness.lifecycle",
        "a13n.harness.tool",
        "a13n.harness_ui.checkpoint",
    }
)


@dataclass(kw_only=True)
class AcpThoughtSummary(CapabilityEvent, namespace="a13n.harness-ui", name="acp_thought", dispatch="immediate"):
    """A finalized summary from the inbound ACP capability's audited provider adapters."""

    message_id: str
    text: str


def live_telemetry(item: Item) -> bool:
    """Observations used by the live transport, with no saved conversation body."""
    if item.kind != "observation" or "entry" in item.content or "turn" in item.content:
        return False
    name = item.content.get("name")
    if name == "a13n.harness.diagnostic":
        value = item.content.get("value")
        event = value.get("event") if isinstance(value, dict) else None
        payload = event.get("payload") if isinstance(event, dict) else None
        return isinstance(payload, dict) and str(payload.get("type")).startswith("codeact_")
    if name == "a13n.harness.context":
        value = item.content.get("value")
        if value is None or "value" in item.content_refs or (isinstance(value, dict) and value.get("omitted") is True):
            return False
        event = value.get("event") if isinstance(value, dict) else None
        payload = event.get("payload") if isinstance(event, dict) else None
        return not (
            isinstance(payload, dict)
            and payload.get("type") == "environment_changed"
            and payload.get("kind") == "availability_changed"
        )
    return isinstance(name, str) and (name in _LIVE_TELEMETRY or name.startswith("a13n.pydantic_ai."))


def _observation_size(observation: Observed) -> int:
    event = observation.event
    if (
        event.get("type") in _SIMPLE_DELTA_TYPES
        and isinstance(delta := event.get("delta"), str)
        and len(delta) < 12000
        and event.get("rawEvent") is None
        and event.get("metadata") is None
        and observation.item is not None
        and len(observation.item.changes) == 1
        and isinstance(change := observation.item.changes[0], ItemUpdate)
        and not change.set
        and not change.unset
    ):
        return 256 + 2 * len(delta.encode("utf-8"))
    return len(observation.model_dump_json().encode("utf-8"))


class DisplayHistory(BaseModel):
    """A detached compact prefix selected with one native execution checkpoint."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    run_id: str | None = None
    items: tuple[Item, ...] = ()
    continuation: DisplayContinuation | None = None
    position: StreamPosition = Field(default_factory=lambda: StreamPosition(attempt=0, sequence=0))
    completed: tuple[str, ...] = ()
    pending_response: str | None = None


def _message_digest(encoded: bytes) -> str:
    return sha256(json.dumps(json.loads(encoded), sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def import_display_history(messages: Sequence[ModelMessage], *, position_offset: int = 0) -> DisplayHistory:
    """One ingress for native initial state and version-1 display envelopes.

    Imported rows retain their original message/part coordinates. They contain
    presentation data, not serialized native messages or executable model state.
    """
    # Storage imports DisplayHistory while initializing the types used by projection.
    from a13n_harness_ui.transcript_entries import additional_input_count, message_entry, transcript_turns

    completed = tuple(
        position
        for position, message in enumerate(messages)
        if isinstance(message, ModelResponse) and (message.metadata or {}).get(_COMPLETED_KEY) is True
    )
    turns = {
        turn.input_position: turn
        for turn in transcript_turns(tuple(messages), completed, position_offset=position_offset)
    }
    items: list[Item] = []
    for position, message in enumerate(messages):
        entry = message_entry(position, message).model_dump(mode="json")
        # The transcript DTO bounds previews. Inspection resolves the original full
        # text, stored once in this compact row, never a truncated preview.
        if isinstance(message, ModelResponse):
            for index, part in enumerate(message.parts):
                if isinstance(part, TextPart):
                    entry["parts"][index]["text"] = part.content
                    entry["parts"][index]["text_truncated"] = False
        content = {"entry": entry, "steering_count": additional_input_count((message,))}
        if isinstance(message, ModelResponse):
            content["response_state"] = message.state
        if position in turns:
            content["turn"] = turns[position].model_dump(mode="json")
        items.append(
            Item(
                id=f"import:{position_offset + position}",
                ordinal=position + 1,
                kind="observation",
                state="completed",
                first_stream_id="0-0",
                last_stream_id="0-0",
                started_at=message.timestamp or datetime(1970, 1, 1, tzinfo=UTC),
                content=content,
            )
        )
    return DisplayHistory(
        items=tuple(items),
        completed=tuple(f"import:{position_offset + position}" for position in completed),
        pending_response=items[-1].id
        if messages and isinstance(messages[-1], ModelResponse) and messages[-1].state == "suspended"
        else None,
    )


def saved_display_history(state: HarnessState) -> DisplayHistory | None:
    return _read_display_history(state, state.agent_context_state.get(_STATE_KEY))


def _read_display_history(state: HarnessState, entry: CapabilityState | None) -> DisplayHistory | None:
    if entry is None:
        return None
    if entry.version == "2":
        return DisplayHistory.model_validate(entry.data)
    if entry.version != "1":
        raise ValueError("Unsupported display history version")
    data = entry.data
    if not isinstance(data, dict):
        raise ValueError("Invalid legacy display history")
    if data.get("model_history_digest") != _message_digest(cast(bytes, state.message_history_json)):
        return None
    messages = decode_messages(json.dumps(data.get("messages", [])).encode())
    positions = data.get("model_positions", [])
    pending = data.get("pending_response_position")
    if (
        not isinstance(positions, list)
        or len(positions) != len(state.message_history)
        or any(
            position is not None and (not isinstance(position, int) or not 0 <= position < len(messages))
            for position in [*positions, pending]
        )
    ):
        raise ValueError("Invalid legacy display history positions")
    return import_display_history(messages)


def with_display_history(state: HarnessState, display: DisplayHistory) -> HarnessState:
    entries = state.agent_context_state.entries
    entries[_STATE_KEY] = CapabilityState(version="2", data=display.model_dump(mode="json"))
    return state.model_copy(update={"agent_context_state": AgentContextStateSnapshot(entries=entries)})


def detach_display_history(state: HarnessState) -> tuple[HarnessState, DisplayHistory | None]:
    entries = state.agent_context_state.entries
    entry = entries.pop(_STATE_KEY, None)
    display = _read_display_history(state, entry)
    if entry is None:
        return state, display
    runtime = state.model_copy(update={"agent_context_state": AgentContextStateSnapshot(entries=entries)})
    return runtime, display


@dataclass(frozen=True)
class DisplayPublication:
    """One producer cut: raw suffix, changed immutable rows and their cut position."""

    observations: tuple[Observed, ...]
    items: tuple[Item, ...]
    position: StreamPosition
    response_group: str | None = None
    reset: bool = False
    progress: tuple[Observed, ...] = ()


class DisplayHistoryCollector:
    """Fold producer observations synchronously; publication never owns capture."""

    def __init__(
        self,
        model_history: Sequence[ModelMessage],
        saved: DisplayHistory | None = None,
        *,
        schedule_origin: ScheduleOrigin | None = None,
    ) -> None:
        self._schedule_origin = schedule_origin
        self.saved = saved if saved is not None else import_display_history(model_history)
        self._pending_response = self.saved.pending_response
        self._resume_group_assigned = False
        if self._pending_response is not None and not (
            model_history and isinstance(model_history[-1], ModelResponse) and model_history[-1].state == "suspended"
        ):
            # A provider-boundary checkpoint has removed the suspended native
            # tail. Retry replaces that slot rather than stranding old partial text.
            items = []
            for item in self.saved.items:
                if item.id == self._pending_response or item.content.get("responseGroup") == self._pending_response:
                    content = dict(item.content)
                    if "text" in content:
                        content["text"] = ""
                    entry = content.get("entry")
                    if isinstance(entry, dict):
                        content["entry"] = {**entry, "parts": []}
                    item = item.model_copy(update={"content": content})
                items.append(item)
            self.saved = self.saved.model_copy(update={"items": tuple(items)})
        self._captured = {item.id: item.model_copy(deep=True) for item in self.saved.items}
        self._saved_ids = frozenset(self._captured)
        self.fold: DisplayFold | None = None
        self._observations: list[Observed] = []
        self._progress: dict[str, Observed] = {}
        self._observation_bytes = 0
        self._reset = False
        self._live_keys: set[str] = set()

    def observe(self, source: HarnessStreamEvent[Any]) -> None:
        if self.fold is None:
            self.fold = DisplayFold(
                source.run_id,
                self.saved.items,
                attempt=self.saved.position.attempt + 1,
                full_content=True,
                first=(self.saved.items[0].ordinal if self.saved.items else 1),
            )
            self.fold.changed.clear()
            self.fold._full_changed.clear()
        from a13n_harness_ui.acp_execution import AcpDisplayEvent

        if isinstance(source, HarnessEvent) and isinstance(source.event, AcpDisplayEvent):
            self._enqueue(self.fold.fold(source.event.events, sequence_progress=False))
        else:
            self._enqueue(self.fold.fold(self.fold.events(source), source, sequence_progress=False))
        if (
            self._pending_response is not None
            and not self._resume_group_assigned
            and "root" in self.fold.response_groups
        ):
            self.fold.response_groups["root"] = self._pending_response
            self._resume_group_assigned = True

    def supplement(self, events: Sequence[Any]) -> None:
        if self.fold is not None:
            self._enqueue(
                self.fold.fold(
                    [event.model_dump(mode="json", by_alias=True) for event in events], sequence_progress=False
                )
            )

    def _enqueue(self, observations: Sequence[Observed]) -> None:
        for observation in observations:
            if self._reset:
                return
            if observation.event.get("name") == TOOL_PROGRESS_EVENT:
                if observation.item is not None and isinstance(change := observation.item.changes[0], ItemUpdate):
                    key = change.id
                    self._progress.pop(key, None)
                    if len(self._progress) >= 32:
                        del self._progress[next(iter(self._progress))]
                    self._progress[key] = observation
                continue
            size = _observation_size(observation)
            # Smaller than the default live subscriber buffer. Loss replaces the
            # entire suffix with an explicit reset, never a partial raw journal.
            if len(self._observations) >= 32 or self._observation_bytes + size > 256 * 1024:
                self.publication_failed()
                return
            self._observations.append(observation)
            self._observation_bytes += size

    def drain(self, *, materialize_appends: bool = True) -> DisplayPublication | None:
        fold = self.fold
        if fold is None or (not self._observations and not self._progress and not self._reset):
            return None
        items = fold.take_materialized_changes(
            reset=self._reset, live_keys=self._live_keys, materialize_appends=materialize_appends
        )
        publication = DisplayPublication(
            observations=tuple(self._observations),
            items=items,
            position=fold.position,
            response_group=fold.response_groups.get("root"),
            reset=self._reset,
            progress=tuple(
                self._progress[item.id] for item in items if item.id in self._progress and "progress" in item.content
            ),
        )
        self._progress.clear()
        self._observations.clear()
        self._observation_bytes = 0
        self._reset = False
        return publication

    def publication_failed(self) -> None:
        self._progress.clear()
        self._observations.clear()
        self._observation_bytes = 0
        self._reset = True

    def input_commitment(
        self, frozen: DisplayHistory, source_id: str, expected_indices: tuple[int, ...]
    ) -> Literal["complete", "partial", "absent"]:
        """Match one new root group, independent of its producer's group ID convention."""
        groups: dict[str, set[int]] = {}
        found = False
        for item in frozen.items:
            if item.id in self._saved_ids or not ordinary_input(item):
                continue
            metadata = item.content.get("metadata")
            if not isinstance(metadata, dict) or metadata.get("source_id") != source_id:
                continue
            found = True
            namespace = metadata.get("harness_ui")
            composer = namespace.get("composer") if isinstance(namespace, dict) else None
            index = composer.get("index") if isinstance(composer, dict) else None
            group = item.content.get("input_group")
            if type(index) is int and isinstance(group, str):
                groups.setdefault(group, set()).add(index)
        expected = set(expected_indices)
        if expected and any(indices == expected for indices in groups.values()):
            return "complete"
        return "partial" if found else "absent"

    def without_uncommitted_input(self, frozen: DisplayHistory, source_id: str) -> DisplayHistory:
        """Omit live input that the selected model state did not retain."""
        items = tuple(
            item
            for item in frozen.items
            if item.id in self._saved_ids
            or not ordinary_input(item)
            or not isinstance(metadata := item.content.get("metadata"), dict)
            or metadata.get("source_id") != source_id
        )
        if len(items) == len(frozen.items):
            return frozen
        first = frozen.items[0].ordinal
        return frozen.model_copy(
            update={"items": tuple(item.model_copy(update={"ordinal": first + i}) for i, item in enumerate(items))}
        )

    def capture(
        self,
        history: Sequence[ModelMessage] = (),
        *,
        completed: bool = False,
        schedule_quiet: bool = False,
    ) -> DisplayHistory:
        if self.fold is None:
            return self.saved.model_copy(deep=True)
        frozen = self.fold.capture_delta()
        for item in frozen.items:
            if item.id not in self._saved_ids and item.state == "completed" and live_telemetry(item):
                self._captured.pop(item.id, None)
            else:
                self._captured[item.id] = item
        if self._schedule_origin is not None:
            origin = self._schedule_origin.model_dump(mode="json")
            input_item = next(
                (item for item in self._captured.values() if item.content.get("schedule_origin") == origin),
                None,
            )
            if input_item is None:
                base = self.saved.items[-1].ordinal if self.saved.items else 0
                input_item = next(
                    (item for item in self._captured.values() if item.ordinal > base and ordinary_input(item)), None
                )
            if input_item is not None:
                content = {**input_item.content, "schedule_origin": origin}
                if schedule_quiet:
                    content["schedule_quiet"] = True
                self._captured[input_item.id] = input_item.model_copy(update={"content": content})
        # Persistence assigns dense coordinates without changing live patches or IDs.
        first = self.saved.items[0].ordinal if self.saved.items else 1
        items = tuple(
            item if item.ordinal == ordinal else item.model_copy(update={"ordinal": ordinal})
            for ordinal, item in enumerate(self._captured.values(), first)
        )
        marks = set(self.saved.completed)
        last_input = next((item.ordinal for item in reversed(items) if ordinary_input(item)), 0)
        # Resuming a turn makes its former answer provisional again.
        marks.difference_update(item.id for item in items if item.ordinal >= last_input)
        group = self.fold.response_groups.get("root")
        if completed and group is not None:
            marks.update(
                item.id for item in items if assistant_text(item) and item.content.get("responseGroup") == group
            )
        return DisplayHistory(
            run_id=self.fold.run_id,
            items=items,
            position=self.fold.position,
            continuation=frozen.continuation,
            completed=tuple(sorted(marks)),
            pending_response=group
            if history and isinstance(history[-1], ModelResponse) and history[-1].state == "suspended"
            else self._pending_response
            if not any(item.content.get("responseGroup") == self._pending_response for item in items)
            else None,
        )


def ordinary_input(item: Item) -> bool:
    if isinstance(item.content.get("turn"), dict):
        return True
    metadata = item.content.get("metadata")
    if isinstance(metadata, dict) and (
        metadata.get("display") is False or metadata.get("a13n.steering-source") in BACKGROUND_NOTICE_SOURCES
    ):
        return False
    return (
        item.kind == "text_message"
        and item.content.get("role") == "user"
        and item.content.get("input_source", "user") == "user"
        and not item.content.get("subagentRunId")
    )


def display_turn_key(item: Item) -> str:
    imported = item.content.get("turn")
    return str(imported["turn_id"] if isinstance(imported, dict) else item.content.get("input_group") or item.id)


def assistant_text(item: Item) -> bool:
    return (
        item.kind == "text_message"
        and item.content.get("role", "assistant") == "assistant"
        and not item.content.get("subagentRunId")
        and isinstance(item.content.get("text"), str)
    )
