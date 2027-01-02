from __future__ import annotations

import json

import httpx2
import pytest
from a13n_harness.providers.web import (
    SearchOptions,
    WebProviderError,
    WebSearchRequest,
)
from a13n_harness.providers.web.errors import WebProviderResponseError
from a13n_harness.providers.web.transport import WebProviderTransport
from a13n_harness.providers.web.vendors import olostep
from pydantic import ValidationError

KEY = "olostep_test_key"


class OlostepEndpointPolicy:
    async def validate(self, endpoint: str) -> str:
        assert endpoint == olostep.SEARCH_URL
        return endpoint


def transport(handler) -> WebProviderTransport:
    return WebProviderTransport(
        client_factory=lambda: httpx2.AsyncClient(transport=httpx2.MockTransport(handler)),
        endpoint_policy=OlostepEndpointPolicy(),
    )


def search_payload(links: object) -> dict[str, object]:
    return {"id": "search_1", "object": "search", "credits_consumed": 15, "result": {"links": links}}


def test_definition_is_search_only_with_a_required_api_key(providers) -> None:
    provider = providers["olostep"]
    assert provider.display_name == "Olostep"
    assert provider.setup_url == "https://www.olostep.com/dashboard/api-keys"
    assert provider.supports_search and not provider.supports_scrape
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
async def test_missing_key_fails_without_dispatch(providers) -> None:
    web = providers["olostep"]
    with pytest.raises(ValueError, match="requires an API key credential"):
        await olostep.search(
            web.configuration_model(),
            None,
            WebSearchRequest(query="query", limit=1),
            SearchOptions(),
            transport(lambda _: pytest.fail("keyless search dispatched")),
        )


@pytest.mark.anyio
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
    providers, status: int, body: dict[str, object], code: str
) -> None:
    async with providers["olostep"].open(
        {},
        {"api_key": KEY},
        transport=transport(lambda _: httpx2.Response(status, headers={"Retry-After": "4"}, json=body)),
    ) as web:
        with pytest.raises(WebProviderResponseError, match=f"^web_search_{code}$") as raised:
            await web.search(WebSearchRequest(query="query", limit=1))
    assert raised.value.retry_after_seconds == 4
    assert KEY not in str(raised.value)
    assert str(body["detail"]) not in str(raised.value)


@pytest.mark.anyio
async def test_timeout_semantics(providers) -> None:
    def timeout(_request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ReadTimeout("private timeout diagnostic")

    async with providers["olostep"].open(
        {},
        {"api_key": KEY},
        transport=transport(timeout),
    ) as web:
        with pytest.raises(TimeoutError):
            await web.search(WebSearchRequest(query="query", limit=1))
