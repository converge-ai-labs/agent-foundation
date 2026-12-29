"""App-owned inspection of saved root and child output, without historical pins."""

from __future__ import annotations

import json
from collections import Counter
from typing import overload

from a13n_harness.tools._output import tool_execution_value
from a13n_stream_protocol.content import tool_result_content
from a13n_stream_protocol.display import Item
from ag_ui.core import TextPart
from anyio import to_thread
from pydantic import JsonValue
from pydantic_ai.messages import ModelRequest, ToolReturnPart

from a13n_harness_ui.errors import StoreConflictError, ThreadError
from a13n_harness_ui.public_tool_values import public_tool_value
from a13n_harness_ui.saved_output_models import (
    ChildOutputLocation,
    ChildToolOutputLocation,
    RootOutputLocation,
    RootToolOutputLocation,
    SavedChildOutputPage,
    SavedOutputModel,
    SavedOutputTarget,
    SavedOutputView,
    SavedToolOutputTarget,
    SavedToolOutputView,
)
from a13n_harness_ui.storage import LocalStore, StoredChildCheckpoint
from a13n_harness_ui.storage.child_display import child_outcome_answer
from a13n_harness_ui.storage.display_pages import DisplayPage, read_page, read_value, restore_item
from a13n_harness_ui.storage.objects import ObjectKind, ObjectRef
from a13n_harness_ui.thread_projection import _decode_cursor, _encode_cursor


class _ChildOutputCursor(SavedOutputModel):
    parent_thread_id: str
    execution_id: str
    source_id: str
    position: int


def _tool_output(item: Item) -> str | None:
    if item.kind != "tool_call" or item.content.get("subagentRunId") or item.content.get("provider"):
        return None
    result = item.content.get("value", item.content.get("result"))
    if result is None and isinstance(parts := item.content.get("result_parts"), list):
        text = [
            value
            for part in parts
            if isinstance(part, dict) and part.get("type") == "text" and isinstance(value := part.get("text"), str)
        ]
        result = "\n".join(text) if text else None
    return _public_output_text(result)


def _public_output_text(result: JsonValue) -> str | None:
    if result is None:
        return None
    if isinstance(result, str) and result.lstrip().startswith(("{", "[")):
        try:
            result = json.loads(result)
        except (ValueError, RecursionError):
            return None
    redacted = public_tool_value(result)
    return redacted if isinstance(redacted, str) else json.dumps(redacted, ensure_ascii=False)


def _child_tool_outputs(checkpoint: StoredChildCheckpoint, ids: set[str]) -> dict[str, str]:
    if not checkpoint.terminal:
        return {}
    visible = Counter(
        item.tool_call_id
        for item in checkpoint.display.activities
        if item.kind == "tool" and item.subagent_run_id is None and item.tool_call_id in ids
    )
    if not visible:
        return {}
    outputs: dict[str, str] = {}
    seen: set[str] = set()
    for message in checkpoint.harness_state.message_history:
        if not isinstance(message, ModelRequest):
            continue
        for part in message.parts:
            if not isinstance(part, ToolReturnPart) or visible[part.tool_call_id] != 1:
                continue
            call_id = part.tool_call_id
            # A reused ID cannot identify a single result, even when only one is visible.
            if call_id in seen:
                outputs.pop(call_id, None)
                continue
            seen.add(call_id)
            if part.outcome != "success":
                continue
            content = tool_result_content(tool_execution_value(part.content, part.metadata))
            text = (
                content
                if isinstance(content, str)
                else "\n".join(block.text for block in content if isinstance(block, TextPart))
            )
            if text and (output := _public_output_text(text)) is not None:
                outputs[call_id] = output
    return outputs


def _item_metadata(item: Item) -> dict[str, JsonValue]:
    metadata = item.content.get("metadata")
    return metadata if isinstance(metadata, dict) else {}


class SavedOutputs:
    def __init__(self, store: LocalStore) -> None:
        self._store = store

    @overload
    async def output(
        self, root_thread_id: str, target: SavedOutputTarget, *, offset: int = 0, limit: int = 64 * 1024
    ) -> SavedOutputView: ...

    @overload
    async def output(
        self, root_thread_id: str, target: SavedToolOutputTarget, *, offset: int = 0, limit: int = 64 * 1024
    ) -> SavedToolOutputView: ...

    async def output(
        self,
        root_thread_id: str,
        target: SavedOutputTarget | SavedToolOutputTarget,
        *,
        offset: int = 0,
        limit: int = 64 * 1024,
    ) -> SavedOutputView | SavedToolOutputView:
        if offset < 0 or not 1 <= limit <= 64 * 1024:
            raise ThreadError("Output window is outside supported bounds.", code="saved_output_output_page_invalid")
        root = await self._store.threads.get(root_thread_id)
        if root is None or root.parent_thread_id is not None:
            raise ThreadError("A root Thread is required.", code="thread_missing")
        source = await self._source(root_thread_id, target)
        text = await self._text(target, source)
        if offset > len(text):
            raise ThreadError("Output offset is outside saved text.", code="saved_output_output_page_invalid")
        end = min(len(text), offset + limit)
        window = dict(
            text=text[offset:end],
            offset=offset,
            total_characters=len(text),
            next_offset=end if end < len(text) else None,
        )
        if isinstance(target, SavedToolOutputTarget):
            return SavedToolOutputView.model_validate({"target": target, **window})
        return SavedOutputView.model_validate({"target": target, **window})

    async def tool_targets(
        self,
        thread_id: str,
        source_id: str,
        display_ids: tuple[str, ...],
    ) -> tuple[SavedToolOutputTarget, ...]:
        if not display_ids:
            return ()
        thread = await self._store.threads.get(thread_id)
        source = thread.continuation if thread is not None and thread.parent_thread_id is None else None
        if source is None or source.logical_digest != source_id:
            return ()
        verified = await self._root_tool_outputs(thread_id, source_id, set(display_ids))
        return tuple(
            SavedToolOutputTarget(
                producing_thread_id=thread_id,
                source_id=source_id,
                location=RootToolOutputLocation(display_id=display_id),
            )
            for display_id in display_ids
            if display_id in verified
        )

    async def child_tool_targets(
        self, parent_thread_id: str, execution_id: str, call_ids: tuple[str, ...]
    ) -> tuple[SavedToolOutputTarget, ...]:
        head = await self._store.child_executions.get(execution_id)
        if (
            head is None
            or head.parent_thread_id != parent_thread_id
            or head.selected_checkpoint is None
            or head.status == "running"
            or not call_ids
        ):
            return ()
        checkpoint = await self._store.read_child_checkpoint(head)
        if checkpoint.execution_id != execution_id or checkpoint.child_thread_id != head.child_thread_id:
            return ()
        verified = await to_thread.run_sync(_child_tool_outputs, checkpoint, set(call_ids))
        return tuple(
            SavedToolOutputTarget(
                producing_thread_id=head.child_thread_id,
                source_id=head.selected_checkpoint.logical_digest,
                location=ChildToolOutputLocation(execution_id=execution_id, tool_call_id=call_id),
            )
            for call_id in call_ids
            if call_id in verified
        )

    async def child_outputs(
        self, parent_thread_id: str, execution_id: str, *, cursor: str | None = None, limit: int = 20
    ) -> SavedChildOutputPage:
        if not 1 <= limit <= 20:
            raise ThreadError("Child output page is outside supported bounds.", code="saved_output_output_page_invalid")
        head = await self._store.child_executions.get(execution_id)
        if (
            head is None
            or head.parent_thread_id != parent_thread_id
            or (head.selected_checkpoint is None and head.outcome is None)
            or head.status == "running"
        ):
            raise ThreadError(
                "Saved child output is unavailable in this parent scope.", code="saved_output_source_unavailable"
            )
        if head.outcome is not None:
            source_id = head.outcome.checkpoint_digest
            activities = ()
            final_answer = await child_outcome_answer(self._store.objects, head.outcome.display, execution_id)
        else:
            assert head.selected_checkpoint is not None
            source_id = head.selected_checkpoint.logical_digest
            checkpoint = await self._store.read_child_checkpoint(head)
            if checkpoint.execution_id != execution_id or checkpoint.child_thread_id != head.child_thread_id:
                raise ThreadError("Saved child output identity is invalid.", code="saved_output_source_unavailable")
            activities = checkpoint.display.activities
            final_answer = checkpoint.display.final_answer
        # Activity pagination is tied to full detail, even though the final
        # answer keeps its old saved-output target after expiry.
        selection = head.display_source_id
        assert selection is not None
        position = 0
        if cursor is not None:
            decoded = _decode_cursor(cursor, _ChildOutputCursor, code="saved_output_cursor_invalid")
            if (
                decoded.parent_thread_id != parent_thread_id
                or decoded.execution_id != execution_id
                or decoded.source_id != selection
                or decoded.position < 0
            ):
                raise StoreConflictError("Child output cursor selection changed.", code="saved_output_target_stale")
            position = decoded.position
        values: list[SavedOutputView] = []
        for index, activity in enumerate(activities):
            if activity.kind == "text" and activity.text is not None:
                target = SavedOutputTarget(
                    producing_thread_id=head.child_thread_id,
                    source_id=source_id,
                    location=ChildOutputLocation(execution_id=execution_id, activity=index),
                )
                values.append(
                    SavedOutputView(target=target, text=activity.text, offset=0, total_characters=len(activity.text))
                )
        if final_answer is not None:
            text = final_answer
            target = SavedOutputTarget(
                producing_thread_id=head.child_thread_id,
                source_id=source_id,
                location=ChildOutputLocation(execution_id=execution_id),
            )
            end = min(len(text), 64 * 1024)
            # Human inspection starts with the latest saved result, not an event log.
            values.insert(
                0,
                SavedOutputView(
                    target=target,
                    text=text[:end],
                    offset=0,
                    total_characters=len(text),
                    next_offset=end if end < len(text) else None,
                ),
            )
        if position > len(values):
            raise ThreadError("Child output cursor is outside saved output.", code="saved_output_cursor_invalid")
        end = min(len(values), position + limit)
        next_cursor = (
            _encode_cursor(
                _ChildOutputCursor(
                    parent_thread_id=parent_thread_id,
                    execution_id=execution_id,
                    source_id=selection,
                    position=end,
                )
            )
            if end < len(values)
            else None
        )
        return SavedChildOutputPage(
            detail_expired=head.detail_expired,
            source_id=source_id,
            outputs=tuple(values[position:end]),
            total=len(values),
            next_cursor=next_cursor,
        )

    async def _source(self, root_thread_id: str, target: SavedOutputTarget | SavedToolOutputTarget) -> ObjectRef:
        if isinstance(target.location, (RootOutputLocation, RootToolOutputLocation)):
            thread = await self._store.threads.get(root_thread_id)
            source = thread.continuation if thread is not None else None
            if target.producing_thread_id != root_thread_id:
                raise ThreadError("Root output belongs to another Thread.", code="saved_output_target_invalid")
        else:
            head = await self._store.child_executions.get(target.location.execution_id)
            if head is None or head.child_thread_id != target.producing_thread_id:
                raise ThreadError("Child output identity is invalid.", code="saved_output_target_invalid")
            thread = await self._store.threads.get(head.child_thread_id)
            seen: set[str] = set()
            while thread is not None and thread.parent_thread_id is not None and thread.thread_id not in seen:
                seen.add(thread.thread_id)
                thread = await self._store.threads.get(thread.parent_thread_id)
            if thread is None or thread.thread_id != root_thread_id:
                raise ThreadError("Child output belongs to another Thread family.", code="saved_output_target_invalid")
            if head.status == "running":
                raise ThreadError(
                    "Saved child output requires a terminal execution.", code="saved_output_source_unavailable"
                )
            if head.outcome is not None and head.outcome.checkpoint_digest == target.source_id:
                if isinstance(target.location, ChildToolOutputLocation) or target.location.activity is not None:
                    raise StoreConflictError("Child activity detail has expired.", code="subagent_detail_expired")
                return head.outcome.display
            source = head.selected_checkpoint
        if source is None or source.logical_digest != target.source_id:
            raise StoreConflictError(
                "Saved output selection changed or is unavailable; refetch.", code="saved_output_target_stale"
            )
        return source

    async def _text(self, target: SavedOutputTarget | SavedToolOutputTarget, source: ObjectRef) -> str:
        location = target.location
        if isinstance(location, RootToolOutputLocation):
            outputs = await self._root_tool_outputs(target.producing_thread_id, target.source_id, {location.display_id})
            if location.display_id in outputs:
                return outputs[location.display_id]
            raise ThreadError("Target is not a saved root tool result.", code="saved_output_target_invalid")
        if isinstance(location, ChildToolOutputLocation):
            head = await self._store.child_executions.get(location.execution_id)
            if head is None or head.selected_checkpoint != source:
                raise StoreConflictError("Saved output selection changed; refetch.", code="saved_output_target_stale")
            checkpoint = await self._store.read_child_checkpoint(head)
            if (
                checkpoint.execution_id == location.execution_id
                and checkpoint.child_thread_id == target.producing_thread_id
            ):
                outputs = await to_thread.run_sync(_child_tool_outputs, checkpoint, {location.tool_call_id})
                if location.tool_call_id in outputs:
                    return outputs[location.tool_call_id]
            raise ThreadError("Target is not a saved child tool result.", code="saved_output_target_invalid")
        if isinstance(location, RootOutputLocation):
            async with self._store.display_reader.selected(target.producing_thread_id, target.source_id) as (
                _,
                display,
            ):
                async for pointer in display.view(self._store.objects).pages(row=location.message):
                    if (
                        pointer.first_row is None
                        or pointer.last_row is None
                        or not pointer.first_row <= location.message <= pointer.last_row
                    ):
                        continue
                    page = await read_page(self._store.objects, pointer)
                    key = f"{location.message}:{location.part}"
                    link = next((link for link in page.links if link.kind == "legacy" and link.key == key), None)
                    if link is None:
                        continue
                    item = page.items[link.ordinal - pointer.first_ordinal]
                    if (
                        item.kind == "text_message"
                        and item.content.get("role") == "assistant"
                        and not item.content.get("subagentRunId")
                        and not item.content.get("acpSessionId")
                        and not any(_item_metadata(item).get(key) for key in ("a13n.context", "a13n.acp.scope"))
                        and _item_metadata(item).get("display") is not False
                    ):
                        value = await self._field(page, item, "text")
                        if isinstance(value, str):
                            return value
                    break
        else:
            if source.object_kind == ObjectKind.continuation_display:
                answer = await child_outcome_answer(self._store.objects, source, location.execution_id)
                if answer is not None:
                    return answer
                raise ThreadError("Child outcome has no saved final answer.", code="saved_output_target_invalid")
            checkpoint = await self._store.objects.read_model(source, StoredChildCheckpoint)
            if (
                checkpoint.execution_id == location.execution_id
                and checkpoint.child_thread_id == target.producing_thread_id
            ):
                if location.activity is None and checkpoint.display.final_answer is not None:
                    return checkpoint.display.final_answer
                if location.activity is not None and location.activity < len(checkpoint.display.activities):
                    activity = checkpoint.display.activities[location.activity]
                    if activity.kind == "text" and activity.text is not None:
                        return activity.text
        raise ThreadError("Target is not saved visible assistant text.", code="saved_output_target_invalid")

    async def _field(self, page: DisplayPage, item: Item, field: str) -> JsonValue:
        edge = next((edge for edge in page.fields.get(item.id, ()) if edge.field == field), None)
        if edge is not None:
            return await read_value(self._store.objects, edge, item.content_refs.get(field))
        return item.content.get(field)

    async def _root_tool_outputs(self, thread_id: str, source_id: str, ids: set[str]) -> dict[str, str]:
        result: dict[str, str] = {}
        async with self._store.display_reader.selected(thread_id, source_id) as (_, display):
            async for pointer in display.view(self._store.objects).pages(reverse=True):
                page = await read_page(self._store.objects, pointer)
                for item in page.items:
                    if item.id not in ids or item.kind != "tool_call" or item.content.get("a13n.legacy_part"):
                        continue
                    restored = await restore_item(self._store.objects, page, item)
                    output = await to_thread.run_sync(_tool_output, restored)
                    if output is not None:
                        result[item.id] = output
                if ids <= result.keys():
                    break
        return result
