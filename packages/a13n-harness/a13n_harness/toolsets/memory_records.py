"""Model-facing record memory tools: similarity search, listing, and writes where the last writer wins."""

from __future__ import annotations

from collections.abc import Collection, Iterator, Sequence
from contextlib import contextmanager
from typing import TYPE_CHECKING, Annotated, Literal

from pydantic import Field, JsonValue
from pydantic_ai import RunContext

from a13n_harness.context import AgentContext
from a13n_harness.providers.memory import (
    MemoryRecord,
    MemoryStoreError,
    RecordFilter,
    RecordMetadata,
    SupermemoryStore,
    supermemory_options,
    validate_record_text,
)

from ._instructions import InstructionFunctionToolset, section, tool_guidance
from ._memory import MemoryName, MemoryTool, failure, memory_tool_name, memory_toolset, mounted

if TYPE_CHECKING:
    from a13n_harness.capabilities.memory import RecordMount

type RecordToolKey = Literal["search", "list", "add", "update", "delete", "sm_get_profile"]

_TOOLS: dict[RecordToolKey, MemoryTool] = {
    "search": MemoryTool(
        "read",
        64 * 1024,
        "Find the records of a memory closest in meaning to a query.",
        requires=SupermemoryStore,
        option="filter",
    ),
    "list": MemoryTool("read", 64 * 1024, "List the records of a memory, one page at a time."),
    "add": MemoryTool("write", 4096, "Add one record to a memory.", requires=SupermemoryStore, option="metadata"),
    "update": MemoryTool(
        "write", 4096, "Replace the whole text of a record.", requires=SupermemoryStore, option="metadata"
    ),
    "delete": MemoryTool("write", 4096, "Delete a record."),
    "sm_get_profile": MemoryTool(
        "read",
        64 * 1024,
        "Read the Supermemory profile for this mount, including stable facts, recent context and custom buckets.",
        name="sm_get_profile",
        requires=SupermemoryStore,
    ),
}
RECORD_READ_TOOL_NAMES = frozenset(
    spec.name or memory_tool_name("record", key) for key, spec in _TOOLS.items() if spec.access == "read"
)
RECORD_TOOL_KEYS: tuple[RecordToolKey, ...] = tuple(_TOOLS)
_WRITE_NAMES = tuple(memory_tool_name("record", key) for key, spec in _TOOLS.items() if spec.access == "write")
_MEMORY_RECORDS_GUIDANCE = tool_guidance(
    "memory-records",
    section("memory-records", "overview"),
    section("memory-records", "profile", any_of=("sm_get_profile",)),
    section("memory-records", "recall", any_of=("memory_record_search", "memory_record_list"), reference=True),
    section("memory-records", "writes", any_of=_WRITE_NAMES, reference=True),
    section("memory-records", "update", all_of=("memory_record_update",), reference=True),
    section("memory-records", "write-recovery", any_of=_WRITE_NAMES, all_of=("memory_record_search",), reference=True),
    section("memory-records", "best-practices", any_of=("memory_record_add", "memory_record_update"), reference=True),
    section("memory-records", "deduplicate", all_of=("memory_record_search", "memory_record_add"), reference=True),
)

_RecordId = Annotated[str, Field(min_length=1, max_length=256, description="The record's id")]
_Text = Annotated[str, Field(min_length=1, description="The record's whole text, one self-contained statement")]
_Metadata = Annotated[RecordMetadata | None, Field(description="Custom metadata. Updates merge supplied keys.")]
_Filter = Annotated[
    RecordFilter | None,
    Field(
        description='Filter by metadata, e.g. {"field":"project","operator":"eq","value":"atlas"}. Combine with {"operator":"and","operands":[...]} or "or".'
    ),
]
_Bucket = Annotated[str, Field(max_length=64, pattern=r"^[a-z0-9][a-z0-9_-]*$")]
_Buckets = Annotated[list[_Bucket], Field(max_length=50)]


class MemoryRecordToolset:
    """The record memory tools over one capability's mounts.

    A tool is offered when it is enabled and some mount's access allows it; its
    `memory` enum lists exactly those mounts. Writes are not versioned: the last
    writer wins, and a write the store does not confirm fails with
    `write_unconfirmed`.
    """

    def __init__(self, mounts: Sequence[RecordMount], *, record_chars: int, tools: Collection[RecordToolKey]) -> None:
        self._mounts = {mount.name: mount for mount in mounts}
        self._record_chars = record_chars
        self._enabled = frozenset(tools)

    def get_toolset(self) -> InstructionFunctionToolset | None:
        return memory_toolset(self, "record", _TOOLS, self._enabled, self._mounts, _MEMORY_RECORDS_GUIDANCE)

    async def sm_get_profile(
        self,
        ctx: RunContext[AgentContext],
        memory: MemoryName,
        buckets: Annotated[
            _Buckets | None, Field(description="Custom bucket names. Omit for all custom buckets.")
        ] = None,
    ) -> dict[str, JsonValue]:
        del ctx
        store = mounted(self._mounts, memory, "read").store
        if not isinstance(store, SupermemoryStore):
            raise failure("unknown_memory", "Select a mounted Supermemory memory.")
        if buckets and {"static", "dynamic"}.intersection(buckets):
            raise failure(
                "invalid_buckets", "Static and dynamic sections are always included. Use custom bucket names."
            )
        with _store_failures():
            profile = await store.sm_get_profile(buckets=buckets)
        return {"memory": memory, "profile": profile}

    async def search(
        self,
        ctx: RunContext[AgentContext],
        memory: MemoryName,
        query: Annotated[str, Field(min_length=1, max_length=2000, description="What to look for, in words")],
        limit: Annotated[int, Field(ge=1, le=20, description="Maximum records to return")] = 5,
        filter: _Filter = None,
    ) -> dict[str, JsonValue]:
        del ctx
        mount = mounted(self._mounts, memory, "read")
        with _store_failures():
            records = await supermemory_options.search_records(mount.store, query, limit, filter)
        return {"memory": mount.name, "records": [record_json(record) for record in records]}

    async def list(
        self,
        ctx: RunContext[AgentContext],
        memory: MemoryName,
        limit: Annotated[int, Field(ge=1, le=100, description="Maximum records to return")] = 20,
        cursor: Annotated[str | None, Field(description="The next_cursor of the previous page")] = None,
    ) -> dict[str, JsonValue]:
        del ctx
        mount = mounted(self._mounts, memory, "read")
        with _store_failures():
            page = await mount.store.list(limit=limit, cursor=cursor)
        return {
            "memory": mount.name,
            "records": [record_json(record) for record in page.records],
            "next_cursor": page.next_cursor,
        }

    async def add(
        self, ctx: RunContext[AgentContext], memory: MemoryName, text: _Text, metadata: _Metadata = None
    ) -> dict[str, JsonValue]:
        del ctx
        mount = mounted(self._mounts, memory, "write")
        with _store_failures():
            record = await supermemory_options.add_record(
                mount.store, validate_record_text(text, max_chars=self._record_chars), metadata
            )
        return {"memory": mount.name, "id": record.id}

    async def update(
        self,
        ctx: RunContext[AgentContext],
        memory: MemoryName,
        id: _RecordId,
        text: _Text,
        metadata: _Metadata = None,
    ) -> dict[str, JsonValue]:
        del ctx
        mount = mounted(self._mounts, memory, "write")
        with _store_failures():
            record = await supermemory_options.update_record(
                mount.store, id, validate_record_text(text, max_chars=self._record_chars), metadata
            )
        return {"memory": mount.name, "id": record.id}

    async def delete(self, ctx: RunContext[AgentContext], memory: MemoryName, id: _RecordId) -> dict[str, JsonValue]:
        del ctx
        mount = mounted(self._mounts, memory, "write")
        with _store_failures():
            await mount.store.delete(id)
        return {"memory": mount.name, "id": id, "deleted": True}


def record_json(record: MemoryRecord, *, include_metadata: bool = True) -> dict[str, JsonValue]:
    """A record as the model sees it, in tool results and recall."""
    value: dict[str, JsonValue] = {"id": record.id, "text": record.text}
    if include_metadata and record.metadata:
        value["metadata"] = record.metadata
    if record.score is not None:
        value["score"] = record.score
    if record.updated_at is not None:
        value["updated_at"] = record.updated_at.isoformat()
    return value


@contextmanager
def _store_failures() -> Iterator[None]:
    try:
        yield
    except MemoryStoreError as error:
        raise failure(error.code, str(error)) from None


__all__ = ["RECORD_TOOL_KEYS", "MemoryRecordToolset", "RecordToolKey", "record_json"]
