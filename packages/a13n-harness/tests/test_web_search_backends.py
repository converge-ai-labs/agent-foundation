from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from types import SimpleNamespace
from typing import Any, cast

import pytest
from a13n_harness import (
    AgentSpec,
    DefinitionError,
    HarnessBuilder,
    RunBindings,
    RunConfiguration,
    RunError,
)
from a13n_harness.capabilities import (
    WebBinding,
    WebCapability,
    WebConfiguration,
    WebProviderError,
    WebRequest,
    WebResponse,
    WebScrapeBackendBinding,
    WebScrapeConfiguration,
    WebScrapeRequest,
    WebScrapeResult,
    WebSearchBackendBinding,
    WebSearchConfiguration,
    WebSearchRequest,
    WebSearchResponse,
    WebSearchResult,
)
from a13n_harness.context import AgentContext
from a13n_harness.tools.permissions import ToolPermissionsCapability
from a13n_harness.toolsets import WebToolset
from a13n_harness.toolsets.web_contracts import _select_backend_bindings
from pydantic import ValidationError
from pydantic_ai import RunContext
from pydantic_ai.messages import ModelMessage
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.native_tools import WebFetchTool, WebSearchTool

pytestmark = pytest.mark.anyio


class _WebPolicy:
    async def authorize(self, url: str, *, purpose: Any) -> None:
        del url, purpose


class _WebClient:
    async def request(self, request: WebRequest, *, policy: Any) -> WebResponse:
        del policy
        raise AssertionError(f"unexpected Web request: {request.url}")


class _WebSearchProvider:
    async def search(self, request: WebSearchRequest) -> WebSearchResponse:
        raise AssertionError(f"unexpected Web search: {request.query}")


class _WebScrapeProvider:
    async def scrape(self, request: WebScrapeRequest, *, policy: Any) -> WebScrapeResult:
        del policy
        raise AssertionError(f"unexpected Web scrape: {request.url}")


class _RecordingWebProvider:
    def __init__(self, backend_id: str, calls: list[str], outcome: object) -> None:
        self.backend_id = backend_id
        self.calls = calls
        self.outcome = outcome

    async def search(self, request: WebSearchRequest) -> WebSearchResponse:
        del request
        self.calls.append(self.backend_id)
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return cast(WebSearchResponse, self.outcome)


class _RecordingScrapeProvider:
    def __init__(self, backend_id: str, calls: list[str], outcome: object) -> None:
        self.backend_id = backend_id
        self.calls = calls
        self.outcome = outcome

    async def scrape(self, request: WebScrapeRequest, *, policy: Any) -> WebScrapeResult:
        del request, policy
        self.calls.append(self.backend_id)
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return cast(WebScrapeResult, self.outcome)


class _ToolContext:
    toolset_instructions = True

    async def record_provider_usage(self, *args: Any, **kwargs: Any) -> None:
        del args, kwargs

    async def _spill_tool_result(self, data: bytes, *, suffix: str) -> str:
        del data, suffix
        raise AssertionError("unexpected tool-result spill")


def _run_context() -> RunContext[AgentContext]:
    return cast(
        RunContext[AgentContext],
        SimpleNamespace(deps=cast(AgentContext, _ToolContext()), tool_call_id="call-1"),
    )


def _configuration(backend: str, *, search_context_size: str = "medium") -> WebConfiguration:
    return WebConfiguration.model_validate(
        {
            "search": {
                "mode": backend,
                "search_context_size": search_context_size,
            }
        }
    )


def _bindings(*, host_search: bool) -> RunBindings:
    return RunBindings.embedded(
        web=WebBinding(
            client=_WebClient(),
            policy=_WebPolicy(),
            search_backends=(WebSearchBackendBinding("default", _WebSearchProvider()),) if host_search else (),
            scrape_backends=(WebScrapeBackendBinding("default", _WebScrapeProvider()),),
        )
    )


def _model(
    *,
    supports_native: bool,
    observed: list[AgentInfo],
    dispatched: list[bool] | None = None,
) -> FunctionModel:
    async def stream(
        messages: Sequence[ModelMessage],
        info: AgentInfo,
    ) -> AsyncIterator[str]:
        del messages
        if dispatched is not None:
            dispatched.append(True)
        observed.append(info)
        yield "done"

    profile = {"supported_native_tools": frozenset({WebSearchTool}) if supports_native else frozenset()}
    return FunctionModel(stream_function=stream, profile=profile)


def test_web_search_configuration_defaults_to_auto_and_is_strict() -> None:
    configuration = WebConfiguration()

    assert configuration.search.backends is None and configuration.search.native is None
    with pytest.raises(ValidationError):
        WebSearchConfiguration.model_validate({"mode": "provider"})
    with pytest.raises(ValidationError):
        WebSearchConfiguration.model_validate({"backend": "auto", "domains": ["example.com"]})
    with pytest.raises(ValidationError, match="mutually exclusive"):
        WebSearchConfiguration(backend="brave", backend_priority=("tavily",))
    with pytest.raises(ValidationError, match="unique"):
        WebScrapeConfiguration(backend_priority=("local", "local"))


def test_backend_selection_uses_binding_order_priority_and_exact_selection() -> None:
    search_calls: list[str] = []
    scrape_calls: list[str] = []
    search_backends = tuple(
        WebSearchBackendBinding(
            backend_id,
            _RecordingWebProvider(backend_id, search_calls, WebSearchResponse(results=())),
        )
        for backend_id in ("google", "brave", "tavily")
    )
    scrape_backends = tuple(
        WebScrapeBackendBinding(
            backend_id,
            _RecordingScrapeProvider(
                backend_id,
                scrape_calls,
                WebScrapeResult(
                    content="ok",
                    source_url="https://example.com",
                    canonical_url="https://example.com",
                ),
            ),
        )
        for backend_id in ("local", "firecrawl", "reader")
    )

    assert [item.backend_id for item in _select_backend_bindings(search_backends, None, operation="search")] == [
        "google",
        "brave",
        "tavily",
    ]
    assert [
        item.backend_id
        for item in _select_backend_bindings(search_backends, ("native", "tavily", "brave"), operation="search")
    ] == ["tavily", "brave"]
    assert [
        item.backend_id for item in _select_backend_bindings(scrape_backends, ("firecrawl",), operation="scrape")
    ] == ["firecrawl"]

    with pytest.raises(DefinitionError) as exc_info:
        _select_backend_bindings(search_backends, ("missing",), operation="search")
    assert exc_info.value.code == "web_search_backend_missing"


def test_web_capability_contributes_native_search_from_copied_configuration() -> None:
    configuration = _configuration("native", search_context_size="high")
    capability = WebCapability(configuration)
    copied = capability.configuration

    assert copied is not configuration
    assert copied.search is not configuration.search
    assert [tool for tool in capability.get_native_tools() if isinstance(tool, WebSearchTool)] == [
        WebSearchTool(search_context_size="high", external_web_access=True)
    ]
    for mode in ("host", "off"):
        assert [tool.kind for tool in WebCapability(_configuration(mode)).get_native_tools()] == ["web_fetch"]


@pytest.mark.parametrize(
    ("backend", "supports_native", "host_search", "expected_host", "expected_native"),
    [
        ("off", True, True, False, False),
        ("auto", True, True, False, True),
        ("auto", False, True, True, False),
    ],
)
async def test_web_search_backend_selects_one_effective_surface(
    backend: str,
    supports_native: bool,
    host_search: bool,
    expected_host: bool,
    expected_native: bool,
) -> None:
    observed: list[AgentInfo] = []
    executable = HarnessBuilder().build(
        AgentSpec(name=f"web-search-{backend}"),
        output_type=str,
        model=_model(supports_native=supports_native, observed=observed),
        capabilities=(WebCapability(_configuration(backend)),),
    )

    result = await executable.run("Search when useful", bindings=_bindings(host_search=host_search))

    assert result.output_or_raise() == "done"
    assert len(observed) == 1
    function_names = {tool.name for tool in observed[0].function_tools}
    native_kinds = {tool.kind for tool in observed[0].model_request_parameters.native_tools}
    assert ("search" in function_names) is expected_host
    assert ("web_search" in native_kinds) is expected_native
    assert (observed[0].instructions or "").count("<search>") == int(expected_host or expected_native)
    assert {"fetch", "scrape", "download"} <= function_names


async def test_unsupported_required_native_search_fails_before_model_dispatch() -> None:
    observed: list[AgentInfo] = []
    dispatched: list[bool] = []
    executable = HarnessBuilder().build(
        AgentSpec(name="web-search-unsupported"),
        output_type=str,
        model=_model(supports_native=False, observed=observed, dispatched=dispatched),
        capabilities=(WebCapability(_configuration("native")),),
    )

    result = await executable.run("Search", bindings=_bindings(host_search=True))

    assert result.status == "failed"
    assert result.failure is not None
    assert result.failure.code == "agent_run_failed"
    assert dispatched == []
    assert observed == []


async def test_search_and_scrape_fall_back_in_selected_backend_order() -> None:
    search_calls: list[str] = []
    scrape_calls: list[str] = []
    search_result = WebSearchResponse(
        results=(
            WebSearchResult(
                title="Result",
                url="https://example.com/result",
                snippet="Found it",
            ),
        )
    )
    scrape_result = WebScrapeResult(
        content="# Result",
        source_url="https://example.com/final",
        canonical_url="https://example.com/final",
    )
    policy = _WebPolicy()
    toolset = WebToolset(
        client=_WebClient(),
        policy=policy,
        files=cast(Any, SimpleNamespace()),
        configuration=WebConfiguration(search=WebSearchConfiguration(backends=("first", "second"))),
        search_backends=(
            WebSearchBackendBinding(
                "first",
                _RecordingWebProvider("first", search_calls, WebProviderError("first_failed")),
            ),
            WebSearchBackendBinding(
                "second",
                _RecordingWebProvider("second", search_calls, search_result),
            ),
        ),
        scrape_backends=(
            WebScrapeBackendBinding(
                "first",
                _RecordingScrapeProvider("first", scrape_calls, ValueError("invalid response")),
            ),
            WebScrapeBackendBinding(
                "second",
                _RecordingScrapeProvider("second", scrape_calls, scrape_result),
            ),
        ),
    )

    search = await toolset.search(_run_context(), "query")
    scrape = await toolset.scrape(_run_context(), "https://example.com/start")

    assert search["ok"] is True
    assert search_calls == ["first", "second"]
    assert scrape["ok"] is True
    assert scrape_calls == ["first", "second"]


@pytest.mark.parametrize(
    ("failure", "expected_code"),
    [
        (WebProviderError("web_policy_denied"), "web_policy_denied"),
        (TimeoutError(), "web_timeout"),
        (RuntimeError("policy failed"), "web_scrape_failed"),
        (RunError("policy failed", code="web_policy_run_error"), None),
    ],
)
async def test_scrape_policy_failure_does_not_fall_back(
    failure: Exception,
    expected_code: str | None,
) -> None:
    calls: list[str] = []

    class _RedirectDenyingPolicy:
        async def authorize(self, url: str, *, purpose: Any) -> None:
            del purpose
            if url == "https://denied.example.com":
                raise failure

    class _PolicyCheckingProvider:
        async def scrape(self, request: WebScrapeRequest, *, policy: Any) -> WebScrapeResult:
            del request
            calls.append("first")
            await policy.authorize("https://denied.example.com", purpose="scrape")
            raise AssertionError("policy failure should have stopped the provider")

    fallback = WebScrapeResult(
        content="unexpected",
        source_url="https://example.com/fallback",
        canonical_url="https://example.com/fallback",
    )
    toolset = WebToolset(
        client=_WebClient(),
        policy=_RedirectDenyingPolicy(),
        files=cast(Any, SimpleNamespace()),
        scrape_backends=(
            WebScrapeBackendBinding("first", _PolicyCheckingProvider()),
            WebScrapeBackendBinding(
                "second",
                _RecordingScrapeProvider("second", calls, fallback),
            ),
        ),
    )

    if expected_code is None:
        with pytest.raises(RunError) as exc_info:
            await toolset.scrape(_run_context(), "https://example.com/start")
        assert exc_info.value.code == "web_policy_run_error"
    else:
        result = await toolset.scrape(_run_context(), "https://example.com/start")
        assert result["ok"] is False
        assert result["error"]["code"] == expected_code
    assert calls == ["first"]


@pytest.mark.parametrize("mode", ["native", "auto"])
def test_web_provider_settings_reach_only_native_search(mode) -> None:
    configuration = WebConfiguration.model_validate(
        {"search": {"mode": mode, "provider_settings": {"openrouter": {"engine": "exa", "max_results": 5}}}}
    )
    capability = WebCapability(configuration)
    tool = capability.get_native_tools()[0]
    assert tool.provider_settings == {"openrouter": {"engine": "exa", "max_results": 5}}
    assert configuration.search.native is not None and configuration.search.native.provider_settings is not None
    configuration.search.native.provider_settings["openrouter"]["max_results"] = 10
    assert tool.provider_settings["openrouter"]["max_results"] == 5
    restricted = configuration.search.model_copy(
        update={"backends": ("native", "default"), "allow_domains": ("example.com",)}
    )
    assert not any(
        isinstance(item, WebSearchTool)
        for item in WebCapability(configuration.model_copy(update={"search": restricted})).get_native_tools()
    )


@pytest.mark.parametrize("configuration", [WebSearchConfiguration, WebScrapeConfiguration])
@pytest.mark.parametrize(
    "selection",
    [
        {"backends": ["default", "native"]},
        {"backends": ["default", "default"]},
        {"backends": ["default"], "native": {"max_uses": 3}},
        {"backends": ["native"], "deny_domains": ["example.com"]},
        {"backends": ["default"], "mode": "host"},
    ],
)
def test_invalid_ordered_routes_are_rejected(configuration, selection):
    with pytest.raises(ValidationError):
        configuration.model_validate(selection)


@pytest.mark.parametrize("policy", ["model", "domains", "permissions"])
async def test_search_and_scrape_choose_corresponding_native_or_host_routes(policy):
    observed = []

    async def stream(messages, info):
        observed.append(info)
        yield "done"

    domains = {"allow_domains": ["example.com"]} if policy == "domains" else {}
    configuration = WebConfiguration.model_validate(
        {
            "search": {"backends": ["native", "default"], **domains},
            "scrape": {"backends": ["native", "default"], "native": {"max_uses": 3}, **domains},
        }
    )
    capabilities = (WebCapability(configuration),)
    if policy == "permissions":
        capabilities += (ToolPermissionsCapability.from_spec(rules={"web.search": "ask", "web.scrape": "ask"}),)
    executable = HarnessBuilder().build(
        AgentSpec(name="web-route"),
        output_type=str,
        model=FunctionModel(
            stream_function=stream,
            profile={
                "supported_native_tools": frozenset()
                if policy == "unsupported"
                else frozenset({WebSearchTool, WebFetchTool}),
            },
        ),
        capabilities=capabilities,
    )
    bindings = RunBindings.embedded(
        configuration=RunConfiguration(allowed_hosts=("example.com",)) if policy == "hosts" else None,
        web=WebBinding(
            client=_WebClient(),
            policy=_WebPolicy(),
            search_backends=(WebSearchBackendBinding("default", _WebSearchProvider()),),
            scrape_backends=(
                WebScrapeBackendBinding("default", _WebScrapeProvider(), supports_domain_restrictions=True),
            ),
        ),
    )
    result = await executable.run("Web", bindings=bindings)
    assert result.status == "completed"
    request = observed[0].model_request_parameters
    native = {tool.kind for tool in request.native_tools}
    host = {tool.name for tool in request.function_tools}
    if policy == "model":
        assert native == {"web_search", "web_fetch"}
        assert next(tool for tool in request.native_tools if isinstance(tool, WebFetchTool)).max_uses == 3
        assert host.isdisjoint({"search", "scrape"})
    else:
        assert native.isdisjoint({"web_search", "web_fetch"})
        assert {"search", "scrape"} <= host
