"""Supermemory v5. A record owns one source ID, regardless of how many memories it produces."""

from __future__ import annotations

import re
import secrets
from collections.abc import AsyncGenerator, Mapping
from contextlib import asynccontextmanager
from datetime import datetime
from itertools import islice
from typing import Annotated
from urllib.parse import quote

import anyio
import httpx2
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    SecretStr,
    StringConstraints,
    ValidationError,
    field_validator,
)

from a13n_harness._urls import require_http_url
from a13n_harness.http import ProviderHttpError, bounded_response_body

from ..endpoint_policy import EndpointPolicyError
from .contracts import MemoryRecord, MemoryStoreError, RecordPage, RecordStore, validate_record_text
from .definition import MemoryProviderDefinition

_RESPONSE_BYTES = 8 * 1024 * 1024
_PROCESSING = {"queued", "extracting", "chunking", "embedding", "indexing"}


class SupermemoryConfiguration(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    base_url: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2048)] = Field(
        default="https://api.supermemory.ai", title="Base URL"
    )

    @field_validator("base_url")
    @classmethod
    def _plain_base_url(cls, value: str) -> str:
        require_http_url(value)
        if "?" in value or "#" in value:
            raise ValueError("A base URL has no query or fragment.")
        return value.rstrip("/")


class SupermemoryCredential(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    api_key: SecretStr = Field(title="API Key", min_length=1, max_length=4096)


def _validate_namespace(namespace: str) -> None:
    if not re.fullmatch(r"[a-zA-Z0-9_:-]{1,100}", namespace):
        raise ValueError(
            "A Supermemory namespace needs 1 to 100 ASCII letters, digits, underscores, colons or hyphens."
        )


class _Source(BaseModel):
    id: str = Field(min_length=1, max_length=255)


class _Receipt(_Source):
    status: str | None = None


class _System(BaseModel):
    status: str
    updated_at: datetime | None = Field(None, alias="updatedAt")


class _Document(_Source):
    content: str | None
    metadata: dict[str, JsonValue] | None = None
    system: _System

    def record(self, score: float | None = None) -> MemoryRecord:
        if self.content is None:
            raise _unavailable()
        text = self.content
        metadata = dict(self.metadata or {})
        # v5 trims the source text. Restore only whitespace saved by this adapter.
        match metadata.pop("a13n_padding", None):
            case [str(left), str(right)] if not left.strip() and not right.strip():
                if len(left) + len(text) + len(right) <= 8000 and text == text.strip():
                    text = left + text + right
        return MemoryRecord(
            id=self.id,
            text=text,
            score=score,
            updated_at=self.system.updated_at,
        )


class _Included(BaseModel):
    document: _Source | None = None


class _Hit(BaseModel):
    similarity: float = Field(ge=0, le=1)
    included: _Included | None = None


class _Search(BaseModel):
    results: list[_Hit]


class _Pagination(BaseModel):
    has_more: bool = Field(alias="hasMore")


class _Page(BaseModel):
    documents: list[_Document]
    pagination: _Pagination


class _Deletion(BaseModel):
    count: int
    errors: list[object]


class _Purge(BaseModel):
    status: str
    namespace: str


def _unavailable() -> MemoryStoreError:
    return MemoryStoreError("unavailable", "Supermemory is unavailable or answered unexpectedly.")


def _unconfirmed() -> MemoryStoreError:
    return MemoryStoreError("write_unconfirmed", "Supermemory did not confirm the write. It may have happened.")


def _missing() -> MemoryStoreError:
    return MemoryStoreError("record_not_found", "No such record in this memory.")


def _path(record_id: str) -> str:
    if not 1 <= len(record_id) <= 255 or record_id in {".", ".."}:
        raise _missing()
    return "/document/" + quote(record_id, safe="")


class _SupermemoryStore:
    def __init__(
        self, http: httpx2.AsyncClient, base_url: str, namespace: str, credential: SupermemoryCredential
    ) -> None:
        self._http = http
        self._namespace = namespace
        self._url = f"{base_url}/ns/{namespace}"
        self._headers = {"Authorization": f"Bearer {credential.api_key.get_secret_value()}"}

    async def _request[T: BaseModel](
        self,
        method: str,
        path: str,
        model: type[T],
        *,
        body: object = None,
        params: Mapping[str, int] | None = None,
        write: bool = False,
        allow_missing: bool = False,
    ) -> T | None:
        try:
            async with self._http.stream(
                method, self._url + path, headers=self._headers, json=body, params=params, follow_redirects=False
            ) as response:
                if response.status_code == 404 and allow_missing:
                    return None
                if 400 <= response.status_code < 500:
                    raise _unavailable()
                response.raise_for_status()
                content = await bounded_response_body(response, max_bytes=_RESPONSE_BYTES)
                return model.model_validate_json(content, strict=True)
        except (httpx2.HTTPError, EndpointPolicyError, ProviderHttpError, ValidationError):
            raise (_unconfirmed() if write else _unavailable()) from None

    async def _get(self, record_id: str) -> _Document | None:
        document = await self._request("GET", _path(record_id), _Document, allow_missing=True)
        if document is not None and document.id != record_id:
            raise _missing()
        return document

    @asynccontextmanager
    async def _mutation(self, record_id: str | None = None) -> AsyncGenerator[_Document | None]:
        """Share one deadline across the ownership check, mutation and confirmation reads."""
        timeout = self._http.timeout.read
        document = None
        writing = False
        try:
            with anyio.fail_after(30 if timeout is None else timeout):
                if record_id is not None:
                    document = await self._get(record_id)
                    if document is None:
                        raise _missing()
                    if document.system.status in _PROCESSING:
                        raise _unavailable()
                writing = True
                yield document
        except TimeoutError:
            raise (_unconfirmed() if writing else _unavailable()) from None

    async def search(self, query: str, *, limit: int) -> tuple[MemoryRecord, ...]:
        if limit <= 0:
            return ()
        body: dict[str, object] = {
            "query": query,
            "searchMode": "hybrid",
            "include": {"documents": True},
        }
        # The API limits hits, but a record can have several matching chunks and facts.
        records: dict[str, MemoryRecord] = {}
        scores: dict[str, float] = {}

        async def resolve(record_id: str) -> None:
            document = await self._get(record_id)
            if document is not None and document.content is not None:
                records[record_id] = document.record(scores[record_id])

        window = min(limit * 2, 100)
        while True:
            body["limit"] = window
            result = await self._request("POST", "/search", _Search, body=body)
            assert result is not None
            candidates = []
            for hit in result.results:
                if hit.included and hit.included.document and hit.included.document.id not in scores:
                    key = hit.included.document.id
                    scores[key] = hit.similarity
                    candidates.append(key)
            remaining = iter(candidates)
            try:
                while batch := list(islice(remaining, min(5, limit - len(records)))):
                    async with anyio.create_task_group() as tasks:
                        for key in batch:
                            tasks.start_soon(resolve, key)
            except* MemoryStoreError:
                raise _unavailable() from None
            if len(records) == limit or len(result.results) < window or window == 100:
                return tuple(records[key] for key in scores if key in records)
            window = min(2 * window, 100)

    async def list(self, *, limit: int, cursor: str | None = None) -> RecordPage:
        # Supermemory's raw cursors require a constant limit. A record offset permits resizing pages.
        if cursor is not None and not (cursor.isascii() and cursor.isdecimal() and len(cursor) <= 9):
            raise MemoryStoreError("invalid_cursor", "Use the next_cursor of a previous page.")
        size = min(limit, 100)
        page, skip = divmod(int(cursor or 0), size)
        result = await self._request(
            "POST",
            "/list/documents",
            _Page,
            body={"include": {"content": True}},
            params={"page": page + 1, "limit": size},
            allow_missing=True,
        )
        if result is None:
            return RecordPage(())
        records = tuple(doc.record() for doc in result.documents[skip:size] if doc.content is not None)
        return RecordPage(records, str((page + 1) * size) if result.pagination.has_more else None)

    async def add(self, text: str) -> MemoryRecord:
        return await self._write(None, text)

    async def update(self, record_id: str, text: str) -> MemoryRecord:
        return await self._write(record_id, text)

    async def _write(self, record_id: str | None, text: str) -> MemoryRecord:
        validate_record_text(text, max_chars=8000)
        content = text.strip()
        body: dict[str, object] = {"content": content, "taskType": "memory"}
        tags: dict[str, list[str]] = {}
        if record_id is None:
            # Reusing a caller-defined ID would append to an existing source.
            body["id"] = "rec_" + secrets.token_urlsafe(16)
            method, path = "POST", "/document"
        else:
            method, path = "PATCH", _path(record_id)
        async with self._mutation(record_id) as previous:
            if content != text:
                left, _, right = text.partition(content)
                tags["a13n_padding"] = [left, right]
            elif previous and "a13n_padding" in (previous.metadata or {}):
                # PATCH merges metadata, so remove any previous padding.
                tags["a13n_padding"] = []
            if tags:
                body["metadata"] = tags
            source = await self._request(
                method, path, _Receipt, body=body, write=True, allow_missing=record_id is not None
            )
            if source is None:
                raise _missing()
            if source.id != (body["id"] if record_id is None else record_id):
                raise _unconfirmed()
            if source.status not in _PROCESSING and source.status not in (None, "done"):
                raise _unconfirmed()
            # Allow quick writes to become immediately readable without turning a
            # queued receipt into a failed tool call when indexing takes longer.
            remaining = anyio.current_effective_deadline() - anyio.current_time()
            with anyio.move_on_after(min(1.0, remaining / 2)):
                confirmed = await self._confirm(source.id, text)
                if confirmed is not None:
                    return confirmed
            if source.status not in _PROCESSING:
                raise _unconfirmed()
            return MemoryRecord(id=source.id, text=text, indexing=True)

    async def _confirm(self, record_id: str, text: str) -> MemoryRecord | None:
        delay = 0.1
        while True:
            try:
                document = await self._get(record_id)
            except MemoryStoreError as error:
                if error.code == "unavailable":
                    return None
                raise _unconfirmed() from None
            if document is not None and document.system.status not in _PROCESSING:
                break
            await anyio.sleep(delay)
            delay *= 2
        if document.system.status != "done" or document.content is None:
            raise _unconfirmed()
        record = document.record()
        if record.text != text:
            raise _unconfirmed()
        return record

    async def delete(self, record_id: str) -> None:
        async with self._mutation(record_id):
            result = await self._request("DELETE", "/document", _Deletion, body={"ids": [record_id]}, write=True)
            assert result is not None
            if result.count == 0 and result.errors:
                if await self._get(record_id) is None:
                    raise _missing()
                raise _unavailable()
            if result.count != 1 or result.errors:
                raise _unconfirmed()

    async def purge(self) -> None:
        result = await self._request("DELETE", "", _Purge, allow_missing=True)
        if result is not None and (result.status != "deleted" or result.namespace != self._namespace):
            raise _unavailable()


@asynccontextmanager
async def _open(
    configuration: SupermemoryConfiguration,
    credential: SupermemoryCredential | None,
    namespace: str,
    http: httpx2.AsyncClient,
) -> AsyncGenerator[RecordStore]:
    if credential is None:
        raise ValueError("Supermemory requires an API key.")
    yield _SupermemoryStore(http, configuration.base_url, namespace, credential)


SUPERMEMORY = MemoryProviderDefinition(
    type="supermemory",
    display_name="Supermemory",
    configuration_model=SupermemoryConfiguration,
    credential_model=SupermemoryCredential,
    open_store=_open,
    validate_namespace=_validate_namespace,
    setup_url="https://console.supermemory.ai/keys",
    setup_label="Supermemory API keys",
)
