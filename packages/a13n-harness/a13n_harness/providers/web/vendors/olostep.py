"""Olostep Search."""

from __future__ import annotations

from typing import TYPE_CHECKING

from a13n_harness._urls import require_http_url
from a13n_harness.providers.web.contracts import (
    WebProviderError,
    WebSearchRequest,
    WebSearchResponse,
)
from a13n_harness.providers.web.options import SearchOptions

from ..configuration import ApiKeyCredential, EmptyConfiguration, require_api_key
from .common import SEARCH_RESPONSE_BYTES, search_response

if TYPE_CHECKING:
    from a13n_harness.providers.web.transport import WebProviderTransport

SEARCH_URL = "https://api.olostep.com/v1/searches"
MAX_RESULTS = 25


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
