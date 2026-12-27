"""Immutable display chunks and their field-level content dependencies."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable
from datetime import UTC, datetime
from functools import partial
from hashlib import sha256
from itertools import islice
from typing import Literal

from a13n_stream_protocol.display import ContentRef, DisplayContinuation, Item, ItemKind, StreamPosition
from anyio import to_thread
from pydantic import BaseModel, ConfigDict, Field, JsonValue, TypeAdapter, model_validator

from a13n_harness_ui.background_input import thread_message_metadata
from a13n_harness_ui.display_history import DisplayHistory, ordinary_input
from a13n_harness_ui.errors import ObjectIntegrityError
from a13n_harness_ui.schedules.models import ScheduleOrigin

from .objects import ImmutableObjectStore, ObjectKind, ObjectRef

PAGE_ITEMS = 128
PAGE_BYTES = 256 * 1024
INLINE_BYTES = 16 * 1024
PREVIEW_BYTES = 1024
STRUCTURED_PREVIEW_BYTES = 4 * 1024
SCOPE_FIELDS = frozenset({"acpSessionId", "subagentRunId"})
_PUBLIC_FIELDS = frozenset({"text", "arguments", "result", "value", "applied_edit", "result_parts", "acp"})
_ACP_OBSERVATIONS = (
    "a13n.acp.compaction",
    "a13n.acp.plan",
    "a13n.acp.session_message",
    "a13n.acp.notice",
)
_CONTEXT_SUMMARIES = ("a13n.context.compaction_summary", "a13n.context.handoff_summary")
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
    thread_message: bool | None = None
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
    input_ordinals: tuple[int, ...] = Field(default=(), exclude_if=lambda value: not value)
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


def _preview_text(data: bytes) -> str:
    return data[:PREVIEW_BYTES].decode(errors="ignore")


def scope_preview(ref: ObjectRef) -> str:
    # Equal private scopes have equal references. The display label is not an object reference.
    return f"scope_{sha256(ref.logical_digest.encode()).hexdigest()[:32]}"


def _preview_fields(value: dict[str, JsonValue], *fields: str, text_bytes: int = PREVIEW_BYTES) -> dict[str, JsonValue]:
    preview: dict[str, JsonValue] = {}
    for field in fields:
        if field not in value or isinstance(entry := value[field], (list, dict)):
            continue
        if isinstance(entry, str):
            entry = entry.encode()[:text_bytes].decode(errors="ignore")
            while len(_JSON.dump_json(entry)) > text_bytes + 2:
                entry = entry[: len(entry) // 2]
        preview[field] = entry
        if len(_JSON.dump_json(preview)) > STRUCTURED_PREVIEW_BYTES:
            del preview[field]
    return preview


def _preview_list(preview: dict[str, JsonValue], field: str, entries: Iterable[JsonValue]) -> None:
    bounded: list[JsonValue] = []
    for entry in islice(entries, 16):
        bounded.append(entry)
        if len(_JSON.dump_json({**preview, field: bounded})) > STRUCTURED_PREVIEW_BYTES:
            bounded.pop()
            break
    if bounded:
        preview[field] = bounded


def _inline_preview(item: Item, field: str, value: JsonValue, encoded: bytes) -> JsonValue:
    if isinstance(value, dict):
        if item.kind == "tool_call" and field == "acp":
            header = _preview_fields(
                value, "title", "kind", "name", "fallbackName", "status", "hostTool", "parentToolUseId", text_bytes=512
            )
            if isinstance(parts := value.get("content"), list):
                _preview_list(
                    header,
                    "content",
                    (
                        {"type": "session", "sessionId": session_id}
                        for part in parts
                        if isinstance(part, dict)
                        and part.get("type") == "session"
                        and isinstance(session_id := part.get("sessionId"), str)
                        and len(_JSON.dump_json(session_id)) <= PREVIEW_BYTES
                    ),
                )
            if isinstance(locations := value.get("locations"), list):
                _preview_list(
                    header,
                    "locations",
                    (
                        {"path": path, **({"line": line} if type(line := location.get("line")) is int else {})}
                        for location in locations
                        if isinstance(location, dict)
                        and isinstance(path := location.get("path"), str)
                        and len(path.encode()) <= PREVIEW_BYTES
                    ),
                )
            return header
        if item.kind == "observation" and field == "value":
            name = item.content.get("name")
            metadata = item.content.get("metadata")
            if item.content.get("type") == "LEGACY_PART" and isinstance(metadata, dict):
                name = metadata.get("a13n.acp.observation")
            if name in _ACP_OBSERVATIONS:
                header = _preview_fields(
                    value,
                    "compactionId",
                    "status",
                    "type",
                    "planId",
                    "title",
                    "messageId",
                    "sessionId",
                    "role",
                    "severity",
                    "omitted",
                    "summary",
                    "error",
                    "content",
                    "text",
                    "description",
                )
                if (
                    name == "a13n.acp.plan"
                    and value.get("type") == "items"
                    and isinstance(entries := value.get("entries"), list)
                ):
                    _preview_list(
                        header,
                        "entries",
                        (_preview_fields(entry, "content", "status") for entry in entries if isinstance(entry, dict)),
                    )
                return header
            if name in _CONTEXT_SUMMARIES and isinstance(event := value.get("event"), dict):
                return {"event": _preview_fields(event, "operation_id", "summary")}
    return _preview_text(encoded)


def _import_part(item: Item, part: dict[str, JsonValue]) -> tuple[ItemKind, dict[str, JsonValue], str | None] | None:
    role = part.get("kind")
    metadata = part.get("metadata")
    if role == "system" or (isinstance(metadata, dict) and metadata.get("display") is False):
        return None
    content: dict[str, JsonValue] = {}
    if isinstance(metadata, dict):
        content["metadata"] = metadata
        if isinstance(scope := metadata.get("a13n.acp.scope"), str):
            content["acpSessionId"] = scope
        if metadata.get("a13n.acp.peer_tool"):
            content["acpPeerTool"] = True
        if "acp" in metadata:
            content["acp"] = metadata["acp"]
    if role in ("user", "assistant", "thinking", "media"):
        content.update(text=part.get("text") or "", role="user" if role in ("user", "media") else "assistant")
        if part.get("citations"):
            content["citations"] = part["citations"]
        return "reasoning_message" if role == "thinking" else "text_message", content, "text"
    if role in ("tool_call", "tool_result", "retry"):
        content.update(toolCallId=part.get("tool_call_id"), toolCallName=part.get("tool_name"))
        for key in ("outcome", "provider"):
            if part.get(key) is not None:
                content[key] = part[key]
        omitted = part.get("value_omitted") is True
        if role == "tool_call":
            content.update(
                arguments=part.get("value"),
                arguments_complete=not omitted and item.content.get("response_state") == "complete",
                truncated=omitted,
            )
            return "tool_call", content, "arguments"
        # A standalone legacy result has no authorized call argument in this
        # item. Guests cannot infer its privacy from a tool name or a preview.
        content.update({"a13n.legacy_tool_result": True, "truncated": omitted, "value": part.get("value")})
        for source, field in (
            ("content_parts", "result_parts"),
            ("applied_edit", "applied_edit"),
            ("host_locations", "host_locations"),
            ("tool_images", "tool_images"),
            ("mcp_apps", "mcp_apps"),
            ("tool_image_unavailable", "tool_image_unavailable"),
        ):
            if part.get(source):
                content[field] = part[source]
        if role == "retry":
            content.update(retry=True, text=part.get("text"))
        return "tool_call", content, "result_parts" if content.get("result_parts") else "value"
    content["type"] = "LEGACY_PART"
    for key in ("text", "value", "app_card"):
        if part.get(key) is not None:
            content[key] = part[key]
    return "observation", content, "text" if "text" in content else "value" if "value" in content else None


def _import_items(item: Item, entry: dict[str, JsonValue]) -> tuple[list[Item], dict[int, tuple[Item, str | None]]]:
    items: list[Item] = []
    coordinates: dict[int, tuple[Item, str | None]] = {}
    unknown_time = entry.get("timestamp") is None

    def project(kind: ItemKind, content: dict[str, JsonValue], part: int | None) -> Item:
        if not items:
            content["a13n.legacy_content"] = item.content
            if unknown_time and item.started_at != _UNKNOWN_TIME:
                content["a13n.legacy_started_at"] = item.started_at.isoformat()
        else:
            content["a13n.legacy_part"] = True
        if unknown_time:
            metadata = content.get("metadata")
            content["metadata"] = {**(metadata if isinstance(metadata, dict) else {}), "a13n.timestamp_unknown": True}
        return item.model_copy(
            update={
                "id": f"{item.id}:part:{part}" if items else item.id,
                "kind": kind,
                "content": content,
                "started_at": _UNKNOWN_TIME if unknown_time else item.started_at,
            }
        )

    if isinstance(parts := entry.get("parts"), list):
        for index, part in enumerate(parts):
            if isinstance(part, dict) and (projection := _import_part(item, part)) is not None:
                kind, content, field = projection
                projected = project(kind, content, index)
                items.append(projected)
                coordinates[index] = (projected, field)
    if not items:
        items.append(
            project(
                "observation", {"type": "LEGACY_MESSAGE", "role": "user" if ordinary_input(item) else "assistant"}, None
            )
        )
    return items, coordinates


def _is_anchor(item: Item) -> bool:
    content = item.content
    raw = content.get("metadata")
    metadata = raw if isinstance(raw, dict) else {}
    return (
        item.kind == "text_message"
        and content.get("role") in ("user", "assistant")
        and metadata.get("display") is not False
        and not content.get("subagentRunId")
        and not content.get("acpSessionId")
        and bool(content.get("text") or content.get("input_media"))
    )


def _prepare(item: Item, ordinal: int, anchor: str | None, run_id: str | None) -> tuple[Item, str | None, str | None]:
    content = item.content.copy()
    if ordinal != item.ordinal and not content.get("a13n.legacy_part"):
        content["a13n.original_ordinal"] = item.ordinal
    raw_metadata = content.get("metadata")
    metadata = dict(raw_metadata) if isinstance(raw_metadata, dict) else {}
    if not isinstance(raw_metadata, dict):
        content["a13n.synthetic_metadata"] = True
    if content.get("type") == "RUN_STARTED" and isinstance(value := content.get("runId"), str):
        run_id = value
    if content.get("type") == "RUN_ERROR" and run_id is not None:
        content["a13n.failure_run_id"] = run_id
        if anchor is not None:
            content["a13n.failure_target"] = anchor
    if anchor is not None:
        metadata["a13n.work_id"] = anchor
    content["metadata"] = metadata
    if _is_anchor(item):
        anchor = item.id
    if content.get("type") in ("RUN_FINISHED", "RUN_ERROR"):
        run_id = None
    return (
        item.model_copy(update={"ordinal": ordinal, "content": content}),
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


def _externalize(objects: ImmutableObjectStore, item: Item) -> tuple[Item, tuple[DisplayField, ...]]:
    fields = list(_fields(item))
    if not fields:
        return item, ()
    content, refs, edges = item.content.copy(), {}, []
    for field, value, encoded, media in fields:
        purpose: Literal["value", "private"] = "value" if field in _PUBLIC_FIELDS else "private"
        ref = (
            objects.publish_model_sync(
                object_kind=ObjectKind.display_content,
                value=DisplayContent(purpose=purpose, value=value),
                # The field was already sized for its public reference. Small
                # values can use the same single encoding as a bounded page.
                bounded_display_value=len(encoded) <= PAGE_BYTES,
            )
        ).ref
        edges.append(DisplayField(field=field, ref=ref, purpose=purpose))
        del content[field]
        if field in SCOPE_FIELDS:
            content[field] = scope_preview(ref)
        if field == "metadata" and isinstance(value, dict):
            # Keep the access policy decidable from a page even when metadata is external.
            content[field] = {
                key: entry
                for key, entry in value.items()
                if key in {"display", "source_id", "a13n.work_id", "a13n.timestamp_unknown", "a13n.acp.peer_tool"}
            }
        if purpose == "value":
            inline = _inline_preview(item, field, value, encoded)
            content[field] = inline
            preview = inline if isinstance(inline, str) else _preview_text(_JSON.dump_json(inline))
            refs[field] = ContentRef(id=_public_id(ref), size_bytes=len(encoded), media_type=media, preview=preview)
    return item.model_copy(update={"content": content, "content_refs": refs}), tuple(edges)


def projected_extent(history: DisplayHistory) -> tuple[int, str | None]:
    """Count expanded items and find the work anchor inherited by the next cut."""
    count = 0
    anchor = None
    for item in history.items:
        if item.id.startswith("import:") and isinstance(entry := item.content.get("entry"), dict):
            parts, _ = _import_items(item, entry)
            count += len(parts)
            for part in parts:
                if _is_anchor(part):
                    anchor = part.id
        else:
            count += 1
            if _is_anchor(item):
                anchor = item.id
    return count, anchor


def project_range(
    objects: ImmutableObjectStore, history: DisplayHistory, start: int, anchor: str | None, first: int, last: int
) -> tuple[list[DisplayPage], tuple[DisplayTurn, ...]]:
    """Project one intersecting legacy cut. Only requested fields need objects."""
    projected, turns, _, _ = _project_span(history, start, 0)
    pages = []
    items = []
    fields = {}
    run_id = None
    for ordinal, original in enumerate(projected, start):
        if ordinal > last:
            break
        prepared, anchor, run_id = _prepare(original, ordinal, anchor, run_id)
        if ordinal >= first:
            item, edges = _externalize(objects, prepared)
            items.append(item)
            if edges:
                fields[item.id] = edges
            if len(items) == PAGE_ITEMS:
                pages.append(DisplayPage(items=tuple(items), fields=fields))
                items, fields = [], {}
    if items:
        pages.append(DisplayPage(items=tuple(items), fields=fields))
    return pages, turns


def _project_span(
    history: DisplayHistory, first: int, row_offset: int
) -> tuple[list[Item], tuple[DisplayTurn, ...], dict[int, list[DisplayEntryLink]], int]:
    from collections import defaultdict

    from a13n_harness_ui.display_projection import _parts, _rows, display_turns

    items = []
    imports = {}
    for item in history.items:
        if item.id.startswith("import:") and isinstance(entry := item.content.get("entry"), dict):
            projected, coordinates = _import_items(item, entry)
            imports[item.id] = coordinates
            items.extend(projected)
        else:
            items.append(item)
    ordinals = {item.id: ordinal for ordinal, item in enumerate(items, first)}
    rows = _rows(history)
    starts = [ordinals[row.items[0].id] for row in rows]
    links: dict[int, list[DisplayEntryLink]] = defaultdict(list)
    output_ordinals: dict[int, int] = {}
    for row_index, row in enumerate(rows):
        position = row_offset + row_index
        part_index = 0
        for item in row.items:
            imported = imports.get(item.id)
            parts = row.parts if imported is not None else _parts(item)
            for part in parts:
                kind = part.get("kind")
                if imported is not None:
                    if part_index not in imported:
                        part_index += 1
                        continue
                    projected, field = imported[part_index]
                else:
                    projected = item
                    field = {
                        "tool_call": "arguments",
                        "tool_result": "value",
                        "retry": "value",
                        "user": "text",
                        "assistant": "text",
                        "thinking": "text",
                    }.get(kind)
                ordinal = ordinals[projected.id]
                links[ordinal].append(
                    DisplayEntryLink(
                        kind="legacy",
                        key=f"{position}:{part_index}",
                        item_id=projected.id,
                        ordinal=ordinal,
                        field=field,
                    )
                )
                part_index += 1
                if kind == "tool_call" and isinstance(tool := part.get("tool_call_id"), str):
                    links[ordinal].append(
                        DisplayEntryLink(kind="tool", key=tool, item_id=projected.id, ordinal=ordinal, field=field)
                    )
                for app in part.get("mcp_apps") or ():
                    if isinstance(app, dict) and isinstance(app_id := app.get("app_id"), str):
                        links[ordinal].append(
                            DisplayEntryLink(kind="app", key=app_id, item_id=projected.id, ordinal=ordinal)
                        )
                metadata = part.get("metadata") or {}
                if kind in {"user", "assistant", "media"} and metadata.get("display") is not False:
                    links[ordinal].append(
                        DisplayEntryLink(kind="title", key=str(position), item_id=projected.id, ordinal=ordinal)
                    )
                    if kind == "assistant" and str(part.get("text") or "").strip() and not metadata.get("a13n.context"):
                        output_ordinals[row_index] = ordinal
    turns = tuple(
        DisplayTurn(
            turn_id=turn.turn_id,
            input_ordinal=starts[turn.input_position],
            end_ordinal=starts[turn.end_position] if turn.end_position < len(starts) else first + len(items),
            final_ordinal=output_ordinals.get(turn.final_position) if turn.final_position is not None else None,
            output_ordinal=output_ordinals.get(turn.output_position) if turn.output_position is not None else None,
            preview=turn.preview,
            output_preview=turn.output_preview,
            timestamp=turn.timestamp,
            duration_ms=turn.duration_ms,
            thread_message=turn.thread_message,
            schedule_origin=turn.schedule_origin,
            schedule_quiet=turn.schedule_quiet,
            steering_count=turn.steering_count,
        )
        for turn in display_turns(history, rows=rows)
    )
    return items, turns, links, len(rows)


async def write_span(
    objects: ImmutableObjectStore,
    history: DisplayHistory,
    *,
    first_ordinal: int,
    anchor: str | None,
    input_keys: tuple[str, ...] = (),
    row_offset: int = 0,
) -> DisplaySpan:
    return await to_thread.run_sync(
        partial(
            _write_span,
            objects,
            history,
            first_ordinal=first_ordinal,
            anchor=anchor,
            input_keys=input_keys,
            row_offset=row_offset,
        )
    )


def _write_span(
    objects: ImmutableObjectStore,
    history: DisplayHistory,
    *,
    first_ordinal: int,
    anchor: str | None,
    input_keys: tuple[str, ...] = (),
    row_offset: int = 0,
) -> DisplaySpan:
    chunks: list[DisplayPageRef] = []
    items: list[Item] = []
    fields: dict[str, tuple[DisplayField, ...]] = {}
    size = 64  # Page envelope within the payload (arrays, mapping, separators).
    completed = set(history.completed)
    run_id = None

    def flush() -> None:
        if not items:
            return
        page = DisplayPage(
            items=tuple(items),
            fields=fields,
            completed=tuple(item.id for item in items if item.id in completed),
            links=tuple(link for item in items for link in row_links.get(item.ordinal, ())),
        )
        ref = (objects.publish_model_sync(object_kind=ObjectKind.display_page, value=page)).ref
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

    projected, turns, row_links, entry_count = _project_span(history, first_ordinal, row_offset)
    for ordinal, original in enumerate(projected, first_ordinal):
        prepared, anchor, run_id = _prepare(original, ordinal, anchor, run_id)
        item, edges = _externalize(objects, prepared)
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
            flush()
            size = 64
        items.append(item)
        if edges:
            fields[item.id] = edges
        size += cost
    flush()
    return DisplaySpan(
        chunks=tuple(chunks),
        run_id=history.run_id,
        position=history.position,
        entry_count=entry_count,
        turn_count=len(turns),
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
    return DisplayTail(**dict(span), parser_ref=parser_ref)


def _thread_message_marker(item: Item) -> bool:
    if thread_message_metadata(item.content.get("metadata")):
        return True
    # Imported rows may keep hidden context only in the original entry.
    original = item.content.get("a13n.legacy_content")
    entry = original.get("entry") if isinstance(original, dict) else None
    return (
        isinstance(entry, dict)
        and isinstance(parts := entry.get("parts"), list)
        and any(isinstance(part, dict) and thread_message_metadata(part.get("metadata")) for part in parts)
    )


async def resolve_input_turn(
    turn: DisplayTurn,
    page_at: Callable[[int], Awaitable[DisplayPage | None]],
    *,
    objects: ImmutableObjectStore | None = None,
) -> DisplayTurn:
    """Resolve a legacy input group. Only the directory can open omitted metadata."""
    if turn.thread_message is not None:
        return turn
    group = None
    marked: bool | None = False
    for ordinal in range(turn.input_ordinal, turn.end_ordinal):
        page = await page_at(ordinal)
        if page is None:
            return turn  # The window ended before the group was complete.
        item = page.items[ordinal - page.items[0].ordinal]
        if ordinal == turn.input_ordinal:
            group = item.content.get("input_group")
        elif item.content.get("input_group") != group:
            break
        if _thread_message_marker(item):
            marked = True
            break
        edge = next((edge for edge in page.fields.get(item.id, ()) if edge.field == "metadata"), None)
        if edge is not None:
            if objects is None:
                marked = None
            elif thread_message_metadata(await read_value(objects, edge)):
                marked = True
                break
        if not group:
            break
    return turn if marked is None else turn.model_copy(update={"thread_message": marked})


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
    edges = page.fields.get(item.id, ())
    ordinal = item.content.get("a13n.original_ordinal", item.ordinal)
    original = item.content.get("a13n.legacy_content")
    if (legacy := next((edge for edge in edges if edge.field == "a13n.legacy_content"), None)) is not None:
        original = await read_value(objects, legacy)
    if isinstance(original, dict):
        original_time = item.content.get("a13n.legacy_started_at")
        return item.model_copy(
            update={
                "kind": "observation",
                "ordinal": ordinal,
                "content": original,
                "content_refs": {},
                "started_at": datetime.fromisoformat(original_time)
                if isinstance(original_time, str)
                else item.started_at,
            }
        )
    content = item.content.copy()
    for field in edges:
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
    content.pop("a13n.original_ordinal", None)
    content.pop("a13n.failure_run_id", None)
    content.pop("a13n.failure_target", None)
    original_time = content.pop("a13n.legacy_started_at", None)
    started_at = datetime.fromisoformat(original_time) if isinstance(original_time, str) else item.started_at
    return item.model_copy(
        update={"kind": kind, "ordinal": ordinal, "content": content, "content_refs": {}, "started_at": started_at}
    )


async def restore_turn_overlays(objects: ImmutableObjectStore, span: DisplaySpan) -> tuple[DisplayTurn, ...]:
    """Rebuild a legacy cut's missing overlays in its saved display coordinates."""
    history = await read_span(objects, span)
    _, turns, _, _ = await to_thread.run_sync(_project_span, history, span.chunks[0].first_ordinal, 0)
    return turns


async def read_span(objects: ImmutableObjectStore, span: DisplaySpan) -> DisplayHistory:
    items, completed = [], []
    for pointer in span.chunks:
        page = await read_page(objects, pointer)
        items.extend(
            [await restore_item(objects, page, item) for item in page.items if not item.content.get("a13n.legacy_part")]
        )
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
