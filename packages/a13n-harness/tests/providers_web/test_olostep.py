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
from a13n_harness.providers.web.vendors import olostep
from pydantic import ValidationError

KEY = "olostep_test_key"


class OlostepEndpointPolicy:
    async def validate(self, endpoint: str) -> str:
        assert endpoint in {olostep.SEARCH_URL, olostep.SCRAPE_URL}
        return endpoint


def transport(handler) -> WebProviderTransport:
    return WebProviderTransport(
        client_factory=lambda: httpx2.AsyncClient(transport=httpx2.MockTransport(handler)),
        endpoint_policy=OlostepEndpointPolicy(),
    )


def scrape_request(*, max_content_bytes: int = 1024) -> WebScrapeRequest:
    return WebScrapeRequest(
        url="https://example.com/article",
        max_content_bytes=max_content_bytes,
        deadline_seconds=30,
        max_redirects=0,
    )


def search_payload(links: object) -> dict[str, object]:
    return {"id": "search_1", "object": "search", "credits_consumed": 15, "result": {"links": links}}


def scrape_payload(**fields: object) -> dict[str, object]:
    result: dict[str, object] = {
        "markdown_content": "# Article",
        "html_content": None,
        "markdown_hosted_url": "https://storage.example.com/article.txt",
        "page_metadata": {"status_code": 200},
        "size_exceeded": False,
    }
    return {"id": "scrape_1", "object": "scrape", "result": result | fields}


def test_definition_uses_shared_empty_configuration_and_api_key_credential(providers) -> None:
    provider = providers["olostep"]
    assert provider.display_name == "Olostep"
    assert provider.setup_url == "https://www.olostep.com/dashboard/api-keys"
    assert provider.supports_search and provider.supports_scrape
    assert not provider.supports_restricted_scrape
    with pytest.raises(ValidationError):
        provider.configuration_model.model_validate({"endpoint": "https://example.com"})
    with pytest.raises(ValidationError):
        provider.credential_model.model_validate({"api_key": " "})
    with pytest.raises(ValueError):
        provider.parse_credential({}, None)


@pytest.mark.anyio
@pytest.mark.parametrize(("requested", "configured", "expected"), [(2, 5, 2), (5, 1, 1), (100, 100, 25)])
async def test_search_maps_request_response_and_domain_filters(
    providers, requested: int, configured: int, expected: int
) -> None:
    def handle(request: httpx2.Request) -> httpx2.Response:
        assert request.method == "POST"
        assert str(request.url) == olostep.SEARCH_URL
        assert request.headers["authorization"] == f"Bearer {KEY}"
        assert json.loads(request.content) == {
            "query": "find sources",
            "limit": expected,
            "include_domains": ["example.com"],
            "exclude_domains": ["private.example.com"],
        }
        return httpx2.Response(
            200,
            json=search_payload(
                [
                    {"title": "Other", "url": "https://other.test/", "description": "filtered"},
                    {"title": "Private", "url": "https://private.example.com/", "description": "denied"},
                    {"title": "Relative", "url": "/1", "description": "dropped"},
                    {"title": "Scheme", "url": "ftp://example.com/1", "description": "dropped"},
                    {"title": "Missing", "url": None, "description": "dropped"},
                    {
                        "title": "First",
                        "url": "https://example.com/1",
                        "description": "one\ntwo",
                        "published_at": "2026-11-30",
                    },
                    {"title": "Second", "url": "https://example.com/2", "description": "body"},
                    {"title": None, "url": "https://example.com/3", "description": None},
                ]
            ),
        )

    async with providers["olostep"].open(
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
async def test_search_accepts_empty_results_and_omits_unset_domain_filters(providers) -> None:
    def handle(request: httpx2.Request) -> httpx2.Response:
        assert json.loads(request.content) == {"query": "query", "limit": 5}
        return httpx2.Response(200, json=search_payload([]))

    async with providers["olostep"].open(
        {},
        {"api_key": KEY},
        transport=transport(handle),
        options=SearchOptions(),
    ) as web:
        result = await web.search(WebSearchRequest(query="query", limit=5))
    assert result.results == ()


@pytest.mark.anyio
@pytest.mark.parametrize(
    "payload",
    [
        [],
        {},
        {"result": None},
        {"result": []},
        {"result": {}},
        search_payload(None),
        search_payload({}),
        search_payload(["https://example.com/"]),
        search_payload([{"title": "missing url"}]),
        search_payload([{"url": 123}]),
        search_payload([{"url": []}, {"url": None}]),
        search_payload([{"url": None}] * 101),
        search_payload([{"url": "https://example.com/", "title": 0}]),
        search_payload([{"url": "https://example.com/", "title": "ok", "description": 1}]),
        search_payload([{"url": "https://example.com/", "title": "ok", "description": ["ok"]}]),
    ],
)
async def test_search_rejects_malformed_responses(payload: object, providers) -> None:
    with pytest.raises(WebProviderError, match=r"^web_search_response_invalid$"):
        async with providers["olostep"].open(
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
        assert str(request.url) == olostep.SCRAPE_URL
        assert request.headers["authorization"] == f"Bearer {KEY}"
        assert json.loads(request.content) == {
            "url_to_scrape": "https://example.com/article",
            "formats": ["markdown"],
        }
        assert request.extensions["timeout"] == {"connect": 5.0, "read": 60.0, "write": 5.0, "pool": 5.0}
        return httpx2.Response(200, json=scrape_payload(markdown_content="界界"))

    async with providers["olostep"].open(
        {},
        {"api_key": KEY},
        transport=transport(handle),
        options=ScrapeOptions(max_content_bytes=4),
    ) as web:
        result = await web.scrape(scrape_request(max_content_bytes=4), policy=policy)
    assert result.content == "界"
    assert result.source_url == "https://example.com/article"
    assert result.canonical_url == "https://example.com/article"
    assert result.title is None
    assert result.truncated
    assert result.usage == ()


@pytest.mark.anyio
@pytest.mark.parametrize(("read", "expected_read"), [(20.0, 60.0), (90.0, 90.0), (None, None)])
async def test_scrape_preserves_custom_client_timeouts(providers, policy, read, expected_read) -> None:
    timeout = httpx2.Timeout(20.0, connect=3.0, read=read, write=7.0, pool=2.0)

    def handle(request: httpx2.Request) -> httpx2.Response:
        assert request.extensions["timeout"] == {"connect": 3.0, "read": expected_read, "write": 7.0, "pool": 2.0}
        return httpx2.Response(200, json=scrape_payload())

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handle), timeout=timeout) as client:
        web_transport = WebProviderTransport(client=client, endpoint_policy=OlostepEndpointPolicy())
        async with providers["olostep"].open({}, {"api_key": KEY}, transport=web_transport) as web:
            assert (await web.scrape(scrape_request(), policy=policy)).content == "# Article"
        assert client.timeout.read == read


@pytest.mark.anyio
async def test_scrape_accepts_empty_content(providers, policy) -> None:
    async with providers["olostep"].open(
        {},
        {"api_key": KEY},
        transport=transport(lambda _: httpx2.Response(200, json=scrape_payload(markdown_content=""))),
        options=ScrapeOptions(),
    ) as web:
        result = await web.scrape(scrape_request(), policy=policy)
    assert result.content == ""
    assert not result.truncated


@pytest.mark.anyio
async def test_scrape_reports_content_too_large_to_return_inline(providers, policy) -> None:
    payload = scrape_payload(markdown_content=None, size_exceeded=True)
    with pytest.raises(WebProviderError, match=r"^web_scrape_failed$") as raised:
        async with providers["olostep"].open(
            {},
            {"api_key": KEY},
            transport=transport(lambda _: httpx2.Response(200, json=payload)),
            options=ScrapeOptions(),
        ) as web:
            await web.scrape(scrape_request(), policy=policy)
    assert not isinstance(raised.value, WebProviderResponseError)


@pytest.mark.anyio
@pytest.mark.parametrize(
    "payload",
    [
        [],
        {},
        {"result": None},
        {"result": []},
        {"result": {}},
        scrape_payload(markdown_content=None),
        scrape_payload(markdown_content=1),
        scrape_payload(markdown_content=["# Article"]),
    ],
)
async def test_scrape_rejects_malformed_responses(payload: object, providers, policy) -> None:
    with pytest.raises(WebProviderError, match=r"^web_scrape_response_invalid$"):
        async with providers["olostep"].open(
            {},
            {"api_key": KEY},
            transport=transport(lambda _: httpx2.Response(200, json=payload)),
            options=ScrapeOptions(),
        ) as web:
            await web.scrape(scrape_request(), policy=policy)


@pytest.mark.anyio
async def test_scrape_refuses_domain_restrictions_before_dispatch(providers, policy) -> None:
    async with providers["olostep"].open(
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
    web = providers["olostep"]
    with pytest.raises(ValueError, match="requires an API key credential"):
        if operation == "search":
            await olostep.search(
                web.configuration_model(),
                None,
                WebSearchRequest(query="query", limit=1),
                SearchOptions(),
                transport(lambda _: pytest.fail("keyless search dispatched")),
            )
        else:
            await olostep.scrape(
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
    async with providers["olostep"].open(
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

    async with providers["olostep"].open(
        {},
        {"api_key": KEY},
        transport=transport(timeout),
    ) as web:
        with pytest.raises(TimeoutError):
            if operation == "search":
                await web.search(WebSearchRequest(query="query", limit=1))
            else:
                await web.scrape(scrape_request(), policy=policy)
