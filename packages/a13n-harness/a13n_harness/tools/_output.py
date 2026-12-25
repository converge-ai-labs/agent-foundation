"""Generic tool result bounding, redaction, acknowledgement, and run-private spills."""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import AsyncIterable, AsyncIterator, Iterator, Mapping
from contextvars import ContextVar
from copy import deepcopy
from dataclasses import replace
from typing import TYPE_CHECKING, Any, cast
from uuid import uuid4

from pydantic import JsonValue, ValidationError
from pydantic_ai import TextContent, ToolReturn
from pydantic_ai.exceptions import ToolFailed
from pydantic_ai.messages import CachePoint

from a13n_harness._json import (
    dump_json_bytes,
    dump_json_text,
    is_sensitive_key,
    redact_bearer,
    redact_json,
    require_finite_json,
)
from a13n_harness._tool_execution import _ACP_HOST_TOOL
from a13n_harness.content import content_items
from a13n_harness.environment._mount_path import operation_path_parent
from a13n_harness.environment.mounts import EnvironmentFileRef
from a13n_harness.tools.diagnostics import SYSTEM_FAILURE_METADATA_KEY, ReportedToolFailure, system_failure

if TYPE_CHECKING:
    from a13n_harness.context import AgentContext
    from a13n_harness.environment.providers import FileScopeSelection
    from a13n_harness.tools.metadata import ToolOutputPolicy

DEFAULT_TOOL_OUTPUT_CHARS = 12_000
FINAL_TOOL_OUTPUT_HARD_CHARS = 20_000

# Nested CodeAct calls retain their execution value until the outer runner settles.
_NESTED_TOOL_EXECUTION: ContextVar[bool] = ContextVar("a13n_nested_tool_execution", default=False)
TOOL_CONTENT_METADATA_KEY = "a13n.tool-content"


class AcknowledgedToolOutput(dict[str, JsonValue]):
    """Ordinary JSON mapping marked as proactively bounded by its Toolset."""


def acknowledge_tool_output(value: Mapping[str, JsonValue]) -> dict[str, JsonValue]:
    """Attach the process-local acknowledgement without changing model-visible shape."""
    return cast(dict[str, JsonValue], AcknowledgedToolOutput(dict(value)))


def is_acknowledged_tool_output(value: object) -> bool:
    """Return whether a result carries the Harness-owned acknowledgement type."""
    return isinstance(value, AcknowledgedToolOutput)


def _delivery_failure(code: str, message: str) -> ToolFailed:
    return system_failure(
        code,
        message,
        hint="The tool already returned. Check the original operation before repeating any side effect.",
    )


def _output_limit_failure(policy: ToolOutputPolicy) -> ToolFailed:
    return _delivery_failure(
        "tool_result_too_large",
        f"Tool result exceeded its output limit ({FINAL_TOOL_OUTPUT_HARD_CHARS} characters or "
        f"{policy.max_inline_bytes} inline bytes).",
    )


async def _apply_result_policy(
    result: Any,
    policy: ToolOutputPolicy,
    *,
    context: AgentContext | None = None,
    reject_non_json: bool = True,
) -> Any:
    """Apply the textual result boundary without rewriting native media."""
    if isinstance(result, ReportedToolFailure) and result.system:
        value = await _apply_json_result_policy(result, policy, context=context)
        return ToolReturn(return_value=value, metadata={SYSTEM_FAILURE_METADATA_KEY: True})
    if is_acknowledged_tool_output(result):
        return await _apply_acknowledged_json_result_policy(result, policy)
    if isinstance(result, ToolReturn):
        return await _apply_native_tool_return_policy(
            result,
            policy,
            context=context,
            reject_non_json=reject_non_json,
        )
    if not reject_non_json and not _is_native_json_result(result):
        return result
    return await _apply_json_result_policy(result, policy, context=context)


async def _apply_acknowledged_json_result_policy(
    result: Any,
    policy: ToolOutputPolicy,
) -> JsonValue:
    """Keep semantic Toolset output intact unless it violates the larger hard ceiling."""
    try:
        value = _project_json_result(result)
        safe_value = redact_json(value) if policy.redact else deepcopy(value)
        output_chars, output_bytes, head, tail = _scan_json(
            safe_value,
            keep_bytes=min(policy.max_inline_bytes, FINAL_TOOL_OUTPUT_HARD_CHARS) // 2,
        )
    except (RecursionError, TypeError, ValueError, ValidationError) as exc:
        raise _delivery_failure("tool_result_invalid", "Tool returned an invalid result.") from exc
    if output_chars <= FINAL_TOOL_OUTPUT_HARD_CHARS and output_bytes <= policy.max_output_bytes:
        return safe_value
    return _bounded_json_preview(
        safe_value,
        output_chars=output_chars,
        output_bytes=output_bytes,
        output_file=None,
        head=head,
        tail=tail,
        char_limit=FINAL_TOOL_OUTPUT_HARD_CHARS,
        byte_limit=policy.max_inline_bytes,
    )


async def _apply_json_result_policy(
    result: Any,
    policy: ToolOutputPolicy,
    *,
    context: AgentContext | None,
) -> JsonValue:
    try:
        value = _project_json_result(result)
        safe_value = redact_json(value) if policy.redact else deepcopy(value)
        output_chars, output_bytes, head, tail = _scan_json(
            safe_value,
            keep_bytes=min(policy.max_inline_bytes, FINAL_TOOL_OUTPUT_HARD_CHARS) // 2,
        )
    except (RecursionError, TypeError, ValueError, ValidationError) as exc:
        raise _delivery_failure("tool_result_invalid", "Tool returned an invalid result.") from exc

    if output_chars <= FINAL_TOOL_OUTPUT_HARD_CHARS and output_bytes <= policy.max_inline_bytes:
        return safe_value
    if policy.overflow == "fail":
        raise _output_limit_failure(policy)

    output_file: dict[str, str] | None = None
    if policy.overflow == "spill" and output_bytes <= policy.max_output_bytes and context is not None:
        encoded = dump_json_bytes(safe_value)
        output_file = await context._spill_tool_result(encoded, suffix=".json")

    return _bounded_json_preview(
        safe_value,
        output_chars=output_chars,
        output_bytes=output_bytes,
        output_file=output_file,
        head=head,
        tail=tail,
        char_limit=FINAL_TOOL_OUTPUT_HARD_CHARS,
        byte_limit=policy.max_inline_bytes,
    )


async def _apply_native_tool_return_policy(
    result: ToolReturn,
    policy: ToolOutputPolicy,
    *,
    context: AgentContext | None,
    reject_non_json: bool,
) -> ToolReturn:
    """Bound textual fields while preserving every native multimodal value."""
    try:
        tools = None if result.tools is None else list(result.tools)
        char_limit, byte_limit = FINAL_TOOL_OUTPUT_HARD_CHARS, policy.max_inline_bytes
        for name in tools or ():
            if not isinstance(name, str):
                raise TypeError("deferred tool names must be strings")
            char_limit -= len(name)
            byte_limit -= len(name.encode("utf-8"))
        if min(char_limit, byte_limit) < 0:
            raise _output_limit_failure(policy)

        return_value = result.return_value
        json_result = reject_non_json or _is_native_json_result(return_value)
        if json_result:
            value = _project_json_result(return_value)
            return_value = redact_json(value) if policy.redact else deepcopy(value)

        content = [result.content] if isinstance(result.content, str) else list(result.content or ())
        text_items: dict[int, str] = {}
        for index, item in enumerate(content):
            if isinstance(item, str | TextContent):
                text = item if isinstance(item, str) else item.content
                if not isinstance(text, str):
                    raise TypeError("native text fields must be strings")
                text_items[index] = redact_bearer(text) if policy.redact else text

        return_value, text_items = await _fit_native_tool_text(
            return_value, json_result, text_items, policy, context=context, char_limit=char_limit, byte_limit=byte_limit
        )
        projected_content: list[Any] = []
        for index, item in enumerate(content):
            if isinstance(item, str | TextContent):
                item = (
                    text_items[index]
                    if isinstance(item, str)
                    else replace(
                        item,
                        content=text_items[index],
                        metadata=(
                            None
                            if item.metadata is None
                            else await _apply_optional_json_result_policy(
                                item.metadata, policy, context=context, reject_non_json=reject_non_json
                            )
                        ),
                    )
                )
            projected_content.append(item)
        native_content: str | list[Any] | tuple[Any, ...] | None
        if isinstance(result.content, str):
            native_content = text_items[0]
        elif isinstance(result.content, tuple):
            native_content = tuple(projected_content)
        else:
            native_content = None if result.content is None else projected_content
        projected_metadata = (
            None
            if result.metadata is None
            else await _apply_optional_json_result_policy(
                result.metadata,
                policy,
                context=context,
                reject_non_json=reject_non_json,
            )
        )
        return ToolReturn(
            return_value=return_value,
            content=native_content,
            metadata=projected_metadata,
            tools=tools,
        )
    except ToolFailed:
        raise
    except (RecursionError, TypeError, ValueError, ValidationError) as exc:
        raise _delivery_failure("tool_result_invalid", "Tool returned invalid native content.") from exc


def _render_tool_return(result: ToolReturn) -> ToolReturn:
    """Lower supplemental values to native multimodal tool content at settlement.

    The first item remains the structured execution result. Presentation uses
    that explicit boundary, while native adapters render the complete tool part.
    CodeAct's nested calls defer lowering until the outer runner settles.
    """
    # ACP's MCP bridge renders the original supplemental content itself.
    if (
        result.content is None
        or _NESTED_TOOL_EXECUTION.get()
        or _ACP_HOST_TOOL.get()
        or TOOL_CONTENT_METADATA_KEY in (result.metadata or {})
    ):
        return result
    supplement = [result.content] if isinstance(result.content, str) else result.content
    # CachePoint is native request control, not tool data. Keep those markers
    # in the native supplemental field so adapters apply their cache semantics.
    cache_points = [item for item in supplement if isinstance(item, CachePoint)]
    items = [item for item in supplement if not isinstance(item, CachePoint)]
    projected = [item.content if isinstance(item, TextContent) else item for item in items]
    return replace(
        result,
        return_value=[result.return_value, *projected],
        content=cache_points or None,
        metadata={
            **(result.metadata or {}),
            TOOL_CONTENT_METADATA_KEY: {
                "result_index": 0,
                "items": [
                    item.metadata.model_copy(
                        update={"display": False, "source_id": item.metadata.source_id or "a13n.tool"}
                    ).model_dump(mode="json")
                    for item in content_items(items)
                ],
            },
        },
    )


def tool_execution_value(content: Any, metadata: dict[str, Any] | None) -> Any:
    """Project a settled tool result without leaking native media payloads."""
    if metadata is not None and TOOL_CONTENT_METADATA_KEY in metadata:
        return content[metadata[TOOL_CONTENT_METADATA_KEY]["result_index"]]
    return content


async def _apply_optional_json_result_policy(
    value: Any,
    policy: ToolOutputPolicy,
    *,
    context: AgentContext | None,
    reject_non_json: bool,
) -> Any:
    if not reject_non_json and not _is_native_json_result(value):
        return value
    return await _apply_json_result_policy(value, policy, context=context)


async def _fit_native_tool_text(
    return_value: Any,
    json_result: bool,
    text_items: dict[int, str],
    policy: ToolOutputPolicy,
    *,
    context: AgentContext | None,
    char_limit: int,
    byte_limit: int,
) -> tuple[Any, dict[int, str]]:
    keep_bytes = min(char_limit, byte_limit) // 2
    chars, size, head, tail = _scan_json(return_value, keep_bytes=keep_bytes) if json_result else (0, 0, b"", b"")
    text_sizes = {index: len(text.encode("utf-8")) for index, text in text_items.items()}
    text_chars = sum(len(text) for text in text_items.values())
    text_bytes = sum(text_sizes.values())
    if chars + text_chars <= char_limit and size + text_bytes <= byte_limit:
        return return_value, text_items
    if policy.overflow == "fail":
        raise _output_limit_failure(policy)

    def preview_json(ch: int, by: int, output_file: dict[str, str] | None) -> JsonValue | None:
        if min(ch, by) <= 0:
            return None
        preview = _bounded_json_preview(
            return_value,
            output_chars=chars,
            output_bytes=size,
            output_file=output_file,
            head=head,
            tail=tail,
            char_limit=ch,
            byte_limit=by,
        )
        return preview if json_fits(preview, char_limit=ch, byte_limit=by) else None

    # Prefer to keep supplemental text intact when the structured preview fits beside it.
    result_chars, result_bytes = char_limit - text_chars, byte_limit - text_bytes
    intact_text_preview = preview_json(result_chars, result_bytes, None) if json_result else None
    spill: dict[str, str] | None = None
    result_only_spill = False
    if policy.overflow == "spill" and context is not None:
        texts = list(text_items.values())
        if not json_result and len(texts) == 1:
            if text_bytes <= policy.max_output_bytes:
                spill = await context._spill_tool_result(texts[0].encode("utf-8"), suffix=".txt")
        else:
            payload: JsonValue = return_value if not text_bytes else list(texts)
            if json_result and text_bytes:
                payload = {"return_value": return_value, "content": payload}
            _, payload_bytes, _, _ = _scan_json(payload, keep_bytes=0)
            if payload_bytes <= policy.max_output_bytes:
                spill = await context._spill_tool_result(dump_json_bytes(payload), suffix=".json")
            elif intact_text_preview is not None and size <= policy.max_output_bytes:
                # The full result exceeds the spill ceiling, but the structured value alone fits.
                spill = await context._spill_tool_result(dump_json_bytes(return_value), suffix=".json")
                result_only_spill = spill is not None

    if intact_text_preview is not None:
        if spill is None:
            return intact_text_preview, text_items
        preview = preview_json(result_chars, result_bytes, spill)
        if preview is not None:
            return preview, text_items
    if not text_bytes:
        raise _output_limit_failure(policy)

    text_spill = None if result_only_spill else spill
    notice = (
        f"\n[tool result truncated; output_chars={text_chars}; output_bytes={text_bytes}; "
        f"output_file={dump_json_text(text_spill) if text_spill else 'unavailable'}]\n"
    )
    compact = "\n[truncated]"
    # Reserve one complete notice and enough space to mark every other shortened slot.
    notice_slot = max(text_sizes, key=text_sizes.__getitem__)
    markers: dict[int, str] = {}
    for index, text in text_items.items():
        # A short multibyte string may cost fewer characters than the compact label.
        marker = compact if len(text) >= len(compact) else "…"
        if index != notice_slot and text_sizes[index] > len(marker.encode("utf-8")):
            markers[index] = marker
    markers[notice_slot] = notice  # Let the largest slot use any remaining budget.

    def try_fit(candidate_markers: dict[int, str], *, empty_others: bool) -> tuple[Any, int, int] | None:
        if empty_others:
            min_chars = sum(len(marker) for marker in candidate_markers.values())
            min_bytes = sum(len(marker.encode("utf-8")) for marker in candidate_markers.values())
        else:
            min_chars = sum(len(candidate_markers.get(index, text)) for index, text in text_items.items())
            min_bytes = sum(
                len(candidate_markers[index].encode("utf-8")) if index in candidate_markers else item_size
                for index, item_size in text_sizes.items()
            )
        spare_chars, spare_bytes = char_limit - min_chars, byte_limit - min_bytes
        if min(spare_chars, spare_bytes) < 0:
            return None
        candidate, c_chars, c_size = return_value, chars, size
        if json_result and (c_chars > spare_chars or c_size > spare_bytes):
            # The notice already carries the recovery reference if there is no room to repeat it.
            preview = preview_json(spare_chars, spare_bytes, spill)
            if preview is None and text_spill is not None:
                preview = preview_json(spare_chars, spare_bytes, None)
            if preview is None:
                return None
            candidate = preview
            c_chars, c_size, _, _ = _scan_json(candidate, keep_bytes=0)
        rem_chars, rem_bytes = spare_chars - c_chars, spare_bytes - c_size
        if min(rem_chars, rem_bytes) < 0:
            return None
        return candidate, rem_chars, rem_bytes

    fitted = try_fit(markers, empty_others=False)
    if fitted is not None:
        return_value, remaining_chars, remaining_bytes = fitted
        # Split remaining budget among these slots; unused capacity rolls into the next slot.
        projected = text_items.copy()
        for slots_left, (index, marker) in zip(range(len(markers), 0, -1), markers.items(), strict=True):
            marker_bytes = len(marker.encode("utf-8"))
            limit_chars = len(marker) + remaining_chars // slots_left
            limit_bytes = marker_bytes + remaining_bytes // slots_left
            text = text_items[index]
            if index == notice_slot or len(text) > limit_chars or text_sizes[index] > limit_bytes:
                text = _bounded_head_tail_text(text, marker=marker, char_limit=limit_chars, byte_limit=limit_bytes)
            projected[index] = text
            remaining_chars -= len(text) - len(marker)
            remaining_bytes -= len(text.encode("utf-8")) - marker_bytes
        return return_value, projected

    if result_only_spill and intact_text_preview is not None:
        return intact_text_preview, text_items

    # Fall back to one complete truncation notice when per-slot markers alone exhaust the budget.
    single_notice_slot = max(index for index, item_size in text_sizes.items() if item_size)
    fitted = try_fit({single_notice_slot: notice}, empty_others=True)
    if fitted is None:
        raise _output_limit_failure(policy)
    return_value, remaining_chars, remaining_bytes = fitted
    projected = {}
    for index, text in text_items.items():
        if index == single_notice_slot:
            continue
        if len(text) <= remaining_chars and text_sizes[index] <= remaining_bytes:
            kept = text
        else:
            kept = _bounded_text_prefix(text, char_limit=remaining_chars, byte_limit=remaining_bytes)
        projected[index] = kept
        remaining_chars -= len(kept)
        remaining_bytes -= len(kept.encode("utf-8"))
    notice_bytes = len(notice.encode("utf-8"))
    projected[single_notice_slot] = _bounded_head_tail_text(
        text_items[single_notice_slot],
        marker=notice,
        char_limit=len(notice) + remaining_chars,
        byte_limit=notice_bytes + remaining_bytes,
    )
    return return_value, projected


def _bounded_json_preview(
    value: JsonValue,
    *,
    output_chars: int,
    output_bytes: int,
    output_file: dict[str, str] | None,
    head: bytes,
    tail: bytes,
    char_limit: int,
    byte_limit: int,
) -> dict[str, JsonValue]:
    leaf_limit = max(8, min(char_limit, byte_limit) // 4)
    while leaf_limit >= 8:
        result = _truncate_json_strings(value, leaf_limit)
        envelope: dict[str, JsonValue] = {
            "result": result,
            "truncated": True,
            "output_chars": output_chars,
            "output_bytes": output_bytes,
            "output_file": cast(JsonValue, output_file),
        }
        if json_fits(envelope, char_limit=char_limit, byte_limit=byte_limit):
            return envelope
        leaf_limit //= 2

    head_text = head.decode("utf-8", errors="ignore")
    tail_text = tail.decode("utf-8", errors="ignore")
    omitted_chars = max(0, output_chars - len(head_text) - len(tail_text))
    omitted_bytes = max(0, output_bytes - len(head) - len(tail))
    preview = f"{head_text}\n[... {omitted_chars} characters / {omitted_bytes} bytes omitted ...]\n{tail_text}"
    envelope = {
        "result": "",
        "truncated": True,
        "output_chars": output_chars,
        "output_bytes": output_bytes,
        "output_file": cast(JsonValue, output_file),
    }
    low = 0
    high = len(preview)
    while low <= high:
        retained = (low + high) // 2
        candidate = _head_tail_chars(preview, retained)
        envelope["result"] = candidate
        if json_fits(envelope, char_limit=char_limit, byte_limit=byte_limit):
            low = retained + 1
        else:
            high = retained - 1
    envelope["result"] = _head_tail_chars(preview, max(0, high))
    return envelope


def _truncate_json_strings(value: JsonValue, limit: int) -> JsonValue:
    if isinstance(value, str):
        if len(value) <= limit and len(value.encode("utf-8")) <= limit:
            return value
        marker = "\n[... truncated ...]\n"
        return _bounded_head_tail_text(
            value,
            marker=marker,
            char_limit=limit,
            byte_limit=limit,
        )
    if isinstance(value, list):
        return [_truncate_json_strings(item, limit) for item in value]
    if isinstance(value, dict):
        return {key: _truncate_json_strings(item, limit) for key, item in value.items()}
    return value


def _bounded_head_tail_text(
    value: str,
    *,
    marker: str,
    char_limit: int,
    byte_limit: int,
) -> str:
    if char_limit <= 0 or byte_limit <= 0:
        return ""
    if len(marker) > char_limit or len(marker.encode("utf-8")) > byte_limit:
        return _bounded_text_prefix(marker, char_limit=char_limit, byte_limit=byte_limit)
    low = 0
    high = len(value)
    while low <= high:
        retained = (low + high) // 2
        head_size = retained // 2
        tail_size = retained - head_size
        tail = value[-tail_size:] if tail_size else ""
        candidate = f"{value[:head_size]}{marker}{tail}"
        if len(candidate) <= char_limit and len(candidate.encode("utf-8")) <= byte_limit:
            low = retained + 1
        else:
            high = retained - 1
    head_size = max(0, high) // 2
    tail_size = max(0, high) - head_size
    tail = value[-tail_size:] if tail_size else ""
    return f"{value[:head_size]}{marker}{tail}"


def _head_tail_chars(value: str, retained: int) -> str:
    head_size = retained // 2
    tail_size = retained - head_size
    tail = value[-tail_size:] if tail_size else ""
    return f"{value[:head_size]}{tail}"


def _bounded_text_prefix(value: str, *, char_limit: int, byte_limit: int) -> str:
    low = 0
    high = min(len(value), char_limit)
    while low <= high:
        selected = (low + high) // 2
        if len(value[:selected].encode("utf-8")) <= byte_limit:
            low = selected + 1
        else:
            high = selected - 1
    return value[: max(0, high)]


def json_fits(value: JsonValue, *, char_limit: int, byte_limit: int) -> bool:
    text = dump_json_text(value)
    return len(text) <= char_limit and len(text.encode("utf-8")) <= byte_limit


def _scan_json(value: JsonValue, *, keep_bytes: int) -> tuple[int, int, bytes, bytes]:
    total_chars = 0
    total_bytes = 0
    head = bytearray()
    tail = bytearray()
    for chunk in _iter_json(value, redact=False):
        total_chars += len(chunk.decode("utf-8"))
        total_bytes += len(chunk)
        if len(head) < keep_bytes:
            head.extend(chunk[: keep_bytes - len(head)])
        if keep_bytes:
            tail.extend(chunk)
            if len(tail) > keep_bytes:
                del tail[: len(tail) - keep_bytes]
    return total_chars, total_bytes, bytes(head), bytes(tail)


def _project_json_result(result: Any) -> JsonValue:
    if not _is_native_json(result):
        raise TypeError("Tool results must be native JSON values")
    return cast(JsonValue, result)


def _is_native_json_result(value: Any) -> bool:
    try:
        return _is_native_json(value)
    except ValueError:
        return False


def _is_native_json(value: Any, active: set[int] | None = None) -> bool:
    if value is None or isinstance(value, str | bool | int):
        return True
    if isinstance(value, float):
        require_finite_json(value)
        return True
    if not isinstance(value, list | dict):
        return False

    active = active if active is not None else set()
    value_id = id(value)
    if value_id in active:
        raise ValueError("JSON values cannot contain cycles")
    active.add(value_id)
    try:
        if isinstance(value, list):
            return all(_is_native_json(item, active) for item in value)
        return all(isinstance(key, str) and _is_native_json(item, active) for key, item in value.items())
    finally:
        active.remove(value_id)


def _iter_json(value: JsonValue, *, redact: bool) -> Iterator[bytes]:
    if value is None:
        yield b"null"
    elif value is True:
        yield b"true"
    elif value is False:
        yield b"false"
    elif isinstance(value, int | float):
        yield json.dumps(value, allow_nan=False).encode("ascii")
    elif isinstance(value, str):
        yield from _iter_json_string(redact_bearer(value) if redact else value)
    elif isinstance(value, list):
        yield b"["
        for index, item in enumerate(value):
            if index:
                yield b","
            yield from _iter_json(item, redact=redact)
        yield b"]"
    else:
        yield b"{"
        for index, (key, item) in enumerate(value.items()):
            if index:
                yield b","
            yield from _iter_json_string(key)
            yield b":"
            if redact and is_sensitive_key(key, value=item):
                yield b'"[REDACTED]"'
            else:
                yield from _iter_json(item, redact=redact)
        yield b"}"


def _iter_json_string(value: str, *, chunk_size: int = 4096) -> Iterator[bytes]:
    yield b'"'
    for offset in range(0, len(value), chunk_size):
        encoded = json.dumps(value[offset : offset + chunk_size], ensure_ascii=False)[1:-1]
        yield encoded.encode("utf-8")
    yield b'"'


class _ToolResultSpillStore:
    """Best-effort run-private spill directories pinned to their original selections."""

    def __init__(self, context: AgentContext, *, directory: EnvironmentFileRef | None = None) -> None:
        run_digest = hashlib.sha256(context.run_id.encode("utf-8")).hexdigest()[:12]
        self._environment = context.environment
        self._directory = directory if directory is not None else context.tool_result_directory
        self._run_directory_prefix = f"run-{run_digest}"
        self._directories: dict[tuple[str, str], tuple[FileScopeSelection, str]] = {}
        self._next_sequence = 1
        self._closed = False
        self._lock = asyncio.Lock()

    async def write(self, data: bytes, *, suffix: str) -> EnvironmentFileRef | None:
        return await self.write_stream(_byte_chunks(data), suffix=suffix)

    async def write_stream(self, chunks: AsyncIterable[bytes], *, suffix: str) -> EnvironmentFileRef | None:
        if suffix not in {".json", ".txt"}:
            raise ValueError("tool result spill suffix is invalid")
        async with self._lock:
            if self._closed:
                return None
            try:
                parent = self._directory
                base = parent.path if parent else ".a13n/tmp/tool-results"
                directory = f"{base.rstrip('/')}/{self._run_directory_prefix}-{uuid4().hex[:12]}"
                selection = await self._environment.resolve_files(directory, alias=parent.alias if parent else None)
                directory = selection.require_resolved_path().path
                key = (selection.resolved_path.mount_id, selection.observed_generation)
                record = self._directories.get(key)
                if record is not None:
                    selection, directory = record
                async with self._environment.open_files(selection) as files:
                    if record is None:
                        await files.mkdir(operation_path_parent(directory), parents=True, exist_ok=True)
                        await files.mkdir(directory, exist_ok=False)
                        # Own the leaf as soon as it exists, including failed writes.
                        self._directories[key] = (selection, directory)
                    path = f"{directory}/tool-result-{self._next_sequence}{suffix}"
                    self._next_sequence += 1
                    await files.write_bytes_stream(path, chunks, mode="create")
                current = self._environment.select_files(directory, alias=selection.alias)
                if (
                    current.resolved_path != selection.resolved_path
                    or current.observed_generation != selection.observed_generation
                ):
                    return None
            except Exception:
                return None
            return EnvironmentFileRef(alias=selection.alias, path=path)

    async def close(self) -> None:
        async with self._lock:
            if self._closed:
                return
            self._closed = True
            for selection, directory in self._directories.values():
                try:
                    async with self._environment.open_files(selection) as files:
                        await files.remove(directory, recursive=True)
                except Exception:
                    # Retired or unavailable selections may leave files behind. Never
                    # reselect a replacement or turn completed effects into retries.
                    continue
            self._directories.clear()


async def _byte_chunks(data: bytes) -> AsyncIterator[bytes]:
    for offset in range(0, len(data), 64 * 1024):
        yield data[offset : offset + 64 * 1024]
