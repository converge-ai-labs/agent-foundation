"""Sofya Search and Fetch."""

from __future__ import annotations

from typing import TYPE_CHECKING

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
    if isinstance(rows, list):
        rows = [row for row in rows if not isinstance(row, dict) or _is_http_url(row.get("url"))]
    return search_response(
        rows,
        lambda item: (item.get("title") or "", item["url"], item.get("description") or item.get("content") or ""),
    )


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
    payload = await transport.exchange_json(
        lambda client: client.build_request(
            "POST",
            SCRAPE_URL,
            headers={"Authorization": f"Bearer {key}"},
            json={"urls": [request.url]},
            timeout=SCRAPE_TIMEOUT_SECONDS,
        ),
        operation="scrape",
        max_response_bytes=scrape_response_bytes(limit),
    )
    item = single_scrape_result(payload)
    success = item.get("success")
    if not isinstance(success, bool):
        raise WebProviderError("web_scrape_response_invalid")
    if not success:
        raise WebProviderError("web_scrape_failed")
    return scrape_result(
        content=item.get("content"),
        canonical_url=item.get("url") or request.url,
        title=item.get("title"),
        request=request,
    )


def _is_http_url(value: object) -> bool:
    if not isinstance(value, str):
        return False
    try:
        require_http_url(value)
    except ValueError:
        return False
    return True
