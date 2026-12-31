"""Host-prepared MCP capabilities and run-scoped upstream composition."""

from __future__ import annotations

import asyncio
import inspect
import json
import math
from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine, Mapping
from contextlib import asynccontextmanager
from contextvars import ContextVar
from copy import copy
from dataclasses import dataclass, field, replace
from datetime import timedelta
from types import MappingProxyType
from typing import Any, Literal, Protocol, Self, cast
from urllib.parse import urlparse

import httpx2
from a13n_logging import get_logger
from anyio import BrokenResourceError, CancelScope, ClosedResourceError, EndOfStream, sleep
from fastmcp import Client
from fastmcp.client.progress import ProgressHandler
from fastmcp.client.roots import RootsHandler, RootsList
from fastmcp.client.transports import ClientTransport
from mcp import MCPError
from mcp.types import CONNECTION_CLOSED, CallToolResult
from pydantic import JsonValue, ValidationError
from pydantic_ai import RunContext
from pydantic_ai._run_context import set_current_run_context
from pydantic_ai.capabilities import MCP as NativeMCP
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.mcp import MCPToolset
from pydantic_ai.models import Model, ModelRequestContext
from pydantic_ai.native_tools import MCPServerTool
from pydantic_ai.toolsets import (
    AbstractToolset,
    ApprovalRequiredToolset,
    FunctionToolset,
    PrefixedToolset,
    RenamedToolset,
    ToolsetTool,
    WrapperToolset,
)

from a13n_harness._json import dump_json_text
from a13n_harness.context import AgentContext
from a13n_harness.errors import DefinitionError, RunError
from a13n_harness.events import ToolProgressPayload, emit_harness_event
from a13n_harness.http import outbound_tls_verify
from a13n_harness.providers.http_transport import EnvironmentProxyClient, GuardedHTTPTransport
from a13n_harness.tools.prefix import _TOOL_PREFIX_ADAPTER, BoundedPrefixToolset, derive_tool_prefix

_TRANSIENT_HTTP_STATUS = {408, 429, 502, 503, 504}
type StartupErrorPolicy = Literal["skip", "raise"]
type ToolsetFactory = Callable[[], Awaitable[MCPToolset[AgentContext]]]
type PrepareToolset = Callable[[RunContext[AgentContext]], Awaitable[ToolsetFactory]]
type ProjectToolset = Callable[[MCPToolset[AgentContext]], NativeMCP[AgentContext]]


class MCPHeadersFactory(Protocol):
    """Resolve exact outbound MCP headers for one logical Harness run."""

    def __call__(
        self,
        context: AgentContext,
    ) -> Mapping[str, str] | Awaitable[Mapping[str, str]]: ...


@dataclass(frozen=True, slots=True)
class MCPContextHeaderBinding:
    """Map one outbound header to one exact trusted context selector."""

    source: str
    required: bool = True

    def __post_init__(self) -> None:
        if not isinstance(self.source, str) or not self.source.strip() or not _is_supported_source(self.source):
            raise DefinitionError(
                "MCP context header source is unsupported.",
                code="mcp_context_header_invalid",
                details={"source": self.source} if isinstance(self.source, str) else {},
            )
        if not isinstance(self.required, bool):
            raise DefinitionError(
                "MCP context header required must be a boolean.",
                code="mcp_context_header_invalid",
                details={"source": self.source},
            )


@dataclass(frozen=True, slots=True)
class MCPContextHeadersConfig:
    """Immutable exact outbound-header bindings for MCP run context."""

    headers: Mapping[str, MCPContextHeaderBinding] = field(default_factory=dict)

    def __post_init__(self) -> None:
        normalized: dict[str, MCPContextHeaderBinding] = {}
        folded_names: set[str] = set()
        for name, binding in self.headers.items():
            if not isinstance(name, str) or not name.strip():
                raise DefinitionError(
                    "MCP context header names must be non-blank strings.",
                    code="mcp_context_header_invalid",
                )
            if not isinstance(binding, MCPContextHeaderBinding):
                raise DefinitionError(
                    "MCP context header values must be MCPContextHeaderBinding instances.",
                    code="mcp_context_header_invalid",
                    details={"header": name},
                )
            folded = name.casefold()
            if folded in folded_names:
                raise DefinitionError(
                    "MCP context header names must be unique case-insensitively.",
                    code="mcp_context_header_conflict",
                    details={"header": name},
                )
            folded_names.add(folded)
            normalized[name] = binding
        object.__setattr__(self, "headers", MappingProxyType(normalized))


@dataclass(frozen=True, slots=True)
class MCPContextHeaders:
    """Resolve declarative MCP header bindings from one trusted Agent context."""

    configuration: MCPContextHeadersConfig

    def __post_init__(self) -> None:
        if not isinstance(self.configuration, MCPContextHeadersConfig):
            raise TypeError("configuration must be MCPContextHeadersConfig")

    def __call__(self, context: AgentContext) -> Mapping[str, str]:
        resolved: dict[str, str] = {}
        for header, binding in self.configuration.headers.items():
            value = _resolve_source(context, binding.source)
            if value is None:
                if binding.required:
                    raise RunError(
                        f"Required MCP context header source {binding.source!r} is missing.",
                        code="mcp_context_header_missing",
                        details={"header": header, "source": binding.source},
                    )
                continue
            resolved[header] = _header_value(value)
        return resolved


@dataclass(frozen=True, slots=True)
class _MCPRecipe:
    url: str
    capability_id: str
    native: bool
    local: bool | None
    authorization_token: str | None
    static_headers: tuple[tuple[str, str], ...]
    allowed_tools: tuple[str, ...] | None
    description: str | None
    defer_loading: bool
    roots: RootsList | RootsHandler | None
    tool_prefix: str | None


def _resolve_mcp_prefix(server_id: str, tool_prefix: str | bool | None) -> str | None:
    if tool_prefix is True:
        return derive_tool_prefix(server_id.removeprefix("mcp-"), stable_key=server_id)
    if tool_prefix is False or tool_prefix is None:
        return None
    try:
        return _TOOL_PREFIX_ADAPTER.validate_python(tool_prefix)
    except ValidationError as exc:
        raise DefinitionError("Invalid MCP tool prefix.", code="mcp_definition_invalid") from exc


class _BoundedLocalMCP(NativeMCP[AgentContext]):
    # Keep the upstream native allowlist and local filtering, then project only local names.
    local_prefix: str | None = None

    def get_toolset(self) -> AbstractToolset[AgentContext] | None:
        local = super().get_toolset()
        if local is not None and self.local_prefix is not None:
            return BoundedPrefixToolset(local, self.local_prefix)
        return local

    async def prepare_model_request(
        self, ctx: RunContext[AgentContext], request_context: ModelRequestContext
    ) -> ModelRequestContext:
        # Check the model selected for this attempt, after request-step routing.
        native = self.native
        if not isinstance(native, MCPServerTool) or not native.headers:
            return request_context
        parameters = request_context.model_request_parameters
        tools = [
            tool
            for tool in parameters.native_tools
            if not (isinstance(tool, MCPServerTool) and tool.unique_id == native.unique_id and tool.headers)
        ]
        if len(tools) == len(parameters.native_tools) or not _drops_native_mcp_headers(request_context.model):
            return request_context
        if self.local is None or self.local is False:
            raise RunError(
                "The model's native MCP adapter does not support custom headers; enable local MCP execution.",
                code="mcp_configuration_unsupported",
                details={"server_id": self.id},
            )
        # Upstream keeps the local functions when their native alternative is absent.
        return replace(request_context, model_request_parameters=replace(parameters, native_tools=tools))


def _drops_native_mcp_headers(model: Model) -> bool:
    from pydantic_ai.models.anthropic import AnthropicModel
    from pydantic_ai.models.fallback import FallbackModel
    from pydantic_ai.models.wrapper import WrapperModel

    if isinstance(model, WrapperModel):
        return _drops_native_mcp_headers(model.wrapped)
    if isinstance(model, FallbackModel):
        return any(_drops_native_mcp_headers(candidate) for candidate in model.models)
    # Of the locked upstream adapters that accept provider-native MCP, only
    # Anthropic omits MCPServerTool.headers from the server declaration.
    return isinstance(model, AnthropicModel)


class ContextualMCP(NativeMCP[AgentContext]):
    """Build one fresh upstream MCP capability with run-resolved headers."""

    def __init__(
        self,
        url: str,
        *,
        id: str,
        headers_factory: MCPHeadersFactory,
        native: bool = False,
        local: bool | None = None,
        authorization_token: str | None = None,
        headers: Mapping[str, str] | None = None,
        allowed_tools: list[str] | tuple[str, ...] | None = None,
        description: str | None = None,
        defer_loading: bool = False,
        roots: RootsList | RootsHandler | None = None,
        tool_prefix: str | bool | None = None,
    ) -> None:
        if not isinstance(url, str) or not url.strip():
            raise DefinitionError("Contextual MCP url must be a non-blank string.", code="mcp_definition_invalid")
        parsed_url = urlparse(url)
        if parsed_url.scheme not in {"http", "https"} or not parsed_url.netloc:
            raise DefinitionError("Contextual MCP url must be an HTTP(S) URL.", code="mcp_definition_invalid")
        if not isinstance(id, str) or not id.strip() or ":" in id:
            raise DefinitionError(
                "Contextual MCP id must be a non-blank string without ':'.",
                code="mcp_definition_invalid",
            )
        if not callable(headers_factory):
            raise DefinitionError("Contextual MCP headers_factory must be callable.", code="mcp_definition_invalid")
        if not isinstance(native, bool) or (local is not None and not isinstance(local, bool)):
            raise DefinitionError(
                "Contextual MCP supports only boolean URL-based native/local selection.",
                code="mcp_definition_invalid",
            )
        if native is False and local is False:
            raise DefinitionError(
                "Contextual MCP native and local execution cannot both be disabled.",
                code="mcp_definition_invalid",
            )

        static_headers = dict(headers or {})
        _require_header_mapping(static_headers, source="static")
        recipe = _MCPRecipe(
            url=url,
            capability_id=id,
            native=native,
            local=local,
            authorization_token=authorization_token,
            static_headers=tuple(static_headers.items()),
            allowed_tools=tuple(allowed_tools) if allowed_tools is not None else None,
            description=description,
            defer_loading=defer_loading,
            roots=roots.copy() if isinstance(roots, list) else roots,
            tool_prefix=_resolve_mcp_prefix(id, tool_prefix),
        )
        self._recipe = recipe
        self._headers_factory = headers_factory

        # The shared definition is intentionally inert. Its fresh upstream replacement is
        # constructed in for_run(), before Pydantic AI re-extracts MCP tools and Toolsets.
        self.url = url
        self.id = id
        self.native = False
        self.local = None
        self.authorization_token = None
        self.headers = None
        self.allowed_tools = None
        self.description = description
        self.defer_loading = defer_loading

    def get_toolset(self) -> None:
        # Only the replacement has a local client to which upstream can apply its authority rules.
        return None

    async def for_run(self, ctx: RunContext[AgentContext]) -> AbstractCapability[AgentContext]:
        cache_id = f"a13n.mcp.context.{self._recipe.capability_id}"
        existing = ctx.deps._run_capability(cache_id)
        if existing is not None:
            if not isinstance(existing, NativeMCP):
                raise DefinitionError(
                    "Contextual MCP has an incompatible logical-run replacement.",
                    code="capability_type_mismatch",
                )
            return existing

        ctx.deps.configuration.authorize_url(self._recipe.url)
        if self._recipe.native and ctx.deps.configuration.allowed_hosts is not None:
            raise DefinitionError(
                "Provider-native MCP cannot enforce Run allowed hosts.", code="mcp_configuration_unsupported"
            )

        produced = self._headers_factory(ctx.deps)
        if inspect.isawaitable(produced):
            produced = await produced
        if not isinstance(produced, Mapping):
            raise TypeError("MCP headers_factory must return a mapping")
        dynamic_headers = dict(cast(Mapping[object, object], produced))
        _require_header_mapping(dynamic_headers, source="resolved")
        validated_dynamic_headers = cast(dict[str, str], dynamic_headers)
        static_headers = dict(self._recipe.static_headers)
        _require_no_header_conflicts(static_headers, validated_dynamic_headers)
        merged_headers = {**static_headers, **validated_dynamic_headers}

        local: bool | ProgressMCPToolset = False
        if self._recipe.local is not False:
            local_headers = dict(merged_headers)
            if self._recipe.authorization_token:
                local_headers["Authorization"] = self._recipe.authorization_token

            async def authorize(request: httpx2.Request) -> None:
                ctx.deps.configuration.authorize_url(str(request.url))

            verify = outbound_tls_verify()
            client = EnvironmentProxyClient(
                GuardedHTTPTransport(ctx.deps.configuration.private_network_access, verify=verify),
                verify=verify,
                timeout=httpx2.Timeout(30.0, read=300.0),
                follow_redirects=False,
                headers=local_headers,
                event_hooks={"request": [authorize]},
            )
            ctx.deps._register_run_cleanup(cache_id, client.aclose)
            local = ProgressMCPToolset(
                self._recipe.url,
                id=self._recipe.capability_id,
                http_client=client,
                include_instructions=True,
                roots=self._recipe.roots,
            )
            # Pydantic AI owns URL transport selection and tool-list invalidation.
            upstream = local.client
            local.client = _ProgressClient(
                upstream.transport,
                init_timeout=5,
                timeout=300,
                roots=self._recipe.roots,
                message_handler=upstream._base_message_handler,
            )

        replacement = _BoundedLocalMCP(
            self._recipe.url,
            id=self._recipe.capability_id,
            native=self._recipe.native,
            local=local,
            authorization_token=self._recipe.authorization_token,
            headers=merged_headers or None,
            allowed_tools=list(self._recipe.allowed_tools) if self._recipe.allowed_tools is not None else None,
            description=self._recipe.description,
            defer_loading=self._recipe.defer_loading,
        )
        replacement.local_prefix = self._recipe.tool_prefix
        replacement = replacement.with_authority(self._effective_authority)
        ctx.deps._record_run_capability(cache_id, replacement)
        return replacement


def _is_supported_source(source: str) -> bool:
    if source in {
        "identity.issuer",
        "identity.subject",
        "instance.agent_instance_id",
        "instance.parent_agent_instance_id",
        "instance.delegation_id",
        "instance.actor",
        "context.run_id",
        "context.thread_id",
    }:
        return True
    if source.startswith("identity."):
        return bool(source.removeprefix("identity."))
    if source.startswith("context.metadata."):
        return bool(source.removeprefix("context.metadata."))
    return False


def _resolve_source(context: AgentContext, source: str) -> JsonValue | str | None:
    if source == "identity.issuer":
        return context.instance.identity.issuer
    if source == "identity.subject":
        return context.instance.identity.subject
    if source.startswith("identity."):
        return context.instance.identity.get_claim(source.removeprefix("identity."))
    if source == "instance.agent_instance_id":
        return context.instance.agent_instance_id
    if source == "instance.parent_agent_instance_id":
        return context.instance.parent_agent_instance_id
    if source == "instance.delegation_id":
        return context.instance.delegation_id
    if source == "instance.actor":
        return context.instance.actor
    if source == "context.run_id":
        return context.run_id
    if source == "context.thread_id":
        return context.thread_id
    metadata_key = source.removeprefix("context.metadata.")
    return context.metadata.get(metadata_key)


def _header_value(value: JsonValue | str) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, bool | int | float | dict | list):
        return dump_json_text(value, sort_keys=True)
    raise TypeError(f"Unsupported MCP context header value: {type(value).__name__}")


def _require_header_mapping(headers: Mapping[Any, Any], *, source: str) -> None:
    folded_names: set[str] = set()
    for name, value in headers.items():
        if not isinstance(name, str) or not name.strip() or not isinstance(value, str):
            raise TypeError(f"MCP {source} headers must map non-blank strings to strings")
        folded = name.casefold()
        if folded in folded_names:
            raise DefinitionError(
                f"MCP {source} header names must be unique case-insensitively.",
                code="mcp_context_header_conflict",
                details={"header": name},
            )
        folded_names.add(folded)


def _require_no_header_conflicts(static: Mapping[str, str], dynamic: Mapping[str, str]) -> None:
    static_names = {name.casefold() for name in static}
    for name in dynamic:
        if name.casefold() in static_names:
            raise DefinitionError(
                "Static and resolved MCP header names must not overlap case-insensitively.",
                code="mcp_context_header_conflict",
                details={"header": name},
            )


async def raise_initialization_status(response: httpx2.Response) -> None:
    """Preserve transient initialize/discovery HTTP status before SDK conversion."""
    if response.status_code not in _TRANSIENT_HTTP_STATUS or response.request.method != "POST":
        return
    try:
        payload = json.loads(response.request.content)
    except ValueError:
        return
    if isinstance(payload, dict) and payload.get("method") in {"initialize", "server/discover"}:
        response.raise_for_status()


def _transient_initialization(error: BaseException) -> bool:
    if isinstance(error, BaseExceptionGroup):
        return all(_transient_initialization(item) for item in error.exceptions)
    if isinstance(error, httpx2.HTTPStatusError):
        return error.response.status_code in _TRANSIENT_HTTP_STATUS
    if isinstance(error, MCPError):
        return error.error.code == 408
    if isinstance(
        error,
        (TimeoutError, ConnectionError, httpx2.TransportError, BrokenResourceError, ClosedResourceError, EndOfStream),
    ):
        return True
    # FastMCP's exception-group flattening can discard the timeout cause.
    if isinstance(error, RuntimeError) and str(error) == "Failed to initialize server session":
        return True
    return (
        isinstance(error, RuntimeError) and error.__cause__ is not None and _transient_initialization(error.__cause__)
    )


_PROGRESS_INTERVAL = 0.25


class _ToolProgress:
    def __init__(self, deps: AgentContext, tool_call_id: str) -> None:
        self.deps, self.tool_call_id = deps, tool_call_id
        self.loop = asyncio.get_running_loop()
        self.next_at = 0.0
        self.pending: ToolProgressPayload | None = None
        self.trailing: asyncio.Task[None] | None = None
        self.closed = False

    async def report(self, progress: float, total: float | None, message: str | None) -> None:
        if self.closed:
            return
        self.pending = ToolProgressPayload(
            tool_call_id=self.tool_call_id,
            progress=progress if math.isfinite(progress) else None,
            total=total if total is not None and math.isfinite(total) else None,
            message=message[:512] if message is not None else None,
        )
        if self.trailing is None:
            self.trailing = asyncio.create_task(self._drain())

    async def _drain(self) -> None:
        try:
            while self.pending is not None and not self.closed:
                delay = self.next_at - self.loop.time()
                if delay > 0:
                    await asyncio.sleep(delay)
                await self._flush()
        except Exception:
            get_logger(__name__).warning("Could not publish MCP tool progress", exc_info=True)
        finally:
            self.trailing = None

    async def _flush(self) -> None:
        pending, self.pending = self.pending, None
        if pending is not None:
            self.next_at = self.loop.time() + _PROGRESS_INTERVAL
            await emit_harness_event(self.deps.events, kind="tool_progress", payload=pending)

    def close(self) -> None:
        self.closed = True
        self.pending = None
        if self.trailing is not None:
            self.trailing.cancel()


_active_progress: ContextVar[_ToolProgress | None] = ContextVar("mcp_tool_progress", default=None)


@asynccontextmanager
async def tool_progress(ctx: RunContext[AgentContext]) -> AsyncIterator[None]:
    """Bind progress to a model tool invocation; SDK callbacks may run on another task."""
    progress = _ToolProgress(ctx.deps, ctx.tool_call_id) if ctx.tool_call_id else None
    token = _active_progress.set(progress)
    try:
        yield
    finally:
        _active_progress.reset(token)
        if progress is not None:
            progress.close()


class _ProgressClient(Client[ClientTransport]):
    async def call_tool_mcp(
        self,
        name: str,
        arguments: dict[str, Any],
        progress_handler: ProgressHandler | None = None,
        timeout: timedelta | float | int | None = None,
        meta: dict[str, Any] | None = None,
    ) -> CallToolResult:
        if (active := _active_progress.get()) is not None:
            delegate = progress_handler or self._progress_handler

            async def report(progress: float, total: float | None, message: str | None) -> None:
                await active.report(progress, total, message)
                await delegate(progress, total, message)

            progress_handler = report
        return await super().call_tool_mcp(name, arguments, progress_handler, timeout, meta)


class InitializationRetryClient(_ProgressClient):
    """At most three initialization attempts, with 1s/2s cancellable backoff.

    Ready business requests retain upstream semantics and are never replayed by
    this wrapper. Each attempt retains the native client's initialization timeout.
    A delivered session failure is not delivered again during teardown.
    """

    _reported_session_error: tuple[asyncio.Task[None], BaseException] | None = None

    async def _await_with_session_monitoring[T](self, coro: Coroutine[Any, Any, T]) -> T:
        task = self._session_state.session_task
        try:
            return await super()._await_with_session_monitoring(coro)
        except Exception as exc:
            closed = (
                isinstance(exc, MCPError)
                and exc.error.code == CONNECTION_CLOSED
                and exc.error.message == "Connection closed"
            )
            if task is not None:
                if closed and not task.done():
                    # The SDK can wake requests before the failed session finishes
                    # unwinding. Observe its cause without cancelling it, closing
                    # borrowed contexts, or waiting beyond native cleanup policy.
                    await asyncio.wait({task}, timeout=self._disconnect_timeout)
                if task.done() and not task.cancelled():
                    failure = task.exception()
                    if failure is not None and (closed or failure is exc):
                        self._reported_session_error = (task, failure)
                        if failure is not exc:
                            raise failure from exc
            raise

    async def _disconnect(self, force: bool = False, held: asyncio.Task[Any] | None = None) -> None:
        task = self._session_state.session_task
        try:
            await super()._disconnect(force=force, held=held)
        except Exception as exc:
            reported = self._reported_session_error
            # Native disconnect re-awaits the same task. Only its already
            # delivered failure is redundant; new/unobserved close errors remain.
            if reported is None or reported[0] is not task or reported[1] is not exc:
                raise
        finally:
            if self._session_state.session_task is None:
                self._reported_session_error = None

    async def __aenter__(self) -> Self:
        for attempt in range(3):
            try:
                return await super().__aenter__()
            except Exception as exc:
                with CancelScope(shield=True):
                    try:
                        await self.close()
                    except Exception as cleanup:
                        if cleanup is not exc and cleanup is not exc.__cause__:
                            # Cleanup failure still stops retry, but the caller's
                            # primary diagnostic remains the initialization error.
                            raise exc from cleanup
                        try:
                            await self.transport.close()
                        except Exception as transport_cleanup:
                            raise exc from transport_cleanup
                if attempt == 2 or not _transient_initialization(exc):
                    raise
                get_logger(__name__).warning(
                    "MCP initialization failed (%s); retrying attempt %s/3", type(exc).__name__, attempt + 2
                )
                await sleep(2**attempt)
        raise AssertionError("unreachable")


class UnavailableMCPToolset(FunctionToolset[AgentContext]):
    """An omitted inventory, retaining its configured tool-name ceiling."""

    def __init__(self, server_id: str, selected_tools: tuple[str, ...] | None) -> None:
        super().__init__(id=server_id)
        self.selected_tools = selected_tools


class _UnavailableMCP(NativeMCP[AgentContext]):
    def __init__(self, server_id: str, selected_tools: tuple[str, ...] | None) -> None:
        super().__init__(
            id=server_id,
            native=False,
            local=UnavailableMCPToolset(server_id, selected_tools),
        )

    def get_instructions(self) -> str:
        # Capability instructions survive ToolSearch deferral of Toolset guidance.
        return self.startup_notice

    @property
    def startup_notice(self) -> str:
        """Host-authored status with no text from the remote server or its error."""
        return (
            f"MCP server {self.id} is unavailable. "
            "Its tools are omitted for this Run. Continue with the remaining capabilities; "
            "do not claim operations on this server succeeded. A later Run can reassess availability."
        )


@dataclass(frozen=True, slots=True)
class _StartedMCPServer:
    capability: NativeMCP[AgentContext]
    client: Client[Any] | None = None


class ProgressMCPToolset(MCPToolset[AgentContext]):
    """Model invocation scope for a toolset backed by a Harness MCP client."""

    async def call_tool(
        self, name: str, tool_args: dict[str, Any], ctx: RunContext[AgentContext], tool: ToolsetTool[AgentContext]
    ) -> Any:
        async with tool_progress(ctx):
            return await super().call_tool(name, tool_args, ctx, tool)


class _ProgressToolset(WrapperToolset[AgentContext]):
    async def call_tool(
        self, name: str, tool_args: dict[str, Any], ctx: RunContext[AgentContext], tool: ToolsetTool[AgentContext]
    ) -> Any:
        async with tool_progress(ctx):
            return await self.wrapped.call_tool(name, tool_args, ctx, tool)


class MCPServer(NativeMCP[AgentContext]):
    """A Host-prepared local MCP capability with a separate startup error policy.

    ``prepare`` resolves authority, configuration and credentials outside isolation,
    then returns a factory for the native Toolset. Use ``InitializationRetryClient``
    in that factory for bounded connection retries. ``project`` can retain Host-owned
    filtering or MCP Apps hooks; its errors are not classified as startup failure.
    The entered projection is borrowed until logical-Run cleanup, independently
    of an enclosing Host-owned client lifetime.
    """

    def __init__(
        self,
        *,
        id: str,
        prepare: PrepareToolset,
        on_error: StartupErrorPolicy = "raise",
        tools: tuple[str, ...] | None = None,
        project: ProjectToolset | None = None,
        defer_loading: bool = False,
        tool_prefix: str | bool | None = None,
    ) -> None:
        if not id or on_error not in {"skip", "raise"}:
            raise DefinitionError("Invalid MCP startup policy.", code="mcp_definition_invalid")
        # Pydantic AI accepts AbstractToolset at runtime; its MCP annotation omits it.
        super().__init__(
            id=id,
            native=False,
            local=FunctionToolset(id=id),
            defer_loading=defer_loading,
        )
        self._prepare = prepare
        self._on_error = on_error
        self._selected_tools = tools
        self._project = project
        self._local_prefix = self._resolve_local_prefix(tool_prefix)

    def _resolve_local_prefix(self, tool_prefix: str | bool | None) -> str | None:
        if self._project is not None and tool_prefix is not None:
            raise DefinitionError(
                "Cannot combine a custom MCP projection with tool_prefix.", code="mcp_definition_invalid"
            )
        assert self.id is not None
        return _resolve_mcp_prefix(self.id, tool_prefix)

    @property
    def local_tool_prefix(self) -> str | None:
        """The resolved prefix for local tool names, if any."""
        return self._local_prefix

    def with_tool_prefix(self, tool_prefix: str | bool | None) -> Self:
        """Return a copy with a different prefix and the same source identity."""
        replacement = copy(self)
        replacement._local_prefix = self._resolve_local_prefix(tool_prefix)
        return replacement

    async def for_run(self, ctx: RunContext[AgentContext]) -> AbstractCapability[AgentContext]:
        return (await self._started(ctx)).capability

    async def _started(self, ctx: RunContext[AgentContext]) -> _StartedMCPServer:
        assert self.id is not None
        # Skills and the MCP capability may be resolved concurrently by Pydantic AI.
        # Share the entered Toolset, including startup failures, for the whole logical Run.
        deps = ctx.deps
        existing = deps._mcp_startups.get(self.id)
        if existing is not None:
            owner, startup = existing
            if owner is not self:
                raise DefinitionError("MCP server IDs must be unique within a Run.", code="mcp_definition_invalid")
        else:
            # FastMCP launches its session task during entry. Give that task
            # no ambient RunContext; preparation still receives the explicit one.
            with set_current_run_context(None):
                startup = asyncio.create_task(self._start(ctx, deps, self.id))
            deps._mcp_startups[self.id] = (self, startup)
        try:
            return await asyncio.shield(startup)
        except asyncio.CancelledError:
            # Both Skills and tools can receive Run cancellation. Cancel the
            # shared task once so the second waiter cannot interrupt its cleanup.
            if not startup.done() and not startup.cancelling():
                startup.cancel()
            with CancelScope(shield=True):
                await asyncio.gather(startup, return_exceptions=True)
            raise

    async def _start(self, ctx: RunContext[AgentContext], deps: AgentContext, server_id: str) -> _StartedMCPServer:
        factory = await self._prepare(ctx)
        del ctx
        try:
            toolset = await factory()
            await toolset.__aenter__()
        except Exception as exc:
            if self._on_error == "raise":
                raise
            get_logger(__name__).warning(
                "MCP server skipped for this Run after connection entry failure",
                extra={"server_id": self.id, "error_type": type(exc).__name__},
            )
            unavailable = _UnavailableMCP(server_id, self._selected_tools).with_authority(self._effective_authority)
            return _StartedMCPServer(unavailable)
        else:
            # Register cleanup before projecting, so a projection error cannot
            # leak an otherwise successfully entered Toolset.
            async def close_projection() -> None:
                await toolset.__aexit__(None, None, None)

            deps._register_run_cleanup(f"a13n.mcp.startup.{server_id}", close_projection)
            if self._project is not None:
                replacement = self._project(toolset)
            else:
                default = _BoundedLocalMCP(
                    id=self.id,
                    native=False,
                    local=toolset,
                    allowed_tools=list(self._selected_tools) if self._selected_tools is not None else None,
                    defer_loading=self.defer_loading,
                )
                default.local_prefix = self._local_prefix
                replacement = default
            bound = replacement.with_authority(self._effective_authority)
            if isinstance(local := bound.local, AbstractToolset):
                # Follow only known dispatch delegates. A Host can reuse a wrapped
                # toolset for discovery but dispatch through a different path.
                scoped = local
                while isinstance(scoped, WrapperToolset) and type(scoped).call_tool in (
                    WrapperToolset.call_tool,
                    ApprovalRequiredToolset.call_tool,
                    PrefixedToolset.call_tool,
                    BoundedPrefixToolset.call_tool,
                    RenamedToolset.call_tool,
                ):
                    scoped = scoped.wrapped
                if type(scoped).call_tool not in (_ProgressToolset.call_tool, ProgressMCPToolset.call_tool):
                    bound.local = _ProgressToolset(local)

            # Inspect the entered transport without unwrapping the tool projection.
            source: AbstractToolset[AgentContext] = toolset
            while isinstance(source, WrapperToolset):
                source = source.wrapped
            return _StartedMCPServer(bound, source.client if isinstance(source, MCPToolset) else None)


__all__ = [
    "ContextualMCP",
    "InitializationRetryClient",
    "MCPContextHeaderBinding",
    "MCPContextHeaders",
    "MCPContextHeadersConfig",
    "MCPHeadersFactory",
    "MCPServer",
    "PrepareToolset",
    "ProgressMCPToolset",
    "ProjectToolset",
    "StartupErrorPolicy",
    "ToolsetFactory",
    "UnavailableMCPToolset",
    "raise_initialization_status",
    "tool_progress",
]
