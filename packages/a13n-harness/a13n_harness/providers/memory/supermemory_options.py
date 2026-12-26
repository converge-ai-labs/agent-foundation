"""Supermemory profile and metadata options for the standard record operations."""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from typing import Annotated, Any, Protocol, runtime_checkable

from pydantic import AfterValidator, Field, JsonValue, StrictBool, StrictFloat, StrictInt, TypeAdapter, ValidationError

from .contracts import MemoryRecord, MemoryStoreError, RecordStore


def _public_key(key: str) -> str:
    if key.startswith("sm_internal_"):
        raise ValueError("Internal metadata keys are reserved.")
    return key


_Key = Annotated[str, AfterValidator(_public_key)]
_Number = Annotated[StrictFloat, Field(allow_inf_nan=False)]
RecordMetadata = dict[_Key, str | StrictInt | _Number | StrictBool | list[str]]


def _expression(node: Any, depth: int = 0) -> dict[str, Any]:
    """Validate the v5 filter tree without creating a recursive JSON schema for model tools."""
    if not isinstance(node, dict):
        raise ValueError("A filter must be an object.")
    op = node.get("operator")
    if op in ("and", "or"):
        children = node.get("operands")
        if (
            depth >= 5
            or node.keys() != {"operator", "operands"}
            or not isinstance(children, list)
            or not 1 <= len(children) <= 200
        ):
            raise ValueError("Use 1 to 200 operands per group and at most five nested groups.")
        for child in children:
            _expression(child, depth + 1)
        return node
    key = node.get("field")
    if not isinstance(key, str) or not re.fullmatch(r"[a-zA-Z0-9_.-]+", _public_key(key)):
        raise ValueError("Use a literal metadata field name.")
    value = node.get("value")
    number = type(value) is int or (isinstance(value, float) and math.isfinite(value))
    string = isinstance(value, str)
    if op in ("eq", "neq"):
        valid = string or number or isinstance(value, bool)
    elif op in ("gt", "gte", "lt", "lte"):
        valid = number
    else:
        valid = string and op in ("contains", "notContains", "arrayContains", "arrayNotContains")
    if not valid or node.keys() - {"field", "operator", "value", "caseSensitive"}:
        raise ValueError("Use a supported filter operator and matching value type.")
    if "caseSensitive" in node and not (
        string and op in ("eq", "neq", "contains", "notContains") and isinstance(node["caseSensitive"], bool)
    ):
        raise ValueError("caseSensitive applies only to string comparisons.")
    return node


RecordFilter = Annotated[
    dict[str, Any],
    AfterValidator(_expression),
    Field(
        description='Metadata predicate {field, operator, value} or a group with operator "and" or "or" and operands.'
    ),
]
_metadata = TypeAdapter(RecordMetadata)
_filter = TypeAdapter(RecordFilter)


def validated_metadata(value: RecordMetadata) -> RecordMetadata:
    try:
        return _metadata.validate_python(value, strict=True)
    except ValidationError:
        raise MemoryStoreError(
            "invalid_metadata", "Use public metadata keys and strings, numbers, booleans or string arrays."
        ) from None


def validated_filter(value: RecordFilter) -> RecordFilter:
    try:
        return _filter.validate_python(value, strict=True)
    except ValidationError:
        raise MemoryStoreError("invalid_filter", "Invalid metadata filter.") from None


@runtime_checkable
class SupermemoryStore(RecordStore, Protocol):
    """A namespace-bound store with profiles, custom metadata and filtered search."""

    async def sm_get_profile(self, *, buckets: Sequence[str] | None = None) -> dict[str, JsonValue]: ...

    async def add(self, text: str, *, metadata: RecordMetadata | None = None) -> MemoryRecord: ...

    async def update(self, record_id: str, text: str, *, metadata: RecordMetadata | None = None) -> MemoryRecord: ...

    async def search(
        self, query: str, *, limit: int, filter: RecordFilter | None = None
    ) -> tuple[MemoryRecord, ...]: ...


async def add_record(store: RecordStore, text: str, metadata: RecordMetadata | None) -> MemoryRecord:
    if metadata is None:
        return await store.add(text)
    if not isinstance(store, SupermemoryStore):
        raise MemoryStoreError("invalid_metadata", "This memory does not support metadata.")
    return await store.add(text, metadata=metadata)


async def update_record(store: RecordStore, record_id: str, text: str, metadata: RecordMetadata | None) -> MemoryRecord:
    if metadata is None:
        return await store.update(record_id, text)
    if not isinstance(store, SupermemoryStore):
        raise MemoryStoreError("invalid_metadata", "This memory does not support metadata.")
    return await store.update(record_id, text, metadata=metadata)


async def search_records(
    store: RecordStore, query: str, limit: int, filter: RecordFilter | None
) -> tuple[MemoryRecord, ...]:
    if filter is None:
        return await store.search(query, limit=limit)
    if not isinstance(store, SupermemoryStore):
        raise MemoryStoreError("invalid_filter", "This memory does not support metadata filters.")
    return await store.search(query, limit=limit, filter=filter)
