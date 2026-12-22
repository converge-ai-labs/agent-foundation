"""Safe, bounded views of the current proxy entry. Pointers address physical JSON, never resolved references."""

from __future__ import annotations

import re
from collections.abc import Iterator
from copy import deepcopy
from typing import Any

from pydantic import JsonValue
from pydantic_ai.exceptions import ToolFailed

from a13n_harness._json import SchemaNames, is_sensitive_key, redact_json
from a13n_harness.tools._output import FINAL_TOOL_OUTPUT_HARD_CHARS, json_fits
from a13n_harness.tools.metadata import UNMANAGED_OUTPUT_POLICY

type Schema = dict[str, Any]

_NAMED_SCHEMAS = ("properties", "patternProperties", "$defs", "definitions", "dependentSchemas")
_CHILD_SCHEMAS = (
    "items",
    "additionalItems",
    "additionalProperties",
    "contains",
    "propertyNames",
    "unevaluatedItems",
    "unevaluatedProperties",
    "not",
    "if",
    "then",
    "else",
    "allOf",
    "anyOf",
    "oneOf",
    "prefixItems",
    "contentSchema",
)


def schema_nodes(schema: Schema) -> Iterator[tuple[Schema, bool]]:
    """Visit physical schemas and propagate sensitive field context through nested schemas."""
    pending = [(schema, False)]
    while pending:
        node, sensitive = pending.pop()
        yield node, sensitive
        for key in _NAMED_SCHEMAS:
            children = node.get(key)
            if isinstance(children, dict):
                pending.extend(
                    (child, sensitive or is_sensitive_key(name))
                    for name, child in children.items()
                    if isinstance(child, dict)
                )
        for key in _CHILD_SCHEMAS:
            child = node.get(key)
            if isinstance(child, dict):
                pending.append((child, sensitive))
            elif isinstance(child, list):
                pending.extend((item, sensitive) for item in child if isinstance(item, dict))


def safe_schema(schema: Schema | None) -> JsonValue:
    """Protect literals before slicing, preserving structural names through final result redaction."""
    if schema is None:
        return None
    projected = deepcopy(schema)
    for node, sensitive in schema_nodes(projected):
        for key in _NAMED_SCHEMAS:
            names = node.get(key)
            if isinstance(names, dict):
                node[key] = SchemaNames(
                    {name: child if isinstance(child, dict | bool) else "[REDACTED]" for name, child in names.items()}
                )
        if sensitive:
            for keyword in ("default", "const", "example", "examples", "enum"):
                if keyword in node and node[keyword] is not None:
                    node[keyword] = ["[REDACTED]"] if keyword in ("examples", "enum") else "[REDACTED]"
    return redact_json(projected)


def fits(result: dict[str, Any], budget: int) -> bool:
    """Measure the entire safe response using the execution boundary's compact encoding."""
    return json_fits(
        result,
        char_limit=FINAL_TOOL_OUTPUT_HARD_CHARS,
        byte_limit=min(budget, UNMANAGED_OUTPUT_POLICY.max_inline_bytes),
    )


def _select(entry: Schema, pointer: str) -> Any:
    value: Any = entry
    if pointer:
        if not pointer.startswith("/") or re.search(r"~(?![01])", pointer):
            raise ValueError
        for part in pointer[1:].split("/"):
            key = part.replace("~1", "/").replace("~0", "~")
            if isinstance(value, dict):
                value = value[key]
            elif isinstance(value, list) and re.fullmatch(r"0|[1-9][0-9]*", key):
                value = value[int(key)]
            else:
                raise ValueError
    return value


def _members(value: dict[str, Any] | list[Any], pointer: str, budget: int) -> Iterator[tuple[str, Any]]:
    children = value.items() if isinstance(value, dict) else enumerate(value)
    for key, child in children:
        path = pointer + "/" + str(key).replace("~", "~0").replace("/", "~1")
        if not pointer and key == "parameters_json_schema" and isinstance(child, dict) and not fits(child, budget):
            # Show required, properties and the other small root keywords beside a pointer to a large $defs.
            yield from _members(child, path, budget)
        else:
            yield path, child


def describe(entry: Schema, pointer: str, offset: int, budget: int) -> dict[str, Any]:
    try:
        value = _select(entry, pointer)
    except (IndexError, KeyError, ValueError):
        raise ToolFailed("Invalid JSON Pointer. Copy a pointer from the current description index.") from None
    scope = {"group": entry["group"], "tool": entry["tool"], "pointer": pointer}
    result = {"detail": "fragment", **scope, "value": value} if pointer else {"detail": "full", "tool": entry}
    if fits(result, budget):
        if offset:
            raise ToolFailed("This value fits in one response. Omit offset.")
        return result

    if isinstance(value, str):

        def chunk(end: int) -> dict[str, Any]:
            return {
                "detail": "text",
                **scope,
                "text": value[offset:end],
                "offset": offset,
                "next_offset": end if end < len(value) else None,
            }

        low, high = offset, min(len(value), offset + FINAL_TOOL_OUTPUT_HARD_CHARS)
        while low < high:
            end = (low + high + 1) // 2
            if fits(chunk(end), budget):
                low = end
            else:
                high = end - 1
        if low > offset:
            return chunk(low)
    elif isinstance(value, dict | list):
        items: list[dict[str, Any]] = []
        page = {"detail": "index", **scope, "items": items, "next_offset": None}
        members = _members(value, pointer, budget)
        total = len(value)
        if not pointer:
            # The root may include the input schema's top-level keywords instead of one schema item.
            root = tuple(members)
            members, total = iter(root), len(root)
        for index, (path, child) in enumerate(members):
            if index < offset:
                continue
            item = {"pointer": path, "value": child}
            items.append(item)
            page["next_offset"] = index + 1 if index + 1 < total else None
            if fits(page, budget):
                continue
            # Prefer a complete value on the next page to a pointer-only item for a small child.
            if not fits({**page, "items": [item]}, budget):
                del item["value"]
                if fits(page, budget):
                    continue
            items.pop()
            page["next_offset"] = index
            break
        if items:
            return page
    raise ToolFailed("Description offset is out of range or one item cannot fit the response budget.")
