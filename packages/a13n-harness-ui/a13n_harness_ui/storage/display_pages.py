"""Immutable display chunks and their field-level content dependencies."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Literal

from a13n_stream_protocol.display import ContentRef, DisplayContinuation, Item, ItemKind, StreamPosition
from anyio import to_thread
from pydantic import BaseModel, ConfigDict, Field, JsonValue, TypeAdapter, model_validator

from a13n_harness_ui.display_history import DisplayHistory, ordinary_input
from a13n_harness_ui.errors import ObjectIntegrityError
from a13n_harness_ui.schedules.models import ScheduleOrigin

from .objects import ImmutableObjectStore, ObjectKind, ObjectRef

PAGE_ITEMS = 128
PAGE_BYTES = 256 * 1024
INLINE_BYTES = 16 * 1024
PREVIEW_BYTES = 1024
_PUBLIC_FIELDS = frozenset({"text", "arguments", "result", "value", "applied_edit", "result_parts"})
_DEDICATED_FIELDS = frozenset({"tool_images", "long_text", "mcp_apps"})
_JSON = TypeAdapter(JsonValue)
_UNKNOWN_TIME = datetime(1970, 1, 1, tzinfo=UTC)


def _invalid() -> ObjectIntegrityError:
    return ObjectIntegrityError("Invalid display page or content reference.", code="object_payload_incompatible")


class DisplayContent(BaseModel):
    """One lossless value. The store's explicit object-size limit also applies here."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    purpose: Literal["value", "private", "continuation"]
    value: JsonValue


class DisplayField(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    field: str
    ref: ObjectRef
    purpose: Literal["value", "private"]


class DisplayEntryLink(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    kind: Literal["tool", "app", "legacy", "title"]
    key: str
    item_id: str
    ordinal: int = Field(ge=1)
    field: str | None = None


class DisplayPage(BaseModel):
    """A bounded contiguous stretch, usable as a sealed page or a COW tail chunk."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    items: tuple[Item, ...] = Field(min_length=1, max_length=PAGE_ITEMS)
    fields: dict[str, tuple[DisplayField, ...]] = Field(default_factory=dict)
    completed: tuple[str, ...] = ()
    links: tuple[DisplayEntryLink, ...] = Field(default=(), exclude_if=lambda value: not value)

    @model_validator(mode="after")
    def validate_edges(self) -> DisplayPage:
        items = {item.id: item for item in self.items}
        origin = self.items[0].ordinal
        if (
            len(items) != len(self.items)
            or any(item.ordinal != origin + index for index, item in enumerate(self.items))
            or not set(self.fields) <= items.keys()
            or not set(self.completed) <= items.keys()
            or any(link.item_id not in items or items[link.item_id].ordinal != link.ordinal for link in self.links)
        ):
            raise ValueError("Invalid display page item directory")
        for item in items.values():
            fields = self.fields.get(item.id, ())
            if len({field.field for field in fields}) != len(fields):
                raise ValueError("Duplicate display page field reference")
            if set(item.content_refs) != {field.field for field in fields if field.purpose == "value"}:
                raise ValueError("Invalid public display field directory")
            for field in fields:
                if field.ref.object_kind != ObjectKind.display_content or (
                    field.purpose == "value" and item.content_refs[field.field].id != _public_id(field.ref)
                ):
                    raise ValueError("Invalid display-content edge")
        return self

    def dependencies(self) -> tuple[ObjectRef, ...]:
        return tuple(dict.fromkeys(field.ref for fields in self.fields.values() for field in fields))


class DisplayPageRef(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    first_ordinal: int = Field(ge=1)
    last_ordinal: int = Field(ge=1)
    first_row: int | None = None
    last_row: int | None = None
    ref: ObjectRef

    @model_validator(mode="after")
    def validate_range(self) -> DisplayPageRef:
        if (
            self.ref.object_kind != ObjectKind.display_page
            or not 0 <= self.last_ordinal - self.first_ordinal < PAGE_ITEMS
        ):
            raise ValueError("Invalid display page range")
        return self


class DisplayTurn(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    turn_id: str
    input_ordinal: int
    end_ordinal: int
    final_ordinal: int | None = None
    output_ordinal: int | None = None
    preview: str
    output_preview: str | None = None
    duration_ms: int | None = None
    timestamp: datetime | None = None
    schedule_origin: ScheduleOrigin | None = None
    schedule_quiet: bool = False
    steering_count: int = 0


class DisplaySpan(BaseModel):
    """An original compatibility projection cut, backed by bounded page objects."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    chunks: tuple[DisplayPageRef, ...] = ()
    run_id: str | None = None
    position: StreamPosition = StreamPosition(attempt=0, sequence=0)
    entry_count: int = Field(default=0, ge=0)
    turn_count: int = Field(default=0, ge=0)
    input_keys: tuple[str, ...] = ()
    turns: tuple[DisplayTurn, ...] = ()
    last_anchor: str | None = None
    pending_response: str | None = None


class DisplayTail(DisplaySpan):
    """A logical revisable suffix whose chunks are independently addressable."""

    parser_ref: ObjectRef | None = None

    @model_validator(mode="after")
    def validate_parser(self) -> DisplayTail:
        if self.parser_ref is not None and self.parser_ref.object_kind != ObjectKind.display_content:
            raise ValueError("Invalid display parser reference")
        return self


def _public_id(ref: ObjectRef) -> str:
    return f"dct_{ref.logical_digest}"


def _encode(value: JsonValue) -> tuple[bytes, Literal["text/plain", "application/json"]]:
    if isinstance(value, str):
        return value.encode(), "text/plain"
    return _JSON.dump_json(value), "application/json"


def _normalized_import(item: Item, entry: dict[str, JsonValue]) -> tuple[ItemKind, dict[str, JsonValue]]:
    kind: ItemKind = "observation"
    content: dict[str, JsonValue] = {}
    parts = entry.get("parts")
    if isinstance(parts, list):
        for part in parts:
            if not isinstance(part, dict):
                continue
            part_kind = part.get("kind")
            if part_kind in ("user", "assistant", "thinking"):
                kind = "reasoning_message" if part_kind == "thinking" else "text_message"
                content = {"text": part.get("text") or "", "role": "user" if part_kind == "user" else "assistant"}
                if isinstance(metadata := part.get("metadata"), dict):
                    content["metadata"] = metadata
                break
            if part_kind == "tool_call":
                kind = "tool_call"
                content = {
                    "toolCallId": part.get("tool_call_id"),
                    "toolCallName": part.get("tool_name"),
                    "arguments": part.get("value"),
                    "arguments_complete": part.get("value_omitted") is not True
                    and item.content.get("response_state") == "complete",
                    "truncated": part.get("value_omitted") is True,
                    "metadata": part.get("metadata"),
                }
                break
    if not content:
        content["type"] = "LEGACY_MESSAGE"
        content["role"] = "user" if ordinary_input(item) else "assistant"
    return kind, content


def _prepare(item: Item, ordinal: int, anchor: str | None, run_id: str | None) -> tuple[Item, str | None, str | None]:
    content = item.content.copy()
    kind = item.kind
    started_at = item.started_at
    if item.id.startswith("import:") and isinstance(entry := content.get("entry"), dict):
        kind, imported = _normalized_import(item, entry)
        content["a13n.legacy_fields"] = list(imported)
        content.update(imported)
        if entry.get("timestamp") is None:
            if started_at != _UNKNOWN_TIME:
                content["a13n.legacy_started_at"] = started_at.isoformat()
            started_at = _UNKNOWN_TIME
    raw_metadata = content.get("metadata")
    metadata = dict(raw_metadata) if isinstance(raw_metadata, dict) else {}
    if not isinstance(raw_metadata, dict):
        content["a13n.synthetic_metadata"] = True
    if started_at == _UNKNOWN_TIME and isinstance(content.get("entry"), dict):
        metadata["a13n.timestamp_unknown"] = True
    if content.get("type") == "RUN_STARTED" and isinstance(value := content.get("runId"), str):
        run_id = value
    if content.get("type") == "RUN_ERROR" and run_id is not None:
        content["a13n.failure_run_id"] = run_id
        if anchor is not None:
            content["a13n.failure_target"] = anchor
    if anchor is not None:
        metadata["a13n.work_id"] = anchor
    content["metadata"] = metadata
    if (
        kind == "text_message"
        and content.get("role") in ("user", "assistant")
        and metadata.get("display") is not False
        and not content.get("subagentRunId")
        and not content.get("acpSessionId")
        and (content.get("text") or content.get("input_media"))
    ):
        anchor = item.id
    if content.get("type") in ("RUN_FINISHED", "RUN_ERROR"):
        run_id = None
    return (
        item.model_copy(update={"ordinal": ordinal, "kind": kind, "started_at": started_at, "content": content}),
        anchor,
        run_id,
    )


def _fields(item: Item) -> Iterable[tuple[str, JsonValue, bytes, Literal["text/plain", "application/json"]]]:
    for field, value in item.content.items():
        if field in _DEDICATED_FIELDS:
            continue
        if isinstance(value, str) and len(value) <= INLINE_BYTES // 4:
            continue  # UTF-8 is at most four bytes per code point.
        encoded, media = _encode(value)
        if len(encoded) > INLINE_BYTES:
            yield field, value, encoded, media


async def _externalize(objects: ImmutableObjectStore, item: Item) -> tuple[Item, tuple[DisplayField, ...]]:
    fields = list(_fields(item))
    if not fields:
        return item, ()
    content, refs, edges = item.content.copy(), {}, []
    for field, value, encoded, media in fields:
        purpose: Literal["value", "private"] = "value" if field in _PUBLIC_FIELDS else "private"
        ref = (
            await objects.publish_model(
                object_kind=ObjectKind.display_content, value=DisplayContent(purpose=purpose, value=value)
            )
        ).ref
        edges.append(DisplayField(field=field, ref=ref, purpose=purpose))
        del content[field]
        if field == "metadata" and isinstance(value, dict):
            # Keep the access policy decidable from a page even when metadata is external.
            content[field] = {
                key: entry
                for key, entry in value.items()
                if key in {"display", "source_id", "a13n.work_id", "a13n.timestamp_unknown", "a13n.acp.peer_tool"}
            }
        if purpose == "value":
            preview = encoded[:PREVIEW_BYTES].decode(errors="ignore")
            content[field] = preview
            refs[field] = ContentRef(id=_public_id(ref), size_bytes=len(encoded), media_type=media, preview=preview)
    return item.model_copy(update={"content": content, "content_refs": refs}), tuple(edges)


def _project_span(
    history: DisplayHistory, first: int, row_offset: int
) -> tuple[tuple[DisplayTurn, ...], dict[int, list[DisplayEntryLink]]]:
    from collections import defaultdict

    from a13n_harness_ui.display_projection import _parts, _rows, display_turns

    rows = _rows(history)
    ordinals = {item.id: ordinal for ordinal, item in enumerate(history.items, first)}
    starts = [ordinals[row.items[0].id] for row in rows]
    ends = [ordinals[row.items[-1].id] for row in rows]
    turns = []
    for turn in display_turns(history, rows=rows):
        turns.append(
            DisplayTurn(
                turn_id=turn.turn_id,
                input_ordinal=starts[turn.input_position],
                end_ordinal=starts[turn.end_position]
                if turn.end_position < len(starts)
                else first + len(history.items),
                final_ordinal=None if turn.final_position is None else ends[turn.final_position],
                output_ordinal=None if turn.output_position is None else ends[turn.output_position],
                preview=turn.preview,
                output_preview=turn.output_preview,
                timestamp=turn.timestamp,
                duration_ms=turn.duration_ms,
                schedule_origin=turn.schedule_origin,
                schedule_quiet=turn.schedule_quiet,
                steering_count=turn.steering_count,
            )
        )
    links: dict[int, list[DisplayEntryLink]] = defaultdict(list)
    for position, row in enumerate(rows, row_offset):
        part_index = 0
        for item in row.items:
            ordinal = ordinals[item.id]
            imported = item.content.get("entry")
            parts = row.parts if isinstance(imported, dict) else _parts(item)
            for part in parts:
                field = {
                    "tool_call": "arguments",
                    "tool_result": "value",
                    "retry": "value",
                    "user": "text",
                    "assistant": "text",
                    "thinking": "text",
                }.get(part.get("kind"))
                if isinstance(imported, dict):
                    field = "entry"
                links[ordinal].append(
                    DisplayEntryLink(
                        kind="legacy",
                        key=f"{position}:{part_index}",
                        item_id=item.id,
                        ordinal=ordinal,
                        field=field,
                    )
                )
                part_index += 1
                if part.get("kind") == "tool_call" and isinstance(tool := part.get("tool_call_id"), str):
                    links[ordinal].append(
                        DisplayEntryLink(kind="tool", key=tool, item_id=item.id, ordinal=ordinal, field=field)
                    )
                for app in part.get("mcp_apps") or ():
                    if isinstance(app, dict) and isinstance(app_id := app.get("app_id"), str):
                        links[ordinal].append(
                            DisplayEntryLink(kind="app", key=app_id, item_id=item.id, ordinal=ordinal)
                        )
                metadata = part.get("metadata") or {}
                if part.get("kind") in {"user", "assistant", "media"} and metadata.get("display") is not False:
                    links[ordinal].append(
                        DisplayEntryLink(kind="title", key=str(position), item_id=item.id, ordinal=ordinal)
                    )
    return tuple(turns), links


async def write_span(
    objects: ImmutableObjectStore,
    history: DisplayHistory,
    *,
    first_ordinal: int,
    anchor: str | None,
    entry_count: int = 0,
    turn_count: int = 0,
    input_keys: tuple[str, ...] = (),
    row_offset: int = 0,
) -> DisplaySpan:
    chunks: list[DisplayPageRef] = []
    items: list[Item] = []
    fields: dict[str, tuple[DisplayField, ...]] = {}
    size = 64  # Page envelope within the payload (arrays, mapping, separators).
    completed = set(history.completed)
    run_id = None

    async def flush() -> None:
        if not items:
            return
        page = DisplayPage(
            items=tuple(items),
            fields=fields,
            completed=tuple(item.id for item in items if item.id in completed),
            links=tuple(link for item in items for link in row_links.get(item.ordinal, ())),
        )
        ref = (await objects.publish_model(object_kind=ObjectKind.display_page, value=page)).ref
        coordinates = [int(link.key.split(":", 1)[0]) for link in page.links if link.kind == "legacy"]
        chunks.append(
            DisplayPageRef(
                first_ordinal=items[0].ordinal,
                last_ordinal=items[-1].ordinal,
                ref=ref,
                first_row=min(coordinates) if coordinates else None,
                last_row=max(coordinates) if coordinates else None,
            )
        )
        items.clear()
        fields.clear()

    turns, row_links = await to_thread.run_sync(_project_span, history, first_ordinal, row_offset)
    for ordinal, original in enumerate(history.items, first_ordinal):
        prepared, anchor, run_id = _prepare(original, ordinal, anchor, run_id)
        item, edges = await _externalize(objects, prepared)
        cost = (
            len(item.model_dump_json().encode())
            + 2 * len(item.id.encode())
            + sum(len(edge.model_dump_json().encode()) + 1 for edge in edges)
            + sum(len(link.model_dump_json().encode()) + 1 for link in row_links.get(ordinal, ()))
            + 32
        )
        if cost + 64 > PAGE_BYTES:
            raise ValueError("Display item exceeds the bounded page limit after externalization")
        if len(items) == PAGE_ITEMS or size + cost > PAGE_BYTES:
            await flush()
            size = 64
        items.append(item)
        if edges:
            fields[item.id] = edges
        size += cost
    await flush()
    return DisplaySpan(
        chunks=tuple(chunks),
        run_id=history.run_id,
        position=history.position,
        entry_count=entry_count,
        turn_count=turn_count,
        input_keys=input_keys,
        turns=turns,
        last_anchor=anchor,
        pending_response=history.pending_response,
    )


async def write_tail(
    objects: ImmutableObjectStore, history: DisplayHistory, *, first_ordinal: int, anchor: str | None, row_offset: int
) -> DisplayTail:
    span = await write_span(objects, history, first_ordinal=first_ordinal, anchor=anchor, row_offset=row_offset)
    parser_ref = None
    if history.continuation is not None:
        parser_ref = (
            await objects.publish_model(
                object_kind=ObjectKind.display_content,
                value=DisplayContent(purpose="continuation", value=history.continuation.model_dump(mode="json")),
            )
        ).ref
    return DisplayTail(**span.model_dump(), parser_ref=parser_ref)


async def read_page(objects: ImmutableObjectStore, pointer: DisplayPageRef) -> DisplayPage:
    page = await objects.read_model(pointer.ref, DisplayPage)
    if page.items[0].ordinal != pointer.first_ordinal or page.items[-1].ordinal != pointer.last_ordinal:
        raise _invalid()
    return page


async def read_value(objects: ImmutableObjectStore, edge: DisplayField, public: ContentRef | None = None) -> JsonValue:
    blob = await objects.read_model(edge.ref, DisplayContent)
    if blob.purpose != edge.purpose or (public is not None and edge.purpose != "value"):
        raise _invalid()
    if public is not None:
        encoded, media = await to_thread.run_sync(_encode, blob.value)
        if len(encoded) != public.size_bytes or media != public.media_type:
            raise _invalid()
    return blob.value


async def restore_item(objects: ImmutableObjectStore, page: DisplayPage, item: Item) -> Item:
    """Hydrate private compatibility inputs; public readers use the projected item instead."""
    content = item.content.copy()
    for field in page.fields.get(item.id, ()):
        content[field.field] = await read_value(objects, field, item.content_refs.get(field.field))
    kind = item.kind
    if isinstance(fields := content.pop("a13n.legacy_fields", None), list):
        for field in fields:
            if isinstance(field, str) and field != "metadata":
                content.pop(field, None)
        kind = "observation"
        content.pop("metadata", None)
    if content.pop("a13n.synthetic_metadata", None):
        content.pop("metadata", None)
    if isinstance(metadata := content.get("metadata"), dict):
        content["metadata"] = {key: value for key, value in metadata.items() if key != "a13n.work_id"}
    content.pop("a13n.failure_run_id", None)
    content.pop("a13n.failure_target", None)
    original_time = content.pop("a13n.legacy_started_at", None)
    started_at = datetime.fromisoformat(original_time) if isinstance(original_time, str) else item.started_at
    return item.model_copy(update={"kind": kind, "content": content, "content_refs": {}, "started_at": started_at})


async def read_span(objects: ImmutableObjectStore, span: DisplaySpan) -> DisplayHistory:
    items, completed = [], []
    for pointer in span.chunks:
        page = await read_page(objects, pointer)
        items.extend([await restore_item(objects, page, item) for item in page.items])
        completed.extend(page.completed)
    parser = None
    if isinstance(span, DisplayTail) and span.parser_ref is not None:
        blob = await objects.read_model(span.parser_ref, DisplayContent)
        if blob.purpose != "continuation":
            raise _invalid()
        parser = DisplayContinuation.model_validate(blob.value)
    return DisplayHistory(
        run_id=span.run_id,
        items=tuple(items),
        position=span.position,
        completed=tuple(completed),
        pending_response=span.pending_response,
        continuation=parser,
    )
