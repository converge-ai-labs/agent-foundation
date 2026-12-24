from __future__ import annotations

import httpx2
import pytest
from a13n_harness.providers.web import SearchOptions, WebProviderError, WebSearchRequest, WebSearchResponse
from a13n_harness.providers.web.errors import WebProviderResponseError
from a13n_harness.providers.web.transport import WebProviderTransport
from a13n_harness.providers.web.vendors import searchapi
from pydantic import ValidationError

KEY = "searchapi-test-key"
SUCCESS = {"search_metadata": {"status": "Success"}}
REDIRECT = "https://www.google.com/goto?url="


async def run_search(
    providers,
    response: httpx2.Response,
    *,
    query: str = "query",
    limit: int = 10,
    options: SearchOptions | None = None,
    key: str = KEY,
    requests: list[httpx2.Request] | None = None,
) -> WebSearchResponse:
    def handle(request: httpx2.Request) -> httpx2.Response:
        assert str(request.url.copy_with(query=None)) == searchapi.SEARCH_URL
        if requests is not None:
            requests.append(request)
        return response

    transport = WebProviderTransport(client_factory=lambda: httpx2.AsyncClient(transport=httpx2.MockTransport(handle)))
    async with providers["searchapi"].open(
        {},
        {"api_key": key},
        transport=transport,
        options=options or SearchOptions(max_results=10),
    ) as web:
        return await web.search(WebSearchRequest(query=query, limit=limit))


def test_definition_is_search_only_with_a_required_api_key(providers) -> None:
    provider = providers["searchapi"]
    assert provider.display_name == "SearchApi"
    assert provider.setup_url == "https://www.searchapi.io/api_tokens"
    assert provider.supports_search and not provider.supports_scrape
    with pytest.raises(ValidationError):
        provider.configuration_model.model_validate({"endpoint": "https://example.com"})
    with pytest.raises(ValueError):
        provider.parse_credential({}, None)


@pytest.mark.anyio
@pytest.mark.parametrize(("requested", "configured", "expected"), [(2, 5, 2), (5, 1, 1), (100, 100, 4)])
async def test_search_maps_request_and_response(providers, requested: int, configured: int, expected: int) -> None:
    requests: list[httpx2.Request] = []
    result = await run_search(
        providers,
        httpx2.Response(
            200,
            json=SUCCESS
            | {
                "organic_results": [
                    {"title": "Missing", "domain": "example.com"},
                    {"title": "Null", "link": None},
                    {"title": "Relative", "link": "/search?q=1"},
                    {"title": "Scheme", "link": "ftp://example.com/1"},
                    {"title": "Port", "link": "https://example.com:port/1"},
                    {"title": "First", "link": "https://example.com/1", "domain": "example.com", "snippet": "one"},
                    {"title": "Second", "link": f"{REDIRECT}a", "domain": "docs.example.com", "snippet": "two"},
                    {"title": "Third", "link": f"{REDIRECT}b", "snippet": None},
                    {"title": None, "link": f"{REDIRECT}c", "domain": "example.org"},
                ]
            },
        ),
        query="find sources & more",
        limit=requested,
        options=SearchOptions(max_results=configured),
        requests=requests,
    )
    (request,) = requests
    assert request.method == "GET"
    assert request.headers["authorization"] == f"Bearer {KEY}"
    assert dict(request.url.params) == {"engine": "google", "q": "find sources & more"}
    assert [(item.title, item.url, item.snippet) for item in result.results] == [
        ("First", "https://example.com/1", "one"),
        ("Second (docs.example.com)", f"{REDIRECT}a", "two"),
        ("Third", f"{REDIRECT}b", ""),
        ("example.org", f"{REDIRECT}c", ""),
    ][:expected]


@pytest.mark.anyio
async def test_deny_list_checks_the_reported_site_of_redirects(providers) -> None:
    requests: list[httpx2.Request] = []
    rows = [
        {"title": "Denied", "link": "https://private.test/1", "domain": "private.test"},
        {"title": "Denied redirect", "link": f"{REDIRECT}a", "domain": "www.private.test"},
        {"title": "Denied redirect", "link": "https://www.google.com./goto?url=d", "domain": "private.test"},
        {"title": "Unknown redirect", "link": f"{REDIRECT}b"},
        {"title": "Redirect", "link": f"{REDIRECT}c", "domain": " example.com "},
        {"title": "Google page", "link": "https://www.google.com/about", "domain": "www.google.com"},
    ]
    options = SearchOptions(max_results=10, deny_domains=("private.test", "other.test"))
    result = await run_search(
        providers,
        httpx2.Response(200, json=SUCCESS | {"organic_results": rows}),
        options=options,
        requests=requests,
    )
    assert requests[0].url.params["q"] == "query -site:private.test -site:other.test"
    assert [item.title for item in result.results] == ["Redirect (example.com)", "Google page"]

    denied = await run_search(
        providers, httpx2.Response(200, json=SUCCESS | {"organic_results": rows[:4]}), options=options
    )
    assert denied.results == ()


@pytest.mark.anyio
async def test_allow_list_checks_the_reported_site_of_redirects(providers) -> None:
    requests: list[httpx2.Request] = []
    rows = [
        {"title": "Other", "link": "https://other.test/", "domain": "other.test"},
        {"title": "Other redirect", "link": f"{REDIRECT}a", "domain": "other.test"},
        {"title": "Unknown redirect", "link": f"{REDIRECT}b"},
        {"title": "Redirect", "link": f"{REDIRECT}c", "domain": "docs.example.com"},
        {"title": "Direct", "link": "https://example.com/1", "domain": "example.com"},
    ]
    result = await run_search(
        providers,
        httpx2.Response(200, json=SUCCESS | {"organic_results": rows}),
        options=SearchOptions(allow_domains=("example.com", "example.org"), deny_domains=("old.example.com",)),
        requests=requests,
    )
    assert requests[0].url.params["q"] == "query (site:example.com OR site:example.org) -site:old.example.com"
    assert [item.title for item in result.results] == ["Direct"]

    # Allowing Google's host must not let redirects to other sites through.
    result = await run_search(
        providers,
        httpx2.Response(200, json=SUCCESS | {"organic_results": rows}),
        options=SearchOptions(allow_domains=("example.com", "google.com")),
    )
    assert [item.title for item in result.results] == ["Redirect (docs.example.com)", "Direct"]


@pytest.mark.anyio
@pytest.mark.parametrize(
    "options",
    [
        SearchOptions(deny_domains=("private.test",)),
        SearchOptions(allow_domains=("example.com", "google.com")),
    ],
    ids=["deny", "allow"],
)
async def test_restricted_search_drops_redirects_with_malformed_domains(providers, options: SearchOptions) -> None:
    rows = [
        {"title": "Redirect", "link": f"{REDIRECT}{index}", "domain": domain}
        for index, domain in enumerate(
            ("private.test@example.com", "example.com/foo", "example.com:443", "exam ple.com", "   ")
        )
    ]
    rows.append({"title": "Direct", "link": "https://example.com/"})
    result = await run_search(
        providers, httpx2.Response(200, json=SUCCESS | {"organic_results": rows}), options=options
    )
    assert [item.title for item in result.results] == ["Direct"]


@pytest.mark.anyio
async def test_whitespace_only_redirect_domain_is_not_added_to_title(providers) -> None:
    rows = [{"title": "Redirect", "link": f"{REDIRECT}a", "domain": "   "}]
    result = await run_search(providers, httpx2.Response(200, json=SUCCESS | {"organic_results": rows}))
    assert [item.title for item in result.results] == ["Redirect"]


@pytest.mark.anyio
async def test_allow_list_fails_only_when_every_match_is_a_redirect(providers) -> None:
    options = SearchOptions(allow_domains=("example.com",))
    match = {"title": "Match", "link": f"{REDIRECT}a", "domain": "example.com"}
    other = {"title": "Other", "link": "https://other.test/", "domain": "other.test"}
    with pytest.raises(WebProviderError, match=r"^web_search_failed$"):
        await run_search(
            providers, httpx2.Response(200, json=SUCCESS | {"organic_results": [match, other]}), options=options
        )
    result = await run_search(
        providers, httpx2.Response(200, json=SUCCESS | {"organic_results": [other]}), options=options
    )
    assert result.results == ()


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("query", "options", "expected"),
    [
        ("python OR rust", SearchOptions(), "python OR rust"),
        ("python OR rust", SearchOptions(allow_domains=("example.com",)), "(python OR rust) (site:example.com)"),
        ("python OR rust", SearchOptions(deny_domains=("example.com",)), "(python OR rust) -site:example.com"),
        (
            "python OR rust",
            SearchOptions(allow_domains=("example.com", "example.org"), deny_domains=("old.example.com",)),
            "(python OR rust) (site:example.com OR site:example.org) -site:old.example.com",
        ),
        ("python or rust", SearchOptions(allow_domains=("example.com",)), "python or rust (site:example.com)"),
    ],
)
async def test_domain_operators_apply_to_the_whole_query(
    providers, query: str, options: SearchOptions, expected: str
) -> None:
    requests: list[httpx2.Request] = []
    await run_search(providers, httpx2.Response(200, json=SUCCESS), query=query, options=options, requests=requests)
    assert requests[0].url.params["q"] == expected


@pytest.mark.anyio
async def test_long_domain_lists_stay_with_the_result_filter(providers) -> None:
    domains = tuple(f"site{index}.example.com" for index in range(searchapi.MAX_DOMAINS + 1))
    for count, operators in ((searchapi.MAX_DOMAINS, searchapi.MAX_DOMAINS), (searchapi.MAX_DOMAINS + 1, 0)):
        for options in (SearchOptions(allow_domains=domains[:count]), SearchOptions(deny_domains=domains[:count])):
            requests: list[httpx2.Request] = []
            query = "python OR rust"
            await run_search(
                providers, httpx2.Response(200, json=SUCCESS), query=query, options=options, requests=requests
            )
            sent_query = requests[0].url.params["q"]
            assert sent_query.count("site:") == operators
            if not operators:
                assert sent_query == query


@pytest.mark.anyio
async def test_search_checks_encoded_query_length_before_dispatch(providers) -> None:
    requests: list[httpx2.Request] = []
    empty = httpx2.Response(200, json=SUCCESS)
    # Each character takes nine bytes once percent-encoded; "engine=google&q=" takes 16.
    longest = "界" * ((searchapi.MAX_QUERY_STRING_BYTES - 16) // 9)
    for query in ("a" * 4096, longest):
        assert (await run_search(providers, empty, query=query, requests=requests)).results == ()
    for query, options in ((longest + "界", None), (longest, SearchOptions(allow_domains=("example.com",)))):
        with pytest.raises(WebProviderError, match=r"^web_search_request_invalid$"):
            await run_search(providers, empty, query=query, options=options, requests=requests)
    assert [request.url.params["q"] for request in requests] == ["a" * 4096, longest]


@pytest.mark.anyio
@pytest.mark.parametrize("key", ["two words", "trailing\n", "tab\tkey", "del\x7f", "clé"])
async def test_search_rejects_unusable_keys_before_dispatch(key: str, providers) -> None:
    requests: list[httpx2.Request] = []
    with pytest.raises(WebProviderError, match=r"^web_search_authentication_failed$"):
        await run_search(providers, httpx2.Response(200, json=SUCCESS), key=key, requests=requests)
    assert requests == []


@pytest.mark.anyio
@pytest.mark.parametrize(
    "payload",
    [
        SUCCESS,
        SUCCESS | {"error": "Google didn't return any results."},
        {"error": "Google didn't return any results."},
        SUCCESS | {"organic_results": []},
    ],
)
async def test_search_accepts_empty_results(payload: object, providers) -> None:
    assert (await run_search(providers, httpx2.Response(200, json=payload))).results == ()


@pytest.mark.anyio
@pytest.mark.parametrize(
    "payload",
    [
        SUCCESS | {"error": "private upstream detail"},
        SUCCESS | {"error": "private upstream detail", "organic_results": [{"link": "https://example.com/"}]},
        {"search_metadata": {"status": "Error"}, "organic_results": [{"link": "https://example.com/"}]},
        {"search_metadata": {"status": "Processing"}},
    ],
)
async def test_search_reports_upstream_failures_without_their_text(payload: object, providers) -> None:
    with pytest.raises(WebProviderError, match=r"^web_search_failed$"):
        await run_search(providers, httpx2.Response(200, json=payload))


@pytest.mark.anyio
@pytest.mark.parametrize(
    "payload",
    [
        [],
        {},
        {"search_metadata": "Success"},
        {"search_metadata": "Error", "organic_results": [{"link": "https://example.com/"}]},
        {"search_metadata": None, "organic_results": [{"link": "https://example.com/"}]},
        {"search_metadata": {}},
        {"search_metadata": {"id": "search_1"}},
        SUCCESS | {"organic_results": None},
        SUCCESS | {"organic_results": {}},
        SUCCESS | {"organic_results": ["https://example.com/"]},
        SUCCESS | {"organic_results": [{"title": "missing link"}, {"link": "/relative"}]},
        SUCCESS | {"organic_results": [{"link": 123}]},
        SUCCESS | {"organic_results": [{"link": "https://example.com/"}, {"link": False}]},
        SUCCESS | {"organic_results": [{"link": "https://example.com/"}] + [{"link": None}] * 100},
        SUCCESS | {"organic_results": [{"link": "https://example.com/", "title": 0}]},
        SUCCESS | {"organic_results": [{"link": "https://example.com/", "snippet": []}]},
        SUCCESS | {"organic_results": [{"link": f"{REDIRECT}a", "title": "ok", "domain": 1}]},
    ],
)
async def test_search_rejects_malformed_responses(payload: object, providers) -> None:
    with pytest.raises(WebProviderError, match=r"^web_search_response_invalid$"):
        await run_search(providers, httpx2.Response(200, json=payload))


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("status", "code"),
    [
        (302, "web_search_failed"),
        (400, "web_search_request_invalid"),
        (401, "web_search_authentication_failed"),
        (429, "web_search_rate_limited"),
        (500, "web_search_failed"),
        (503, "web_search_unavailable"),
    ],
)
async def test_http_errors_are_stable_and_redirects_are_not_followed(status: int, code: str, providers) -> None:
    requests: list[httpx2.Request] = []
    with pytest.raises(WebProviderResponseError) as raised:
        await run_search(
            providers,
            httpx2.Response(
                status,
                json={"error": f"private upstream detail {KEY}"},
                headers={"Retry-After": "7", "Location": "https://elsewhere.test/"},
            ),
            requests=requests,
        )
    assert str(raised.value) == raised.value.code == code
    assert raised.value.retry_after_seconds == 7
    assert len(requests) == 1
