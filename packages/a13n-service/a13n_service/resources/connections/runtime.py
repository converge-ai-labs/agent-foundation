"""What a worker calls for a run's connections: resolve in its short session, then open outside any session.

Opening yields one Harness capability per selected connection for the run's agent definition: a
native `MCP` whose caller headers are the run's frozen copy of its thread's `mcp_headers` for that
connection, or a toolset over the connector account. Before every tool call the connection must still be
enabled and ready, and the worker's `DispatchCheck` must pass; otherwise the call is never sent.
"""

from collections.abc import AsyncGenerator, Callable, Collection, Mapping, Sequence
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from functools import partial

import anyio
from a13n_harness import AgentContext, RequestContext
from a13n_harness.providers.endpoint_policy import EndpointPolicy
from fastmcp import Client
from fastmcp.client.transports import ClientTransport
from mcp.types import Tool
from pydantic_ai._run_context import set_current_run_context
from pydantic_ai.capabilities import AbstractCapability, Toolset
from pydantic_ai.exceptions import ToolFailed
from pydantic_ai.mcp import MCPAppToolResult
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from a13n_service.app_plugins import AppActivation
from a13n_service.infra.crypto import KeyRing
from a13n_service.infra.db import Storage, short_session
from a13n_service.infra.errors import conflict
from a13n_service.providers.registry import Registry
from a13n_service.providers.tools import DISCOVERY_MAX_TOOLS, MAX_TOOLS, DispatchCheck, ToolDispatch
from a13n_service.providers.tools.connectors import connector_toolset, list_connector_tools
from a13n_service.providers.tools.mcp import AcquireClient, PrepareClient, mcp_capability, mcp_client
from a13n_service.resources.connections.access import McpConnection, ResolvedConnection, resolve_connection
from a13n_service.resources.connections.account import open_account
from a13n_service.resources.connections.discovery import cache_tools, cached_tools
from a13n_service.resources.connections.oauth import McpAuthentication
from a13n_service.resources.connections.schemas import ConnectionSelection, exposed_tools
from a13n_service.resources.connections.service import check_caller_headers
from a13n_service.resources.connections.tables import ConnectionRow
from a13n_service.settings import Providers
from a13n_service.tenancy.authorize import ExecutionAuthority, Principal, WorkspaceScope


@dataclass(frozen=True, slots=True)
class SelectedConnection:
    connection: ResolvedConnection
    # The agent's tools that the connection still exposes; None is everything an MCP server lists.
    tools: tuple[str, ...] | None
    # The run's frozen caller headers for this connection; empty for connectors.
    caller_headers: Mapping[str, str]
    selection: ConnectionSelection | None = None
    # Direct model exposure stays within MAX_TOOLS; Tool-Search-discovered connections allow DISCOVERY_MAX_TOOLS.
    max_tools: int = MAX_TOOLS
    effective_prefix: str | None = None


async def resolve_connections(
    session: AsyncSession,
    actor: Principal,
    scope: WorkspaceScope,
    selections: Sequence[ConnectionSelection],
    mcp_headers: Mapping[str, Mapping[str, str]],
    *,
    authority: ExecutionAuthority,
    discovered: Collection[str] = (),
    tool_prefixes: Mapping[str, str] | None = None,
    registry: Registry | None = None,
    activation: AppActivation | None = None,
) -> tuple[SelectedConnection, ...]:
    """Each selected connection, enabled, ready and usable under the run's authority; no external I/O."""
    selected: list[SelectedConnection] = []
    for selection in selections:
        connection = await resolve_connection(
            session,
            actor,
            scope,
            selection.connection_id,
            verb="run",
            authority=authority,
            registry=registry,
            activation=activation,
        )
        if connection.status != "ready":
            raise conflict("connection", connection.id, connection.status)
        headers: dict[str, str] = {}
        if isinstance(connection, McpConnection):
            headers = dict(mcp_headers.get(connection.id, {}))
            # Rechecked at use: the connection's headers may have changed since the thread was written.
            check_caller_headers(connection.id, connection.config, headers)
        exposed = exposed_tools(connection.config)
        tools = selection.tools
        if tools is None:
            tools = exposed
        elif exposed is not None:
            tools = tuple(name for name in tools if name in exposed)
        max_tools = DISCOVERY_MAX_TOOLS if selection.connection_id in discovered else MAX_TOOLS
        prefix = tool_prefixes.get(connection.id) if tool_prefixes is not None else None
        selected.append(
            SelectedConnection(connection, tools, headers, selection, max_tools=max_tools, effective_prefix=prefix)
        )
    return tuple(selected)


@asynccontextmanager
async def open_connections(
    connections: Sequence[SelectedConnection],
    check: DispatchCheck,
    *,
    storage: Storage,
    redis: Redis,
    keys: KeyRing,
    registry: Registry,
    policy: EndpointPolicy,
    settings: Providers,
    capture: Callable[[SelectedConnection, AgentContext, str, Tool, MCPAppToolResult], None] | None = None,
    request_context: RequestContext | None = None,
) -> AsyncGenerator[tuple[AbstractCapability[AgentContext], ...]]:
    """One worker attempt owns lazily entered clients; native Runs borrow fresh projections."""
    async with AsyncExitStack() as stack:

        def client_source(connection: McpConnection, headers: Mapping[str, str]) -> PrepareClient:
            # One closure per authorized selection/definition use, never a URL-wide
            # pool or mutable caller-header map shared with another Agent.
            lock = anyio.Lock()
            entered: Client[ClientTransport] | None = None

            prepared: Client[ClientTransport] | None = None
            authentication: McpAuthentication | None = None

            async def prepare() -> AcquireClient:
                nonlocal prepared, authentication
                async with lock:
                    if authentication is None:
                        authentication = McpAuthentication(
                            connection, storage=storage, keys=keys, policy=policy, settings=settings
                        )
                    # Each logical Run preflights credentials outside isolation,
                    # even when an earlier Run already prepared the HTTP client.
                    await authentication.prepare()
                    if prepared is None:
                        http = await stack.enter_async_context(authentication.open_client())
                        if (
                            request_context is not None
                            and settings.forward_mcp_context_headers
                            and connection.config.forward_context_headers
                        ):
                            http.headers.update(
                                {
                                    name: value
                                    for name, value in request_context.headers.items()
                                    if name not in connection.config.headers
                                }
                            )
                        http.headers.update(headers)
                        prepared = mcp_client(
                            connection.config.url,
                            connection.id,
                            http,
                            timeout=settings.tool_call_seconds,
                            apps=capture is not None,
                            durable_tasks=connection.config.durable_tasks,
                        )
                return acquire

            async def acquire() -> Client[ClientTransport]:
                nonlocal entered
                async with lock:
                    if entered is None:
                        assert prepared is not None
                        with set_current_run_context(None):
                            entered = await stack.enter_async_context(prepared)
                    # A ready client that disconnected is never reopened here.
                    return entered

            return prepare

        capabilities: list[AbstractCapability[AgentContext]] = []
        for selected in connections:
            connection = selected.connection
            checked = _checked(storage, connection.id, connection.version, check)
            if isinstance(connection, McpConnection):
                capabilities.append(
                    mcp_capability(
                        connection.id,
                        client_source(connection, selected.caller_headers),
                        tools=selected.tools,
                        object_ref_tools=dict(connection.config.object_ref_tools),
                        on_error=connection.config.on_error,
                        authority=connection.config.authority,
                        durable_tasks=connection.config.durable_tasks,
                        check=checked,
                        capture=partial(capture, selected) if capture is not None else None,
                        max_tools=selected.max_tools,
                        effective_prefix=selected.effective_prefix,
                    )
                )
                continue
            account = await stack.enter_async_context(
                open_account(
                    connection,
                    keys=keys,
                    registry=registry,
                    policy=policy,
                    settings=settings,
                    timeout=settings.tool_call_seconds,
                )
            )
            tools = await cached_tools(redis, connection)
            if tools is None:
                tools = await list_connector_tools(account)
                await cache_tools(redis, connection, tools, ttl=settings.discovery_ttl)
            chosen = [tool for tool in tools if selected.tools is None or tool.name in selected.tools]
            toolset = connector_toolset(
                connection.id,
                connection.provider.id,
                account,
                chosen,
                check=checked,
                timeout=settings.tool_call_seconds,
                max_tools=selected.max_tools,
                effective_prefix=selected.effective_prefix,
            )
            capabilities.append(Toolset(toolset))
        yield tuple(capabilities)


def _checked(storage: Storage, connection_id: str, version: int, check: DispatchCheck) -> DispatchCheck:
    async def live(dispatch: ToolDispatch) -> None:
        async with short_session(storage) as session:
            usable = await session.scalar(
                select(ConnectionRow.id).where(
                    ConnectionRow.id == connection_id,
                    ConnectionRow.version == version,
                    ConnectionRow.enabled,
                    ConnectionRow.status == "ready",
                )
            )
        if usable is None:
            raise ToolFailed("The connection changed, was disabled, or needs reauthorization; the call was not sent.")
        await check(dispatch)

    return live
