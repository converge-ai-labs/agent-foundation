"""Olostep Search and Scrape."""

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
from .common import SEARCH_RESPONSE_BYTES, scrape_response_bytes, scrape_result, search_response

if TYPE_CHECKING:
    from a13n_harness.providers.web.transport import WebProviderTransport

SEARCH_URL = "https://api.olostep.com/v1/searches"
SCRAPE_URL = "https://api.olostep.com/v1/scrapes"
MAX_RESULTS = 25
# Large or slow pages can take longer than the shared client default; the scrape deadline still bounds the call.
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
        "limit": min(request.limit, options.max_results, MAX_RESULTS),
    }
    if options.allow_domains:
        body["include_domains"] = list(options.allow_domains)
    if options.deny_domains:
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
    result = payload.get("result") if isinstance(payload, dict) else None
    if not isinstance(result, dict):
        raise WebProviderError("web_search_response_invalid")
    rows = result.get("links")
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
            json={"url_to_scrape": request.url, "formats": ["markdown"]},
            timeout=timeout,
        )

    payload = await transport.exchange_json(
        build_request,
        operation="scrape",
        max_response_bytes=scrape_response_bytes(limit),
    )
    result = payload.get("result") if isinstance(payload, dict) else None
    if not isinstance(result, dict):
        raise WebProviderError("web_scrape_response_invalid")
    # Content that is too large to return inline is only offered as a separate download.
    if result.get("size_exceeded") is True and result.get("markdown_content") is None:
        raise WebProviderError("web_scrape_failed")
    return scrape_result(
        content=result.get("markdown_content"),
        canonical_url=request.url,
        title=None,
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
    return _optional_text(item.get("title")), item["url"], _optional_text(item.get("description"))


def _optional_text(value: object) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError("invalid text field")
    return value
