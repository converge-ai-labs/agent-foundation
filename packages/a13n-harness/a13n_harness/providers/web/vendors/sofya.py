"""Sofya Search and Fetch."""

from __future__ import annotations

from typing import TYPE_CHECKING

import httpx2

from a13n_harness._urls import require_http_url
from a13n_harness.providers.web.contracts import (
    WebProviderError,
    WebScrapeRequest,
    WebScrapeResult,
    WebSearchRequest,
    WebSearchResponse,
)
from a13n_harness.providers.web.options import ScrapeOptions, SearchOptions

from ..configuration import ApiKeyCredential, EmptyConfiguration, require_api_key
from ..contracts import WebPolicy
from .common import SEARCH_RESPONSE_BYTES, scrape_response_bytes, scrape_result, search_response, single_scrape_result

if TYPE_CHECKING:
    from a13n_harness.providers.web.transport import WebProviderTransport

SEARCH_URL = "https://sofya.co/v1/search"
SCRAPE_URL = "https://sofya.co/v1/fetch"
MAX_RESULTS = 20
MAX_DOMAINS = 10
MAX_QUERY_CHARS = 2048
# One page read can take up to 50 seconds upstream; the scrape deadline still bounds the call.
SCRAPE_TIMEOUT_SECONDS = 60


async def search(
    configuration: EmptyConfiguration,
    credential: ApiKeyCredential | None,
    request: WebSearchRequest,
    options: SearchOptions,
    transport: WebProviderTransport,
) -> WebSearchResponse:
    key = require_api_key(credential)
    if len(request.query) > MAX_QUERY_CHARS:
        raise WebProviderError("web_search_request_invalid")
    body: dict[str, object] = {
        "query": request.query,
        "max_results": min(request.limit, options.max_results, MAX_RESULTS),
        "search_depth": "snippets",
    }
    # Longer lists stay with the caller's result filter, which applies either way.
    if 0 < len(options.allow_domains) <= MAX_DOMAINS:
        body["include_domains"] = list(options.allow_domains)
    if 0 < len(options.deny_domains) <= MAX_DOMAINS:
        body["exclude_domains"] = list(options.deny_domains)
    payload = await transport.exchange_json(
        lambda client: client.build_request(
            "POST",
            SEARCH_URL,
            headers={"Authorization": f"Bearer {key}"},
            json=body,
        ),
        operation="search",
        max_response_bytes=SEARCH_RESPONSE_BYTES,
    )
    if not isinstance(payload, dict):
        raise WebProviderError("web_search_response_invalid")
    rows = payload.get("results")
    # Let the shared parser reject oversized responses before dropping unusable URLs.
    if isinstance(rows, list) and len(rows) <= 100:
        rows = [row for row in rows if not _skip_search_row(row)]
    return search_response(rows, _search_fields)


async def scrape(
    configuration: EmptyConfiguration,
    credential: ApiKeyCredential | None,
    request: WebScrapeRequest,
    options: ScrapeOptions,
    transport: WebProviderTransport,
    policy: WebPolicy,
) -> WebScrapeResult:
    key = require_api_key(credential)
    limit = min(request.max_content_bytes, options.max_content_bytes)

    def build_request(client: httpx2.AsyncClient) -> httpx2.Request:
        timeout = client.timeout
        if timeout.read is not None and timeout.read < SCRAPE_TIMEOUT_SECONDS:
            timeout = httpx2.Timeout(
                connect=timeout.connect,
                read=float(SCRAPE_TIMEOUT_SECONDS),
                write=timeout.write,
                pool=timeout.pool,
            )
        return client.build_request(
            "POST",
            SCRAPE_URL,
            headers={"Authorization": f"Bearer {key}"},
            json={"urls": [request.url]},
            timeout=timeout,
        )

    payload = await transport.exchange_json(
        build_request,
        operation="scrape",
        max_response_bytes=scrape_response_bytes(limit),
    )
    item = single_scrape_result(payload)
    success = item.get("success")
    if not isinstance(success, bool):
        raise WebProviderError("web_scrape_response_invalid")
    if not success:
        raise WebProviderError("web_scrape_failed")
    raw_url = item.get("url")
    if raw_url is not None and not isinstance(raw_url, str):
        raise WebProviderError("web_scrape_response_invalid")
    return scrape_result(
        content=item.get("content"),
        canonical_url=raw_url or request.url,
        title=item.get("title"),
        request=request,
    )


def _skip_search_row(row: object) -> bool:
    if not isinstance(row, dict) or "url" not in row:
        return False
    url = row["url"]
    return url is None or (isinstance(url, str) and not _is_http_url(url))


def _is_http_url(value: str) -> bool:
    try:
        require_http_url(value)
    except ValueError:
        return False
    return True


def _search_fields(item: dict[str, object]) -> tuple[str, object, str]:
    title = _optional_text(item.get("title"))
    description = _optional_text(item.get("description"))
    content = _optional_text(item.get("content"))
    return title, item["url"], description or content


def _optional_text(value: object) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError("invalid text field")
    return value
