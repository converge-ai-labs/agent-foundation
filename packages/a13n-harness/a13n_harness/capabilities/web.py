"""Policy-bound Web tools over explicit asynchronous provider ports."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field

from pydantic_ai import RunContext
from pydantic_ai.agent.spec import AgentSpec
from pydantic_ai.capabilities import AbstractCapability, WebFetch, WebSearch, WrapperCapability
from pydantic_ai.native_tools import AbstractNativeTool, WebFetchTool, WebSearchTool
from pydantic_ai.toolsets import AbstractToolset, DynamicToolset

from a13n_harness.configuration import HostNotAllowedError, RunConfiguration
from a13n_harness.context import AgentContext
from a13n_harness.errors import DefinitionError
from a13n_harness.providers.web.contracts import WebPurpose
from a13n_harness.tools.identity import ToolIdentity
from a13n_harness.tools.permissions import ToolPermissionsCapability
from a13n_harness.toolsets.web import (
    WEB_SCRAPE_BACKEND_ENV,
    WEB_SCRAPE_BACKEND_PRIORITY_ENV,
    WEB_SCRAPE_MODE_ENV,
    WEB_SEARCH_BACKEND_ENV,
    WEB_SEARCH_BACKEND_PRIORITY_ENV,
    WEB_SEARCH_CONTEXT_SIZE_ENV,
    WEB_SEARCH_MODE_ENV,
    NativeWebFetchOptions,
    NativeWebSearchOptions,
    WebClient,
    WebConfiguration,
    WebDomainPolicy,
    WebDownloadConfiguration,
    WebFetchConfiguration,
    WebPolicy,
    WebProviderError,
    WebRequest,
    WebResponse,
    WebScrapeBackendBinding,
    WebScrapeConfiguration,
    WebScrapeProvider,
    WebScrapeRequest,
    WebScrapeResult,
    WebSearchBackendBinding,
    WebSearchConfiguration,
    WebSearchProvider,
    WebSearchRequest,
    WebSearchResponse,
    WebSearchResult,
    WebToolset,
)

WEB_CAPABILITY_ID = "a13n.web"
_WEB_TOOLSET_ID = "a13n-web-tools"


@dataclass(frozen=True, slots=True, kw_only=True)
class WebBinding:
    """Host-owned Web transport, policy, and providers for one logical run."""

    client: WebClient = field()
    policy: WebPolicy = field()
    search_backends: tuple[WebSearchBackendBinding, ...] = ()
    scrape_backends: tuple[WebScrapeBackendBinding, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.client, WebClient):
            raise TypeError("client must implement WebClient")
        if not isinstance(self.policy, WebPolicy):
            raise TypeError("policy must implement WebPolicy")
        if not all(isinstance(item, WebSearchBackendBinding) for item in self.search_backends):
            raise TypeError("search_backends must contain WebSearchBackendBinding values")
        if not all(isinstance(item, WebScrapeBackendBinding) for item in self.scrape_backends):
            raise TypeError("scrape_backends must contain WebScrapeBackendBinding values")
        if len({item.backend_id for item in self.search_backends}) != len(self.search_backends):
            raise ValueError("search backend IDs must be unique")
        if len({item.backend_id for item in self.scrape_backends}) != len(self.scrape_backends):
            raise ValueError("scrape backend IDs must be unique")


@dataclass(frozen=True, slots=True)
class _RunWebPolicy(WebPolicy):
    base: WebPolicy
    configuration: RunConfiguration

    async def authorize(self, url: str, *, purpose: WebPurpose) -> None:
        try:
            self.configuration.authorize_url(url)
        except HostNotAllowedError as error:
            raise WebProviderError("web_destination_denied") from error
        await self.base.authorize(url, purpose=purpose)


@dataclass(init=False)
class WebCapability(AbstractCapability[AgentContext]):
    """Expose provider-neutral search, scrape, fetch, and download tools."""

    id = WEB_CAPABILITY_ID

    def __init__(self, configuration: WebConfiguration | None = None) -> None:
        resolved = WebConfiguration.from_environment() if configuration is None else configuration
        self.configuration = resolved.model_copy(deep=True)

    async def for_run(self, ctx: RunContext[AgentContext]) -> AbstractCapability[AgentContext]:
        restricted_hosts = ctx.deps.configuration.allowed_hosts is not None
        leaves: list[AbstractCapability[AgentContext]] = []
        if ctx.agent is not None:
            ctx.agent.root_capability.apply(leaves.append)
        permissions = next((item.permissions for item in leaves if isinstance(item, ToolPermissionsCapability)), None)
        binding = ctx.deps.web
        operations = (
            ("search", self.configuration.search, binding.search_backends if binding else ()),
            ("scrape", self.configuration.scrape, binding.scrape_backends if binding else ()),
        )
        host_routes = {}
        for name, operation, bound_backends in operations:
            if not operation.has_native:
                continue
            host_required = (
                permissions is not None and permissions.resolve(ToolIdentity(f"web.{name}", "allow")) != "allow"
            )
            # Keep strict native-only permission errors explicit at the model request guard.
            if restricted_hosts or (host_required and operation.backends != ("native",)):
                backends = (
                    tuple(item.backend_id for item in bound_backends)
                    if operation.backends is None
                    else operation.backends[1:]
                )
                host_routes[name] = operation.model_copy(update={"backends": backends, "native": None})
        if not host_routes:
            return self
        owner = WebCapability(self.configuration.model_copy(update=host_routes))
        return owner

    def get_native_tools(self) -> list[WebSearchTool | WebFetchTool]:
        search, scrape = self.configuration.search, self.configuration.scrape
        tools: list[WebSearchTool | WebFetchTool] = []
        if search.has_native:
            options = search.native or NativeWebSearchOptions()
            tools.append(WebSearchTool(optional=search.backends is None, **options.model_dump()))
        if scrape.has_native:
            options = scrape.native or NativeWebFetchOptions()
            tools.append(WebFetchTool(optional=scrape.backends is None, **options.model_dump()))
        return tools

    def get_toolset(self) -> AbstractToolset[AgentContext]:
        return DynamicToolset(self._toolset_for_run, per_run_step=False, id=_WEB_TOOLSET_ID)

    async def _toolset_for_run(self, ctx: RunContext[AgentContext]) -> AbstractToolset[AgentContext]:
        attachment = self._bind(ctx)
        return WebToolset(
            client=attachment.client,
            policy=_RunWebPolicy(attachment.policy, ctx.deps.configuration),
            configuration=self.configuration,
            search_backends=attachment.search_backends,
            scrape_backends=attachment.scrape_backends,
            files=ctx.deps.environment.files,
            file_scopes=ctx.deps.environment,
        ).get_toolset(native_tools=self.get_native_tools())

    def _bind(self, ctx: RunContext[AgentContext]) -> WebBinding:
        if WEB_CAPABILITY_ID not in ctx.deps._capability_provenance.definition_ids:
            raise DefinitionError(
                "WebCapability must originate from the Agent definition.", code="capability_scope_invalid"
            )
        owner = ctx.capabilities.get(WEB_CAPABILITY_ID)
        if type(owner) is not WebCapability or owner is not self:
            raise DefinitionError(
                "The finalized Web owner has an incompatible identity.", code="capability_scope_invalid"
            )
        binding = ctx.deps.web
        if binding is None:
            raise DefinitionError("WebCapability requires RunBindings.web.", code="web_binding_missing")
        return binding


def validate_web_tool_conflicts(
    capabilities: Iterable[AbstractCapability[AgentContext]], *, spec: AgentSpec | None = None
) -> None:
    """Keep the managed Web operations and standalone native Web tools disjoint."""
    leaves: list[AbstractCapability[AgentContext]] = []
    for capability in capabilities:
        capability.apply(leaves.append)
    for index, capability in enumerate(leaves):
        while isinstance(capability, WrapperCapability):
            capability = capability.wrapped
        leaves[index] = capability
    if not any(
        isinstance(capability, WebCapability)
        and (capability.configuration.search.backends != () or capability.configuration.scrape.backends != ())
        for capability in leaves
    ):
        return
    if any(
        (isinstance(capability, (WebSearch, WebFetch)) and bool(capability.get_native_tools()))
        or any(isinstance(tool, (WebSearchTool, WebFetchTool)) for tool in capability.get_native_tools())
        for capability in leaves
        if not isinstance(capability, WebCapability)
    ) or (spec is not None and any(_declares_native_web(item.name, item.kwargs) for item in spec.capabilities)):
        raise DefinitionError(
            "Configure native Web search and fetch through WebCapability's search and scrape backends.",
            code="web_tool_conflict",
        )


def _declares_native_web(name: str, config: dict | None) -> bool:
    # Agent.from_spec can reject conflicting native options before returning the built tree.
    config = config or {}
    if name in {"WebSearch", "WebFetch"}:
        return config.get("native") is not False
    if name == "NativeTool":
        options = config.get("tool", config)
        return isinstance(options, dict) and options.get("kind") in {"web_search", "web_fetch"}
    return False


def validate_native_tool_ids(capabilities: Iterable[AbstractCapability[AgentContext]]) -> None:
    """Validate static native tools before agent construction."""
    seen: set[str] = set()
    for capability in capabilities:
        for tool in capability.get_native_tools():
            if isinstance(tool, AbstractNativeTool):
                if tool.unique_id in seen:
                    raise DefinitionError(
                        f"Native tool ID {tool.unique_id!r} is configured more than once.",
                        code="native_tool_id_duplicate",
                    )
                seen.add(tool.unique_id)


__all__ = [
    "WEB_SCRAPE_BACKEND_ENV",
    "WEB_SCRAPE_BACKEND_PRIORITY_ENV",
    "WEB_SCRAPE_MODE_ENV",
    "WEB_SEARCH_BACKEND_ENV",
    "WEB_SEARCH_BACKEND_PRIORITY_ENV",
    "WEB_SEARCH_CONTEXT_SIZE_ENV",
    "WEB_SEARCH_MODE_ENV",
    "NativeWebFetchOptions",
    "NativeWebSearchOptions",
    "WebBinding",
    "WebCapability",
    "WebClient",
    "WebConfiguration",
    "WebDomainPolicy",
    "WebDownloadConfiguration",
    "WebFetchConfiguration",
    "WebPolicy",
    "WebProviderError",
    "WebRequest",
    "WebResponse",
    "WebScrapeBackendBinding",
    "WebScrapeConfiguration",
    "WebScrapeProvider",
    "WebScrapeRequest",
    "WebScrapeResult",
    "WebSearchBackendBinding",
    "WebSearchConfiguration",
    "WebSearchProvider",
    "WebSearchRequest",
    "WebSearchResponse",
    "WebSearchResult",
]
