"""Wire previews for collapsed work; selected storage and live events stay lossless."""

from __future__ import annotations

import json
from hashlib import sha256

from a13n_stream_protocol.display import ContentRef, Item
from pydantic import JsonValue

_PREVIEW_BYTES = 512
_TOOL_FIELDS = ("arguments", "value", "result", "result_parts", "applied_edit")
# Fields used by collapsed tool labels, status, links and background work. Keep
# identifiers intact; only display text may be shortened.
_IDENTITY = frozenset(
    {
        "Action",
        "Path",
        "StartLine",
        "EndLine",
        "TaskId",
        "accepted",
        "alias",
        "execution_id",
        "exit_code",
        "filePath",
        "file_path",
        "group",
        "key",
        "mode",
        "name",
        "observation_id",
        "ok",
        "path",
        "process_id",
        "project_id",
        "run_id",
        "signal",
        "subagent_name",
        "target_id",
        "task_id",
        "thread_id",
        "tool",
        "tool_name",
        "type",
    }
)
_LABEL_TEXT = frozenset(
    {"CommandLine", "command", "message", "pattern", "prompt", "q", "query", "subject", "text", "title", "url"}
)
_NESTED = {
    "status": ("phase", "exit_code"),
    "error": ("code", "message"),
    "stdout": ("content_complete", "coverage", "omitted_before_bytes"),
    "stderr": ("content_complete", "coverage", "omitted_before_bytes"),
}


def _utf8(value: str) -> bytes | None:
    try:
        return value.encode()
    except UnicodeEncodeError:
        return None


def _json(value: JsonValue) -> bytes | None:
    try:
        return _utf8(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
    except RecursionError:
        return None


def _prefix(value: str, limit: int = _PREVIEW_BYTES) -> str:
    return value.encode(errors="backslashreplace")[:limit].decode(errors="ignore")


def _parsed(value: JsonValue) -> JsonValue:
    if isinstance(value, str) and value.lstrip().startswith(("{", "[")):
        try:
            return json.loads(value)
        except (ValueError, RecursionError):
            pass
    return value


def _tool_preview(value: dict[str, JsonValue], text_limit: int) -> dict[str, JsonValue]:
    preview: dict[str, JsonValue] = {key: entry for key, entry in value.items() if key in _IDENTITY or key == "receipt"}
    for key in _LABEL_TEXT.intersection(value):
        entry = value[key]
        if isinstance(entry, str):
            preview[key] = _prefix(entry, text_limit)
    for key, fields in _NESTED.items():
        entry = value.get(key)
        if isinstance(entry, dict):
            preview[key] = {
                field: _prefix(part, text_limit)
                if key == "error" and field == "message" and isinstance(part, str)
                else part
                for field in fields
                if (part := entry.get(field)) is not None
            }
        elif key == "status" and isinstance(entry, str):
            preview[key] = entry
    if isinstance(value.get("arguments"), dict):
        # Tool Search uses the shape to distinguish calls from discovery.
        preview["arguments"] = {}
    if isinstance(thread := value.get("thread"), dict):
        nested = thread.get("thread")
        preview["thread"] = _tool_preview(nested if isinstance(nested, dict) else thread, text_limit)
    if isinstance(urls := value.get("urls"), list):
        preview["urls"] = [_prefix(url, text_limit) for url in urls[:4] if isinstance(url, str)]
    return preview


def _preview(field: str, value: JsonValue, stored: ContentRef | None, tool: JsonValue) -> JsonValue:
    if field == "result_parts":
        return []
    if field == "text":
        return _prefix(value) if isinstance(value, str) else None
    parsed = _parsed(value)
    if isinstance(value, str) and "\\u" in value and isinstance(parsed, (dict, list)) and _json(parsed) is None:
        # JSON decoding can introduce lone surrogates into valid wire text.
        return _prefix(value)
    if field == "applied_edit":
        if isinstance(parsed, dict) and isinstance(path := parsed.get("file_path"), str):
            return {"alias": parsed.get("alias"), "file_path": path, "omitted": True}
        # Older external structured previews may be a partial JSON string.
        return {"omitted": True} if stored else None
    if isinstance(parsed, dict):
        for limit in (128, 64, 24):
            preview = _tool_preview(parsed, limit)
            if (encoded := _json(preview)) is not None and len(encoded) <= _PREVIEW_BYTES:
                return preview
        # Keep original identity values when the exact header itself is large.
    elif isinstance(parsed, list):
        if tool == "tool_execution_info" and field in {"value", "result"}:
            return {"executions_listed": len(parsed)}
        if all(isinstance(entry, dict) for entry in parsed):
            rows: list[JsonValue] = [_tool_preview(entry, 64) for entry in parsed if isinstance(entry, dict)]
            if (encoded := _json(rows)) is not None and len(encoded) <= _PREVIEW_BYTES:
                return rows
        # Apart from the execution count above, array results are detail-only.
        # Do not send a fragment that looks like a complete set of results.
        if field in {"value", "result"}:
            return []
    elif isinstance(parsed, str):
        if stored and (stored.media_type == "application/json" or parsed.lstrip().startswith(("{", "["))):
            return [] if parsed.lstrip().startswith("[") else {}
        return _prefix(parsed)
    return None


def compact_work(item: Item) -> Item:
    """Build the same authorized preview for a window and for inline hydration."""
    name = item.content.get("toolCallName")
    if item.kind == "reasoning_message":
        fields = ("text",)
    elif item.kind == "tool_call":
        if isinstance(name, str) and ("ask_user_question" in name or name.endswith("post_to_inbox")):
            return item
        fields = _TOOL_FIELDS
    else:
        return item

    content, refs = item.content.copy(), item.content_refs.copy()
    for field in fields:
        if field not in content:
            continue
        value = content[field]
        stored = refs.get(field)
        media = "text/plain" if isinstance(value, str) else "application/json"
        encoded = _utf8(value) if isinstance(value, str) else _json(value)
        stored_preview = _utf8(stored.preview) if stored else b""
        if encoded is None:
            # An in-memory value without a UTF-8 representation cannot be
            # served as inline hydration. Keep an existing storage ref intact.
            content[field] = _prefix(value) if isinstance(value, str) else [] if isinstance(value, list) else {}
            if stored is not None:
                refs[field] = stored.model_copy(update={"preview": _prefix(stored.preview)})
            continue
        if len(encoded) <= _PREVIEW_BYTES and stored_preview is not None and len(stored_preview) <= _PREVIEW_BYTES:
            continue
        summary = _preview(field, value, stored, name)
        preview = _utf8(summary) if isinstance(summary, str) else _json(summary)
        if summary is None or preview is None:
            if stored is not None:
                refs[field] = stored.model_copy(update={"preview": _prefix(stored.preview)})
            continue
        text = preview.decode()
        if stored is None:
            if len(preview) >= len(encoded):
                continue
            digest = sha256(b"\0".join((media.encode(), field.encode(), encoded))).hexdigest()[:32]
            refs[field] = ContentRef(
                id=f"inline_{digest}", size_bytes=len(encoded), media_type=media, preview=_prefix(text)
            )
        else:
            refs[field] = stored.model_copy(update={"preview": _prefix(text)})
        content[field] = summary
    return item.model_copy(update={"content": content, "content_refs": refs})
