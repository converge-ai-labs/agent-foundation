"""Credential-free DuckDuckGo HTML search."""

from __future__ import annotations

from html.parser import HTMLParser
from typing import TYPE_CHECKING
from urllib.parse import parse_qs, urljoin, urlsplit

from a13n_harness.providers.web.contracts import WebProviderError, WebSearchRequest, WebSearchResponse, WebSearchResult
from a13n_harness.providers.web.options import SearchOptions

from ..configuration import EmptyConfiguration
from .common import SEARCH_RESPONSE_BYTES

if TYPE_CHECKING:
    from a13n_harness.providers.web.transport import WebProviderTransport

SEARCH_URL = "https://html.duckduckgo.com/html/"


async def search(
    configuration: EmptyConfiguration,
    credential: EmptyConfiguration | None,
    request: WebSearchRequest,
    options: SearchOptions,
    transport: WebProviderTransport,
) -> WebSearchResponse:
    content = await transport.exchange(
        lambda client: client.build_request("GET", SEARCH_URL, params={"q": request.query}),
        operation="search",
        max_response_bytes=SEARCH_RESPONSE_BYTES,
    )
    try:
        parser = DuckDuckGoParser()
        parser.feed(content.decode("utf-8"))
        return WebSearchResponse(results=tuple(parser.results))
    except (UnicodeError, ValueError) as error:
        raise WebProviderError("web_search_response_invalid") from error


class DuckDuckGoParser(HTMLParser):
    def __init__(self, limit: int = 100) -> None:
        super().__init__(convert_charrefs=True)
        self._limit = limit
        self.results: list[WebSearchResult] = []
        self._active: str | None = None
        self._href: str | None = None
        self._title: list[str] = []
        self._snippet: list[str] = []
        self._snippet_tag: str | None = None
        self._snippet_depth = 0
        self._pending: tuple[str, str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if len(self.results) >= self._limit:
            return
        if self._snippet_tag is not None:
            if tag == self._snippet_tag:
                self._snippet_depth += 1
            return
        values = dict(attrs)
        classes = set((values.get("class") or "").split())
        if tag == "a" and "result__a" in classes:
            self._active = "title"
            self._href = values.get("href")
            self._title = []
        elif "result__snippet" in classes:
            self._active = "snippet"
            self._snippet_tag = tag
            self._snippet_depth = 1
            self._snippet = []

    def handle_data(self, data: str) -> None:
        if self._active == "title":
            self._title.append(data)
        elif self._active == "snippet":
            self._snippet.append(data)

    def handle_endtag(self, tag: str) -> None:
        if self._active == "title" and tag == "a":
            url = _result_url(self._href)
            title = " ".join("".join(self._title).split())
            self._pending = (title[:4096], url) if title and url else None
            self._active = None
        elif tag == self._snippet_tag:
            self._snippet_depth -= 1
            if self._snippet_depth:
                return
            self._snippet_tag = None
            if self._pending:
                title, url = self._pending
                self.results.append(
                    WebSearchResult(title=title, url=url, snippet=" ".join("".join(self._snippet).split())[: 16 * 1024])
                )
                self._pending = None
            self._active = None


def _result_url(value: str | None) -> str | None:
    if value is None:
        return None
    absolute = urljoin("https://duckduckgo.com", value)
    target = parse_qs(urlsplit(absolute).query).get("uddg", [absolute])[0]
    parsed = urlsplit(target)
    return target if parsed.scheme in {"http", "https"} and parsed.hostname else None
