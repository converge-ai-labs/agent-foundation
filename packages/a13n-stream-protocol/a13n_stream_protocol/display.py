"""Shared semantic display snapshots and raw-event normalization; Hosts own persistence and paging."""

from __future__ import annotations

import copy
import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated, Any, Literal, TypedDict, cast

from a13n_harness import HarnessEvent, HarnessStreamEvent
from a13n_harness.acp import acp_host_tool_name, acp_host_tool_turn_id
from a13n_harness.events import (
    MAX_CODEACT_OUTER_CALL_ID,
    CodeActExecutionCompletedPayload,
    CodeActExecutionStartedPayload,
    CodeActToolCallCompletedPayload,
    CodeActToolCallStartedPayload,
    ToolProgressPayload,
    codeact_outer_call_key,
)
from a13n_harness.tools.diagnostics import SYSTEM_FAILURE_METADATA_KEY
from ag_ui.core import Event, TextPart, ToolCallArgsEvent, ToolCallResultEvent
from pydantic import BaseModel, ConfigDict, Field, JsonValue, TypeAdapter, ValidationError
from pydantic_ai.messages import (
    FunctionToolResultEvent,
    ModelMessage,
    ModelResponse,
    OutputToolResultEvent,
    RetryPromptPart,
    ToolCallPart,
    ToolReturnPart,
)

from a13n_stream_protocol import AUTHORED_INPUT_EVENT_NAMES, HarnessAguiStreamObserver
from a13n_stream_protocol.citations import TEXT_CITATIONS_EVENT, project_citations
from a13n_stream_protocol.fragments import CustomEventAssembler, FragmentState
from a13n_stream_protocol.memory import MemorySource, memory_sources
from a13n_stream_protocol.observer import (
    DESKTOP_OVERLAY_EVENT,
    TOOL_PROGRESS_EVENT,
    TRANSIENT_EVENT_NAMES,
    AguiEventProcessor,
    ObserverContinuation,
)
from a13n_stream_protocol.realtime import REALTIME_TRANSCRIPT_EVENT

type ItemKind = Literal["text_message", "reasoning_message", "tool_call", "observation"]
type ItemState = Literal["in_progress", "waiting", "completed", "interrupted", "failed"]

# Harness observations beyond this size keep only their name: Debug evidence, not an unbounded payload copy.
MAX_OBSERVATION_BYTES = 32768
# A message text, tool arguments or tool result keeps this many characters; the full value stays in the state.
MAX_FIELD_CHARS = 262144

_MAX_CODEACT_CALLS = 64
_MAX_UNATTACHED_CODEACT_EXECUTIONS = 64
_CODEACT_DIAGNOSTIC = TypeAdapter(
    Annotated[
        CodeActExecutionStartedPayload
        | CodeActToolCallStartedPayload
        | CodeActToolCallCompletedPayload
        | CodeActExecutionCompletedPayload,
        Field(discriminator="type"),
    ]
)

_MESSAGE_KINDS: dict[str, ItemKind] = {
    "TEXT_MESSAGE_START": "text_message",
    "TEXT_MESSAGE_CONTENT": "text_message",
    "TEXT_MESSAGE_END": "text_message",
    "REASONING_MESSAGE_START": "reasoning_message",
    "REASONING_MESSAGE_CONTENT": "reasoning_message",
    "REASONING_MESSAGE_END": "reasoning_message",
    "REASONING_ENCRYPTED_VALUE": "reasoning_message",
}
_TOOL_EVENTS = frozenset({"TOOL_CALL_START", "TOOL_CALL_ARGS", "TOOL_CALL_END", "TOOL_CALL_RESULT"})
_ENDS = frozenset({"TEXT_MESSAGE_END", "REASONING_MESSAGE_END", "TOOL_CALL_RESULT"})
_FINISHED: frozenset[ItemState] = frozenset({"completed", "failed"})
_COPIED = (
    "messageId",
    "role",
    "toolCallId",
    "toolCallName",
    "parentMessageId",
    "metadata",
    "subagentRunId",
    "acpSessionId",
    "acpPeerTool",
    "acpReasoningSummary",
    "responseGroup",
)
_ACCUMULATED = {
    "TEXT_MESSAGE_CONTENT": "text",
    "REASONING_MESSAGE_CONTENT": "text",
    "TOOL_CALL_ARGS": "arguments",
}
# Events that append their `delta` to one message or tool call.
FRAGMENTS = frozenset(_ACCUMULATED)
# The observation the observer reports for each streamed delta of a model response part, a tool call's arguments
# included: the stream protocol completes a tool call only at the part's end.
_PART_DELTA = "a13n.pydantic_ai.part_delta"


class StreamPosition(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    attempt: int = Field(ge=0)
    sequence: int = Field(ge=0)

    def __str__(self) -> str:
        return f"{self.attempt}-{self.sequence}"


class ContentRef(BaseModel):
    """An immutable Host-owned value, loaded through that Host's authorized content API."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    id: str
    size_bytes: int = Field(ge=0)
    media_type: Literal["text/plain", "application/json"]
    preview: str
    truncated: bool = False


class Item(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    # The item's place in the run's display: 1 for the first item, dense after it.
    ordinal: int = Field(ge=1)
    kind: ItemKind
    state: ItemState
    first_stream_id: str
    last_stream_id: str
    # When the item's first event occurred, and the latest event that left it completed or failed.
    started_at: datetime
    ended_at: datetime | None = None
    content: dict[str, JsonValue]
    content_refs: dict[str, ContentRef] = Field(default_factory=dict, exclude_if=lambda value: not value)


class ItemFields(TypedDict, total=False):
    kind: ItemKind
    state: ItemState
    last_stream_id: str
    ended_at: datetime | None


class ItemCreation(BaseModel):
    op: Literal["create"] = "create"
    item: Item


class ItemAppend(BaseModel):
    path: tuple[str, ...] = Field(min_length=1)
    text: str


class ItemUpdate(BaseModel):
    op: Literal["update"] = "update"
    id: str
    fields: ItemFields = Field(default_factory=ItemFields, exclude_if=lambda value: not value)
    set: dict[str, JsonValue] = Field(default_factory=dict, exclude_if=lambda value: not value)
    append: tuple[ItemAppend, ...] = Field(default=(), exclude_if=lambda value: not value)
    unset: tuple[str, ...] = Field(default=(), exclude_if=lambda value: not value)


type ItemChange = Annotated[ItemCreation | ItemUpdate, Field(discriminator="op")]


class ItemPatch(BaseModel):
    """The ordered display changes produced by one event."""

    changes: tuple[ItemChange, ...] = Field(min_length=1)


class Observed(BaseModel):
    """One AG-UI event at its stream sequence, with any resulting display changes."""

    sequence: int
    event: dict[str, Any]
    item: ItemPatch | None


def _append_text(value: JsonValue, path: tuple[str, ...], text: str) -> JsonValue:
    if not path and isinstance(value, str):
        return value + text
    if path and isinstance(value, dict) and path[0] in value:
        key = path[0]
        return {**value, key: _append_text(value[key], path[1:], text)}
    raise ValueError("Item patch has no text base")


def apply_item_patch(items: Mapping[str, Item], patch: ItemPatch | None) -> tuple[Item, ...]:
    """Return the changed items against the supplied baseline without mutating it."""
    changed: dict[str, Item] = {}
    for change in patch.changes if patch is not None else ():
        if isinstance(change, ItemCreation):
            changed[change.item.id] = change.item
            continue
        previous = changed.get(change.id) or items.get(change.id)
        if previous is None:
            raise ValueError("Item patch has no item base")
        content = {**previous.content, **change.set}
        refs = previous.content_refs.copy()
        for key in change.unset:
            content.pop(key, None)
        for key in (*change.set, *change.unset):
            refs.pop(key, None)
        for suffix in change.append:
            key = suffix.path[0]
            if key not in refs:
                content[key] = _append_text(content.get(key), suffix.path[1:], suffix.text)
        changed[change.id] = previous.model_copy(update={**change.fields, "content": content, "content_refs": refs})
    return tuple(changed.values())


_OMITTED: dict[str, JsonValue] = {"omitted": True}


def _suffix(before: JsonValue, after: JsonValue) -> str | None:
    if isinstance(before, str) and isinstance(after, str) and after.startswith(before):
        return after[len(before) :]
    return None


def _argument_text(value: JsonValue) -> JsonValue:
    for key in ("event", "delta", "args_delta"):
        if not isinstance(value, dict):
            return None
        value = value.get(key)
    return value


def item_change(before: Item | None, after: Item) -> ItemChange | None:
    """Describe the change between two representations of the same display item."""
    if before is None:
        return ItemCreation(item=after)
    fields: ItemFields = {}
    if before.kind != after.kind:
        fields["kind"] = after.kind
    if before.state != after.state:
        fields["state"] = after.state
    if before.last_stream_id != after.last_stream_id:
        fields["last_stream_id"] = after.last_stream_id
    if before.ended_at != after.ended_at:
        fields["ended_at"] = after.ended_at
    values: dict[str, JsonValue] = {}
    appended: list[ItemAppend] = []
    for key, value in after.content.items():
        if key not in before.content:
            values[key] = value
            continue
        old = before.content[key]
        if old == value:
            continue
        if key in {"text", "arguments", "result"} and (text := _suffix(old, value)) is not None:
            appended.append(ItemAppend(path=(key,), text=text))
        elif (
            key == "value"
            and after.content.get("name") == _PART_DELTA
            and (text := _suffix(_argument_text(old), _argument_text(value)))
        ):
            # The fold extends only args_delta in this consecutive tool-argument observation.
            appended.append(ItemAppend(path=(key, "event", "delta", "args_delta"), text=text))
        else:
            values[key] = value
    removed = tuple(key for key in before.content if key not in after.content)
    if fields or values or appended or removed:
        return ItemUpdate(id=after.id, fields=fields, set=values, append=tuple(appended), unset=removed)
    return None


def bounded_live_item(item: Item) -> Item:
    """Expose bounded live fields while a retaining Host keeps the original for hydration."""
    content = item.content.copy()
    for name in ("text", "arguments", "result"):
        value = content.get(name)
        if isinstance(value, str):
            encoded = value.encode("utf-8") if not value.isascii() else None
            if (len(encoded) if encoded is not None else len(value)) > MAX_FIELD_CHARS:
                content[name] = (
                    encoded[:MAX_FIELD_CHARS].decode("utf-8", errors="ignore")
                    if encoded is not None
                    else value[:MAX_FIELD_CHARS]
                )
                content["truncated"] = True
    if item.kind == "tool_call":
        # Keep room for identity, state and the raw result envelope. Full structured values stay in the saved item.
        for name in ("result_parts", "value"):
            if name in content and _json_size(content[name]) > MAX_FIELD_CHARS - MAX_OBSERVATION_BYTES:
                del content[name]
                content["truncated"] = True
    if item.kind == "observation" and (value := content.get("value")) is not None and value is not _OMITTED:
        # The JSON-encoded value takes at least one byte per argument character.
        text = _argument_text(value)
        if (isinstance(text, str) and len(text) > MAX_OBSERVATION_BYTES) or _json_size(value) > MAX_OBSERVATION_BYTES:
            content["value"] = _OMITTED
    return item.model_copy(update={"content": content})


def _bounded(content: dict[str, JsonValue], field: str, value: str) -> None:
    content[field] = value[:MAX_FIELD_CHARS]
    if len(value) > MAX_FIELD_CHARS:
        content["truncated"] = True


def _json_size(value: JsonValue) -> int:
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8", errors="surrogatepass"))


def _streamed_arguments(event: dict[str, Any]) -> dict[str, Any] | None:
    """The source delta of a streamed tool-call argument observation; None for any other event."""
    if event["type"] != "CUSTOM" or event.get("name") != _PART_DELTA:
        return None
    delta = event["value"]["event"]["delta"]
    arguments = delta.get("part_delta_kind") == "tool_call" and isinstance(delta.get("args_delta"), str)
    return delta if arguments and not delta.get("tool_name_delta") else None


def fragment(event: dict[str, Any]) -> tuple[JsonValue, str] | None:
    """The stream a fragment event continues and the text it appends; None for any other event.

    Text, reasoning and tool-call argument deltas continue their message or tool call, and a streamed tool-call
    argument observation continues its model response part. Fragments of one stream differ only in their text and in
    when, and at which source position, they occurred.
    """
    if event["type"] in FRAGMENTS:
        return {name: value for name, value in event.items() if name not in ("delta", "timestamp")}, event["delta"]
    if (delta := _streamed_arguments(event)) is None:
        return None
    value = event["value"]
    source = {**value["event"], "delta": {**delta, "args_delta": None}}
    return [event["name"], value["thread_id"], value["run_id"], source], delta["args_delta"]


def extend(event: dict[str, Any], text: str) -> None:
    """Append a later fragment's text to a fragment event."""
    if event["type"] == "CUSTOM":
        event["value"]["event"]["delta"]["args_delta"] += text
    else:
        event["delta"] += text


@dataclass
class _Arguments:
    """A tool-call part's streamed arguments so far and the one observation item that holds them."""

    stream: JsonValue
    key: str
    at: datetime
    # The sequence of the last delta folded in: only the next event continues the item.
    sequence: int
    # The whole observation until its value outgrows the observation limit.
    event: dict[str, Any] | None
    size: int


class _CodeActCall(BaseModel):
    ordinal: int
    tool: str
    outcome: str = "running"
    duration_ms: int | None = None
    error_type: str | None = None


class _CodeActExecution(BaseModel):
    tool_item_id: str
    execution_id: str
    kind: str
    status: str = "running"
    duration_ms: int | None = None
    call_count: int = 0
    side_effect_uncertain: bool | None = None
    error_type: str | None = None
    total_started: int = 0
    calls: dict[str, _CodeActCall] = Field(default_factory=dict)

    def owns_tool(self, name: JsonValue) -> bool:
        return isinstance(name, str) and acp_host_tool_name(name) == (
            "run_code" if self.kind == "inline" else "run_program"
        )

    def content(self) -> JsonValue:
        summary = self.model_dump(mode="json", exclude={"tool_item_id", "total_started", "calls"}, exclude_none=True)
        summary["calls"] = [
            call.model_dump(mode="json", exclude_none=True)
            for call in sorted(self.calls.values(), key=lambda call: call.ordinal)
        ]
        if omitted := self.total_started - len(self.calls):
            summary["omitted_calls"] = omitted
        return summary


def _codeact_label(label: str, max_bytes: int) -> str:
    # A count cap alone does not bound an array of arbitrary Unicode labels.
    # Budget JSON-escaped bytes, leaving room for numeric fields and keys.
    if len(json.dumps(label)) <= max_bytes:
        return label
    label = label[: max_bytes - 3]
    while len(json.dumps(label + "…")) > max_bytes:
        label = label[:-1]
    return label + "…"


class DisplayContinuation(BaseModel):
    """Parsing state at a semantic cut; Host paging may retire only immutable items."""

    model_config = ConfigDict(extra="forbid")
    run_id: str
    position: StreamPosition
    next_ordinal: int = Field(ge=1)
    full_content: bool = False
    response_groups: dict[str, str] = Field(default_factory=dict)
    open_request_items: dict[str, list[str]] = Field(default_factory=dict, exclude_if=lambda value: not value)
    open_request_tools: dict[str, list[str]] = Field(default_factory=dict, exclude_if=lambda value: not value)
    memory_sources: dict[str, tuple[MemorySource, ...]] = Field(
        default_factory=dict, exclude_if=lambda value: not value
    )
    codeact_executions: dict[str, _CodeActExecution] = Field(default_factory=dict, exclude_if=lambda value: not value)
    arguments: _Arguments | None = None
    fragments: FragmentState = Field(default_factory=FragmentState)
    observer: ObserverContinuation = Field(default_factory=ObserverContinuation)


class DisplaySnapshot(BaseModel):
    """Completed blocks and active accumulations, with enough state for an intact suffix."""

    model_config = ConfigDict(extra="forbid")
    items: list[Item]
    continuation: DisplayContinuation


def item_id(run_id: str, kind: ItemKind, source_id: str) -> str:
    """Stable across attempts: a tool call retried after recovery updates the item already committed."""
    return "itm_" + hashlib.sha256(f"{run_id}\0{kind}\0{source_id}".encode()).hexdigest()[:32]


def _event_item_id(run_id: str, kind: ItemKind, source_id: str, event: Mapping[str, object]) -> str:
    if isinstance(session := event.get("acpSessionId"), str):
        # The kind namespace separates peer children from every possible root ID.
        identity = json.dumps([session, source_id], separators=(",", ":"))
        return "itm_" + hashlib.sha256(f"{run_id}\0{kind}:acp\0{identity}".encode()).hexdigest()[:32]
    scope = event.get("subagentRunId")
    return item_id(run_id, kind, f"{scope}:{source_id}" if scope else source_id)


def _hashed_codeact_item_id(run_id: str, digest: str, event: Mapping[str, object]) -> str:
    # A bounded digest is not an ACP tool ID. Keep correlation separate from row identity.
    return _event_item_id(run_id, "observation", f"codeact-tool:{digest}", event)


def _codeact_item_alias(run_id: str, content: Mapping[str, object]) -> str | None:
    if isinstance(call_id := content.get("toolCallId"), str) and len(call_id) > MAX_CODEACT_OUTER_CALL_ID:
        return _hashed_codeact_item_id(run_id, codeact_outer_call_key(call_id), content)
    return None


def open_tool_calls(messages: Sequence[ModelMessage]) -> frozenset[str]:
    """The tool calls of the latest model response that no later request answers."""
    answered: set[str] = set()
    for message in reversed(messages):
        if isinstance(message, ModelResponse):
            calls = (part.tool_call_id for part in message.parts if isinstance(part, ToolCallPart))
            return frozenset(call for call in calls if call not in answered)
        answered.update(
            part.tool_call_id for part in message.parts if isinstance(part, ToolReturnPart | RetryPromptPart)
        )
    return frozenset()


def _occurred(payload: Mapping[str, object]) -> datetime:
    """The event's own time in epoch milliseconds, or the worker's clock for an event that carries none."""
    timestamp = payload.get("timestamp")
    return datetime.fromtimestamp(timestamp / 1000, UTC) if isinstance(timestamp, int) else datetime.now(UTC)


def _tool_failure(value: JsonValue) -> dict[str, JsonValue]:
    text = (
        value
        if isinstance(value, str)
        else json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    )
    return {"code": "tool_failed", "message": text[:4096]}


def _source_tool_outcome(
    source: HarnessStreamEvent[Any] | None, event: Mapping[str, object], call_id: str
) -> tuple[str | None, bool] | None:
    if not isinstance(source, HarnessEvent) or not isinstance(
        source.event, FunctionToolResultEvent | OutputToolResultEvent
    ):
        return None
    envelope = event.get("value")
    if (
        not isinstance(envelope, dict)
        or envelope.get("thread_id") != source.thread_id
        or envelope.get("run_id") != source.run_id
        or envelope.get("sequence") != source.sequence
    ):
        return None
    part = source.event.part
    if not isinstance(part, ToolReturnPart | RetryPromptPart) or part.tool_call_id != call_id:
        return None
    if isinstance(part, RetryPromptPart):
        return None, True
    return part.outcome, part.outcome == "retried"


def bound_event(event: Event) -> Event:
    """Cap the payloads the observer retains for the whole attempt; the state keeps them whole.

    One character over the bound survives, so the fold still sees the value was truncated.
    """
    if (
        isinstance(event, ToolCallResultEvent)
        and isinstance(event.content, str)
        and len(event.content) > MAX_FIELD_CHARS
    ):
        return event.model_copy(update={"content": event.content[: MAX_FIELD_CHARS + 1]})
    if isinstance(event, ToolCallResultEvent) and isinstance(event.content, list):
        if len(event.model_dump_json()) > MAX_FIELD_CHARS:
            return event.model_copy(
                update={"content": [TextPart(text="Result parts omitted: display size limit exceeded.")]}
            )
    if isinstance(event, ToolCallArgsEvent) and len(event.delta) > MAX_FIELD_CHARS:
        return event.model_copy(update={"delta": event.delta[: MAX_FIELD_CHARS + 1]})
    return event


class DisplayFold:
    """Fold converted events once into compact items, independently of Host storage."""

    def __init__(
        self,
        run_id: str,
        items: Sequence[Item] = (),
        *,
        attempt: int = 0,
        first: int = 1,
        full_content: bool = False,
        retain_content: bool = False,
        processor: AguiEventProcessor | None = None,
        continuation: DisplayContinuation | None = None,
    ):
        self.run_id, self.attempt = run_id, attempt
        self._items: dict[str, Item] = {item.id: item.model_copy(deep=True) for item in items}
        self._buffers: dict[tuple[str, str], list[str]] = {}
        self._buffer_lens: dict[tuple[str, str], int] = {}
        self._pending_stream_id: dict[str, str] = {}
        self._custom_patch_item = type(self).patch_item is not DisplayFold.patch_item
        self.next = first + len(items)
        self._progress: dict[str, ToolProgressPayload] = {}
        self._before: dict[str, Item | None] = {}
        self.changed: set[str] = set(self._items)
        self._full_changed: set[str] = set(self._items)
        self._checkpoint_changed: set[str] = set(self._items)
        self.sequence = 0
        self.full_content = full_content
        # Keep the same item identities and observation policy, but let a durable Host store full values.
        # Unlike full_content, this does not suppress native observations for an interactive Host.
        self.retain_content = retain_content
        self.response_groups: dict[str, str] = {}
        self.open_request_items: dict[str, list[str]] = {}
        self.open_request_tools: dict[str, list[str]] = {}
        self.memory_sources: dict[str, tuple[MemorySource, ...]] = {}
        self._codeact_executions: dict[str, _CodeActExecution] = {}

        def process(source: HarnessStreamEvent[Any], event: Event) -> Event | None:
            selected = processor(source, event) if processor is not None else event
            return selected if selected is None or full_content or retain_content else bound_event(selected)

        self.observer = HarnessAguiStreamObserver(processor=process, retain_events=False)
        self.assembler = CustomEventAssembler()
        self.arguments: _Arguments | None = None
        if continuation is not None:
            state = continuation.model_copy(deep=True)
            if state.run_id != run_id or state.position.attempt != attempt or state.full_content != full_content:
                raise ValueError("Display continuation does not match the run, attempt or content policy")
            self.next, self.sequence = state.next_ordinal, state.position.sequence
            self.response_groups, self.arguments = state.response_groups, state.arguments
            self.memory_sources = state.memory_sources
            self._codeact_executions = state.codeact_executions
            self.open_request_items = state.open_request_items
            self.open_request_tools = state.open_request_tools
            self.assembler = CustomEventAssembler.restore(state.fragments)
            self.observer = HarnessAguiStreamObserver.restore(state.observer, processor=process)

    @property
    def items(self) -> dict[str, Item]:
        self._flush_all()
        return self._items

    def _flush_item(self, key: str) -> None:
        pending_stream_id = self._pending_stream_id.pop(key, None)
        updates: dict[str, JsonValue] = {}
        for field in ("text", "arguments"):
            chunks = self._buffers.pop((key, field), None)
            self._buffer_lens.pop((key, field), None)
            if chunks is not None:
                updates[field] = "".join(chunks)
        if not updates and pending_stream_id is None:
            return
        item = self._items.get(key)
        if item is None:
            return
        patch: dict[str, Any] = {}
        if pending_stream_id is not None:
            patch["last_stream_id"] = pending_stream_id
        if updates:
            patch["content"] = {**item.content, **updates}
        self._items[key] = item.model_copy(update=patch)

    def _flush_all(self) -> None:
        if not self._pending_stream_id:
            return
        for key in tuple(self._pending_stream_id):
            self._flush_item(key)

    def live_item(self, key: str) -> Item:
        """Apply the live overlay without changing the durable item or its cursor."""
        self._flush_item(key)
        item = self._items[key]
        if item.state == "in_progress" and (progress := self._progress.get(key)) is not None:
            return item.model_copy(update={"content": {**item.content, "progress": progress.model_dump(mode="json")}})
        return item

    def take_materialized_changes(
        self, *, reset: bool = False, live_keys: set[str] | None = None, materialize_appends: bool = False
    ) -> tuple[Item, ...]:
        """Return full items for changes, optionally skipping materialization of pure-append buffers."""
        if live_keys is not None:
            live_keys.update(self.changed)
        if reset and live_keys is not None:
            keys = live_keys
        elif materialize_appends:
            keys = set(self.changed)
        else:
            keys = self._full_changed & self.changed
        self._full_changed.clear()
        self.changed.clear()
        if not keys:
            return ()
        return tuple(self.live_item(key) for key in sorted(keys, key=lambda key: self._items[key].ordinal))

    def export(self) -> DisplaySnapshot:
        """Detach a pure cut. Export never ends, interrupts or pages active content."""
        self._flush_all()
        return DisplaySnapshot(
            items=list(self._items.values()),
            continuation=self.export_continuation(),
        ).model_copy(deep=True)

    def capture_delta(self) -> DisplaySnapshot:
        """Detach changed items and parser state independently of live publication.

        The Host retains earlier cuts. Clearing ``changed`` for a live subscriber
        does not consume checkpoint changes; corrections retain their item IDs.
        """
        for key in self._checkpoint_changed:
            self._flush_item(key)
        snapshot = DisplaySnapshot(
            items=[
                self._items[key].model_copy(deep=True)
                for key in sorted(self._checkpoint_changed, key=lambda key: self._items[key].ordinal)
            ],
            continuation=self.export_continuation(),
        )
        self._checkpoint_changed.clear()
        return snapshot

    def export_continuation(self) -> DisplayContinuation:
        """Detach parser state without copying the accumulated display prefix."""
        return DisplayContinuation(
            run_id=self.run_id,
            position=self.position,
            next_ordinal=self.next,
            full_content=self.full_content,
            response_groups=self.response_groups,
            open_request_items=self.open_request_items,
            open_request_tools=self.open_request_tools,
            memory_sources=self.memory_sources,
            codeact_executions=self._codeact_executions,
            arguments=self.arguments,
            fragments=self.assembler.export(),
            observer=self.observer.export(),
        ).model_copy(deep=True)

    @staticmethod
    def restore(
        snapshot: DisplaySnapshot, *, retain_content: bool = False, processor: AguiEventProcessor | None = None
    ) -> DisplayFold:
        state = snapshot.continuation
        return DisplayFold(
            state.run_id,
            snapshot.items,
            attempt=state.position.attempt,
            full_content=state.full_content,
            retain_content=retain_content,
            processor=processor,
            continuation=state,
        )

    def _bounded(self, content: dict[str, JsonValue], field: str, value: str) -> None:
        if self.full_content or self.retain_content:
            content[field] = value
        else:
            _bounded(content, field, value)

    @property
    def position(self) -> StreamPosition:
        return StreamPosition(attempt=self.attempt, sequence=self.sequence)

    def events(self, source: HarnessStreamEvent[Any]) -> list[dict[str, Any]]:
        """The AG-UI events of one Harness event, as the JSON the stream carries."""
        return [event.model_dump(mode="json", by_alias=True) for event in self.observer.observe(source)]

    def _try_fast_append(self, payload: dict[str, Any]) -> ItemPatch | None:
        if self._custom_patch_item:
            return None
        event_type = payload["type"]
        field = _ACCUMULATED.get(event_type)
        if field is None:
            return None
        delta = payload["delta"]
        if not isinstance(delta, str):
            return None
        if event_type == "TOOL_CALL_ARGS":
            kind: ItemKind = "tool_call"
            source_id = payload["toolCallId"]
        else:
            kind = _MESSAGE_KINDS[event_type]
            source_id = payload["messageId"]
        key = _event_item_id(self.run_id, kind, source_id, payload)
        previous = self._items.get(key)
        if previous is None or previous.kind != kind or previous.state in _FINISHED or key in self._progress:
            return None
        content = previous.content
        for name in _COPIED:
            if name in payload and (name not in content or content[name] != payload[name]):
                return None
        scope = str(content.get("subagentRunId") or "root")
        if self.response_groups.get(scope) is not None and "responseGroup" not in content:
            return None
        buf_key = (key, field)
        chunks = self._buffers.get(buf_key)
        if chunks is None:
            existing = content.get(field)
            if not isinstance(existing, str):
                return None
            cur_len = len(existing)
        else:
            cur_len = self._buffer_lens[buf_key]
        unbounded = self.full_content or self.retain_content
        if not unbounded:
            if cur_len >= MAX_FIELD_CHARS:
                if not content.get("truncated"):
                    return None
                delta = ""
            elif cur_len + len(delta) > MAX_FIELD_CHARS:
                return None
        position = str(self.position)
        previous_stream_id = self._pending_stream_id.get(key, previous.last_stream_id)
        if delta:
            if chunks is None:
                existing_str = cast(str, content[field])
                chunks = [existing_str, delta] if existing_str else [delta]
                self._buffers[buf_key] = chunks
            else:
                chunks.append(delta)
            self._buffer_lens[buf_key] = cur_len + len(delta)
        self._pending_stream_id[key] = position
        self.changed.add(key)
        self._checkpoint_changed.add(key)
        fields: ItemFields = {"last_stream_id": position} if previous_stream_id != position else {}
        appended = (ItemAppend(path=(field,), text=delta),) if delta else ()
        if not fields and not appended:
            return None
        return ItemPatch(changes=(ItemUpdate(id=key, fields=fields, append=appended),))

    def fold(
        self,
        events: Sequence[dict[str, Any]],
        source: HarnessStreamEvent[Any] | None = None,
        *,
        sequence_progress: bool = True,
    ) -> list[Observed]:
        """Fold sequenced events. A matching source may fill in a missing tool outcome on a complete result."""
        observed: list[Observed] = []
        for payload in events:
            if sequence_progress or payload.get("name") not in TRANSIENT_EVENT_NAMES:
                self.sequence += 1
            patch = self._try_fast_append(payload)
            if patch is None:
                self._before.clear()
                self._fold(payload, source)
                changes = tuple(
                    change
                    for key, before in self._before.items()
                    if (change := item_change(before, self.patch_item(key))) is not None
                )
                patch = ItemPatch(changes=changes) if changes else None
            if self.arguments is not None and self.arguments.sequence != self.sequence:
                self.arguments = None
            observed.append(Observed(sequence=self.sequence, event=payload, item=patch))
        self._before.clear()
        return observed

    def patch_item(self, key: str) -> Item:
        """The live item representation carried by patches; a retaining Host can bound it."""
        return self.live_item(key)

    def _remember(self, key: str) -> None:
        if key not in self._before:
            self._before[key] = self.patch_item(key) if key in self._items else None

    def _settle_scope(self, payload: dict[str, Any]) -> None:
        scope = payload.get("subagentRunId")
        outcome = payload.get("outcome")
        waiting: set[str] = set()
        interrupts = (
            outcome.get("interrupts") if isinstance(outcome, dict) and outcome.get("type") == "interrupt" else None
        )
        if isinstance(interrupts, list):
            for call in interrupts:
                if isinstance(call, dict) and isinstance(call.get("toolCallId"), str):
                    call_id = call["toolCallId"]
                    waiting.add(item_id(self.run_id, "tool_call", f"{scope}:{call_id}" if scope else call_id))
        for key, item in self._items.items():
            if item.content.get("subagentRunId") != scope or item.state != "in_progress":
                continue
            deferred = key in waiting
            # Recovery can defer a call from its native checkpoint without emitting another START.
            last_stream_id = self._pending_stream_id.get(key, item.last_stream_id)
            if not deferred and not last_stream_id.startswith(f"{self.attempt}-"):
                continue
            self._flush_item(key)
            item = self._items[key]
            state: ItemState = "waiting" if deferred else "interrupted"
            self._put(key, item.kind, state, item.content, at=_occurred(payload))

    def _fold(self, payload: dict[str, Any], source: HarnessStreamEvent[Any] | None) -> Item | None:
        event_type = payload["type"]
        if event_type == "CUSTOM":
            return self._observation(payload, source)
        if event_type in {"RUN_FINISHED", "RUN_ERROR", "SUBAGENT_FINISHED", "SUBAGENT_ERROR"}:
            scope = payload.get("subagentRunId")
            if scope is None:
                self.open_request_items.clear()
                self.open_request_tools.clear()
                self._codeact_executions.clear()
            else:
                self.open_request_items.pop(scope, None)
                self.open_request_tools.pop(scope, None)
            self._settle_scope(payload)
            for key in tuple(self._progress):
                item = self._items.get(key)
                if item is None or scope is None or item.content.get("subagentRunId") == scope:
                    self.clear_progress(key)
        if event_type in {
            "RUN_STARTED",
            "RUN_FINISHED",
            "RUN_ERROR",
            "SUBAGENT_STARTED",
            "SUBAGENT_FINISHED",
            "SUBAGENT_ERROR",
        }:
            key = item_id(self.run_id, "observation", f"{self.attempt}:{self.sequence}")
            return self._put(key, "observation", "completed", payload, at=_occurred(payload))
        if event_type in _MESSAGE_KINDS:
            # An encrypted value names its reasoning message as the entity it belongs to.
            source_id = payload["entityId"] if event_type == "REASONING_ENCRYPTED_VALUE" else payload["messageId"]
            kind = _MESSAGE_KINDS[event_type]
        elif event_type in _TOOL_EVENTS:
            kind, source_id = "tool_call", payload["toolCallId"]
        else:
            return None
        key = _event_item_id(self.run_id, kind, source_id, payload)
        self._flush_item(key)
        previous = self._items.get(key)
        starting_tool = event_type == "TOOL_CALL_START"
        content: dict[str, JsonValue] = dict(previous.content) if previous is not None and not starting_tool else {}
        content.update({name: payload[name] for name in _COPIED if name in payload})
        group = self.response_groups.get(str(content.get("subagentRunId") or "root"))
        if group is not None and "responseGroup" not in content:
            content["responseGroup"] = group
        scope = str(content.get("subagentRunId") or "root")
        if (
            event_type == "TEXT_MESSAGE_START"
            and content.get("role") == "assistant"
            and (open_items := self.open_request_items.get(scope)) is not None
            and key not in open_items
        ):
            open_items.append(key)
        if event_type == "TEXT_MESSAGE_END" and content.get("role") == "assistant":
            sources = self.memory_sources.get(scope)
            if sources is not None:
                content["memory_sources"] = [item.model_dump(mode="json") for item in sources]
        if starting_tool:
            if (
                previous is not None
                and "codeact" in previous.content
                and previous.last_stream_id.partition("-")[0] == str(self.attempt)
                and previous.content.get("responseGroup") == content.get("responseGroup")
                and previous.content.get("toolCallName") == content.get("toolCallName")
            ):
                content["codeact"] = previous.content["codeact"]
            self._attach_codeact(key, content)
            self.clear_progress(key)
            tools = self.open_request_tools.setdefault(scope, [])
            if key not in tools:
                tools.append(key)
        if event_type == "TOOL_CALL_END":
            content["arguments_complete"] = True
        if (accumulated := _ACCUMULATED.get(event_type)) is not None:
            self._bounded(content, accumulated, str(content.get(accumulated, "")) + payload["delta"])
        if event_type == "REASONING_ENCRYPTED_VALUE":
            content["encrypted_value"] = payload.get("encryptedValue")
        if event_type == "TOOL_CALL_RESULT":
            tools = self.open_request_tools.get(scope)
            if tools is not None and key in tools:
                tools.remove(key)
                if not tools:
                    self.open_request_tools.pop(scope)
            result = payload.get("content", "")
            if isinstance(result, list):
                content["result_parts"] = (
                    result if self.full_content or self.retain_content or _json_size(result) <= MAX_FIELD_CHARS else []
                )
                if not content["result_parts"]:
                    content["truncated"] = True
            else:
                self._bounded(content, "result", str(result))
        metadata = payload.get("metadata")
        state: ItemState
        if (
            event_type == "TOOL_CALL_RESULT"
            and isinstance(metadata, dict)
            and metadata.get(SYSTEM_FAILURE_METADATA_KEY) is True
        ):
            state = "failed"
            content["outcome"] = "failed"
        elif event_type in _ENDS:
            state = "completed"
        else:
            state = "in_progress" if previous is None or starting_tool else previous.state
        return self._put(key, kind, state, content, at=_occurred(payload))

    def _observation(self, payload: dict[str, Any], source: HarnessStreamEvent[Any] | None) -> Item | None:
        if payload.get("name") == TOOL_PROGRESS_EVENT:
            return self._observe_progress(payload)
        if payload.get("name") == DESKTOP_OVERLAY_EVENT:
            return None
        if (streamed := fragment(payload)) is not None:
            return None if self.full_content else self._arguments(payload, *streamed)
        assembled = self.assembler.accept(payload)
        if assembled is None:
            return None
        # The assembler preserves a JSON payload or decodes it from validated wire frames.
        value = cast(JsonValue, assembled.get("value"))
        if assembled.get("name") == "a13n.acp.tool" and isinstance(value, dict):
            if not isinstance(call_id := value.get("toolCallId"), str):
                return None
            scope = assembled.get("subagentRunId")
            key = _event_item_id(self.run_id, "tool_call", call_id, assembled)
            self._flush_item(key)
            previous = self._items.get(key)
            if previous is None or previous.content.get("subagentRunId") != scope:
                return None
            content = dict(previous.content)
            prior = content.get("acp")
            details: dict[str, JsonValue] = {
                **(prior if isinstance(prior, dict) else {}),
                **{name: field for name, field in value.items() if name not in {"rawInput", "rawOutput"}},
            }
            if isinstance(name := details.get("name") or details.get("fallbackName"), str):
                content["toolCallName"] = acp_host_tool_name(name)
            if "rawInput" in value:
                self._bounded(content, "arguments", json.dumps(value["rawInput"], ensure_ascii=False))
            if "rawOutput" in value:
                raw = value["rawOutput"]
                self._bounded(content, "result", raw if isinstance(raw, str) else json.dumps(raw, ensure_ascii=False))
            if not (self.full_content or self.retain_content) and _json_size(details) > MAX_OBSERVATION_BYTES:
                details = {
                    name: details[name]
                    for name in ("title", "kind", "status", "hostTool", "parentToolUseId", "terminalPreview")
                    if name in details
                }
            self._attach_codeact(key, content)
            return self._put(key, "tool_call", previous.state, {**content, "acp": details}, at=_occurred(payload))
        input_event = value.get("event") if isinstance(value, dict) else None
        if assembled.get("name") == REALTIME_TRANSCRIPT_EVENT and isinstance(input_event, dict):
            message_id = str(input_event["message_id"])
            scope = assembled.get("subagentRunId")
            key = item_id(self.run_id, "text_message", f"{scope}:{message_id}" if scope else message_id)
            text = str(input_event["text"])
            if not text.strip() and key not in self._items:
                return None
            content: dict[str, JsonValue] = {"messageId": message_id, "role": input_event["role"], "speech": True}
            if isinstance(scope, str):
                content["subagentRunId"] = scope
            self._bounded(content, "text", text)
            state = "completed" if input_event["final"] else "in_progress"
            return self._put(key, "text_message", state, content, at=_occurred(assembled))
        if assembled.get("name") == TEXT_CITATIONS_EVENT and isinstance(input_event, dict):
            return self._citations(assembled, input_event)
        scope = str(assembled.get("subagentRunId") or "root")
        if assembled.get("name") == "a13n.pydantic_ai.model_response_rejected":
            for key in self.open_request_tools.pop(scope, ()):
                self.clear_progress(key)
                if (item := self._items.get(key)) is not None and item.state == "in_progress":
                    self._flush_item(key)
                    item = self._items[key]
                    self._put(key, "tool_call", "interrupted", item.content, at=_occurred(assembled))
                    # Keep the item in the active tail: a fallback can reuse this provider call ID.
                    open_items = self.open_request_items.setdefault(scope, [])
                    if key not in open_items:
                        open_items.append(key)
        lifecycle = input_event.get("payload") if isinstance(input_event, dict) else None
        if assembled.get("name") == "a13n.harness.diagnostic" and isinstance(lifecycle, dict):
            self._codeact_diagnostic(assembled, lifecycle)
        if assembled.get("name") == "a13n.harness.lifecycle" and isinstance(lifecycle, dict):
            lifecycle_type = lifecycle.get("type")
            # A new request can be announced before the previous native stream drains.
            if lifecycle_type in {"model_request_completed", "model_request_failed"}:
                self.open_request_items.pop(scope, None)
                self.open_request_tools.pop(scope, None)
            if lifecycle_type == "model_request_started":
                self.open_request_items.setdefault(scope, [])
                self.response_groups[scope] = f"{self.run_id}:{self.attempt}:{self.sequence}"
        if assembled.get("name") == "a13n.harness.context" and isinstance(lifecycle, dict):
            sources = memory_sources(lifecycle)
            if sources is not None:
                scope = str(assembled.get("subagentRunId") or "root")
                kinds = {item.kind for item in sources}
                kept = tuple(item for item in self.memory_sources.get(scope, ()) if item.kind not in kinds)
                self.memory_sources[scope] = (*kept, *sources)
        media_input = (
            assembled.get("name") == "a13n.input.media"
            and isinstance(input_event, dict)
            and input_event.get("source") in {"user", "steering"}
        )
        if assembled.get("name") in AUTHORED_INPUT_EVENT_NAMES or media_input:
            assert isinstance(value, dict) and isinstance(value["event"], dict)
            message_id = str(value["event"]["message_id"])
            content: dict[str, JsonValue] = {"messageId": message_id, "role": "user"}
            if "subagentRunId" in assembled:
                content["subagentRunId"] = cast(JsonValue, assembled["subagentRunId"])
            if "metadata" in assembled:
                content["metadata"] = cast(JsonValue, assembled["metadata"])
            if media_input:
                content["input_media"] = value["event"]["content"]
            else:
                self._bounded(content, "text", str(value["event"]["content"]))
            content["input_source"] = value["event"].get("source", "user")
            content["input_group"] = value["event"].get("input_id")
            scope = assembled.get("subagentRunId")
            key = item_id(self.run_id, "text_message", f"{scope}:{message_id}" if scope else message_id)
            return self._put(key, "text_message", "completed", content, at=_occurred(assembled))
        if (
            isinstance(input_event, dict)
            and (ref := self._tool_observation(assembled, input_event, source)) is not None
        ):
            return ref
        if self.full_content and assembled.get("name") in {
            "a13n.pydantic_ai.part_start",
            "a13n.pydantic_ai.part_end",
            "a13n.pydantic_ai.part_delta",
        }:
            return None
        name = str(assembled.get("name"))
        if name.startswith("a13n.acp.") and isinstance(value, dict):
            folded = self._acp_observation(assembled, name, value)
            if folded is not None:
                return folded
        compaction_id = (
            value.get("compactionId")
            if name == "a13n.acp.compaction" and isinstance(value, dict) and isinstance(value.get("compactionId"), str)
            else None
        )
        summary = name in {
            "a13n.context.handoff_summary",
            "a13n.context.compaction_summary",
            "a13n.acp.compaction",
        }
        if (
            not self.retain_content
            and not (self.full_content and summary)
            and _json_size(value) > MAX_OBSERVATION_BYTES
        ):
            value = _OMITTED
        scope = assembled.get("subagentRunId") or "root"
        event = value.get("event") if isinstance(value, dict) and name == "a13n.app.card" else None
        card = event.get("card") if isinstance(event, dict) else None
        card_id = card.get("id") if isinstance(card, dict) else None
        if isinstance(card_id, str):
            identity = f"{scope}:{name}:{card_id}"
        elif compaction_id:
            identity = f"{scope}:{name}:{compaction_id}"
        else:
            identity = f"{self.attempt}:{self.sequence}"
        key = item_id(self.run_id, "observation", identity)
        content: dict[str, JsonValue] = {"name": name, "value": value}
        if "metadata" in assembled:
            content["metadata"] = cast(JsonValue, assembled["metadata"])
        if "subagentRunId" in assembled:
            content["subagentRunId"] = cast(JsonValue, assembled["subagentRunId"])
        if "acpSessionId" in assembled:
            content["acpSessionId"] = cast(JsonValue, assembled["acpSessionId"])
        return self._put(key, "observation", "completed", content, at=_occurred(payload))

    def _attach_codeact(self, item_key: str, content: dict[str, JsonValue]) -> None:
        alias = _codeact_item_alias(self.run_id, content)
        for key, execution in tuple(self._codeact_executions.items()):
            if execution.tool_item_id in {item_key, alias} and execution.owns_tool(content.get("toolCallName")):
                execution.tool_item_id = item_key
                content["codeact"] = execution.content()
                if execution.status != "running":
                    del self._codeact_executions[key]

    def _codeact_diagnostic(self, event: Mapping[str, object], payload: dict[str, JsonValue]) -> None:
        if not isinstance(event_type := payload.get("type"), str) or not event_type.startswith("codeact_"):
            return
        try:
            diagnostic = _CODEACT_DIAGNOSTIC.validate_python(payload)
        except ValidationError:
            return
        key = _event_item_id(self.run_id, "observation", diagnostic.execution_id, event)
        if isinstance(diagnostic, CodeActExecutionStartedPayload):
            outer_id = diagnostic.outer_tool_call_id
            if outer_id == diagnostic.execution_id or acp_host_tool_turn_id(outer_id) is not None:
                return  # No native or peer tool row can use an unanchored Host call ID.
            if diagnostic.outer_tool_call_id_hashed:
                alias = _hashed_codeact_item_id(self.run_id, outer_id, event)
                item_id = next(
                    (
                        item.id
                        for item in self._items.values()
                        if _codeact_item_alias(self.run_id, item.content) == alias
                    ),
                    alias,
                )
            else:
                item_id = _event_item_id(self.run_id, "tool_call", outer_id, event)
            execution = _CodeActExecution(
                tool_item_id=item_id,
                execution_id=diagnostic.execution_id,
                kind=diagnostic.kind,
            )
            self._codeact_executions[key] = execution
        elif (execution := self._codeact_executions.get(key)) is None:
            return
        elif isinstance(diagnostic, CodeActToolCallStartedPayload):
            if diagnostic.nested_tool_call_id in execution.calls:
                return
            execution.total_started += 1
            execution.call_count = execution.total_started
            execution.calls[diagnostic.nested_tool_call_id] = _CodeActCall(
                ordinal=diagnostic.ordinal,
                tool=_codeact_label(diagnostic.canonical_tool_name, 96),
            )
            if len(execution.calls) > _MAX_CODEACT_CALLS:
                last = max(execution.calls, key=lambda call_id: execution.calls[call_id].ordinal)
                del execution.calls[last]
        elif isinstance(diagnostic, CodeActToolCallCompletedPayload):
            call = execution.calls.get(diagnostic.nested_tool_call_id)
            if call is None:
                return
            call.outcome = diagnostic.outcome
            call.duration_ms = diagnostic.duration_ms
            if diagnostic.error_type is not None:
                call.error_type = _codeact_label(diagnostic.error_type, 48)
        else:
            execution.status = diagnostic.status
            execution.duration_ms = diagnostic.duration_ms
            execution.call_count = diagnostic.call_count
            execution.side_effect_uncertain = diagnostic.side_effect_uncertain
            if diagnostic.error_type is not None:
                execution.error_type = _codeact_label(diagnostic.error_type, 48)

        item_key = execution.tool_item_id
        self._flush_item(item_key)
        if (item := self._items.get(item_key)) is not None and execution.owns_tool(item.content.get("toolCallName")):
            self._put(
                item_key,
                "tool_call",
                item.state,
                {**item.content, "codeact": execution.content()},
                at=item.ended_at or _occurred(event),
            )
            if execution.status != "running":
                del self._codeact_executions[key]
        elif execution.status != "running":
            # A peer can finish an invocation without ever emitting its tool row.
            # Keep a bounded tail for rows which arrive after their diagnostics.
            unattached = [key for key, item in self._codeact_executions.items() if item.status != "running"]
            for old in unattached[:-_MAX_UNATTACHED_CODEACT_EXECUTIONS]:
                del self._codeact_executions[old]

    def _acp_observation(self, event: Mapping[str, object], name: str, value: dict[str, JsonValue]) -> Item | None:
        scope = event.get("subagentRunId")
        if name == "a13n.acp.session_message_chunk":
            name = "a13n.acp.session_message"
        if name == "a13n.acp.plan":
            subject = value.get("planId")
        elif name == "a13n.acp.subagent":
            subject = value.get("sessionId")
        elif name == "a13n.acp.session_message":
            subject = value.get("messageId")
        elif name in {"a13n.acp.usage", "a13n.acp.usage_report"}:
            subject = None
        else:
            return None
        key = item_id(self.run_id, "observation", json.dumps([scope, name, subject]))
        previous = self._items.get(key)
        base = previous.content.get("value") if previous else None
        if not isinstance(base, dict):
            base = {}
        if name == "a13n.acp.usage":
            # Occupancy is replaced or cleared independently of cumulative cost.
            if value.get("cleared") is True:
                value = {**({"cost": base["cost"]} if "cost" in base else {}), **value}
            else:
                has_occupancy = "used" in value and "size" in value
                value = {**base, **value}
                if has_occupancy:
                    value.pop("cleared", None)
        elif name in {"a13n.acp.subagent", "a13n.acp.session_message", "a13n.acp.usage_report"}:
            value = {**base, **value}
            if isinstance(delta := value.pop("textDelta", None), str):
                value["text"] = (str(value.get("text", "")) + delta)[: MAX_OBSERVATION_BYTES // 2]
        if not (self.full_content or self.retain_content) and _json_size(value) > MAX_OBSERVATION_BYTES:
            value = {
                "omitted": True,
                **{field: value[field] for field in ("planId", "sessionId", "messageId") if field in value},
            }
        content: dict[str, JsonValue] = {"name": name, "value": value}
        if isinstance(scope, str):
            content["subagentRunId"] = scope
        if isinstance(acp_session := event.get("acpSessionId"), str):
            content["acpSessionId"] = acp_session
        return self._put(key, "observation", "completed", content, at=_occurred(event))

    def _citations(self, event: Mapping[str, object], value: dict[str, JsonValue]) -> Item | None:
        message_id, additions = value.get("message_id"), value.get("citations")
        if not isinstance(message_id, str) or not isinstance(additions, list):
            return None
        key = _event_item_id(self.run_id, "text_message", message_id, event)
        self._flush_item(key)
        previous = self._items.get(key)
        if previous is None or previous.content.get("role") != "assistant":
            return None
        content = previous.content
        text, existing = content.get("text"), content.get("citations")
        existing = existing if isinstance(existing, list) else []
        supplied = additions if value.get("replace") is True else [*existing, *additions]
        citations = project_citations(supplied, text_length=len(text) if isinstance(text, str) else 0)
        stored = [citation.model_dump(mode="json") for citation in citations]
        if stored == existing:
            return None
        self._remember(key)
        self._items[key] = previous.model_copy(
            update={"last_stream_id": str(self.position), "content": {**content, "citations": stored}}
        )
        self.changed.add(key)
        self._full_changed.add(key)
        self._checkpoint_changed.add(key)
        return self._items[key]

    def clear_progress(self, key: str) -> None:
        if key in self._progress:
            if key in self._items:
                self._remember(key)
                self.changed.add(key)
                self._full_changed.add(key)
            del self._progress[key]

    def _observe_progress(self, event: dict[str, Any]) -> Item | None:
        try:
            progress = ToolProgressPayload.model_validate(event["value"]["event"]["payload"], strict=True)
        except (KeyError, TypeError, ValidationError):
            return None
        scope = event.get("subagentRunId")
        call_id = progress.tool_call_id
        key = item_id(self.run_id, "tool_call", f"{scope}:{call_id}" if scope else call_id)
        item = self._items.get(key)
        if item is None or item.state != "in_progress":
            return None
        self._remember(key)
        self._progress[key] = progress
        self.changed.add(key)
        self._full_changed.add(key)
        return item

    def _tool_observation(
        self, event: Mapping[str, object], value: dict[str, Any], original: HarnessStreamEvent[Any] | None
    ) -> Item | None:
        name, part = event.get("name"), value.get("part")
        native = isinstance(part, dict) and part.get("part_kind") in {"builtin-tool-call", "builtin-tool-return"}
        result = not native and name in {"a13n.pydantic_ai.function_tool_result", "a13n.pydantic_ai.output_tool_result"}
        supplement = name in {
            "a13n.filesystem.edit_applied",
            "a13n.harness-ui.host_locations",
            "a13n.tool_images",
            "a13n.harness-ui.tool_images",
            "a13n.harness-ui.mcp_apps",
            "a13n.mcp_apps",
        }
        source = part if native or result else value if supplement else None
        if not isinstance(source, dict) or not isinstance(call_id := source.get("tool_call_id"), str):
            return None
        scope = event.get("subagentRunId")
        provider = str(source.get("provider_name") or "provider") if native else None
        identity = f"native:{provider}:{call_id}" if native else call_id
        key = item_id(self.run_id, "tool_call", f"{scope}:{identity}" if scope else identity)
        self._flush_item(key)
        previous = self._items.get(key)
        content = dict(previous.content) if previous is not None else {}
        content["toolCallId"] = call_id
        if isinstance(scope, str):
            content["subagentRunId"] = scope
        if provider:
            content["provider"] = provider
        if "tool_name" in source:
            content["toolCallName"] = source["tool_name"]
        group = self.response_groups.get(str(scope or "root"))
        if group is not None:
            content.setdefault("responseGroup", group)
        state: ItemState = "in_progress" if previous is None else previous.state
        if supplement:
            if name == "a13n.filesystem.edit_applied":
                content["applied_edit"] = {key: source.get(key) for key in ("alias", "file_path", "before", "after")}
            elif name == "a13n.harness-ui.host_locations":
                content["host_locations"] = source.get("host_locations", [])
            elif name in {"a13n.tool_images", "a13n.harness-ui.tool_images"}:
                content["tool_images"] = source.get("images", [])
                content["tool_image_unavailable"] = source.get("unavailable", False)
            else:
                content["mcp_apps"] = source.get("apps", [])
        elif source.get("part_kind") == "builtin-tool-call":
            args = source.get("args")
            self._bounded(
                content,
                "arguments",
                args if isinstance(args, str) else json.dumps(args, ensure_ascii=False, separators=(",", ":")),
            )
            content["arguments_complete"] = True
        else:
            result_value = source.get("content")
            if self.full_content or self.retain_content or _json_size(result_value) <= MAX_FIELD_CHARS:
                content["value"] = result_value
            else:
                content["truncated"] = True
            outcome = source.get("outcome")
            retry = source.get("part_kind") == "retry-prompt" or outcome == "retried"
            if result and outcome is None and not retry:
                if (fallback := _source_tool_outcome(original, event, call_id)) is not None:
                    outcome, retry = fallback
            content["outcome"], content["retry"] = outcome, retry
            state = "failed" if retry or outcome in ("failed", "denied", "interrupted") else "completed"
            if result:
                if state == "failed":
                    content["failure"] = _tool_failure(result_value)
                else:
                    content.pop("failure", None)
        return self._put(key, "tool_call", state, content, at=_occurred(event))

    def _arguments(self, event: dict[str, Any], stream: JsonValue, text: str) -> Item:
        """Consecutive argument deltas of one tool-call part fold into one observation: the first delta's, with the
        argument text of all of them and the first one's time."""
        held = self.arguments
        if held is not None and held.stream == stream and held.sequence == self.sequence - 1:
            if held.event is not None:
                extend(held.event, text)
                # JSON escapes character by character, so the value grows by the escaped text alone.
                held.size += _json_size(text) - 2
        else:
            event = copy.deepcopy(event)
            key = item_id(self.run_id, "observation", f"{self.attempt}:{self.sequence}")
            held = self.arguments = _Arguments(stream, key, _occurred(event), 0, event, _json_size(event["value"]))
        held.sequence = self.sequence
        if not self.retain_content and held.size > MAX_OBSERVATION_BYTES:
            held.event = None
        value = copy.deepcopy(held.event["value"]) if held.event is not None else _OMITTED
        content: dict[str, JsonValue] = {"name": _PART_DELTA, "value": value}
        if "subagentRunId" in event:
            content["subagentRunId"] = cast(JsonValue, event["subagentRunId"])
        return self._put(held.key, "observation", "completed", content, at=held.at)

    def _put(
        self,
        key: str,
        kind: ItemKind,
        state: ItemState,
        content: dict[str, JsonValue],
        *,
        at: datetime,
    ) -> Item:
        self._remember(key)
        if state != "in_progress":
            self._progress.pop(key, None)
        position = str(self.position)
        previous = self._items.get(key)
        if previous is None:
            ordinal, self.next = self.next, self.next + 1
        else:
            ordinal = previous.ordinal
        self._items[key] = Item(
            id=key,
            ordinal=ordinal,
            kind=kind,
            state=state,
            first_stream_id=previous.first_stream_id if previous is not None else position,
            last_stream_id=position,
            started_at=previous.started_at if previous is not None else at,
            ended_at=at if state in _FINISHED else None,
            content=content,
        )
        self.changed.add(key)
        self._full_changed.add(key)
        self._checkpoint_changed.add(key)
        return self._items[key]
