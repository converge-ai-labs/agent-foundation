"""Supermemory v5 source identity, processing, and error semantics over the REST interface."""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager

import anyio
import httpx2
import pytest
from a13n_harness.providers.memory import (
    SUPERMEMORY,
    MemoryRecord,
    MemoryStoreError,
    RecordPage,
    RecordStore,
)

pytestmark = pytest.mark.anyio
_NS = "a13n-probe"


@asynccontextmanager
async def _store(
    handle: Callable[[httpx2.Request], httpx2.Response], *, timeout: float = 5
) -> AsyncGenerator[RecordStore]:
    def check(request: httpx2.Request) -> httpx2.Response:
        assert request.url.host == "api.supermemory.ai"
        assert request.headers["Authorization"] == "Bearer test"
        assert request.url.path.split("/")[1:3] == ["ns", _NS]
        return handle(request)

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(check), timeout=timeout) as http:
        async with SUPERMEMORY.open({}, {"api_key": "test"}, namespace=_NS, http=http) as store:
            yield store
        assert not http.is_closed


async def test_custom_base_url_preserves_prefix_and_sends_key() -> None:
    def handle(request: httpx2.Request) -> httpx2.Response:
        assert str(request.url) == f"http://127.0.0.1:8080/v5/ns/{_NS}/search"
        assert request.headers["Authorization"] == "Bearer test"
        return httpx2.Response(200, json={"results": []})

    config = {"base_url": "http://127.0.0.1:8080/v5/"}
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handle)) as http:
        async with SUPERMEMORY.open(config, {"api_key": "test"}, namespace=_NS, http=http) as store:
            assert await store.search("tea", limit=1) == ()


@pytest.mark.parametrize(
    "url", ["file:///tmp", "https://user@host", "https://host?key=x", "https://host#frag", "https://host?"]
)
def test_invalid_base_url(url: str) -> None:
    with pytest.raises(ValueError, match="base_url"):
        SUPERMEMORY.open({"base_url": url}, {"api_key": "test"}, namespace=_NS)


def _doc(key: str, text: str | None, status: str = "done") -> dict[str, object]:
    return {"id": key, "content": text, "system": {"status": status, "dreamingStatus": "dreaming"}}


@pytest.mark.parametrize("namespace", ["", "a" * 101, "team/a", "team.a", "café", "*", "x y"])
def test_invalid_namespace(namespace: str) -> None:
    with pytest.raises(ValueError, match="namespace"):
        SUPERMEMORY.open({}, {"api_key": "test"}, namespace=namespace)


async def test_each_add_has_a_fresh_source_and_patch_replaces_it_without_waiting_for_dreaming() -> None:
    sources: dict[str, str] = {}
    processing: set[str] = set()
    tags: dict[str, dict[str, object]] = {}

    def handle(request: httpx2.Request) -> httpx2.Response:
        path = request.url.path
        if request.method == "GET":
            key = path.split("/")[-1]
            if key in processing:
                processing.remove(key)
                return httpx2.Response(200, json=_doc(key, None, "indexing"))
            return httpx2.Response(200, json={**_doc(key, sources[key]), "metadata": tags[key]})
        body = json.loads(request.content)
        if request.method == "POST":
            assert path == f"/ns/{_NS}/document"
            key = body.pop("id")
            assert key not in sources
        else:
            key = path.split("/")[-1]
            assert request.method == "PATCH" and key in sources
        assert body["taskType"] == "memory"
        tags.setdefault(key, {}).update(body.get("metadata", {}))
        sources[key] = body["content"].strip()
        processing.add(key)
        return httpx2.Response(200, json={"id": key, "status": "queued"})

    async with _store(handle) as store:
        text = "  绿茶\nno sugar\n"
        first = await store.add(text)
        second = await store.add(text)
        assert first.id != second.id and first.text == second.text == text
        assert await store.update(first.id, "coffee\n") == MemoryRecord(first.id, "coffee\n")
        assert await store.update(first.id, "coffee") == MemoryRecord(first.id, "coffee")
        assert sources == {first.id: "coffee", second.id: text.strip()}


async def test_hybrid_search_resolves_distinct_sources_in_rank_order_with_exact_text() -> None:
    fetched: list[str] = []

    def handle(request: httpx2.Request) -> httpx2.Response:
        if request.method == "POST":
            assert request.url.path.endswith("/search")
            body = json.loads(request.content)
            window = body.pop("limit")
            assert 1 <= window <= 100
            assert body == {
                "query": "drinks",
                "searchMode": "hybrid",
                "include": {"documents": True},
            }
            return httpx2.Response(
                200,
                json={
                    "results": [
                        {"id": "chunk", "chunk": "tea", "similarity": 0.9, "included": {"document": {"id": "a"}}},
                        {"id": "mem", "memory": "fact", "similarity": 0.8, "included": {"document": {"id": "a"}}},
                        {"id": "orphan", "similarity": 0.7},
                        {"id": "gone", "similarity": 0.6, "included": {"document": {"id": "deleted"}}},
                        {"id": "other", "similarity": 0.5, "included": {"document": {"id": "b"}}},
                    ][:window]
                },
            )
        key = request.url.path.split("/")[-1]
        fetched.append(key)
        if key == "deleted":
            return httpx2.Response(404)
        return httpx2.Response(200, json=_doc(key, {"a": "  green tea\n", "b": "Coffee"}[key]))

    async with _store(handle) as store:
        assert await store.search("drinks", limit=2) == (
            MemoryRecord("a", "  green tea\n", 0.9),
            MemoryRecord("b", "Coffee", 0.5),
        )
        assert sorted(fetched) == ["a", "b", "deleted"]


@pytest.mark.parametrize("readback", ["queued", "unavailable", "missing"])
async def test_queued_mutations_return_the_receipt_while_indexing_continues(readback: str) -> None:
    writes = []

    def handle(request: httpx2.Request) -> httpx2.Response:
        if request.method == "GET":
            key = request.url.path.split("/")[-1]
            if key == "existing" and len(writes) == 1:
                return httpx2.Response(200, json=_doc(key, "old"))
            if readback == "unavailable":
                raise httpx2.ReadTimeout("index read timed out")
            if readback == "missing":
                return httpx2.Response(404)
            return httpx2.Response(200, json=_doc(key, None, "queued"))
        key = json.loads(request.content).get("id", "existing")
        writes.append(key)
        return httpx2.Response(200, json={"id": key, "status": "queued"})

    async with _store(handle, timeout=0.1) as store:
        added = await store.add("tea")
        assert added == MemoryRecord(writes[0], "tea", indexing=True)
        assert await store.update("existing", "coffee") == MemoryRecord("existing", "coffee", indexing=True)
        assert writes == [added.id, "existing"]


async def test_list_resizes_pages_and_skips_unpublished_sources() -> None:
    docs = [_doc("a", "exact "), _doc("b", None, "queued"), _doc("c", "third")]

    def handle(request: httpx2.Request) -> httpx2.Response:
        assert request.url.path.endswith("/list/documents")
        assert json.loads(request.content) == {"include": {"content": True}}
        size = int(request.url.params["limit"])
        end = int(request.url.params["page"]) * size
        return httpx2.Response(
            200, json={"documents": docs[end - size : end], "pagination": {"hasMore": end < len(docs)}}
        )

    async with _store(handle) as store:
        page = await store.list(limit=2)
        assert page.records == (MemoryRecord("a", "exact "),) and page.next_cursor
        assert await store.list(limit=3, cursor=page.next_cursor) == RecordPage((MemoryRecord("c", "third"),))
        with pytest.raises(MemoryStoreError) as exc:
            await store.list(limit=1, cursor="x")
        assert exc.value.code == "invalid_cursor"


async def test_probe_and_repeat_purge_of_unused_namespace() -> None:
    replies = iter(
        [
            httpx2.Response(404),
            httpx2.Response(200, json={"status": "deleted", "namespace": _NS}),
            httpx2.Response(404),
            httpx2.Response(409),
        ]
    )

    def handle(request: httpx2.Request) -> httpx2.Response:
        if request.method == "POST":
            assert request.url.path.endswith("/list/documents") and request.url.params["limit"] == "1"
        else:
            assert request.method == "DELETE" and request.url.path == f"/ns/{_NS}" and not request.url.query
        return next(replies)

    async with _store(handle) as store:
        assert await store.list(limit=1) == RecordPage(())
        await store.purge()
        await store.purge()
        with pytest.raises(MemoryStoreError) as exc:
            await store.purge()
        assert exc.value.code == "unavailable"


@pytest.mark.parametrize(("status", "code"), [(404, "record_not_found"), (200, "unavailable"), (403, "unavailable")])
async def test_missing_foreign_and_processing_records_cannot_be_mutated(status: int, code: str) -> None:
    def handle(request: httpx2.Request) -> httpx2.Response:
        assert request.method == "GET" and request.url.path == f"/ns/{_NS}/document/foreign"
        return httpx2.Response(status, json=_doc("foreign", None, "queued"))

    async with _store(handle) as store:
        for call in (store.update("foreign", "new"), store.delete("foreign")):
            with pytest.raises(MemoryStoreError) as exc:
                await call
            assert exc.value.code == code


async def test_delete_checks_individual_failure_even_on_http_success() -> None:
    replies = iter([{"count": 0, "errors": [{"id": "a", "error": "processing"}]}, {"count": 1, "errors": []}])

    def handle(request: httpx2.Request) -> httpx2.Response:
        if request.method == "GET":
            return httpx2.Response(200, json=_doc("a", "tea"))
        assert request.method == "DELETE" and request.url.path.endswith("/document")
        assert json.loads(request.content) == {"ids": ["a"]}
        return httpx2.Response(200, json=next(replies))

    async with _store(handle) as store:
        with pytest.raises(MemoryStoreError) as exc:
            await store.delete("a")
        assert exc.value.code == "unavailable"
        await store.delete("a")


@pytest.mark.parametrize("failure", ["transport", "malformed", "server", "changed", "failed", "timeout", "wrong_id"])
async def test_uncertain_writes_are_never_retried(failure: str) -> None:
    writes = 0

    def handle(request: httpx2.Request) -> httpx2.Response:
        nonlocal writes
        if request.method == "POST":
            writes += 1
            if failure == "transport":
                raise httpx2.ReadError("lost")
            if failure == "malformed":
                return httpx2.Response(200, content=b"{")
            if failure == "server":
                return httpx2.Response(503)
            key = json.loads(request.content)["id"]
            if failure == "wrong_id":
                return httpx2.Response(200, json={"id": "foreign", "status": "queued"})
            return httpx2.Response(200, json={"id": key} if failure == "timeout" else {"id": key, "status": "queued"})
        state = {"changed": "done", "failed": "failed", "timeout": "queued"}[failure]
        return httpx2.Response(200, json=_doc(request.url.path.split("/")[-1], "trimmed", state))

    async with _store(handle, timeout=0.03 if failure == "timeout" else 5) as store:
        with anyio.fail_after(2), pytest.raises(MemoryStoreError) as exc:
            await store.add(" trimmed ")
        assert exc.value.code == "write_unconfirmed"
        assert writes == 1


async def test_concurrent_removal_never_turns_update_into_an_add() -> None:
    def handle(request: httpx2.Request) -> httpx2.Response:
        assert request.url.path.endswith("/document/a")
        if request.method == "GET":
            return httpx2.Response(200, json=_doc("a", "tea"))
        assert request.method == "PATCH"
        return httpx2.Response(404)

    async with _store(handle) as store:
        with pytest.raises(MemoryStoreError) as exc:
            await store.update("a", "coffee")
    assert exc.value.code == "record_not_found"


async def test_timeout_before_mutation_is_a_read_failure() -> None:
    async def blocked(request: httpx2.Request) -> httpx2.Response:
        assert request.method == "GET"
        await anyio.sleep_forever()
        raise AssertionError

    async with (
        httpx2.AsyncClient(transport=httpx2.MockTransport(blocked), timeout=0.03) as http,
        SUPERMEMORY.open({}, {"api_key": "test"}, namespace=_NS, http=http) as store,
    ):
        with anyio.fail_after(2), pytest.raises(MemoryStoreError) as exc:
            await store.delete("a")
        assert exc.value.code == "unavailable"
