from __future__ import annotations

import json

import httpx2
import pytest
from a13n_harness.providers.web import (
    ScrapeOptions,
    SearchOptions,
    WebProviderError,
    WebScrapeRequest,
    WebSearchRequest,
)
from a13n_harness.providers.web.errors import WebProviderResponseError
from a13n_harness.providers.web.transport import WebProviderTransport
from a13n_harness.providers.web.vendors import sofya
from pydantic import ValidationError

KEY = "sofya_live_test"


class SofyaEndpointPolicy:
    async def validate(self, endpoint: str) -> str:
        assert endpoint in {sofya.SEARCH_URL, sofya.SCRAPE_URL}
        return endpoint


def transport(handler) -> WebProviderTransport:
    return WebProviderTransport(
        client_factory=lambda: httpx2.AsyncClient(transport=httpx2.MockTransport(handler)),
        endpoint_policy=SofyaEndpointPolicy(),
    )


def scrape_request(*, max_content_bytes: int = 1024) -> WebScrapeRequest:
    return WebScrapeRequest(
        url="https://example.com/article",
        max_content_bytes=max_content_bytes,
        deadline_seconds=30,
        max_redirects=0,
    )


def fetch_row(**fields: object) -> dict[str, object]:
    row: dict[str, object] = {
        "url": "https://example.com/article",
        "title": "Article",
        "content": "# Article",
        "success": True,
        "error": None,
        "reason": None,
        "status": 200,
    }
    return row | fields


def fetch_payload(**fields: object) -> dict[str, object]:
    return {"results": [fetch_row(**fields)], "credits_used": 1, "credits_remaining": 122}


def test_definition_uses_shared_empty_configuration_and_api_key_credential(providers) -> None:
    provider = providers["sofya"]
    assert provider.display_name == "Sofya"
    assert provider.setup_url == "https://sofya.co/dashboard"
    assert provider.supports_search and provider.supports_scrape
    assert not provider.supports_restricted_scrape
    with pytest.raises(ValidationError):
        provider.configuration_model.model_validate({"endpoint": "https://example.com"})
    with pytest.raises(ValidationError):
        provider.credential_model.model_validate({"api_key": " "})
    with pytest.raises(ValueError):
        provider.parse_credential({}, None)


@pytest.mark.anyio
@pytest.mark.parametrize(("requested", "configured", "expected"), [(2, 5, 2), (5, 1, 1), (100, 100, 20)])
async def test_search_maps_request_response_and_domain_filters(
    providers, requested: int, configured: int, expected: int
) -> None:
    def handle(request: httpx2.Request) -> httpx2.Response:
        assert request.method == "POST"
        assert str(request.url) == sofya.SEARCH_URL
        assert request.headers["authorization"] == f"Bearer {KEY}"
        assert json.loads(request.content) == {
            "query": "find sources",
            "max_results": expected,
            "search_depth": "snippets",
            "include_domains": ["example.com"],
            "exclude_domains": ["private.example.com"],
        }
        return httpx2.Response(
            200,
            json={
                "query": "find sources",
                "answer": None,
                "results": [
                    {"title": "Other", "url": "https://other.test/", "content": "filtered", "description": None},
                    {"title": "Private", "url": "https://private.example.com/", "content": "denied"},
                    {"title": "Relative", "url": "/1", "content": "dropped"},
                    {"title": "Scheme", "url": "ftp://example.com/1", "content": "dropped"},
                    {"title": "Missing", "url": None, "content": "dropped"},
                    {
                        "title": "First",
                        "url": "https://example.com/1",
                        "content": "one\ntwo",
                        "description": "one\ntwo",
                        "published_date": "2026-11-30",
                    },
                    {"title": "Second", "url": "https://example.com/2", "content": "body", "description": None},
                    {"title": None, "url": "https://example.com/3", "content": None, "description": None},
                ],
                "search_depth": "snippets",
                "credits_used": 1,
                "credits_remaining": 123,
            },
        )

    async with providers["sofya"].open(
        {},
        {"api_key": KEY},
        transport=transport(handle),
        options=SearchOptions(
            max_results=configured,
            allow_domains=("example.com",),
            deny_domains=("private.example.com",),
        ),
    ) as web:
        result = await web.search(WebSearchRequest(query="find sources", limit=requested))
    expected_items = [
        ("First", "https://example.com/1", "one\ntwo"),
        ("Second", "https://example.com/2", "body"),
        ("", "https://example.com/3", ""),
    ][:expected]
    assert [(item.title, item.url, item.snippet) for item in result.results] == expected_items
    assert result.usage == ()


@pytest.mark.anyio
async def test_search_accepts_empty_results_and_leaves_long_domain_lists_to_the_result_filter(providers) -> None:
    domains = tuple(f"site{index}.example.com" for index in range(sofya.MAX_DOMAINS + 1))

    def handle(request: httpx2.Request) -> httpx2.Response:
        assert json.loads(request.content) == {"query": "query", "max_results": 5, "search_depth": "snippets"}
        return httpx2.Response(200, json={"query": "query", "answer": None, "results": []})

    for options in (SearchOptions(), SearchOptions(allow_domains=domains, deny_domains=domains)):
        async with providers["sofya"].open(
            {},
            {"api_key": KEY},
            transport=transport(handle),
            options=options,
        ) as web:
            result = await web.search(WebSearchRequest(query="query", limit=5))
        assert result.results == ()


@pytest.mark.anyio
async def test_search_checks_query_length_before_dispatch(providers) -> None:
    query = "界" * 2048
    dispatched: list[str] = []

    def handle(request: httpx2.Request) -> httpx2.Response:
        dispatched.append(json.loads(request.content)["query"])
        return httpx2.Response(200, json={"results": []})

    async with providers["sofya"].open({}, {"api_key": KEY}, transport=transport(handle)) as web:
        assert (await web.search(WebSearchRequest(query=query, limit=1))).results == ()
        with pytest.raises(WebProviderError, match=r"^web_search_request_invalid$"):
            await web.search(WebSearchRequest(query=query + "界", limit=1))
    assert dispatched == [query]


@pytest.mark.anyio
@pytest.mark.parametrize(
    "payload",
    [
        [],
        {},
        {"results": {}},
        {"results": ["https://example.com/"]},
        {"results": [{"title": "missing url"}]},
        {"results": [{"url": 123}]},
        {"results": [{"url": False}]},
        {"results": [{"url": []}, {"url": None}]},
        {"results": [{"url": None}] * 101},
        {"results": [{"url": "https://example.com/", "title": 0}]},
        {"results": [{"url": "https://example.com/", "title": False}]},
        {"results": [{"url": "https://example.com/", "title": 1, "content": "ok"}]},
        {"results": [{"url": "https://example.com/", "description": 0}]},
        {"results": [{"url": "https://example.com/", "description": {}}]},
        {"results": [{"url": "https://example.com/", "content": 0}]},
        {"results": [{"url": "https://example.com/", "content": []}]},
        {"results": [{"url": "https://example.com/", "description": "ok", "content": 123}]},
        {"results": [{"url": "https://example.com/", "title": "ok", "description": 1}]},
        {"results": [{"url": "https://example.com/", "title": "ok", "content": ["ok"]}]},
    ],
)
async def test_search_rejects_malformed_responses(payload: object, providers) -> None:
    with pytest.raises(WebProviderError, match=r"^web_search_response_invalid$"):
        async with providers["sofya"].open(
            {},
            {"api_key": KEY},
            transport=transport(lambda _: httpx2.Response(200, json=payload)),
            options=SearchOptions(),
        ) as web:
            await web.search(WebSearchRequest(query="query", limit=1))


@pytest.mark.anyio
async def test_scrape_maps_markdown_truncates_utf8_and_allows_a_slow_read(providers, policy) -> None:
    def handle(request: httpx2.Request) -> httpx2.Response:
        assert request.method == "POST"
        assert str(request.url) == sofya.SCRAPE_URL
        assert request.headers["authorization"] == f"Bearer {KEY}"
        assert json.loads(request.content) == {"urls": ["https://example.com/article"]}
        assert request.extensions["timeout"] == {"connect": 5.0, "read": 60.0, "write": 5.0, "pool": 5.0}
        return httpx2.Response(200, json=fetch_payload(content="界界"))

    async with providers["sofya"].open(
        {},
        {"api_key": KEY},
        transport=transport(handle),
        options=ScrapeOptions(max_content_bytes=4),
    ) as web:
        result = await web.scrape(scrape_request(max_content_bytes=4), policy=policy)
    assert result.content == "界"
    assert result.source_url == "https://example.com/article"
    assert result.canonical_url == "https://example.com/article"
    assert result.title == "Article"
    assert result.truncated
    assert result.usage == ()


@pytest.mark.anyio
@pytest.mark.parametrize(("read", "expected_read"), [(20.0, 60.0), (90.0, 90.0), (None, None)])
async def test_scrape_preserves_custom_client_timeouts(providers, policy, read, expected_read) -> None:
    timeout = httpx2.Timeout(20.0, connect=3.0, read=read, write=7.0, pool=2.0)

    def handle(request: httpx2.Request) -> httpx2.Response:
        assert request.extensions["timeout"] == {"connect": 3.0, "read": expected_read, "write": 7.0, "pool": 2.0}
        return httpx2.Response(200, json=fetch_payload())

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handle), timeout=timeout) as client:
        web_transport = WebProviderTransport(client=client, endpoint_policy=SofyaEndpointPolicy())
        async with providers["sofya"].open({}, {"api_key": KEY}, transport=web_transport) as web:
            assert (await web.scrape(scrape_request(), policy=policy)).content == "# Article"
        assert client.timeout.read == read


@pytest.mark.anyio
async def test_scrape_falls_back_to_the_requested_url_and_accepts_empty_content(providers, policy) -> None:
    async with providers["sofya"].open(
        {},
        {"api_key": KEY},
        transport=transport(lambda _: httpx2.Response(200, json=fetch_payload(url=None, title=None, content=""))),
        options=ScrapeOptions(),
    ) as web:
        result = await web.scrape(scrape_request(), policy=policy)
    assert result.content == ""
    assert result.canonical_url == "https://example.com/article"
    assert result.title is None
    assert not result.truncated


@pytest.mark.anyio
@pytest.mark.parametrize(
    "fields",
    [
        {"error": "Page not found", "reason": "not_found", "status": 404},
        {"error": "Timed out", "reason": "timeout", "status": None, "content": ""},
        {"error": None, "reason": None, "status": None, "content": "Error page"},
    ],
)
async def test_scrape_maps_a_failed_row(fields: dict[str, object], providers, policy) -> None:
    with pytest.raises(WebProviderError, match=r"^web_scrape_failed$") as raised:
        async with providers["sofya"].open(
            {},
            {"api_key": KEY},
            transport=transport(lambda _: httpx2.Response(200, json=fetch_payload(success=False, **fields))),
            options=ScrapeOptions(),
        ) as web:
            await web.scrape(scrape_request(), policy=policy)
    assert not isinstance(raised.value, WebProviderResponseError)


@pytest.mark.anyio
async def test_scrape_rejects_malformed_responses(providers, policy) -> None:
    row = fetch_row()
    for payload in (
        [],
        {},
        {"results": {}},
        {"results": []},
        {"results": ["https://example.com/article"]},
        {"results": [row, row]},
        {"results": [{"url": "https://example.com/article", "content": "missing success"}]},
        fetch_payload(success="true"),
        fetch_payload(success=1),
        fetch_payload(content=None),
        fetch_payload(title=1),
        fetch_payload(url=1),
        fetch_payload(url=0),
        fetch_payload(url=False),
    ):
        with pytest.raises(WebProviderError, match=r"^web_scrape_response_invalid$"):
            async with providers["sofya"].open(
                {},
                {"api_key": KEY},
                transport=transport(lambda _, body=payload: httpx2.Response(200, json=body)),
                options=ScrapeOptions(),
            ) as web:
                await web.scrape(scrape_request(), policy=policy)


@pytest.mark.anyio
async def test_scrape_refuses_domain_restrictions_before_dispatch(providers, policy) -> None:
    async with providers["sofya"].open(
        {},
        {"api_key": KEY},
        options=ScrapeOptions(allow_domains=("example.com",)),
        transport=transport(lambda _: pytest.fail("restricted scrape dispatched")),
    ) as web:
        with pytest.raises(WebProviderError, match=r"^web_scrape_domain_restrictions_unsupported$"):
            await web.scrape(scrape_request(), policy=policy)


@pytest.mark.anyio
@pytest.mark.parametrize("operation", ["search", "scrape"])
async def test_missing_key_fails_without_dispatch(providers, policy, operation: str) -> None:
    web = providers["sofya"]
    with pytest.raises(ValueError, match="requires an API key credential"):
        if operation == "search":
            await sofya.search(
                web.configuration_model(),
                None,
                WebSearchRequest(query="query", limit=1),
                SearchOptions(),
                transport(lambda _: pytest.fail("keyless search dispatched")),
            )
        else:
            await sofya.scrape(
                web.configuration_model(),
                None,
                scrape_request(),
                ScrapeOptions(),
                transport(lambda _: pytest.fail("keyless scrape dispatched")),
                policy,
            )


@pytest.mark.anyio
@pytest.mark.parametrize("operation", ["search", "scrape"])
@pytest.mark.parametrize(
    ("status", "body", "code"),
    [
        (401, {"detail": f"Invalid API key {KEY}", "error": "invalid_api_key"}, "authentication_failed"),
        (402, {"detail": "Insufficient credits", "error": "insufficient_credits"}, "quota_exceeded"),
        (422, {"detail": [{"loc": ["body", "query"], "msg": "Field required"}]}, "request_invalid"),
        (429, {"detail": "Rate limit exceeded", "error": "rate_limited"}, "rate_limited"),
        (500, {"detail": "Internal error", "error": "internal_error"}, "failed"),
        (503, {"detail": "Unavailable", "error": "unavailable"}, "unavailable"),
    ],
)
async def test_http_errors_map_to_stable_codes_without_response_text(
    providers, policy, operation: str, status: int, body: dict[str, object], code: str
) -> None:
    async with providers["sofya"].open(
        {},
        {"api_key": KEY},
        transport=transport(lambda _: httpx2.Response(status, headers={"Retry-After": "4"}, json=body)),
    ) as web:
        with pytest.raises(WebProviderResponseError, match=f"^web_{operation}_{code}$") as raised:
            if operation == "search":
                await web.search(WebSearchRequest(query="query", limit=1))
            else:
                await web.scrape(scrape_request(), policy=policy)
    assert raised.value.retry_after_seconds == 4
    assert KEY not in str(raised.value)
    assert str(body["detail"]) not in str(raised.value)


@pytest.mark.anyio
@pytest.mark.parametrize("operation", ["search", "scrape"])
async def test_timeout_semantics(providers, policy, operation: str) -> None:
    def timeout(_request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ReadTimeout("private timeout diagnostic")

    async with providers["sofya"].open(
        {},
        {"api_key": KEY},
        transport=transport(timeout),
    ) as web:
        with pytest.raises(TimeoutError):
            if operation == "search":
                await web.search(WebSearchRequest(query="query", limit=1))
            else:
                await web.scrape(scrape_request(), policy=policy)
