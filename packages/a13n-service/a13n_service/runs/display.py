"""Service-owned immutable display pages and mutable checkpoint tail."""

from collections.abc import Collection, Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any

from a13n_harness import HarnessEvent, HarnessExtensionEvent, HarnessStreamEvent
from a13n_stream_protocol.display import (
    FRAGMENTS,
    MAX_FIELD_CHARS,
    MAX_OBSERVATION_BYTES,
    DisplayContinuation,
    Item,
    ItemKind,
    ItemPatch,
    ItemState,
    Observed,
    StreamPosition,
    bounded_live_item,
    extend,
    fragment,
    item_id,
    open_tool_calls,
)
from a13n_stream_protocol.display import (
    DisplayFold as SemanticDisplayFold,
)
from a13n_stream_protocol.fragments import fragment_custom_event
from a13n_stream_protocol.realtime import transcript_event
from pydantic import BaseModel, ConfigDict, Field, JsonValue
from pydantic_ai.messages import PartStartEvent, RealtimeTurnCompleteEvent, SpeechPart

from a13n_service.runs.contents import ContentObject
from a13n_service.runs.realtime_transcript import LiveTranscripts
from a13n_service.runs.search import SearchState

# Re-export existing Service imports while keeping the semantic contract shared.
__all__ = [
    "FRAGMENTS",
    "MAX_FIELD_CHARS",
    "MAX_OBSERVATION_BYTES",
    "DisplayFold",
    "Item",
    "ItemKind",
    "ItemPatch",
    "ItemState",
    "Observed",
    "Page",
    "Snapshot",
    "StreamPosition",
    "Tail",
    "extend",
    "fragment",
    "item_id",
    "open_tool_calls",
]


class Tail(BaseModel):
    """The items of a run's display not in a page at one checkpoint, and the stream position the display covers."""

    model_config = ConfigDict(extra="forbid")
    # The ordinal of the first item, or of the next one when there is none: every earlier item is in a page.
    first: int = Field(default=1, ge=1)
    items: list[Item] = Field(default_factory=list)
    position: StreamPosition = StreamPosition(attempt=0, sequence=0)
    # Optional Redis resume hint; attempts without confirmed writes have none.
    resume_after: str | None = None
    continuation: DisplayContinuation | None = None
    refs: tuple[ContentObject, ...] = ()
    continuation_ref: ContentObject | None = None
    search: SearchState | None = None


class Page(BaseModel):
    """Consecutive final items of a run's display, written once."""

    model_config = ConfigDict(extra="forbid")
    items: list[Item]
    refs: tuple[ContentObject, ...] = ()


@dataclass(frozen=True, slots=True)
class Snapshot:
    """What one checkpoint writes of the display: the pages it filled and the tail after them."""

    pages: list[Page]
    tail: Tail


def _size(item: Item) -> int:
    return len(item.model_dump_json().encode("utf-8"))


class DisplayFold(SemanticDisplayFold):
    """Add Service page selection and retirement to the shared semantic fold."""

    def __init__(
        self,
        run_id: str,
        tail: Tail,
        *,
        attempt: int,
        page_items: int,
        page_bytes: int,
        memory_ids: Mapping[str, str] | None = None,
        group_live_user_speech: bool = False,
    ):
        super().__init__(
            run_id,
            tail.items,
            attempt=attempt,
            first=tail.first,
            continuation=tail.continuation if tail.position.attempt == attempt else None,
            retain_content=True,
        )
        self.memory_ids = memory_ids or {}
        # Parser identities reset on takeover; memory delivery evidence belongs to the same Service Run.
        if tail.continuation is not None and tail.continuation.run_id == run_id:
            self.memory_sources = tail.continuation.memory_sources.copy()
        self.first = tail.first
        self.page_items, self.page_bytes = page_items, page_bytes
        self.paged: set[str] = set()
        self.sizes: dict[str, int] = {}
        self.revisable_speech: int | None = None
        self.live_transcripts = LiveTranscripts(group_user_speech=True) if group_live_user_speech else None

    def events(self, source: HarnessStreamEvent[Any]) -> list[dict[str, Any]]:
        if isinstance(source, HarnessEvent):
            event = source.event
            if isinstance(event, RealtimeTurnCompleteEvent):
                self.revisable_speech = None
            elif (
                self.revisable_speech is None
                and isinstance(event, PartStartEvent)
                and isinstance(event.part, SpeechPart)
                and (event.part.speaker == "assistant" or self.live_transcripts is not None)
            ):
                # Native speech can be revised or grouped until the exchange settles.
                self.revisable_speech = self.next
            if self.live_transcripts is not None and source.run_id == (self.observer.run_id or source.run_id):
                update = self.live_transcripts.observe(source)
                if update is not None and update["role"] == "user":
                    frames = fragment_custom_event(
                        transcript_event(source, update),
                        identity=f"{source.thread_id}:{source.run_id}:{source.sequence}:0",
                    )
                    return [frame.model_dump(mode="json", by_alias=True) for frame in frames]
        if isinstance(source, HarnessEvent) and isinstance(source.event, HarnessExtensionEvent):
            event = source.event
            if (
                event.kind == "context"
                and isinstance(event.payload, dict)
                and event.payload.get("type") in {"memory_recall", "memory_context"}
                and source.run_id == (self.observer.run_id or source.run_id)
            ):
                memories = event.payload.get("memories")
                if isinstance(memories, list):
                    payload = {
                        **event.payload,
                        "memories": [
                            {**memory, "memory_id": self.memory_ids.get(str(memory.get("memory")))}
                            if isinstance(memory, dict)
                            else memory
                            for memory in memories
                        ],
                    }
                    source = replace(source, event=event.model_copy(update={"payload": payload}))
        return super().events(source)

    def close_realtime_tools(self, decisions: Mapping[str, bool | None], dispatched: set[str]) -> None:
        for key, current in self.items.items():
            call_id = current.content.get("toolCallId")
            if current.kind != "tool_call" or "subagentRunId" in current.content or not isinstance(call_id, str):
                continue
            if decisions.get(call_id) is False:
                state, outcome = "failed", "denied"
            elif current.state in {"in_progress", "interrupted"} or current.content.get("outcome") == "interrupted":
                state = "interrupted"
                outcome = "interrupted" if call_id in dispatched or current.content.get("provider") else "expired"
            else:
                continue
            self.items[key] = current.model_copy(
                update={"state": state, "content": {**current.content, "outcome": outcome}}
            )
            self.changed.add(key)

    def interrupt(self, open_calls: Collection[str] = ()) -> None:
        """Host terminal/retry policy, separate from pure checkpoint capture."""
        self.revisable_speech = None
        self.open_request_items.clear()
        kept = {item_id(self.run_id, "tool_call", call) for call in open_calls}
        for key, item in self.items.items():
            if item.state in {"in_progress", "waiting"} and key not in kept:
                self.items[key] = item.model_copy(update={"state": "interrupted"})
                self.clear_progress(key)
                self.changed.add(key)

    def snapshot(self) -> Snapshot:
        """Freeze active continuation and page only the immutable prefix; do not close active blocks."""
        for key in self.changed & self.items.keys():
            self.sizes[key] = _size(self.items[key])
        self.changed.clear()
        frozen = self.export()
        items = frozen.items
        pages: list[Page] = []
        open_items = {key for keys in self.open_request_items.values() for key in keys}
        start, size = 0, 0
        for end, item in enumerate(items, 1):
            if self.revisable_speech is not None and item.ordinal >= self.revisable_speech:
                break
            if (
                item.state in {"in_progress", "waiting"}
                or item.id in open_items
                or (
                    self.arguments is not None
                    and item.id == self.arguments.key
                    and self.arguments.sequence == self.sequence
                )
            ):
                break
            size += self.sizes[item.id]
            if end - start == self.page_items or size >= self.page_bytes:
                pages.append(Page(items=items[start:end]))
                start, size = end, 0
        return Snapshot(
            pages,
            Tail(
                first=self.first + start,
                items=items[start:],
                position=self.position,
                continuation=frozen.continuation,
            ),
        )

    def pending(self, snapshot: Snapshot) -> Snapshot:
        """Drop pages an earlier frozen boundary published while production advanced."""
        return Snapshot(
            pages=[page for page in snapshot.pages if page.items[-1].ordinal >= self.first],
            tail=snapshot.tail,
        )

    def committed(self, snapshot: Snapshot) -> None:
        """The snapshot's pages were committed: their items leave the tail for good."""
        for page in snapshot.pages:
            for item in page.items:
                del self.items[item.id], self.sizes[item.id]
                self.paged.add(item.id)
        self.first = snapshot.tail.first

    def patch_item(self, key: str) -> Item:
        return bounded_live_item(super().patch_item(key))

    def _put(self, key: str, kind: ItemKind, state: ItemState, content: dict[str, JsonValue], *, at: datetime) -> Item:
        if key in self.paged:
            raise RuntimeError("An event changed a display item that is already in a page")
        return super()._put(key, kind, state, content, at=at)
