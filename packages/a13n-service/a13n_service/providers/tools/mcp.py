"""Remote MCP servers: configuration, tool discovery and the per-run Harness capability.

Every request goes through a host-owned HTTP client that enforces the endpoint policy and presents the
connection's authentication; this module only speaks MCP over it.
"""

import re
from collections.abc import AsyncGenerator, Awaitable, Callable, Iterator
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from dataclasses import replace
from typing import Annotated, Any, Literal, Self, Unpack

import httpx2
from a13n_harness import AgentContext
from a13n_harness.http import forward_context_headers_default
from a13n_harness.mcp import InitializationRetryClient, MCPServer, StartupErrorPolicy, ToolsetFactory
from a13n_harness.mcp_tasks import (
    CancelTask,
    DurableTasks,
    GetTask,
    UpdateTask,
    enable_task_ownership,
    has_tasks,
    task_server_id,
)
from a13n_harness.providers.connector.bounds import DISCOVERY_MAX_TOOLS
from a13n_harness.tools.prefix import BoundedPrefixToolset, ToolPrefix
from fastmcp import Client
from fastmcp.client.transports import ClientTransport
from fastmcp.client.transports.base import SessionKwargs, TransportOptions
from mcp import ClientSession
from mcp.client.extension import advertise
from mcp.server.apps import APP_MIME_TYPE, EXTENSION_ID
from mcp.types import CallToolRequest
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StrictBool, StringConstraints, model_validator
from pydantic_ai import RunContext
from pydantic_ai.capabilities import MCP
from pydantic_ai.exceptions import ToolFailed
from pydantic_ai.mcp import MCPToolset
from pydantic_ai.messages import Authority
from pydantic_ai.toolsets import AbstractToolset, ToolsetTool

from a13n_service.providers.tools import MAX_TOOLS, CheckedToolset, DispatchCheck, ToolDispatch, ToolInfo, unique
from a13n_service.providers.tools.mcp_apps import AppClient, AppMCP, AppToolset, Capture

MAX_HEADERS = 32

_HEADER_NAME = r"^[!#$%&'*+.^_`|~0-9a-z-]{1,128}$"
# Headers the HTTP client and the MCP transport own; only an entered bearer token sets `authorization`.
_RESERVED_HEADERS = frozenset(
    {
        "authorization",
        "connection",
        "content-length",
        "content-type",
        "accept",
        "accept-encoding",
        "cookie",
        "set-cookie",
        "host",
        "keep-alive",
        "te",
        "trailer",
        "transfer-encoding",
        "upgrade",
    }
)


def check_header_name(name: str, *, authentication: bool = False) -> str:
    """A lowercase header name a connection may send: its credential headers or a thread's caller headers."""
    if not re.fullmatch(_HEADER_NAME, name):
        raise ValueError("Header names must be lowercase HTTP tokens of at most 128 characters")
    if name.startswith(("proxy-", "mcp-", "sec-")) or (
        name in _RESERVED_HEADERS and not (authentication and name == "authorization")
    ):
        raise ValueError("Reserved HTTP header")
    return name


ToolName = Annotated[str, StringConstraints(min_length=1, max_length=128)]
HeaderName = Annotated[str, StringConstraints(pattern=_HEADER_NAME), AfterValidator(check_header_name)]
# How a connection authenticates to its MCP server; `account` belongs to connector connections.
type McpAuth = Literal["none", "bearer", "headers", "oauth"]
type ClientAuthentication = Literal["none", "client_secret_post", "client_secret_basic"]
type OAuthGrant = Literal["authorization_code", "client_credentials"]


class OAuthSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    # A client registered in advance; without one, each authorization registers a public client dynamically.
    client_id: str | None = Field(default=None, min_length=1, max_length=512)
    # How a client registered in advance authenticates to the token endpoint; the secret methods use the
    # connection's write-only `client_secret`.
    token_endpoint_auth_method: ClientAuthentication = "none"
    # `client_credentials` obtains a token for the client itself without a browser: a machine account that
    # serves every run of the workspace, as a bearer token does.
    grant_type: OAuthGrant = "authorization_code"
    # Empty requests the scopes the server advertises.
    scopes: tuple[Annotated[str, StringConstraints(pattern=r"^[!#-\[\]-~]{1,256}$")], ...] = Field(
        default=(), max_length=64
    )

    @model_validator(mode="after")
    def confidential_client(self) -> Self:
        if self.token_endpoint_auth_method != "none" and self.client_id is None:
            raise ValueError("A client secret authenticates only a client registered in advance")
        if self.grant_type == "client_credentials" and self.token_endpoint_auth_method == "none":
            raise ValueError("The client credentials grant needs a client that authenticates with a secret")
        return self


class McpConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    forward_context_headers: bool = Field(default_factory=forward_context_headers_default)
    object_ref_tools: dict[ToolName, bool] = Field(
        default_factory=dict,
        max_length=MAX_TOOLS,
        description="Object Reference Transport rules by original tool name; '*' matches any characters. "
        "Exact names win, then more literal characters, with false winning equally specific patterns. "
        "Use {'*': true} to enable all tools; unmatched tools retain native metadata, defaulting to false.",
    )
    on_error: StartupErrorPolicy = "raise"
    authority: Authority = "operator"
    tool_prefix: ToolPrefix | StrictBool = True

    url: str = Field(min_length=1, max_length=2048)
    durable_tasks: bool = False
    # None exposes every tool the server lists (up to `MAX_TOOLS` directly, or `DISCOVERY_MAX_TOOLS` under Tool Search).
    tools: Annotated[tuple[ToolName, ...], Field(min_length=1, max_length=MAX_TOOLS), AfterValidator(unique)] | None = (
        None
    )
    # With `auth = 'headers'`, the names of the credential headers; their values stay write-only.
    headers: Annotated[tuple[HeaderName, ...], AfterValidator(unique)] = Field(default=(), max_length=MAX_HEADERS)
    # With `auth = 'oauth'`, how the authorization flow identifies the client.
    oauth: OAuthSettings | None = None


def _toolset(url: str, connection_id: str, client: httpx2.AsyncClient, *, timeout: float) -> MCPToolset[AgentContext]:
    return MCPToolset(
        url,
        id=connection_id,
        http_client=client,
        init_timeout=timeout,
        read_timeout=timeout,
        max_retries=0,
        tool_error_behavior="failed",
        prefer_tasks=False,
        cache_tools=True,
        cache_resources=False,
        cache_prompts=False,
        include_instructions=False,
    )


async def list_mcp_tools(url: str, connection_id: str, client: httpx2.AsyncClient, *, timeout: float) -> list[ToolInfo]:
    """Every tool the server lists, so a connection can select from a server larger than it may expose."""
    async with mcp_client(url, connection_id, client, timeout=timeout, apps=True) as remote:
        tools = await remote.list_tools()
    if len(tools) > DISCOVERY_MAX_TOOLS:
        raise ValueError("The server lists more tools than discovery reads")
    return [
        ToolInfo(
            name=tool.name,
            description=tool.description,
            input_schema=tool.input_schema,
            output_schema=tool.output_schema,
            metadata=tool.meta or {},
            annotations={}
            if tool.annotations is None
            else tool.annotations.model_dump(mode="json", by_alias=True, exclude_none=True),
        )
        for tool in tools
    ]


# Native MRTR runs in the calling task. Carry its original model identity through
# every SDK round, without using server-supplied metadata as execution authority.
_dispatch: ContextVar[tuple[ToolDispatch, DispatchCheck] | None] = ContextVar("mcp_dispatch", default=None)


class DispatchTransport(ClientTransport):
    """Authorize every native business round through the public session seam."""

    def __init__(self, wrapped: ClientTransport, connection_id: str):
        self.wrapped, self.connection_id = wrapped, connection_id
        self.legacy_only = wrapped.legacy_only

    @asynccontextmanager
    async def connect_session(
        self, *, transport_options: TransportOptions | None = None, **session_kwargs: Unpack[SessionKwargs]
    ) -> AsyncGenerator[ClientSession]:
        options = transport_options or TransportOptions()
        connection_id = self.connection_id

        class DispatchSession(options.session_class):
            async def send_request(self, request: Any, *args: Any, **kwargs: Any) -> Any:
                if isinstance(request, (CallToolRequest, GetTask, UpdateTask, CancelTask)):
                    current = _dispatch.get()
                    if current is None or current[0].connection_id != connection_id:
                        raise ToolFailed("The MCP request has no dispatch identity and was not sent.")
                    dispatch, check = current
                    await check(dispatch)
                return await super().send_request(request, *args, **kwargs)

        async with self.wrapped.connect_session(
            transport_options=replace(options, session_class=DispatchSession), **session_kwargs
        ) as session:
            yield session

    async def close(self) -> None:
        await self.wrapped.close()

    def get_session_id(self) -> str | None:
        return self.wrapped.get_session_id()


def mcp_client(
    url: str,
    connection_id: str,
    http: httpx2.AsyncClient,
    *,
    timeout: float,
    apps: bool = False,
    durable_tasks: bool = False,
) -> Client[ClientTransport]:
    """Use the upstream adapter; its transport enters the attempt's configured HTTP client."""
    client = _toolset(url, connection_id, http, timeout=timeout).client
    extensions = [advertise(EXTENSION_ID, {"mimeTypes": [APP_MIME_TYPE]})] if apps else []
    if durable_tasks:
        extensions.append(DurableTasks(connection_id, server_id=task_server_id(url)))
    client = (AppClient if apps else InitializationRetryClient)(
        client.transport,
        timeout=timeout,
        init_timeout=timeout,
        extensions=extensions,
    )
    client.transport = DispatchTransport(client.transport, connection_id)
    return client


class DispatchToolset(CheckedToolset):
    async def call_tool(
        self, name: str, tool_args: dict[str, Any], ctx: RunContext[AgentContext], tool: ToolsetTool[AgentContext]
    ) -> Any:
        if ctx.tool_call_id is None:
            raise ToolFailed("The tool call has no call identity and was not sent.")
        token = _dispatch.set((ToolDispatch(self.connection_id, None, name, ctx.tool_call_id), self.check))
        try:
            # DispatchSession performs the check immediately before each send;
            # a logical-call-only check would miss state-only SDK continuations.
            return await self.wrapped.call_tool(name, tool_args, ctx, tool)
        finally:
            _dispatch.reset(token)


@contextmanager
def task_dispatch(dispatch: ToolDispatch, check: DispatchCheck) -> Iterator[None]:
    token = _dispatch.set((dispatch, check))
    try:
        yield
    finally:
        _dispatch.reset(token)


async def call_app_tool(
    toolset: MCPToolset[AgentContext], dispatch: ToolDispatch, check: DispatchCheck, arguments: dict[str, Any]
) -> dict[str, Any]:
    """Direct control dispatch, with per-round dispatch checks and no replay."""
    token = _dispatch.set((dispatch, check))
    try:
        return await toolset.call_tool_for_app(dispatch.tool_name, arguments)
    finally:
        _dispatch.reset(token)


class AttemptToolset(AppToolset):
    durable_tasks: bool = False

    async def get_tools(self, ctx: RunContext[AgentContext]) -> dict[str, ToolsetTool[AgentContext]]:
        tools = await super().get_tools(ctx)
        if self.durable_tasks and has_tasks(self.client.server_capabilities):
            return enable_task_ownership(tools)
        return tools

    async def __aenter__(self) -> Self:
        if not self.client.is_connected():
            raise RuntimeError("The attempt-owned MCP client disconnected; the business call will not be replayed.")
        return await super().__aenter__()


type AcquireClient = Callable[[], Awaitable[Client[ClientTransport]]]
type PrepareClient = Callable[[], Awaitable[AcquireClient]]


def mcp_capability(
    connection_id: str,
    prepare_client: PrepareClient,
    *,
    tools: tuple[str, ...] | None,
    check: DispatchCheck,
    capture: Capture | None = None,
    object_ref_tools: dict[str, bool] | None = None,
    on_error: StartupErrorPolicy = "raise",
    authority: Authority = "operator",
    durable_tasks: bool = False,
    max_tools: int = MAX_TOOLS,
    effective_prefix: str | None = None,
) -> MCPServer:
    """Fresh native projections borrow one entered client from the worker attempt.

    Filtering precedes the dispatch check's catalog bound. No human input handler
    is advertised without a durable Service response channel.
    """

    async def prepare(_ctx: RunContext[AgentContext]) -> ToolsetFactory:
        acquire = await prepare_client()

        async def create_toolset() -> MCPToolset[AgentContext]:
            native = AttemptToolset(
                await acquire(),
                id=connection_id,
                max_retries=0,
                tool_error_behavior="failed",
                prefer_tasks=False,
                # Cache for this logical Harness Run. The attempt's stable Host
                # handler owns notifications; tool-list changes appear next Run.
                cache_tools=True,
                cache_resources=False,
                cache_prompts=False,
                include_instructions=True,
            )
            native.capture = capture
            native.durable_tasks = durable_tasks
            return native

        return create_toolset

    def project(native: MCPToolset[AgentContext]) -> MCP[AgentContext]:
        listed: AbstractToolset[AgentContext] = native
        if tools is not None:
            selected = frozenset(tools)
            listed = listed.filtered(lambda _ctx, tool: tool.name in selected)
        from a13n_harness.capabilities.object_store import ObjectRefToolset

        references = ObjectRefToolset(listed, object_ref_tools=object_ref_tools or {})
        local: AbstractToolset[AgentContext] = DispatchToolset(
            references, connection_id, None, check, max_tools=max_tools
        )
        if effective_prefix is not None:
            local = BoundedPrefixToolset(local, effective_prefix)
        return AppMCP(
            id=connection_id,
            # MCP accepts any AbstractToolset at runtime, not just MCPToolset.
            local=local,  # ty: ignore[invalid-argument-type]
            defer_loading=False,
        )

    return MCPServer(id=connection_id, prepare=prepare, project=project, on_error=on_error, tools=tools).with_authority(
        authority
    )
