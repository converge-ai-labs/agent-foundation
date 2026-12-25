"""Release-owned Harness UI definition capabilities and fresh run collaborators."""

from __future__ import annotations

import asyncio
import posixpath
from collections.abc import AsyncIterator, Collection
from dataclasses import replace
from io import BytesIO
from pathlib import Path
from urllib.parse import unquote, urlencode, urljoin, urlsplit, urlunsplit
from uuid import uuid4
from xml.etree import ElementTree
from zipfile import ZipFile

import httpx2
from a13n_harness._urls import require_http_url
from a13n_harness.capabilities import (
    DocumentConversionError,
    DocumentConversionRequest,
    DocumentConversionResult,
    WebBinding,
    WebPolicy,
    WebProviderError,
    WebRequest,
    WebResponse,
    WebScrapeBackendBinding,
    WebScrapeRequest,
    WebScrapeResult,
    WebSearchBackendBinding,
    WebSearchRequest,
    WebSearchResponse,
)
from a13n_harness.capabilities.documents import DOCUMENTS_CAPABILITY_ID
from a13n_harness.capabilities.web import WEB_CAPABILITY_ID
from a13n_harness.configuration import HostNotAllowedError, RunConfiguration
from a13n_harness.context import AgentContext, RunBindings
from a13n_harness.http import outbound_tls_verify
from a13n_harness.media_types import text_charset
from a13n_harness.providers.http_transport import EnvironmentProxyClient, GuardedHTTPTransport
from a13n_harness.providers.ssrf import PrivateNetworkError
from a13n_harness.providers.web.vendors.duckduckgo import DuckDuckGoParser
from a13n_harness.toolsets.web import WebConfiguration
from anyio import to_thread
from pydantic_ai import RunContext
from pydantic_ai.messages import FilePart

from a13n_harness_ui.configuration.models import WebProviderResource, default_ui_run_configuration
from a13n_harness_ui.model_accounts.api_keys import ApiKeyStore
from a13n_harness_ui.settings import ObjectStoreSettings

_MAX_SEARCH_RESPONSE_BYTES = 2 * 1024 * 1024
_USER_AGENT = "a13n-harness-ui/0 web tools"
_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
_MAX_EPUB_ENTRIES = 4096
_MAX_EPUB_UNCOMPRESSED_BYTES = 64 * 1024 * 1024
_MAX_WORKBOOK_CELLS = 1_000_000


class HttpWebPolicy(WebPolicy):
    """Validate HTTP(S) URLs against the accepted Run's exact allowed hosts."""

    def __init__(self, configuration: RunConfiguration | None = None) -> None:
        self.configuration = configuration or default_ui_run_configuration()

    async def authorize(self, url: str, *, purpose: str) -> None:
        del purpose
        try:
            if require_http_url(url).port == 0:
                raise ValueError("URL port cannot be zero")
        except ValueError as error:
            raise WebProviderError("web_url_invalid") from error
        try:
            self.configuration.authorize_url(url)
        except HostNotAllowedError as error:
            raise WebProviderError("web_destination_denied") from error


class HttpxWebClient:
    """Bounded async HTTP transport with explicit per-hop policy checks."""

    def __init__(self, configuration: RunConfiguration | None = None) -> None:
        self.configuration = configuration or default_ui_run_configuration()

    async def request(self, request: WebRequest, *, policy: WebPolicy) -> WebResponse:
        verify = outbound_tls_verify()
        client = EnvironmentProxyClient(
            GuardedHTTPTransport(self.configuration.private_network_access, verify=verify),
            verify=verify,
            follow_redirects=False,
            timeout=httpx2.Timeout(request.deadline_seconds),
            headers={"User-Agent": _USER_AGENT},
        )
        response: httpx2.Response | None = None
        current_url = request.url
        redirects = 0
        try:
            while True:
                await policy.authorize(current_url, purpose=request.purpose)
                response = await client.send(
                    client.build_request(request.method, current_url),
                    stream=True,
                )
                if response.status_code not in _REDIRECT_STATUSES:
                    break
                location = response.headers.get("location")
                await response.aclose()
                response = None
                if location is None:
                    raise WebProviderError("web_redirect_invalid")
                if redirects >= request.max_redirects:
                    raise WebProviderError("web_redirect_limit")
                current_url = urljoin(current_url, location)
                redirects += 1

            final_url = str(response.url)
            headers = dict(response.headers.items())

            async def body() -> AsyncIterator[bytes]:
                assert response is not None
                remaining = request.max_response_bytes
                async for chunk in response.aiter_bytes(chunk_size=request.max_stream_chunk_bytes):
                    if len(chunk) > remaining:
                        # A preview consumer can stop at its probe byte. Full-body consumers
                        # that continue reading still receive an explicit limit failure.
                        if request.purpose == "fetch" and remaining:
                            yield chunk[:remaining]
                        raise WebProviderError("web_body_too_large")
                    remaining -= len(chunk)
                    yield chunk

            async def close() -> None:
                assert response is not None
                try:
                    await response.aclose()
                finally:
                    await client.aclose()

            return WebResponse(
                status_code=response.status_code,
                final_url=final_url,
                canonical_url=_canonical_url(final_url),
                headers=headers,
                body=body(),
                reason=response.reason_phrase,
                redirect_count=redirects,
                _close=close,
            )
        except BaseException as error:
            try:
                if response is not None:
                    await response.aclose()
            finally:
                await client.aclose()
            if isinstance(error, PrivateNetworkError):
                raise WebProviderError("web_destination_denied") from error
            raise


class DuckDuckGoSearchProvider:
    """Keyless bounded Host search through DuckDuckGo's HTML endpoint."""

    def __init__(self, client: HttpxWebClient, policy: HttpWebPolicy) -> None:
        self._client = client
        self._policy = policy

    async def search(self, request: WebSearchRequest) -> WebSearchResponse:
        url = f"https://html.duckduckgo.com/html/?{urlencode({'q': request.query})}"
        response = await self._client.request(
            WebRequest(
                url=url,
                purpose="fetch",
                deadline_seconds=30,
                max_redirects=4,
                max_response_bytes=_MAX_SEARCH_RESPONSE_BYTES,
                max_header_count=128,
                max_header_bytes=64 * 1024,
                max_stream_chunk_bytes=64 * 1024,
            ),
            policy=self._policy,
        )
        try:
            if not 200 <= response.status_code < 300:
                raise WebProviderError("web_search_failed")
            parser = DuckDuckGoParser(request.limit)
            parser.feed((await _read_body(response)).decode("utf-8", errors="replace"))
            return WebSearchResponse(results=tuple(parser.results))
        finally:
            await response.close()


class HtmlScrapeProvider:
    """Fetch public HTML and convert its bounded main document to Markdown."""

    supports_domain_restrictions = True

    def __init__(self, client: HttpxWebClient) -> None:
        self._client = client

    async def scrape(self, request: WebScrapeRequest, *, policy: WebPolicy) -> WebScrapeResult:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + request.deadline_seconds
        response = await self._client.request(
            WebRequest(
                url=request.url,
                purpose="scrape",
                deadline_seconds=request.deadline_seconds,
                max_redirects=request.max_redirects,
                max_response_bytes=min(request.max_content_bytes * 4, 16 * 1024 * 1024),
                max_header_count=128,
                max_header_bytes=64 * 1024,
                max_stream_chunk_bytes=64 * 1024,
            ),
            policy=policy,
        )
        try:
            if not 200 <= response.status_code < 300:
                raise WebProviderError("web_scrape_failed")
            content_type = response.headers.get("content-type", "")
            if "html" not in content_type.casefold() and "text/" not in content_type.casefold():
                raise WebProviderError("web_content_type_unsupported")
            source = await _read_body(response)
        finally:
            await response.close()
        async with asyncio.timeout_at(deadline):
            converted = await asyncio.to_thread(_html_to_markdown, source, text_charset(content_type))
        if loop.time() >= deadline:
            raise TimeoutError
        if len(converted.encode("utf-8")) > request.max_content_bytes:
            raise WebProviderError("web_body_too_large")
        return WebScrapeResult(content=converted, source_url=request.url, canonical_url=response.canonical_url)


def _html_to_markdown(source: bytes, charset: str) -> str:
    from markdownify import markdownify

    return markdownify(source.decode(charset, errors="replace"), heading_style="ATX").strip()


class LocalDocumentConverter:
    """Convert common local PDF, Office, and EPUB inputs without external services."""

    async def convert(self, request: DocumentConversionRequest) -> DocumentConversionResult:
        return await to_thread.run_sync(_convert_document, request)


def production_run_bindings(
    bindings: RunBindings,
    owner_capability_ids: Collection[str],
    *,
    data_root: Path | None = None,
    thread_id: str | None = None,
    object_store_policy: ObjectStoreSettings | None = None,
    web: WebBinding | None = None,
) -> RunBindings:
    """Supply fresh Host collaborators required by one logical Harness Run."""

    from a13n_harness.objects import OBJECT_STORE_CAPABILITY_ID

    if OBJECT_STORE_CAPABILITY_ID in owner_capability_ids:
        from a13n_harness_ui.object_store import ThreadObjectStore

        if data_root is None or thread_id is None:
            raise ValueError("Object Store binding requires the data root and Thread identity")
        bindings = replace(bindings, object_store=ThreadObjectStore(data_root, thread_id, policy=object_store_policy))
    if WEB_CAPABILITY_ID in owner_capability_ids:
        bindings = replace(bindings, web=web or web_run_binding(bindings.configuration))
    if DOCUMENTS_CAPABILITY_ID in owner_capability_ids:
        bindings = replace(bindings, document_converter=LocalDocumentConverter())
    return bindings


def web_run_binding(
    configuration: RunConfiguration,
    *,
    accounts: tuple[WebProviderResource, ...] = (),
    web_configuration: WebConfiguration | None = None,
    keys: ApiKeyStore | None = None,
) -> WebBinding:
    """Fresh local defaults plus explicitly selected account adapters; no credential I/O."""
    from a13n_harness.providers.endpoint_policy import EndpointPolicy

    from a13n_harness_ui.web_providers import account_backend_bindings

    client = HttpxWebClient(configuration)
    policy = HttpWebPolicy(configuration)
    search, scrape = account_backend_bindings(
        web_configuration or WebConfiguration(),
        accounts,
        keys=keys,
        endpoint_policy=EndpointPolicy(configuration=configuration, require_https=True),
    )
    return WebBinding(
        client=client,
        policy=policy,
        search_backends=(WebSearchBackendBinding("default", DuckDuckGoSearchProvider(client, policy)), *search),
        scrape_backends=(
            WebScrapeBackendBinding("default", HtmlScrapeProvider(client), supports_domain_restrictions=True),
            *scrape,
        ),
    )


async def save_native_image(ctx: RunContext[AgentContext], image: FilePart) -> str:
    """Save model-native output in this Run's Thread scratch mount."""
    extensions = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp", "image/gif": ".gif"}
    suffix = extensions.get(image.content.media_type, ".img")
    name = f"image-{uuid4().hex}{suffix}"
    environment = ctx.deps.environment
    selected = environment.select_files(name, alias="thread-files")
    path = selected.require_resolved_path().path

    async def chunks() -> AsyncIterator[bytes]:
        for offset in range(0, len(image.content.data), 65_536):
            yield image.content.data[offset : offset + 65_536]

    async with environment.open_files(selected) as files:
        await files.write_bytes_stream(path, chunks(), mode="create")
    return path


async def _read_body(response: WebResponse) -> bytes:
    chunks = [chunk async for chunk in response.body]
    return b"".join(chunks)


def _canonical_url(url: str) -> str:
    parsed = urlsplit(url)
    hostname = parsed.hostname or ""
    if ":" in hostname and not hostname.startswith("["):
        hostname = f"[{hostname}]"
    if parsed.port is not None:
        hostname = f"{hostname}:{parsed.port}"
    return urlunsplit((parsed.scheme, hostname, parsed.path, "", ""))


def _convert_document(request: DocumentConversionRequest) -> DocumentConversionResult:
    suffix = Path(request.source_name).suffix.casefold()
    try:
        if request.kind == "pdf":
            return _convert_pdf(request)
        if suffix == ".docx":
            import mammoth

            return _text_result(mammoth.convert_to_markdown(BytesIO(request.source_bytes)).value, request)
        if suffix == ".pptx":
            return _convert_presentation(request)
        if suffix == ".xlsx":
            return _convert_workbook(request)
        if suffix == ".epub":
            return _convert_epub(request)
    except DocumentConversionError:
        raise
    except Exception as exc:
        raise DocumentConversionError("document_conversion_failed") from exc
    raise DocumentConversionError("document_format_unsupported")


def _convert_pdf(request: DocumentConversionRequest) -> DocumentConversionResult:
    from pypdf import PdfReader

    reader = PdfReader(BytesIO(request.source_bytes))
    total = len(reader.pages)
    start = request.page_start or 1
    requested_end = total if request.page_end in (None, -1) else request.page_end
    assert requested_end is not None
    end = min(total, requested_end)
    if total == 0 or start > end:
        raise DocumentConversionError("document_page_range_invalid")
    output = _MarkdownOutput(request.max_markdown_bytes)
    for number in range(start, end + 1):
        text = reader.pages[number - 1].extract_text() or ""
        output.append(f"## Page {number}\n\n{text.strip()}".rstrip())
    return DocumentConversionResult(
        markdown=output.text(),
        total_pages=total,
        converted_pages=end - start + 1,
        page_start=start,
        page_end=end,
    )


def _convert_presentation(request: DocumentConversionRequest) -> DocumentConversionResult:
    from pptx import Presentation
    from pptx.shapes.autoshape import Shape
    from pptx.shapes.placeholder import BasePlaceholder

    presentation = Presentation(BytesIO(request.source_bytes))
    output = _MarkdownOutput(request.max_markdown_bytes)
    for index, slide in enumerate(presentation.slides, start=1):
        text = [
            shape.text.strip()
            for shape in slide.shapes
            if isinstance(shape, (Shape, BasePlaceholder)) and shape.text.strip()
        ]
        output.append((f"## Slide {index}\n\n" + "\n\n".join(text)).rstrip())
    return DocumentConversionResult(markdown=output.text())


def _convert_workbook(request: DocumentConversionRequest) -> DocumentConversionResult:
    from openpyxl import load_workbook

    workbook = load_workbook(BytesIO(request.source_bytes), read_only=True, data_only=True)
    output = _MarkdownOutput(request.max_markdown_bytes)
    scanned = 0
    try:
        for sheet in workbook.worksheets:
            output.append(f"## {sheet.title}")
            rows: list[tuple[str, int]] = []
            width = 0
            row_bytes = 0
            for row in sheet.iter_rows(values_only=True):
                scanned += max(1, len(row))
                if scanned > _MAX_WORKBOOK_CELLS:
                    raise DocumentConversionError("document_source_too_large")
                if not row:
                    continue
                width = max(width, len(row))
                cells = " | ".join(_table_cell(str(value)) if value is not None else "" for value in row)
                row_bytes += len(cells.encode("utf-8")) + 5  # Surrounding pipes, spaces, and newline.
                output.check_remaining(row_bytes)
                rows.append((cells, len(row)))
            for index, (cells, count) in enumerate(rows):
                output.append(f"| {cells}{' | ' * (width - count)} |", separator="\n\n" if index == 0 else "\n")
                if index == 0:
                    output.append("| " + " | ".join(["---"] * width) + " |", separator="\n")
        return DocumentConversionResult(markdown=output.text())
    finally:
        workbook.close()


def _convert_epub(request: DocumentConversionRequest) -> DocumentConversionResult:
    output = _MarkdownOutput(request.max_markdown_bytes)
    with ZipFile(BytesIO(request.source_bytes)) as archive:
        if len(archive.infolist()) > _MAX_EPUB_ENTRIES:
            raise DocumentConversionError("document_source_too_large")
        remaining = _MAX_EPUB_UNCOMPRESSED_BYTES

        def read_member(path: str) -> bytes:
            nonlocal remaining
            member = archive.getinfo(path)
            if member.file_size > remaining:
                raise DocumentConversionError("document_source_too_large")
            with archive.open(member) as source:
                data = source.read(remaining + 1)
            if len(data) > remaining:
                raise DocumentConversionError("document_source_too_large")
            remaining -= len(data)
            return data

        container = ElementTree.fromstring(read_member("META-INF/container.xml"))
        rootfile = container.find("./{*}rootfiles/{*}rootfile")
        if rootfile is None:
            raise DocumentConversionError("document_conversion_failed")
        package_path = rootfile.attrib["full-path"]
        package = ElementTree.fromstring(read_member(package_path))
        manifest = {item.attrib["id"]: item.attrib["href"] for item in package.findall("./{*}manifest/{*}item")}
        for itemref in package.findall("./{*}spine/{*}itemref"):
            href = urlsplit(manifest[itemref.attrib["idref"]])
            if href.scheme or href.netloc:
                continue
            member_path = posixpath.normpath(posixpath.join(posixpath.dirname(package_path), unquote(href.path)))
            if not member_path.casefold().endswith((".html", ".htm", ".xhtml")):
                continue
            converted = _html_to_markdown(read_member(member_path), "utf-8")
            if converted:
                output.append(converted)
    return DocumentConversionResult(markdown=output.text())


class _MarkdownOutput:
    def __init__(self, limit: int) -> None:
        self._remaining = limit
        self._parts: list[str] = []

    def check_remaining(self, size: int) -> None:
        if size > self._remaining:
            raise DocumentConversionError("document_markdown_too_large")

    def append(self, text: str, *, separator: str = "\n\n") -> None:
        prefix = separator if self._parts else ""
        size = len(prefix.encode("utf-8")) + len(text.encode("utf-8"))
        self.check_remaining(size)
        self._remaining -= size
        self._parts.extend((prefix, text))

    def text(self) -> str:
        return "".join(self._parts)


def _text_result(markdown: str, request: DocumentConversionRequest) -> DocumentConversionResult:
    output = _MarkdownOutput(request.max_markdown_bytes)
    output.append(markdown.strip())
    return DocumentConversionResult(markdown=output.text())


def _table_cell(value: str) -> str:
    return value.replace("|", "\\|").replace("\n", "<br>")


__all__ = [
    "DuckDuckGoSearchProvider",
    "HtmlScrapeProvider",
    "HttpWebPolicy",
    "HttpxWebClient",
    "LocalDocumentConverter",
    "production_run_bindings",
]
