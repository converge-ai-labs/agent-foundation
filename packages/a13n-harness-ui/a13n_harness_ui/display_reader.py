"""Exact-source display windows, migration, and authorized field hydration."""

from __future__ import annotations

import asyncio
from base64 import b64decode, urlsafe_b64encode
from bisect import bisect_left, bisect_right
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from shutil import disk_usage
from typing import TYPE_CHECKING, Literal

from a13n_logging import get_logger
from a13n_stream_protocol.display import Item, StreamPosition
from anyio import Event, move_on_after, sleep, to_process, to_thread
from pydantic import BaseModel, ConfigDict, Field, JsonValue, ValidationError
from pydantic_ai.messages import ModelResponse

from a13n_harness_ui import __version__
from a13n_harness_ui.app_cards import APP_CARD_EVENT, parse_app_card
from a13n_harness_ui.display_history import DisplayHistory, import_display_history
from a13n_harness_ui.errors import HarnessUiError, ObjectIntegrityError, StoreConflictError, ThreadError
from a13n_harness_ui.guest_tool_privacy import guest_item, private_tool_payload
from a13n_harness_ui.question_receipts import QUESTION_RECEIPTS_KEY, question_receipts_from_metadata
from a13n_harness_ui.storage.child_display import child_history, read_child_outcome
from a13n_harness_ui.storage.continuations import (
    ContinuationDisplay,
    ContinuationDisplayV2,
    ContinuationPayload,
    DisplayPayload,
    read_display_payload,
    write_display_payload,
)
from a13n_harness_ui.storage.contracts import (
    ChildExecutionHead,
    ReferencedContinuation,
    StoredChildCheckpoint,
    StoredThreadInitialState,
    Thread,
)
from a13n_harness_ui.storage.display import DisplayArchive
from a13n_harness_ui.storage.display_index import DisplayHeader
from a13n_harness_ui.storage.display_pages import (
    SCOPE_FIELDS,
    DisplayField,
    DisplayPage,
    DisplayTurn,
    read_page,
    read_value,
    scope_preview,
)
from a13n_harness_ui.storage.layout import StorageLayout
from a13n_harness_ui.storage.legacy_window import LegacyWindow, LegacyWindows
from a13n_harness_ui.storage.objects import ImmutableObjectStore, ObjectKind, ObjectRef
from a13n_harness_ui.storage.ownership import OwnershipLocks

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from a13n_harness import HarnessState

    from a13n_harness_ui.settings import StorageSettings
    from a13n_harness_ui.storage.runtime import LocalStore

_MAX_WINDOW = 128
_OWNER_CONVERSATION = (512, 8, 512 * 1024)
_GUEST_CONVERSATION = (256, 4, 256 * 1024)
_GUEST_CONVERSATION_FIELD_READS = 64
_MIGRATION_WORKER = "display-sidecar-background"
_MIN_FREE_BYTES = 512 * 1024 * 1024
_LOGGER = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class DisplayAccess:
    """Host authorization admission; guest presentation remains enforced by the reader."""

    authorize: Callable[[str], Awaitable[None]]
    guest: bool = False


class DisplayWindow(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    items: tuple[Item, ...]
    turns: tuple[DisplayTurn, ...]
    earlier_cursor: str | None = None
    later_cursor: str | None = None
    position: StreamPosition
    continuation_id: str
    completion_version: int


class DisplayValue(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    id: str
    media_type: Literal["text/plain", "application/json"]
    value: JsonValue
    truncated: bool = False


class _Cursor(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    thread_id: str
    source_id: str
    direction: Literal["earlier", "later"]
    boundary: int = Field(ge=1)

    def encode(self) -> str:
        return urlsafe_b64encode(self.model_dump_json().encode()).decode().rstrip("=")

    @classmethod
    def parse(cls, value: str, thread_id: str, source_id: str) -> _Cursor:
        if len(value) <= 1024:
            try:
                cursor = cls.model_validate_json(
                    b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True)
                )
                if cursor.thread_id == thread_id and cursor.source_id == source_id:
                    return cursor
            except (ValidationError, ValueError):
                pass
        raise ThreadError("Cursor belongs to another history or is invalid.", code="thread_history_cursor_mismatch")


def _changed() -> ThreadError:
    return ThreadError("The selected history changed.", code="thread_history_continuation_changed")


def _missing() -> ThreadError:
    return ThreadError("Display item or content is unavailable.", code="display_content_missing")


def _header(thread: Thread, composition: ObjectRef | None, state: HarnessState | None) -> DisplayHeader:
    latest = empty = None
    if state is not None:
        messages = state.message_history
        empty = not messages
        latest = next(
            (
                value.usage.total_tokens
                for value in reversed(messages)
                if isinstance(value, ModelResponse) and value.usage.total_tokens > 0
            ),
            None,
        )
    return DisplayHeader(
        run_composition=composition,
        latest_request_tokens=latest,
        context_empty=empty,
        title_head=thread.excerpt.first_input,
        title_tail=thread.excerpt.latest_reply,
    )


async def context_header(store: LocalStore, thread: Thread) -> DisplayHeader:
    """Resolve only native context accounting, independent of transcript materialization."""
    reference = thread.continuation
    if reference is None:
        return _header(thread, None, None)
    source_id = reference.logical_digest
    header = await store.display_index.read_header(thread.thread_id, source_id)
    if header is not None and header.context_empty is not None:
        return header
    native = await store.read_continuation(thread.thread_id, reference)
    header = await to_thread.run_sync(_header, thread, native.run_composition, native.harness_state)
    await store.display_index.select(thread.thread_id, source_id, header)
    return header


def _hidden(item: Item) -> bool:
    meta = item.content.get("metadata")
    return isinstance(meta, dict) and (
        meta.get("display") is False or meta.get("source_id") == "tool_execution.completion"
    )


def _public(item: Item) -> Item:
    content = {
        key: value
        for key, value in item.content.items()
        if key not in {"entry", "turn", "response_state"} and not key.startswith("a13n.")
    }
    if (run_id := item.content.get("a13n.failure_run_id")) is not None:
        content["runId"] = run_id
    if (target := item.content.get("a13n.failure_target")) is not None:
        content["target"] = target
    return item.model_copy(update={"content": content})


async def _root_display(
    objects: ImmutableObjectStore, ref: ObjectRef, thread_id: str
) -> tuple[ObjectRef, ContinuationDisplayV2 | DisplayArchive, HarnessState | None]:
    stored = (await objects.read_model(ref, ContinuationPayload)).root
    if isinstance(stored, ReferencedContinuation):
        display = await read_display_payload(objects, stored)
        if isinstance(display, ContinuationDisplayV2):
            return stored.run_composition, display, None
        if isinstance(display, ContinuationDisplay):
            return (
                stored.run_composition,
                display.archive.model_copy(update={"sealed_prefixes": display.sealed_prefixes}),
                None,
            )
        from a13n_harness_ui.storage.continuations import read_continuation

        state = (await read_continuation(objects, ref)).harness_state
        history = None
    else:
        state = stored.harness_state
        history = await to_thread.run_sync(lambda: stored.display_history)
    if state.thread_id != thread_id:
        raise ObjectIntegrityError("Display state belongs to another Thread.", code="object_payload_incompatible")
    if history is None:
        history = await to_thread.run_sync(lambda: import_display_history(state.message_history))
    return stored.run_composition, DisplayArchive(tail=history), state


def _build_sidecar(
    settings: StorageSettings, ref: ObjectRef, thread_id: str
) -> tuple[ObjectRef, ObjectRef | None, int]:
    """Process entry point. Only immutable objects cross the filesystem boundary."""
    objects = ImmutableObjectStore(StorageLayout.from_root(settings.data_root), settings, producer_release=__version__)

    async def build() -> tuple[ObjectRef, ObjectRef | None, int]:
        composition, source, _ = await _root_display(objects, ref, thread_id)
        sidecar = None
        if isinstance(source, DisplayArchive):
            sidecar, _ = await write_display_payload(objects, source, checkpoint_id=ref.logical_digest)
        return composition, sidecar, objects.take_count_delta()

    try:
        return asyncio.run(build())
    except HarnessUiError as exc:
        # Host exceptions have required keyword-only arguments and cannot be
        # reconstructed by a process pool. Keep diagnostics free of payloads.
        raise ValueError(exc.code) from None


class DisplayReader:
    def __init__(self, store: LocalStore) -> None:
        self._store = store
        self._locks = OwnershipLocks(store.layout.root / "display-materialization-locks")
        self._legacy = LegacyWindows(store.objects)
        self._requested: dict[str, None] = {}
        self._active: set[str] = set()
        self._migration_wakeup = Event()

    async def source(self, thread: Thread) -> tuple[str, ObjectRef, ChildExecutionHead | None]:
        child = (
            await self._store.child_executions.latest_checkpoint_for_child(thread.thread_id)
            if thread.parent_thread_id is not None
            else None
        )
        if child is not None and child.outcome is not None:
            return child.outcome.display.logical_digest, child.outcome.display, child
        ref = child.selected_checkpoint if child else thread.continuation
        return (
            (ref.logical_digest, ref, child)
            if ref is not None
            else (
                f"initial:{thread.initial_state.logical_digest}",
                thread.initial_state,
                None,
            )
        )

    async def child_transcript(self, head: ChildExecutionHead) -> DisplayHistory:
        """Read legacy native-message coordinates; child UI uses retained activities."""
        checkpoint = await self._store.read_child_checkpoint(head)
        if checkpoint.child_thread_id != head.child_thread_id or checkpoint.execution_id != head.execution_id:
            raise ThreadError("Child checkpoint identity is invalid.", code="thread_continuation_incompatible")

        def project() -> DisplayHistory:
            messages = checkpoint.harness_state.message_history
            display = import_display_history(messages)
            if checkpoint.terminal and head.status == "succeeded":
                final = next(
                    (i for i in range(len(messages) - 1, -1, -1) if isinstance(messages[i], ModelResponse)), None
                )
                if final is not None:
                    return display.model_copy(update={"completed": (*display.completed, f"import:{final}")})
            return display

        return await to_thread.run_sync(project)

    async def _require_current(
        self, thread_id: str, source_id: str
    ) -> tuple[Thread, ObjectRef, ChildExecutionHead | None]:
        thread = await self._store.threads.get(thread_id)
        if thread is None:
            raise ThreadError("Thread does not exist.", code="thread_missing")
        selected, ref, child = await self.source(thread)
        if selected != source_id:
            raise _changed()
        return thread, ref, child

    async def _sidecar(self, thread_id: str, source_id: str) -> ContinuationDisplayV2 | None:
        ref = await self._store.display_index.sidecar(thread_id, source_id)
        if ref is None:
            return None
        try:
            return await self._read_owned_display(ref, source_id)
        except ObjectIntegrityError:
            await self._store.display_index.revoke_sidecar(thread_id, source_id, ref.logical_digest)
            return None

    async def _read_owned_display(self, ref: ObjectRef, owner: str) -> ContinuationDisplayV2:
        payload = (await self._store.objects.read_model(ref, DisplayPayload)).root
        if not isinstance(payload, ContinuationDisplayV2) or payload.checkpoint_id != owner:
            raise ObjectIntegrityError("Display belongs to another source.", code="object_payload_incompatible")
        return payload

    @asynccontextmanager
    async def selected(self, thread_id: str, source_id: str) -> AsyncIterator[tuple[int, ContinuationDisplayV2]]:
        async with self._selection(thread_id, source_id, window=False) as (version, display):
            assert isinstance(display, ContinuationDisplayV2)
            yield version, display

    @asynccontextmanager
    async def _selection(
        self, thread_id: str, source_id: str, *, window: bool
    ) -> AsyncIterator[tuple[int, ContinuationDisplayV2 | LegacyWindow]]:
        sidecar = None
        index = self._store.display_index
        try:
            selection = await index.current(thread_id, source_id)
            if selection is None:
                raise ThreadError("Thread does not exist.", code="thread_missing")
            if selection.source_id != source_id:
                raise _changed()
            sidecar = selection.sidecar
            display = None
            if sidecar is not None:
                try:
                    display = await self._read_owned_display(sidecar, source_id)
                except ObjectIntegrityError:
                    await index.revoke_sidecar(thread_id, source_id, sidecar.logical_digest)
                    sidecar = None
            elif selection.continuation_version is not None:
                ref = ObjectRef(
                    object_kind=ObjectKind.continuation,
                    object_schema_version=selection.continuation_version,
                    logical_digest=source_id,
                )
                stored = (await self._store.objects.read_model(ref, ContinuationPayload)).root
                if isinstance(stored, ReferencedContinuation):
                    payload = await read_display_payload(self._store.objects, stored)
                    if isinstance(payload, ContinuationDisplayV2):
                        display = payload
                    elif window and isinstance(payload, ContinuationDisplay):
                        self.request_materialization(thread_id)
                        display = await self._legacy.open(payload.archive)
                elif window and (history := await to_thread.run_sync(lambda: stored.display_history)) is not None:
                    if stored.harness_state.thread_id != thread_id:
                        raise ObjectIntegrityError(
                            "Display state belongs to another Thread.", code="object_payload_incompatible"
                        )
                    self.request_materialization(thread_id)
                    display = await self._legacy.open(DisplayArchive(tail=history))
            if display is None:
                thread, ref, child = await self._require_current(thread_id, source_id)
                display = await self._load(thread, source_id, ref, child)
                if display.checkpoint_id == source_id:
                    sidecar = await index.sidecar(thread_id, source_id)
            yield selection.completion_version, display
        except (ObjectIntegrityError, StoreConflictError) as exc:
            if isinstance(exc, ObjectIntegrityError) and sidecar is not None:
                await index.revoke_sidecar(thread_id, source_id, sidecar.logical_digest)
            selection = await index.current(thread_id, source_id)
            if selection is None or selection.source_id != source_id:
                raise _changed() from None
            raise

    async def _load(
        self,
        thread: Thread,
        source_id: str,
        ref: ObjectRef,
        child: ChildExecutionHead | None,
    ) -> ContinuationDisplayV2:
        if (sidecar := await self._sidecar(thread.thread_id, source_id)) is not None:
            return sidecar
        objects = self._store.objects
        archive = None
        state = None
        composition = None
        if child is not None:
            if child.detail_expired:
                display = await read_child_outcome(objects, ref, child.execution_id)
                return display
            checkpoint = await objects.read_model(ref, StoredChildCheckpoint)
            if checkpoint.child_thread_id != thread.thread_id or checkpoint.execution_id != child.execution_id:
                raise ObjectIntegrityError(
                    "Child display belongs to another execution.", code="object_payload_incompatible"
                )
            composition = checkpoint.run_composition
            if checkpoint.display_ref is not None and checkpoint.display_checkpoint_id is not None:
                return await self._read_owned_display(checkpoint.display_ref, checkpoint.display_checkpoint_id)
            state = checkpoint.harness_state
            archive = DisplayArchive(
                tail=child_history(checkpoint.display, checkpoint.child_run_id, checkpoint.created_at)
            )
        elif thread.continuation is not None:
            composition, source, state = await _root_display(objects, ref, thread.thread_id)
            if isinstance(source, ContinuationDisplayV2):
                return source
            archive = source
        else:
            initial = await objects.read_model(ref, StoredThreadInitialState)
            state = initial.harness_state
        if state is not None and state.thread_id != thread.thread_id:
            raise ObjectIntegrityError("Display state belongs to another Thread.", code="object_payload_incompatible")

        # The OS lock covers competing Apps for this exact immutable source. A
        # background worker skips a source with foreground work already in flight.
        key = f"{thread.thread_id}:{source_id}"
        while not await self._locks.acquire(key, allow_owned=False):
            await sleep(0.05)
            if (sidecar := await self._sidecar(thread.thread_id, source_id)) is not None:
                return sidecar
            await self._require_current(thread.thread_id, source_id)
        try:
            if (sidecar := await self._sidecar(thread.thread_id, source_id)) is not None:
                return sidecar
            await self._require_current(thread.thread_id, source_id)
            if archive is None:
                history = await to_thread.run_sync(
                    lambda: import_display_history(state.message_history) if state else DisplayHistory()
                )
                archive = DisplayArchive(tail=history)
            display_ref, display = await write_display_payload(objects, archive, checkpoint_id=source_id)
            header = await to_thread.run_sync(_header, thread, composition, state)
            await self._index(thread, source_id, header, display_ref)
            return display
        finally:
            await self._locks.release(key)

    async def _index(
        self,
        thread: Thread,
        source_id: str,
        header: DisplayHeader,
        sidecar: ObjectRef | None = None,
    ) -> None:
        index = self._store.display_index
        if not await index.select(
            thread.thread_id, source_id, header.model_copy(update={"materialization_checked": True}), sidecar
        ):
            raise _changed()

    async def materialize(self, thread_id: str, source_id: str) -> None:
        """Warm the same sidecar used by the window reader and legacy adapter."""
        async with self.selected(thread_id, source_id):
            pass

    def request_materialization(self, thread_id: str) -> None:
        """Prioritize an opened thread without blocking the old conversation API."""
        self._requested[thread_id] = None
        if len(self._requested) > 128:
            self._requested.pop(next(iter(self._requested)))
        self._migration_wakeup.set()

    async def wait_for_migration(self, timeout: float) -> None:
        wakeup = self._migration_wakeup
        with move_on_after(timeout):
            await wakeup.wait()
        if self._migration_wakeup is wakeup:
            self._migration_wakeup = Event()

    async def migrate_next(self, slot: int = 0) -> bool:
        """Share a bounded number of background slots across Apps on this root."""
        worker = f"{_MIGRATION_WORKER}:{slot}" if slot else _MIGRATION_WORKER
        if not await self._locks.acquire(worker, allow_owned=False):
            return False
        try:
            if (await to_thread.run_sync(disk_usage, self._store.layout.root)).free < _MIN_FREE_BYTES:
                return False
            requested = tuple(self._requested)
            jobs = await self._store.display_index.newest_missing(preferred=requested)
            if not jobs:
                for thread_id in requested:
                    self._requested.pop(thread_id, None)
            for thread_id, source_id in jobs:
                key = f"{thread_id}:{source_id}"
                if key in self._active or not await self._locks.acquire(key, allow_owned=False):
                    continue
                self._active.add(key)
                self._requested.pop(thread_id, None)
                try:
                    thread, ref, _ = await self._require_current(thread_id, source_id)
                    if await self._store.display_index.sidecar(thread_id, source_id) is not None:
                        continue
                    composition, sidecar, delta = await to_process.run_sync(
                        _build_sidecar, self._store.settings, ref, thread_id, cancellable=True
                    )
                    self._store.objects.record_publications(delta)
                    await self._index(thread, source_id, _header(thread, composition, None), sidecar)
                    return True
                except (ThreadError, StoreConflictError, ObjectIntegrityError, ValueError) as exc:
                    _LOGGER.debug(
                        "Display materialization skipped",
                        extra={"thread_id": thread_id, "error_type": type(exc).__name__},
                    )
                finally:
                    self._active.discard(key)
                    await self._locks.release(key)
            return False
        finally:
            await self._locks.release(worker)

    @staticmethod
    def _guest_fields(page: DisplayPage, item: Item) -> tuple[DisplayField, ...] | None:
        fields = page.fields.get(item.id, ())
        if (
            _hidden(item)
            or SCOPE_FIELDS.intersection(item.content)
            or any(edge.field in SCOPE_FIELDS for edge in fields)
            or item.content.get("a13n.legacy_tool_result")
        ):
            return None
        policy_fields = {"metadata"}
        if item.kind == "tool_call":
            policy_fields.update(
                ("arguments", "value", "result", "result_parts", "applied_edit", "acp", "toolCallName")
            )
        elif item.kind == "observation":
            policy_fields.add("value")
        return tuple(edge for edge in fields if edge.field in policy_fields)

    async def _guest(self, page: DisplayPage, item: Item) -> Item:
        fields = self._guest_fields(page, item)
        if fields is None:
            return item.model_copy(update={"content": {"redacted": True}, "content_refs": {}})
        content = _public(item).content
        # A short preview cannot identify forwarded private tools.
        decision = content.copy()
        for edge in fields:
            decision[edge.field] = await read_value(self._store.objects, edge, item.content_refs.get(edge.field))
        full = item.model_copy(update={"content": decision})
        visible = guest_item(full)
        if visible is None or visible is not full or private_tool_payload(decision.get("applied_edit")):
            return item.model_copy(update={"content": {"redacted": True}, "content_refs": {}})
        for key in ("mcp_apps", "tool_images", "applied_edit"):
            content.pop(key, None)
        if item.kind == "observation":
            content = {key: value for key, value in content.items() if key in {"type", "runId", "target"}}
        return item.model_copy(
            update={
                "content": content,
                "content_refs": {key: value for key, value in item.content_refs.items() if key in content},
            }
        )

    async def _project(self, scope: DisplayAccess, page: DisplayPage, item: Item) -> Item:
        if _hidden(item):
            metadata = item.content.get("metadata")
            if (
                not scope.guest
                and not item.content.get("subagentRunId")
                and isinstance(metadata, dict)
                and metadata.get("source_id") == "tool_execution.completion"
            ):
                for edge in page.fields.get(item.id, ()):
                    if edge.field == "metadata":
                        metadata = await read_value(self._store.objects, edge)
                        break
                if receipts := question_receipts_from_metadata(metadata):
                    return item.model_copy(
                        update={
                            "kind": "observation",
                            "content": {
                                "type": "QUESTION_RECEIPT",
                                "metadata": {
                                    "display": False,
                                    "source_id": "tool_execution.completion",
                                    "harness_ui": {
                                        QUESTION_RECEIPTS_KEY: [receipt.model_dump(mode="json") for receipt in receipts]
                                    },
                                },
                            },
                            "content_refs": {},
                        }
                    )
            return item.model_copy(update={"content": {"redacted": True}, "content_refs": {}})
        if scope.guest:
            return await self._guest(page, item)
        public = _public(item)
        # Older pages may have kept the private edge without an inline scope label.
        for edge in page.fields.get(item.id, ()):
            if edge.field in SCOPE_FIELDS:
                public.content.setdefault(edge.field, scope_preview(edge.ref))
        if item.content.get("name") == APP_CARD_EVENT and (ref := item.content_refs.get("value")) is not None:
            # The bounded card can fit 16 KiB while its event envelope does not.
            for edge in page.fields.get(item.id, ()):
                if edge.field == "value" and (card := parse_app_card(await read_value(self._store.objects, edge, ref))):
                    return public.model_copy(
                        update={
                            "content": {**public.content, "value": {"event": {"card": card.model_dump(mode="json")}}},
                            "content_refs": {
                                field: value for field, value in public.content_refs.items() if field != "value"
                            },
                        }
                    )
        return public

    async def _range(
        self,
        display: ContinuationDisplayV2 | LegacyWindow,
        first: int,
        last: int,
        turns: list[DisplayTurn] | None = None,
    ) -> AsyncIterator[tuple[DisplayPage, Item]]:
        if first > last:
            return
        if isinstance(display, LegacyWindow):
            projected, selected = await to_thread.run_sync(display.read, self._store.objects, first, last)
            if turns is not None:
                turns.extend(selected)
            for page in projected:
                for item in page.items:
                    yield page, item
            return
        pages = display.pages()
        start = bisect_left(pages, first, key=lambda page: page.last_ordinal)
        for pointer in pages[start:]:
            if pointer.first_ordinal > last:
                break
            page = await read_page(self._store.objects, pointer)
            for item in page.items:
                if first <= item.ordinal <= last:
                    yield page, item

    async def _conversation_pages(
        self, display: ContinuationDisplayV2 | LegacyWindow, max_items: int, max_pages: int
    ) -> AsyncIterator[tuple[DisplayPage, tuple[DisplayTurn, ...]]]:
        if isinstance(display, LegacyWindow):
            async for page in display.tail_pages(
                self._store.objects, max(1, display.next_ordinal - max_items), max_pages
            ):
                yield page
            return
        for span in (display.tail, *reversed(display.seals)):
            for pointer in reversed(span.chunks):
                if max_pages == 0:
                    return
                yield await read_page(self._store.objects, pointer), span.turns
                max_pages -= 1

    async def _conversation_window(
        self,
        scope: DisplayAccess,
        thread_id: str,
        envelope: DisplayWindow,
        display: ContinuationDisplayV2 | LegacyWindow,
    ) -> DisplayWindow:
        max_items, max_pages, max_bytes = _GUEST_CONVERSATION if scope.guest else _OWNER_CONVERSATION
        field_reads = _GUEST_CONVERSATION_FIELD_READS
        items: list[Item] = []
        turns: list[DisplayTurn] = []
        entries_bytes = prose_items = prose_bytes = 0

        def finish() -> DisplayWindow:
            return envelope.model_copy(update={"items": tuple(reversed(items)), "turns": tuple(reversed(turns))})

        async for page, page_turns in self._conversation_pages(display, max_items, max_pages):
            for raw in reversed(page.items):
                if scope.guest:
                    field_reads -= len(self._guest_fields(page, raw) or ())
                    if field_reads < 0:
                        return finish()
                value = await self._project(scope, page, raw)
                ordinal = value.ordinal
                index = bisect_right(page_turns, ordinal, key=lambda turn: turn.input_ordinal)
                turn = page_turns[index - 1] if index else None
                if turn is not None and (ordinal >= turn.end_ordinal or (turns and turn.turn_id == turns[-1].turn_id)):
                    turn = None
                if turn is not None and scope.guest:
                    turn = turn.model_copy(update={"preview": "", "output_preview": None})

                # Account for the actual JSON envelope and only serialize each new
                # item and intersecting turn once. The two [] slots remain in the envelope.
                candidate = envelope.model_copy(
                    update={
                        "earlier_cursor": _Cursor(
                            thread_id=thread_id,
                            source_id=envelope.continuation_id,
                            direction="earlier",
                            boundary=ordinal,
                        ).encode()
                        if ordinal > 1
                        else None,
                    }
                )
                added = len(value.model_dump_json().encode()) + bool(items)
                if turn is not None:
                    added += len(turn.model_dump_json().encode()) + bool(turns)
                total = len(candidate.model_dump_json().encode()) + entries_bytes + added
                if items and total > max_bytes:
                    return finish()
                envelope = candidate
                entries_bytes += added
                items.append(value)
                if turn is not None:
                    turns.append(turn)
                if len(items) == max_items or total >= max_bytes or field_reads == 0:
                    return finish()

                content = value.content
                if (
                    value.kind == "text_message"
                    and not _hidden(value)
                    and not content.get("redacted")
                    and not content.get("subagentRunId")
                    and not content.get("acpSessionId")
                ):
                    text = content.get("text")
                    if (isinstance(text, str) and text.strip()) or content.get("input_media") is not None:
                        prose_items += 1
                        if isinstance(text, str):
                            prose_bytes += len(text.encode())
                if (
                    len(turns) >= 3 and ordinal <= turns[2].input_ordinal and (prose_items >= 8 or prose_bytes >= 4096)
                ) or (len(turns) >= 8 and ordinal <= turns[7].input_ordinal):
                    return finish()
        return finish()

    async def read_window(
        self,
        scope: DisplayAccess,
        thread_id: str,
        source_id: str | None,
        *,
        limit: int | None = None,
        window: Literal["raw", "conversation"] = "raw",
        cursor: str | None = None,
        turn_id: str | None = None,
        item: tuple[str, int] | None = None,
    ) -> DisplayWindow:
        await scope.authorize(thread_id)
        targets = (cursor, turn_id, item)
        if (
            (limit is not None and not 1 <= limit <= _MAX_WINDOW)
            or sum(value is not None for value in targets) > 1
            or (window == "conversation" and any(value is not None for value in (*targets, limit)))
        ):
            raise ValueError("Invalid display window selection")
        limit = 64 if limit is None else limit
        if source_id is None:
            thread = await self._store.threads.get(thread_id)
            if thread is None:
                raise ThreadError("Thread does not exist.", code="thread_missing")
            source_id, _, _ = await self.source(thread)
        decoded = _Cursor.parse(cursor, thread_id, source_id) if cursor is not None else None
        async with self._selection(thread_id, source_id, window=turn_id is None) as (completion_version, display):
            if window == "conversation":
                return await self._conversation_window(
                    scope,
                    thread_id,
                    DisplayWindow(
                        items=(),
                        turns=(),
                        position=display.tail.position,
                        continuation_id=source_id,
                        completion_version=completion_version,
                    ),
                    display,
                )
            turns = (
                [turn for span in (*display.seals, display.tail) for turn in span.turns]
                if isinstance(display, ContinuationDisplayV2)
                else []
            )
            count = display.next_ordinal - 1
            last = count
            if decoded is not None:
                if decoded.direction == "earlier":
                    last = min(count, decoded.boundary - 1)
                    first = max(1, last - limit + 1)
                else:
                    first = decoded.boundary + 1
                    last = min(count, first + limit - 1)
            elif turn_id is not None or item is not None:
                if item is not None:
                    _, ordinal = item
                    if not 1 <= ordinal <= count:
                        raise _missing()
                else:
                    turn = next((value for value in turns if value.turn_id == turn_id), None)
                    if turn is None:
                        raise _missing()
                    ordinal = turn.input_ordinal
                first = max(1, min(ordinal - limit // 2, count - limit + 1))
                last = min(count, first + limit - 1)
            else:
                first = max(1, count - limit + 1)
            result = [
                await self._project(scope, page, value)
                async for page, value in self._range(display, first, last, turns)
            ]
            if item is not None and not any((value.id, value.ordinal) == item for value in result):
                raise _missing()
            selected_turns = tuple(
                turn.model_copy(update={"preview": "", "output_preview": None}) if scope.guest else turn
                for turn in turns
                if turn.input_ordinal <= last and turn.end_ordinal > first
            )
            return DisplayWindow(
                items=tuple(result),
                turns=selected_turns,
                earlier_cursor=_Cursor(
                    thread_id=thread_id, source_id=source_id, direction="earlier", boundary=first
                ).encode()
                if first > 1 and result
                else None,
                later_cursor=_Cursor(
                    thread_id=thread_id, source_id=source_id, direction="later", boundary=last
                ).encode()
                if last < count and result
                else None,
                position=display.tail.position,
                continuation_id=source_id,
                completion_version=completion_version,
            )

    async def read_field_content(
        self, scope: DisplayAccess, thread_id: str, source_id: str, item_id: str, ordinal: int, field: str, ref_id: str
    ) -> DisplayValue:
        await scope.authorize(thread_id)
        async with self._selection(thread_id, source_id, window=True) as (_, display):
            async for page, item in self._range(display, ordinal, ordinal):
                if item.id != item_id or _hidden(item):
                    break
                ref = item.content_refs.get(field)
                if ref is None or ref.id != ref_id:
                    break
                if scope.guest and field not in (await self._guest(page, item)).content_refs:
                    break
                edge = next((value for value in page.fields.get(item.id, ()) if value.field == field), None)
                if edge is None or edge.purpose != "value":
                    break
                value = await read_value(self._store.objects, edge, ref)
                return DisplayValue(id=ref.id, media_type=ref.media_type, value=value, truncated=ref.truncated)
            raise _missing()
