from __future__ import annotations

import socket
from io import BytesIO
from threading import get_ident
from types import SimpleNamespace
from typing import Any, cast
from zipfile import ZIP_DEFLATED, ZipFile

import httpx2
import pytest
from a13n_harness import RunBindings, RunConfiguration
from a13n_harness.capabilities import (
    DocumentConversionError,
    DocumentConversionRequest,
    WebBinding,
    WebProviderError,
    WebRequest,
    WebScrapeRequest,
    WebSearchRequest,
)
from a13n_harness.toolsets.web import WebConfiguration, WebToolset
from a13n_harness_ui import capability_runtime
from a13n_harness_ui.capability_runtime import (
    DuckDuckGoSearchProvider,
    HtmlScrapeProvider,
    HttpWebPolicy,
    HttpxWebClient,
    LocalDocumentConverter,
    production_run_bindings,
)
from openpyxl import Workbook

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize("enabled", [False, True])
@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/private",
        "https://[::1]/",
        "http://10.0.0.8/",
        "http://169.254.169.254/",
        "http://localhost./",
        "http://app.localhost/",
    ],
)
async def test_web_host_authorization_is_run_scoped(url: str, enabled: bool) -> None:
    policy = HttpWebPolicy(RunConfiguration(allowed_hosts={"proxy-only.test", "93.184.216.34"} if enabled else None))
    if enabled:
        with pytest.raises(WebProviderError) as denied:
            await policy.authorize(url, purpose="fetch")
        assert denied.value.code == "web_destination_denied"
    else:
        await policy.authorize(url, purpose="fetch")


@pytest.mark.parametrize("enabled", [False, True])
async def test_web_policy_never_resolves_hostnames(monkeypatch: pytest.MonkeyPatch, enabled: bool) -> None:
    def unexpected_dns(*args, **kwargs):
        pytest.fail("URL authorization must not depend on local DNS")

    monkeypatch.setattr(socket, "getaddrinfo", unexpected_dns)
    await HttpWebPolicy(
        RunConfiguration(allowed_hosts={"proxy-only.test", "93.184.216.34"} if enabled else None)
    ).authorize("https://proxy-only.test/page", purpose="fetch")
    await HttpWebPolicy(
        RunConfiguration(allowed_hosts={"proxy-only.test", "93.184.216.34"} if enabled else None)
    ).authorize("https://93.184.216.34/page", purpose="fetch")


@pytest.mark.parametrize("enabled", [False, True])
@pytest.mark.parametrize(
    "url",
    ["file:///etc/passwd", "https:///page", "https://example.com:65536", "https://[bad]/", "http://example.com:0/"],
)
async def test_web_url_validation_remains_enabled(url: str, enabled: bool) -> None:
    with pytest.raises(WebProviderError) as invalid:
        await HttpWebPolicy(
            RunConfiguration(allowed_hosts={"proxy-only.test", "93.184.216.34"} if enabled else None)
        ).authorize(url, purpose="fetch")
    assert invalid.value.code == "web_url_invalid"


async def test_local_document_converter_converts_a_real_workbook(monkeypatch: pytest.MonkeyPatch) -> None:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Metrics"
    sheet.append(["name", "value"])
    sheet.append(["latency", 42])
    source = BytesIO()
    workbook.save(source)
    workbook.close()

    request = _document_request("metrics.xlsx", source.getvalue())
    converter = LocalDocumentConverter()
    result = await converter.convert(request)
    assert result.markdown == "## Metrics\n\n| name | value |\n| --- | --- |\n| latency | 42 |"

    output_bytes = len(result.markdown.encode())
    assert await converter.convert(request.model_copy(update={"max_markdown_bytes": output_bytes})) == result
    with pytest.raises(DocumentConversionError) as over_budget:
        await converter.convert(request.model_copy(update={"max_markdown_bytes": output_bytes - 1}))
    assert over_budget.value.code == "document_markdown_too_large"

    monkeypatch.setattr(capability_runtime, "_MAX_WORKBOOK_CELLS", 3)
    with pytest.raises(DocumentConversionError) as over_cells:
        await converter.convert(request)
    assert over_cells.value.code == "document_source_too_large"


def test_production_capabilities_bind_only_required_fresh_collaborators() -> None:
    baseline = RunBindings.embedded()
    none = production_run_bindings(baseline, frozenset())
    web = production_run_bindings(baseline, frozenset({"a13n.web"}))
    documents = production_run_bindings(baseline, frozenset({"a13n.documents"}))

    assert none is baseline
    assert isinstance(web.web, WebBinding) and web.document_converter is None
    assert isinstance(documents.document_converter, LocalDocumentConverter) and documents.web is None
    assert web.web is not production_run_bindings(baseline, frozenset({"a13n.web"})).web
    assert web.instance is baseline.instance and documents.instance is baseline.instance
    assert isinstance(web.web.policy, HttpWebPolicy) and web.web.policy.configuration == baseline.configuration
    restricted = RunBindings.embedded(configuration=RunConfiguration(allowed_hosts={"allowed.test"}))
    guarded = production_run_bindings(restricted, frozenset({"a13n.web"}))
    assert guarded.web is not None
    assert (
        isinstance(guarded.web.policy, HttpWebPolicy) and guarded.web.policy.configuration == restricted.configuration
    )


async def test_existing_web_yaml_runs_host_scrape_with_search_off(monkeypatch: pytest.MonkeyPatch) -> None:
    import yaml
    from a13n_harness import AgentSpec, HarnessBuilder
    from a13n_harness.capabilities import WebCapability, WebResponse
    from a13n_harness_ui.configuration.models import AgentResource
    from a13n_harness_ui.extensions import HarnessUiExtensionCatalog
    from pydantic_ai.messages import ToolReturnPart
    from pydantic_ai.models.function import DeltaToolCall, FunctionModel

    selections = yaml.safe_load("""
- capability: web
  configuration:
    search:
      mode: 'off'
    scrape:
      mode: host
""")
    resource = AgentResource.model_validate(
        {
            "schema_version": "1",
            "kind": "agent",
            "id": "agent-legacy-web",
            "name": "Legacy Web",
            "capabilities": selections,
        }
    )
    selected = HarnessUiExtensionCatalog().capabilities(
        tuple((item.capability, item.configuration) for item in resource.capabilities)
    )
    capability = selected[0].capability
    assert isinstance(capability, WebCapability)
    assert capability.configuration.search.backends == ()
    assert capability.configuration.scrape.backends == ("default",)
    assert resource.model_dump(mode="json")["capabilities"] == [
        {"capability": "web", "configuration": {"search": {"backends": []}, "scrape": {"backends": ["default"]}}}
    ]
    requests = []
    closed = []

    async def body():
        yield b"<html><body><h1>Legacy configuration works</h1></body></html>"

    async def close():
        closed.append(True)

    async def request(self, request, *, policy):
        requests.append(request)
        return WebResponse(
            status_code=200,
            final_url=request.url,
            canonical_url=request.url,
            headers={"content-type": "text/html"},
            body=body(),
            _close=close,
        )

    monkeypatch.setattr(HttpxWebClient, "request", request)

    async def model(messages, info):
        assert {tool.name for tool in info.function_tools} == {"scrape", "fetch", "download"}
        assert not info.model_request_parameters.native_tools
        returns = [part for message in messages for part in message.parts if isinstance(part, ToolReturnPart)]
        if not returns:
            yield {
                0: DeltaToolCall(
                    name="scrape", json_args='{"url":"https://example.com/article"}', tool_call_id="scrape-1"
                )
            }
        else:
            assert "Legacy configuration works" in str(returns[-1].content)
            yield "done"

    executable = HarnessBuilder().build(
        AgentSpec(), output_type=str, model=FunctionModel(stream_function=model), capabilities=(capability,)
    )
    result = await executable.run(
        "Read the page",
        bindings=production_run_bindings(RunBindings.embedded(), frozenset({"a13n.web"})),
    )
    assert result.output_or_raise() == "done"
    assert len(requests) == 1 and requests[0].purpose == "scrape"
    assert closed == [True]


def _document_request(name: str, source: bytes, *, max_markdown_bytes: int = 1024 * 1024) -> DocumentConversionRequest:
    return DocumentConversionRequest(
        kind="pdf" if name.endswith(".pdf") else "office",
        source_name=name,
        source_bytes=source,
        max_markdown_bytes=max_markdown_bytes,
        max_asset_bytes=1024 * 1024,
        max_total_asset_bytes=1024 * 1024,
        max_assets=10,
        deadline_seconds=30,
    )


async def test_pdf_budget_stops_before_reading_remaining_pages(monkeypatch: pytest.MonkeyPatch) -> None:
    visited: list[int] = []

    def read_page(number: int) -> str:
        visited.append(number)
        return "界" * 8

    pages = [SimpleNamespace(extract_text=lambda number=i: read_page(number)) for i in range(4)]
    monkeypatch.setattr("pypdf.PdfReader", lambda _: SimpleNamespace(pages=pages))
    request = _document_request("sample.pdf", b"", max_markdown_bytes=50)
    with pytest.raises(DocumentConversionError) as over_budget:
        await LocalDocumentConverter().convert(request)
    assert over_budget.value.code == "document_markdown_too_large"
    assert visited == [0, 1]


def _epub() -> DocumentConversionRequest:
    with BytesIO() as source:
        with ZipFile(source, "w", compression=ZIP_DEFLATED) as archive:
            archive.writestr(
                "META-INF/container.xml",
                '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                '<rootfiles><rootfile full-path="OPS/book.opf"/></rootfiles></container>',
            )
            archive.writestr(
                "OPS/book.opf",
                '<package xmlns="http://www.idpf.org/2007/opf">'
                '<manifest><item id="a" href="chapters/a.xhtml"/><item id="b" href="chapters/b%20one.xhtml"/></manifest>'
                '<spine><itemref idref="b"/><itemref idref="a"/></spine></package>',
            )
            archive.writestr("OPS/chapters/a.xhtml", "<h1>Second</h1>")
            archive.writestr("OPS/chapters/b one.xhtml", "<h1>第一</h1>")
            archive.writestr("OPS/nav.xhtml", "<p>Navigation, not spine content</p>")
        return _document_request("book.epub", source.getvalue())


async def test_epub_reads_the_spine_in_order_and_bounds_utf8_output() -> None:
    request = _epub()
    expected = "# 第一\n\n# Second"
    budget = len(expected.encode())
    converter = LocalDocumentConverter()
    assert (await converter.convert(request.model_copy(update={"max_markdown_bytes": budget}))).markdown == expected
    with pytest.raises(DocumentConversionError) as over_budget:
        await converter.convert(request.model_copy(update={"max_markdown_bytes": budget - 1}))
    assert over_budget.value.code == "document_markdown_too_large"


@pytest.mark.parametrize(("setting", "limit"), [("_MAX_EPUB_ENTRIES", 4), ("_MAX_EPUB_UNCOMPRESSED_BYTES", 350)])
async def test_epub_bounds_archive_entries_and_expanded_bytes(
    monkeypatch: pytest.MonkeyPatch, setting: str, limit: int
) -> None:
    monkeypatch.setattr(capability_runtime, setting, limit)
    with pytest.raises(DocumentConversionError) as over_budget:
        await LocalDocumentConverter().convert(_epub())
    assert over_budget.value.code == "document_source_too_large"


def _use_mock_http(monkeypatch: pytest.MonkeyPatch, transport: httpx2.MockTransport) -> None:
    monkeypatch.setattr(
        capability_runtime,
        "EnvironmentProxyClient",
        lambda _transport, **kwargs: httpx2.AsyncClient(transport=transport, **kwargs),
    )


@pytest.mark.parametrize("body", [b"12345678", b"123456789", b"123456789XYZ"])
async def test_ui_web_client_preserves_fetch_probe_without_loosening_download(
    monkeypatch: pytest.MonkeyPatch, body: bytes
) -> None:
    _use_mock_http(
        monkeypatch,
        httpx2.MockTransport(
            lambda request: httpx2.Response(200, headers={"content-type": "text/plain"}, content=body)
        ),
    )
    client = HttpxWebClient()
    policy = HttpWebPolicy()
    toolset = WebToolset(client=client, policy=policy, configuration=WebConfiguration(max_text_bytes=8))
    url = "https://example.test/notes.txt"

    result = await toolset.fetch(cast(Any, SimpleNamespace(deps=SimpleNamespace())), url)
    assert result["ok"] is True and result.get("content") == "12345678"
    assert result.get("truncated") is (len(body) > 8)

    response = await client.request(
        WebRequest(
            url=url,
            purpose="download",
            deadline_seconds=10,
            max_redirects=0,
            max_response_bytes=8,
            max_header_count=128,
            max_header_bytes=8192,
            max_stream_chunk_bytes=65536,
        ),
        policy=policy,
    )
    try:
        if len(body) == 8:
            assert b"".join([chunk async for chunk in response.body]) == body
        else:
            with pytest.raises(WebProviderError) as over_budget:
                _ = [chunk async for chunk in response.body]
            assert over_budget.value.code == "web_body_too_large"
    finally:
        await response.close()


async def test_local_scrape_decodes_declared_charset_and_preserves_request_origin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def origin(request: httpx2.Request) -> httpx2.Response:
        if request.url.path == "/start":
            return httpx2.Response(302, headers={"location": "/article"})
        return httpx2.Response(
            200, headers={"content-type": "Text/Html; charset=ISO-8859-1"}, content=b"<p>Caf\xe9</p>"
        )

    _use_mock_http(monkeypatch, httpx2.MockTransport(origin))
    convert = capability_runtime._html_to_markdown
    loop_thread = get_ident()

    def worker(source: bytes, charset: str) -> str:
        assert get_ident() != loop_thread
        return convert(source, charset)

    monkeypatch.setattr(capability_runtime, "_html_to_markdown", worker)
    url = "https://example.test/start?session=opaque"
    request = WebScrapeRequest(url=url, max_content_bytes=1024, deadline_seconds=10, max_redirects=1)
    result = await HtmlScrapeProvider(HttpxWebClient()).scrape(request, policy=HttpWebPolicy())
    assert (result.content, result.source_url, result.canonical_url) == ("Café", url, "https://example.test/article")


async def test_duckduckgo_preserves_text_after_nested_snippet_elements(monkeypatch: pytest.MonkeyPatch) -> None:
    html = (
        '<a class="result__a" href="https://example.test/first">First</a>'
        '<div class="result__snippet">A <span>highlight</span><div> and a nested div</div> followed by text.</div>'
        '<a class="result__a" href="https://example.test/second">Second</a>'
        '<div class="result__snippet">Not requested.</div>'
    )
    _use_mock_http(monkeypatch, httpx2.MockTransport(lambda _: httpx2.Response(200, text=html)))
    result = await DuckDuckGoSearchProvider(HttpxWebClient(), HttpWebPolicy()).search(
        WebSearchRequest(query="a", limit=1)
    )
    assert [item.snippet for item in result.results] == ["A highlight and a nested div followed by text."]
