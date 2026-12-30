"""The store contracts behind agent memory: versioned files with compare-and-swap writes, and records."""

from __future__ import annotations

import builtins
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol, runtime_checkable

from pydantic import JsonValue

type MemoryAccess = Literal["read", "write"]
type MemoryErrorCode = Literal[
    "not_found",
    "already_exists",
    "version_mismatch",
    "read_conflict",
    "read_set_full",
    "invalid_path",
    "invalid_file",
    "invalid_pattern",
    "too_large",
    "memory_full",
    "memory_deleted",
    "forbidden",
    "unavailable",
    "record_not_found",
    "invalid_text",
    "invalid_metadata",
    "invalid_filter",
    "invalid_cursor",
    "write_unconfirmed",
]


class MemoryStoreError(Exception):
    """A store refused or could not complete an operation.

    `current` carries the file as it is now when a version check failed, or
    None when the file no longer exists.
    """

    def __init__(self, code: MemoryErrorCode, message: str, *, current: FileText | None = None) -> None:
        super().__init__(message)
        self.code: MemoryErrorCode = code
        self.current = current


@dataclass(frozen=True, slots=True)
class Origin:
    """Who a change is attributed to. Stores without history ignore it."""

    run_id: str | None = None
    principal_id: str | None = None
    tool_call_id: str | None = None


@dataclass(frozen=True, slots=True)
class FileEntry:
    path: str
    version: str
    size: int
    description: str | None


@dataclass(frozen=True, slots=True)
class FileText:
    path: str
    text: str
    version: str


@dataclass(frozen=True, slots=True)
class Changes:
    """The paths changed after the caller's cursor, and the cursor that covers them."""

    cursor: str
    paths: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class FullResync:
    """The store cannot list changes since the caller's cursor; the caller reads everything as of `cursor`."""

    cursor: str


@dataclass(frozen=True, slots=True)
class GrepMatch:
    path: str
    line: int
    text: str
    version: str


@runtime_checkable
class FileStore(Protocol):
    """One memory's files. Versions are opaque; every mutation is atomic and compare-and-swap.

    `write` with `expected=None` creates a file that must not exist yet. A failed
    check raises `version_mismatch` with the current file. `changes` returns a
    cursor taken before any content the caller reads next, so a change made
    meanwhile is listed again rather than skipped. Mutations validate every
    `dependencies` path/version under the same lock or transaction as the write;
    None expects absence. A stale dependency raises `read_conflict` before any
    effect. Dependencies belong to this store's namespace.
    """

    async def list(self) -> builtins.list[FileEntry]: ...

    async def read(self, path: str) -> FileText: ...

    async def write(
        self,
        path: str,
        text: str,
        *,
        expected: str | None,
        origin: Origin,
        dependencies: Mapping[str, str | None] | None = None,
    ) -> str: ...

    async def move(
        self,
        source: str,
        destination: str,
        *,
        expected: str,
        origin: Origin,
        dependencies: Mapping[str, str | None] | None = None,
    ) -> str: ...

    async def delete(
        self,
        path: str,
        *,
        expected: str,
        origin: Origin,
        dependencies: Mapping[str, str | None] | None = None,
    ) -> None: ...

    async def changes(self, since: str | None) -> Changes | FullResync: ...

    async def purge(self) -> None:
        """Remove every file of the memory."""
        ...


@runtime_checkable
class SearchableFileStore(FileStore, Protocol):
    """A store that matches lines itself; callers scan the files of any other store."""

    async def search(
        self, pattern: str, *, regex: bool, case_sensitive: bool, path: str, limit: int
    ) -> tuple[list[GrepMatch], bool]:
        """Matching lines under `path` ("" or a directory ending in "/"), and whether more matched."""
        ...


@dataclass(frozen=True, slots=True)
class MemoryRecord:
    """A short record. `score` is its similarity to a search query, when it came from one."""

    id: str
    text: str
    score: float | None = None
    updated_at: datetime | None = None
    metadata: dict[str, JsonValue] | None = None


@dataclass(frozen=True, slots=True)
class RecordPage:
    records: tuple[MemoryRecord, ...]
    next_cursor: str | None = None


def validate_record_text(text: str, *, max_chars: int) -> str:
    """The text of a record, or `invalid_text` when it is blank or longer than `max_chars` characters."""
    if not text.strip() or len(text) > max_chars:
        raise MemoryStoreError("invalid_text", f"A record holds 1 to {max_chars} characters and is not blank.")
    return text


@runtime_checkable
class RecordStore(Protocol):
    """One memory's records, recalled by similarity. The last writer wins.

    Record IDs may be global to the backend: `update` and `delete` raise
    `record_not_found` for a record outside this store's namespace. A write the
    backend does not confirm raises `write_unconfirmed` and is never retried.
    `list` pages with the opaque `next_cursor` it returned; a cursor it cannot
    read raises `invalid_cursor`.
    """

    async def search(self, query: str, *, limit: int) -> tuple[MemoryRecord, ...]: ...

    async def list(self, *, limit: int, cursor: str | None = None) -> RecordPage: ...

    async def add(self, text: str) -> MemoryRecord: ...

    async def update(self, record_id: str, text: str) -> MemoryRecord: ...

    async def delete(self, record_id: str) -> None: ...

    async def purge(self) -> None:
        """Remove every record of the namespace."""
        ...
