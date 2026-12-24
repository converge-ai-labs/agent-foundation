"""SearchApi Google organic search."""

from __future__ import annotations

from typing import TYPE_CHECKING
from urllib.parse import urlsplit

import httpx2

from a13n_harness._urls import require_http_url
from a13n_harness.providers.web.contracts import WebProviderError, WebSearchRequest, WebSearchResponse
from a13n_harness.providers.web.domains import _domain
from a13n_harness.providers.web.options import SearchOptions

from ..configuration import ApiKeyCredential, EmptyConfiguration, require_api_key
from .common import SEARCH_RESPONSE_BYTES, search_response

if TYPE_CHECKING:
    from a13n_harness.providers.web.transport import WebProviderTransport

SEARCH_URL = "https://www.searchapi.io/api/v1/search"
MAX_DOMAINS = 10
# Longer request lines are rejected upstream with HTTP 414.
MAX_QUERY_STRING_BYTES = 8000
NO_RESULTS_ERROR = "Google didn't return any results."


async def search(
    configuration: EmptyConfiguration,
    credential: ApiKeyCredential | None,
    request: WebSearchRequest,
    options: SearchOptions,
    transport: WebProviderTransport,
) -> WebSearchResponse:
    key = require_api_key(credential)
    # An unusable header value would otherwise surface inside the HTTP client's error.
    if not key.isascii() or not key.isprintable() or " " in key:
        raise WebProviderError("web_search_authentication_failed")
    params = httpx2.QueryParams({"engine": "google", "q": _query(request.query, options)})
    if len(str(params)) > MAX_QUERY_STRING_BYTES:
        raise WebProviderError("web_search_request_invalid")
    payload = await transport.exchange_json(
        lambda client: client.build_request(
            "GET",
            SEARCH_URL,
            headers={"Authorization": f"Bearer {key}"},
            params=params,
        ),
        operation="search",
        max_response_bytes=SEARCH_RESPONSE_BYTES,
    )
    rows = _organic_rows(payload)
    usable = [row for row in rows if not _skip_search_row(row)]
    if rows and not usable:
        raise WebProviderError("web_search_response_invalid")
    response = search_response(usable, _search_fields)
    if not options.restricted:
        return response
    results = tuple(
        result for row, result in zip(usable, response.results, strict=True) if options.allows(_site_url(row))
    )
    # The caller's result filter drops redirects whose own host is not allowed. When only those
    # matched, fail so another backend can run instead of reporting that nothing was found.
    if results and not any(options.allows(result.url) for result in results):
        raise WebProviderError("web_search_failed")
    return response.model_copy(update={"results": results})


def _query(query: str, options: SearchOptions) -> str:
    # Longer lists stay with the result filters, which apply either way.
    add_allow = 0 < len(options.allow_domains) <= MAX_DOMAINS
    add_deny = 0 < len(options.deny_domains) <= MAX_DOMAINS
    if (add_allow or add_deny) and "OR" in query.split():
        query = f"({query})"
    if add_allow:
        query += f" ({' OR '.join(f'site:{domain}' for domain in options.allow_domains)})"
    if add_deny:
        query += "".join(f" -site:{domain}" for domain in options.deny_domains)
    return query


def _organic_rows(payload: object) -> list[dict[str, object]]:
    if not isinstance(payload, dict):
        raise WebProviderError("web_search_response_invalid")
    metadata = payload.get("search_metadata")
    if "search_metadata" in payload and not isinstance(metadata, dict):
        raise WebProviderError("web_search_response_invalid")
    if isinstance(metadata, dict) and metadata.get("status", "Success") != "Success":
        raise WebProviderError("web_search_failed")
    error = payload.get("error")
    if error == NO_RESULTS_ERROR:
        return []
    if error:
        raise WebProviderError("web_search_failed")
    # Without a stated success, a missing list is a malformed response, so a fallback backend can run.
    if "organic_results" not in payload and isinstance(metadata, dict) and metadata.get("status") == "Success":
        return []
    rows = payload.get("organic_results")
    # Check the whole list here: dropping unusable links first would hide a malformed response.
    if not isinstance(rows, list) or len(rows) > 100 or not all(isinstance(row, dict) for row in rows):
        raise WebProviderError("web_search_response_invalid")
    return rows


def _skip_search_row(row: dict[str, object]) -> bool:
    link = row.get("link")
    return link is None or (isinstance(link, str) and not _is_http_url(link))


def _is_http_url(value: str) -> bool:
    try:
        require_http_url(value)
    except ValueError:
        return False
    return True


def _is_google_redirect(link: str) -> bool:
    parsed = urlsplit(link)
    return (parsed.hostname or "").rstrip(".") in {"google.com", "www.google.com"} and parsed.path == "/goto"


def _site_url(row: dict[str, object]) -> str:
    """Return the URL that names the result's site; a Google redirect hides it behind Google's host."""
    link = str(row["link"])
    if not _is_google_redirect(link):
        return link
    try:
        domain = _domain(_optional_text(row.get("domain")).strip())
    except ValueError:
        return ""
    return f"https://{domain}/"


def _search_fields(item: dict[str, object]) -> tuple[str, object, str]:
    title = _optional_text(item.get("title"))
    link = item["link"]
    if isinstance(link, str) and _is_google_redirect(link):
        domain = _optional_text(item.get("domain")).strip()
        title = f"{title} ({domain})" if title and domain else title or domain
    return title, link, _optional_text(item.get("snippet"))


def _optional_text(value: object) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError("invalid text field")
    return value
