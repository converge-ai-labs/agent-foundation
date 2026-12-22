"""Small shared checks for bounded Harness JSON boundaries."""

from __future__ import annotations

import json
import math
import re
from collections.abc import Iterator
from dataclasses import is_dataclass
from functools import lru_cache
from typing import Any

from pydantic import BaseModel, JsonValue, TypeAdapter

_ANY_ADAPTER = TypeAdapter(Any)
_JSON_ADAPTER = TypeAdapter(JsonValue)

_BEARER_REPLACEMENT = "Bearer [REDACTED]"
_BEARER_VALUE = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+")
_SENSITIVE_KEY_SEGMENTS = frozenset(
    {
        "authorization",
        "credential",
        "credentials",
        "grant",
        "grants",
        "password",
        "passwd",
        "secret",
        "token",
    }
)


def require_finite_json(value: Any, _active: set[int] | None = None) -> None:
    """Reject non-finite numbers and cycles in an otherwise JSON-shaped value."""
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("JSON numbers must be finite")
        return
    if not isinstance(value, list | tuple | dict):
        return

    active = _active if _active is not None else set()
    value_id = id(value)
    if value_id in active:
        raise ValueError("JSON values cannot contain cycles")
    active.add(value_id)
    try:
        items = value.values() if isinstance(value, dict) else value
        for item in items:
            require_finite_json(item, active)
    finally:
        active.remove(value_id)


@lru_cache(maxsize=128)
def _runtime_adapter(value_type: type[Any]) -> TypeAdapter[Any]:
    return TypeAdapter(value_type)


def project_json(value: Any, *, adapter: TypeAdapter[Any] | None = None) -> JsonValue:
    """Project a typed value before enforcing the finite JSON boundary.

    Prefer the owning contract's adapter. Native toolsets expose only argument
    validators, so their process-local values use runtime structured serializers
    inside ordinary containers; erased Annotated metadata cannot be recovered.
    """
    require_finite_json(value)
    projected = (
        adapter.dump_python(value, mode="json", warnings="error")
        if adapter is not None
        else _project_runtime_value(value)
    )
    require_finite_json(projected)
    return _JSON_ADAPTER.validate_python(projected, strict=True)


def _project_runtime_value(value: Any) -> Any:
    if isinstance(value, BaseModel) or (is_dataclass(value) and not isinstance(value, type)):
        projected = _runtime_adapter(type(value)).dump_python(value, mode="json", warnings="error")
        require_finite_json(projected)
        return projected
    if isinstance(value, dict):
        value = {key: _project_runtime_value(item) for key, item in value.items()}
    elif isinstance(value, list | tuple):
        value = [_project_runtime_value(item) for item in value]
    return _ANY_ADAPTER.dump_python(value, mode="json", warnings="error")


def redact_bearer(value: str) -> str:
    """Remove Bearer credentials from one text value."""
    return _BEARER_VALUE.sub(_BEARER_REPLACEMENT, value)


def redact_bearer_lines(value: str) -> tuple[str, set[int]]:
    """Preserve source line layout and report line offsets inside redacted spans."""
    protected_offsets: set[int] = set()
    line_offset = previous_end = 0

    def replacement(match: re.Match[str]) -> str:
        nonlocal line_offset, previous_end
        line_offset += value.count("\n", previous_end, match.start())
        line_feeds = match[0].count("\n")
        protected_offsets.update(range(line_offset + 1, line_offset + line_feeds + 1))
        line_offset += line_feeds
        previous_end = match.end()
        if line_feeds:
            return "Bearer" + "\n" * line_feeds + "[REDACTED]"
        return _BEARER_REPLACEMENT

    return _BEARER_VALUE.sub(replacement, value), protected_offsets


def bearer_byte_spans(value: bytes) -> Iterator[tuple[int, int]]:
    """Locate the same Bearer matches in a stream's original byte coordinates."""
    # Preserve invalid bytes for offsets; each is a non-word, non-space
    # character in the matcher, as it would be with replacement decoding.
    text = value.decode("utf-8", errors="surrogateescape")
    chars = offset = 0
    for match in _BEARER_VALUE.finditer(text):
        offset += len(text[chars : match.start()].encode("utf-8", errors="surrogateescape"))
        end = offset + len(match[0].encode("utf-8", errors="surrogateescape"))
        yield offset, end
        chars, offset = match.end(), end


def is_sensitive_key(key: str, *, value: JsonValue = None) -> bool:
    """Identify authority-bearing fields, preserving only typed, known-safe status metadata."""
    if key == "credential_configured" and isinstance(value, bool):
        return False
    normalized = key.lower().replace("-", "_").replace(".", "_")
    segments = frozenset(normalized.split("_"))
    return bool(segments & _SENSITIVE_KEY_SEGMENTS) or "api_key" in normalized


class SchemaNames(dict[str, JsonValue]):
    """A schema's property/definition names, never a map of submitted values."""


def redact_json(value: JsonValue) -> JsonValue:
    """Return a detached JSON value with common authority-bearing content removed.

    Object members whose key names an authority, such as `authorization`, `api_key`, `password`, `secret` or
    `token` (but not token counts such as `input_tokens`), become `"[REDACTED]"`. Boolean
    `credential_configured` values remain visible; other values under that key are still redacted. Every string
    has its `Bearer <credential>` values replaced. This is the rule the Harness applies to extension event payloads;
    Hosts apply it to trace content they read back from a collector.
    """
    if isinstance(value, str):
        return redact_bearer(value)
    if isinstance(value, list):
        return [redact_json(item) for item in value]
    if isinstance(value, SchemaNames):
        # Only the discovery projector marks schema maps. Ordinary tool results,
        # including objects that look like schemas, retain key-based redaction.
        return SchemaNames({key: redact_json(item) for key, item in value.items()})
    if isinstance(value, dict):
        return {
            key: "[REDACTED]" if is_sensitive_key(key, value=item) else redact_json(item) for key, item in value.items()
        }
    return value


def dump_json_text(value: Any, *, sort_keys: bool = False) -> str:
    """Serialize strict finite JSON with the Harness canonical compact encoding."""
    try:
        return json.dumps(
            value,
            sort_keys=sort_keys,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        )
    except ValueError as exc:
        message = str(exc)
        if "Circular reference" in message:
            raise ValueError("JSON values cannot contain cycles") from exc
        if "Out of range float" in message:
            raise ValueError("JSON numbers must be finite") from exc
        raise


def dump_json_bytes(value: Any, *, sort_keys: bool = False) -> bytes:
    """Serialize canonical strict JSON as UTF-8 bytes."""
    return dump_json_text(value, sort_keys=sort_keys).encode("utf-8")
