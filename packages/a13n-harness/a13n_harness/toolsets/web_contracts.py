"""Public contracts and backend selection for the Web Toolset."""

from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Annotated, Literal, NotRequired, TypedDict

from pydantic import BaseModel, ConfigDict, Field, model_validator
from pydantic_ai.native_tools import WebFetchProviderSettings, WebSearchProviderSettings, WebSearchUserLocation

from a13n_harness.errors import DefinitionError
from a13n_harness.providers.web.contracts import (
    MAX_RESPONSE_HEADER_BYTES,
    MAX_RESPONSE_HEADERS,
    WebClient,
    WebDomainPolicy,
    WebMethod,
    WebPolicy,
    WebProviderError,
    WebPurpose,
    WebRequest,
    WebResponse,
    WebScrapeProvider,
    WebScrapeRequest,
    WebScrapeResult,
    WebSearchProvider,
    WebSearchRequest,
    WebSearchResponse,
    WebSearchResult,
)
from a13n_harness.providers.web.domains import DomainRestrictions

from ._results import ToolFailure
from .output import ToolOutputDisclosure

WEB_SEARCH_MODE_ENV = "A13N_HARNESS_WEB_SEARCH_MODE"
WEB_SEARCH_BACKEND_ENV = "A13N_HARNESS_WEB_SEARCH_BACKEND"
WEB_SEARCH_BACKEND_PRIORITY_ENV = "A13N_HARNESS_WEB_SEARCH_BACKEND_PRIORITY"
WEB_SEARCH_CONTEXT_SIZE_ENV = "A13N_HARNESS_WEB_SEARCH_CONTEXT_SIZE"
WEB_SCRAPE_MODE_ENV = "A13N_HARNESS_WEB_SCRAPE_MODE"
WEB_SCRAPE_BACKEND_ENV = "A13N_HARNESS_WEB_SCRAPE_BACKEND"
WEB_SCRAPE_BACKEND_PRIORITY_ENV = "A13N_HARNESS_WEB_SCRAPE_BACKEND_PRIORITY"


type WebSearchContextSize = Literal["low", "medium", "high"]


class _WebPolicyFailure(Exception):
    """A policy failure that must escape backend fallback unchanged."""

    def __init__(self, error: Exception) -> None:
        self.error = error
        super().__init__(str(error))


@dataclass(frozen=True, slots=True)
class _FallbackBlockingWebPolicy:
    policy: WebPolicy

    async def authorize(self, url: str, *, purpose: WebPurpose) -> None:
        try:
            await self.policy.authorize(url, purpose=purpose)
        except Exception as exc:
            raise _WebPolicyFailure(exc) from exc


class NativeWebSearchOptions(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    search_context_size: WebSearchContextSize = "medium"
    external_web_access: bool = True
    user_location: WebSearchUserLocation | None = None
    max_uses: int | None = Field(default=None, ge=1)
    provider_settings: WebSearchProviderSettings | None = None


class NativeWebFetchOptions(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    max_uses: int | None = Field(default=None, ge=1)
    provider_settings: WebFetchProviderSettings | None = None


def validate_web_backends(backends: tuple[str, ...], *, has_native_options: bool) -> None:
    if len(set(backends)) != len(backends):
        raise ValueError("Web backends must be unique")
    if "native" in backends[1:]:
        raise ValueError("The native Web backend must be first")
    if has_native_options and "native" not in backends:
        raise ValueError("Native options require the native Web backend")


class _WebBackendConfiguration[NativeOptionsT](DomainRestrictions):
    model_config = ConfigDict(frozen=True, extra="forbid", str_strip_whitespace=True)

    backends: tuple[Annotated[str, Field(min_length=1)], ...] | None = None
    native: NativeOptionsT | None = None

    @property
    def has_native(self) -> bool:
        return not self.restricted and (self.backends is None or self.backends[:1] == ("native",))

    @model_validator(mode="after")
    def _validate_backend_selection(self):
        if self.backends is not None:
            validate_web_backends(self.backends, has_native_options=self.native is not None)
        if self.restricted and self.backends == ("native",):
            raise ValueError("Domain-restricted Web operations require Host execution")
        return self


def _normalize_legacy_web_operation(data: object, *, default_mode: str, native_fields: tuple[str, ...]) -> object:
    if not isinstance(data, Mapping) or not {"mode", "backend", "backend_priority", *native_fields}.intersection(data):
        return data
    values = dict(data)
    if "backends" in values and {"mode", "backend", "backend_priority"}.intersection(values):
        raise ValueError("backends cannot be combined with legacy Web backend selection")
    mode = values.pop("mode", default_mode)
    backend = values.pop("backend", None)
    priority = values.pop("backend_priority", ())
    if not isinstance(priority, (tuple, list)):
        raise ValueError("backend_priority must be a sequence of backend IDs")
    if mode not in ("off", "host", "native", "auto"):
        raise ValueError("Invalid legacy Web mode")
    if backend is not None and priority:
        raise ValueError("backend and backend_priority are mutually exclusive")
    if mode in ("off", "native") and (backend is not None or priority):
        raise ValueError("Host backend preferences require mode 'host' or 'auto'")
    # Explicit legacy preferences become exact routes, just like new selections.
    if "backends" not in values:
        if mode == "off":
            values["backends"] = ()
        elif mode == "native":
            values["backends"] = ("native",)
        elif mode == "host":
            values["backends"] = (backend,) if backend is not None else priority or ("default",)
        elif backend is not None or priority:
            values["backends"] = ("native", backend) if backend is not None else ("native", *priority)
    options = {key: values.pop(key) for key in native_fields if key in values}
    if options and mode in ("native", "auto"):
        if values.get("native") is not None:
            raise ValueError("native cannot be combined with legacy native options")
        values["native"] = options
    return values


class WebSearchConfiguration(_WebBackendConfiguration[NativeWebSearchOptions]):
    """Ordered native and Host Web search backends."""

    @model_validator(mode="before")
    @classmethod
    def _read_legacy_selection(cls, data: object) -> object:
        return _normalize_legacy_web_operation(
            data, default_mode="auto", native_fields=("search_context_size", "provider_settings")
        )


class WebScrapeConfiguration(_WebBackendConfiguration[NativeWebFetchOptions]):
    """Ordered native and Host Web scrape backends."""

    @model_validator(mode="before")
    @classmethod
    def _read_legacy_selection(cls, data: object) -> object:
        return _normalize_legacy_web_operation(data, default_mode="host", native_fields=("provider_settings",))


class WebFetchConfiguration(DomainRestrictions):
    model_config = ConfigDict(frozen=True, extra="forbid")

    enabled: bool = True


class WebDownloadConfiguration(DomainRestrictions):
    model_config = ConfigDict(frozen=True, extra="forbid")

    enabled: bool = True


class WebConfiguration(BaseModel):
    """Definition-owned tool selection, redirect, deadline, concurrency, and output bounds."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    search: WebSearchConfiguration = Field(default_factory=WebSearchConfiguration)
    scrape: WebScrapeConfiguration = Field(default_factory=WebScrapeConfiguration)
    fetch: WebFetchConfiguration = Field(default_factory=WebFetchConfiguration)
    download: WebDownloadConfiguration = Field(default_factory=WebDownloadConfiguration)
    deadline_seconds: float = Field(default=60.0, gt=0, le=600, allow_inf_nan=False)
    max_redirects: int = Field(default=8, ge=0, le=32)
    max_text_bytes: int = Field(default=256 * 1024, gt=0, le=256 * 1024)
    max_download_bytes: int = Field(default=256 * 1024 * 1024, gt=0, le=4 * 1024 * 1024 * 1024)
    max_download_urls: int = Field(default=16, gt=0, le=128)
    download_concurrency: int = Field(default=4, gt=0, le=32)
    max_search_results: int = Field(default=10, gt=0, le=100)
    max_scrape_bytes: int = Field(default=512 * 1024, gt=0, le=4 * 1024 * 1024)
    stream_chunk_size: int = Field(default=64 * 1024, gt=0, le=1024 * 1024)
    max_response_headers: int = Field(default=128, gt=0, le=MAX_RESPONSE_HEADERS)
    max_response_header_bytes: int = Field(default=64 * 1024, gt=0, le=MAX_RESPONSE_HEADER_BYTES)

    @classmethod
    def from_environment(cls, environ: Mapping[str, str] | None = None) -> WebConfiguration:
        """Build default search and scrape selection from process environment values."""
        source = os.environ if environ is None else environ
        search = _legacy_environment_selection(
            source, WEB_SEARCH_MODE_ENV, WEB_SEARCH_BACKEND_ENV, WEB_SEARCH_BACKEND_PRIORITY_ENV
        )
        scrape = _legacy_environment_selection(
            source, WEB_SCRAPE_MODE_ENV, WEB_SCRAPE_BACKEND_ENV, WEB_SCRAPE_BACKEND_PRIORITY_ENV
        )
        if (size := _optional_env_value(source, WEB_SEARCH_CONTEXT_SIZE_ENV)) is not None:
            search["search_context_size"] = size
        return cls(
            search=WebSearchConfiguration.model_validate(search), scrape=WebScrapeConfiguration.model_validate(scrape)
        )


def _legacy_environment_selection(
    source: Mapping[str, str], mode_key: str, backend_key: str, priority_key: str
) -> dict[str, object]:
    selection: dict[str, object] = {}
    if (mode := _optional_env_value(source, mode_key)) is not None:
        selection["mode"] = mode
    if (backend := _optional_env_value(source, backend_key)) is not None:
        selection["backend"] = backend
    elif priority := _backend_priority_from_environment(source, priority_key):
        selection["backend_priority"] = priority
    return selection


def _optional_env_value(environ: Mapping[str, str], name: str) -> str | None:
    value = environ.get(name)
    if value is None:
        return None
    normalized = value.strip()
    return normalized or None


def _backend_priority_from_environment(environ: Mapping[str, str], name: str) -> tuple[str, ...]:
    value = _optional_env_value(environ, name)
    if value is None:
        return ()
    return tuple(part.strip() for part in value.split(","))


class WebSearchItem(TypedDict):
    title: str
    url: str
    snippet: str


class WebSearchSuccess(TypedDict):
    ok: Literal[True]
    results: list[WebSearchItem]
    showing: int
    disclosure: NotRequired[ToolOutputDisclosure]


class WebScrapeSuccess(TypedDict):
    ok: Literal[True]
    content: str
    source_url: str
    canonical_url: str
    title: str | None
    truncated: bool
    bytes: int
    disclosure: NotRequired[ToolOutputDisclosure]


class WebHeadSuccess(TypedDict):
    ok: Literal[True]
    exists: bool
    status_code: int
    content_type: str | None
    content_length: int | None
    last_modified: str | None
    final_url: str


class WebTextSuccess(TypedDict):
    ok: Literal[True]
    content: str
    truncated: bool
    max_bytes: int
    bytes: int
    final_url: str
    disclosure: NotRequired[ToolOutputDisclosure]


class WebStatusFailure(ToolFailure):
    final_url: str
    content_type: str | None


class WebDownloadSuccess(TypedDict):
    alias: str
    ok: Literal[True]
    url: str
    final_url: str
    save_path: str
    size: int
    content_type: str | None


class WebDownloadFailure(ToolFailure):
    url: str


class WebDownloadStatusFailure(WebStatusFailure):
    url: str


type WebSearchToolResult = WebSearchSuccess | ToolFailure
type WebScrapeToolResult = WebScrapeSuccess | ToolFailure
type WebFetchToolResult = WebHeadSuccess | WebTextSuccess | WebStatusFailure | ToolFailure
type WebDownloadItemResult = WebDownloadSuccess | WebDownloadFailure | WebDownloadStatusFailure | ToolFailure
type WebDownloadToolResult = list[WebDownloadItemResult]


@dataclass(frozen=True, slots=True)
class WebSearchBackendBinding:
    """One named Host search backend in fallback priority order."""

    backend_id: str
    provider: WebSearchProvider

    def __post_init__(self) -> None:
        _validate_backend_id(self.backend_id)
        if not isinstance(self.provider, WebSearchProvider):
            raise TypeError("provider must implement WebSearchProvider")


@dataclass(frozen=True, slots=True)
class WebScrapeBackendBinding:
    """One named Host scrape backend in fallback priority order."""

    backend_id: str
    provider: WebScrapeProvider
    supports_domain_restrictions: bool = False

    def __post_init__(self) -> None:
        _validate_backend_id(self.backend_id)
        if not isinstance(self.provider, WebScrapeProvider):
            raise TypeError("provider must implement WebScrapeProvider")


@dataclass(frozen=True, slots=True)
class WebToolBinding:
    client: WebClient
    policy: WebPolicy
    search_backends: tuple[WebSearchBackendBinding, ...] = ()
    scrape_backends: tuple[WebScrapeBackendBinding, ...] = ()


def _validate_backend_id(backend_id: str) -> None:
    if not isinstance(backend_id, str) or backend_id != backend_id.strip() or not backend_id:
        raise ValueError("backend_id must be a non-blank normalized string")
    if backend_id == "native":
        raise ValueError("The native backend ID is reserved")


def _validate_search_backend_bindings(
    backends: Sequence[WebSearchBackendBinding],
) -> tuple[WebSearchBackendBinding, ...]:
    values = tuple(backends)
    if not all(isinstance(item, WebSearchBackendBinding) for item in values):
        raise TypeError("search_backends must contain WebSearchBackendBinding values")
    if len({item.backend_id for item in values}) != len(values):
        raise ValueError("search backend IDs must be unique")
    return values


def _validate_scrape_backend_bindings(
    backends: Sequence[WebScrapeBackendBinding],
) -> tuple[WebScrapeBackendBinding, ...]:
    values = tuple(backends)
    if not all(isinstance(item, WebScrapeBackendBinding) for item in values):
        raise TypeError("scrape_backends must contain WebScrapeBackendBinding values")
    if len({item.backend_id for item in values}) != len(values):
        raise ValueError("scrape backend IDs must be unique")
    return values


def _select_backend_bindings[BackendT: (WebSearchBackendBinding, WebScrapeBackendBinding)](
    backends: tuple[BackendT, ...],
    selected: tuple[str, ...] | None,
    *,
    operation: Literal["search", "scrape"],
) -> tuple[BackendT, ...]:
    if selected is None:
        return backends
    by_id = {backend.backend_id: backend for backend in backends}
    try:
        return tuple(by_id[backend_id] for backend_id in selected if backend_id != "native")
    except KeyError as exc:
        raise DefinitionError(
            f"The selected Web {operation} backend is not bound for this run.",
            code=f"web_{operation}_backend_missing",
            details={"backend_id": exc.args[0]},
        ) from None


__all__ = [
    "WebClient",
    "WebDomainPolicy",
    "WebMethod",
    "WebPolicy",
    "WebProviderError",
    "WebPurpose",
    "WebRequest",
    "WebResponse",
    "WebScrapeProvider",
    "WebScrapeRequest",
    "WebScrapeResult",
    "WebSearchProvider",
    "WebSearchRequest",
    "WebSearchResponse",
    "WebSearchResult",
]
