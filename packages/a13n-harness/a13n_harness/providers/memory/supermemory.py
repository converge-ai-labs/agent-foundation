"""Supermemory v5. A record owns one source ID, regardless of how many memories it produces."""

from __future__ import annotations

import re
import secrets
from collections.abc import AsyncGenerator, Mapping, Sequence
from contextlib import asynccontextmanager
from datetime import datetime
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
from .supermemory_options import RecordFilter, RecordMetadata, validated_filter, validated_metadata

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
        return MemoryRecord(
            id=self.id,
            text=self.content,
            score=score,
            updated_at=self.system.updated_at,
            metadata=self.metadata or None,
        )


class _Included(BaseModel):
    document: _Source | None = None


class _Hit(BaseModel):
    similarity: float = Field(ge=0, le=1)
    included: _Included | None = None


class _Search(BaseModel):
    results: list[_Hit]


class _Fact(BaseModel):
    memory: str


class _Profile(BaseModel):
    static: list[_Fact]
    dynamic: list[_Fact]
    buckets: dict[str, list[_Fact]]


class _ProfileResponse(BaseModel):
    profile: _Profile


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
    async def _mutation(self, record_id: str | None = None) -> AsyncGenerator[None]:
        """Share one deadline across the ownership check, mutation and confirmation reads."""
        timeout = self._http.timeout.read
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
                yield
        except TimeoutError:
            raise (_unconfirmed() if writing else _unavailable()) from None

    async def sm_get_profile(self, *, buckets: Sequence[str] | None = None) -> dict[str, JsonValue]:
        body = {} if buckets is None else {"buckets": buckets}
        result = await self._request("POST", "/profile", _ProfileResponse, body=body)
        assert result is not None
        profile = result.profile
        # Profile fact IDs (including synthesized summaries) are not editable record IDs.
        return {
            "static": [fact.memory for fact in profile.static],
            "dynamic": [fact.memory for fact in profile.dynamic],
            "buckets": {
                key: [fact.memory for fact in facts]
                for key, facts in profile.buckets.items()
                if buckets is None or key in buckets
            },
        }

    async def search(self, query: str, *, limit: int, filter: RecordFilter | None = None) -> tuple[MemoryRecord, ...]:
        body: dict[str, object] = {
            "query": query,
            "searchMode": "hybrid",
            "include": {"documents": True},
            "limit": min(limit, 100),
        }
        if filter is not None:
            body["filter"] = validated_filter(filter)
        result = await self._request("POST", "/search", _Search, body=body)
        assert result is not None
        # Both chunks and learned facts can match the same source. Keep its first rank.
        scores: dict[str, float] = {}
        for hit in result.results:
            if hit.included and hit.included.document:
                scores.setdefault(hit.included.document.id, hit.similarity)
                if len(scores) == limit:
                    break

        records: dict[str, MemoryRecord] = {}
        limiter = anyio.CapacityLimiter(5)

        async def resolve(record_id: str) -> None:
            async with limiter:
                document = await self._get(record_id)
                if document is not None and document.content is not None:
                    records[record_id] = document.record(scores[record_id])

        try:
            async with anyio.create_task_group() as tasks:
                for record_id in scores:
                    tasks.start_soon(resolve, record_id)
        except* MemoryStoreError:
            raise _unavailable() from None
        return tuple(records[key] for key in scores if key in records)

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

    async def add(self, text: str, *, metadata: RecordMetadata | None = None) -> MemoryRecord:
        return await self._write(None, text, metadata)

    async def update(self, record_id: str, text: str, *, metadata: RecordMetadata | None = None) -> MemoryRecord:
        return await self._write(record_id, text, metadata)

    async def _write(self, record_id: str | None, text: str, metadata: RecordMetadata | None) -> MemoryRecord:
        validate_record_text(text, max_chars=8000)
        body: dict[str, object] = {"content": text, "taskType": "memory"}
        if metadata is not None:
            body["metadata"] = validated_metadata(metadata)
        if record_id is None:
            # Reusing a caller-defined ID would append to an existing source.
            body["id"] = "rec_" + secrets.token_urlsafe(16)
            method, path = "POST", "/document"
        else:
            method, path = "PATCH", _path(record_id)
        async with self._mutation(record_id):
            source = await self._request(
                method, path, _Source, body=body, write=True, allow_missing=record_id is not None
            )
            if source is None:
                raise _missing()
            if record_id is not None and source.id != record_id:
                raise _unconfirmed()
            return await self._confirm(source.id, text, metadata)

    async def _confirm(self, record_id: str, text: str, metadata: RecordMetadata | None) -> MemoryRecord:
        # Indexed chunks are enough for hybrid recall. Learned memories can form later.
        delay = 0.1
        try:
            while True:
                document = await self._get(record_id)
                if document is None:
                    break
                if document.system.status == "done" and document.content == text:
                    stored = document.metadata or {}
                    if metadata and any(
                        stored.get(k) != v or isinstance(stored.get(k), bool) != isinstance(v, bool)
                        for k, v in metadata.items()
                    ):
                        raise _unconfirmed()
                    return document.record()
                if document.system.status not in _PROCESSING:
                    break
                await anyio.sleep(delay)
                delay = min(1.0, delay * 2)
        except MemoryStoreError:
            raise _unconfirmed() from None
        raise _unconfirmed()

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
