"""Run-fresh MCP reconstruction from credential-reference-only recipes."""

from __future__ import annotations

import os
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Any

import httpx2
from a13n_harness.configuration import RunConfiguration
from a13n_harness.context import AgentContext
from a13n_harness.errors import RunError
from a13n_harness.http import outbound_tls_verify
from a13n_harness.mcp import (
    InitializationRetryClient,
    MCPServer,
    ToolsetFactory,
    raise_initialization_status,
)
from a13n_harness.mcp_tasks import has_tasks, supervise_mcp_task, task_server_id, task_value
from a13n_harness.providers.http_transport import EnvironmentProxyClient, GuardedHTTPTransport
from a13n_harness.tool_execution import StoredToolExecution
from a13n_harness.tools.prefix import BoundedPrefixToolset
from anyio import CancelScope, to_thread
from fastmcp.client.transports import ClientTransport, StdioTransport, StreamableHttpTransport
from pydantic_ai import RunContext
from pydantic_ai.capabilities import MCP
from pydantic_ai.exceptions import ToolFailed
from pydantic_ai.mcp import MCPToolset
from pydantic_ai.toolsets import AbstractToolset, ToolsetTool, WrapperToolset

from a13n_harness_ui.composition.mcp_presentation import McpPresentation
from a13n_harness_ui.composition.models import ResolvedMcpRecipe, ResolvedRunComposition
from a13n_harness_ui.configuration.loader import read_mcp_file_values
from a13n_harness_ui.configuration.models import (
    EnvironmentVariableSource,
    McpCommandTransport,
    McpFileValueSource,
    McpPrivateValueSource,
    McpRemoteTransport,
    McpValueSource,
    default_ui_run_configuration,
)
from a13n_harness_ui.errors import ConfigurationError
from a13n_harness_ui.mcp_apps.connections import AppMCP, AppToolset, Connections
from a13n_harness_ui.mcp_oauth.models import OAuthError
from a13n_harness_ui.mcp_oauth.service import McpOAuth
from a13n_harness_ui.mcp_runtime import connections as mcp_runtime_connections
from a13n_harness_ui.mcp_runtime.connections import Connections as HostConnections
from a13n_harness_ui.mcp_runtime.connections import HostClient, Operation
from a13n_harness_ui.mcp_runtime.projection import HostToolset


class HarnessUiMCP(MCPServer):
    """Inert definition capability that creates one MCP client per logical Run."""

    def __init__(
        self,
        recipe: ResolvedMcpRecipe,
        *,
        configuration_root: Path | None = None,
        apps: Connections | None = None,
        connections: HostConnections | None = None,
        private_values: Callable[[McpPrivateValueSource], Awaitable[str]] | None = None,
        operation_guard: Callable[[], Awaitable[None]] | None = None,
        oauth: McpOAuth | None = None,
        presentation: McpPresentation | None = None,
    ) -> None:
        if not isinstance(recipe, ResolvedMcpRecipe):
            raise TypeError("recipe must be a ResolvedMcpRecipe")
        self._recipe = recipe.model_copy(deep=True)
        self._resolved_prefix = presentation.prefix if presentation is not None else recipe.tool_prefix
        self._oauth = oauth
        self._configuration_root = configuration_root
        self._private_values = private_values
        self._operation_guard = operation_guard
        self._apps = apps
        self._connections = apps or connections
        super().__init__(
            id=recipe.server_id,
            prepare=self._prepare_toolset,
            project=self._project_toolset,
            on_error=recipe.on_error,
            tools=recipe.tools,
        )

    async def _prepare_toolset(self, ctx: RunContext[AgentContext]) -> ToolsetFactory:
        client_transport, effective_recipe, init_timeout = await prepare_mcp_transport(
            self._recipe,
            self._configuration_root,
            configuration=ctx.deps.configuration,
            private_values=self._private_values,
            oauth=self._oauth,
        )
        return partial(
            self._start_toolset,
            ctx,
            f"a13n.ui.mcp.{self._recipe.server_id}",
            client_transport,
            effective_recipe,
            init_timeout,
        )

    def _project_toolset(self, toolset: MCPToolset[AgentContext]) -> MCP[AgentContext]:
        from a13n_harness.capabilities.object_store import ObjectRefToolset

        references = ObjectRefToolset(toolset, object_ref_tools=dict(self._recipe.object_ref_tools))
        local: AbstractToolset[AgentContext] = (
            _GuardedToolset(references, self._operation_guard) if self._operation_guard is not None else references
        )
        if self._recipe.tools is not None:
            selected = frozenset(self._recipe.tools)
            local = local.filtered(lambda _, tool: tool.name in selected)
        if self._resolved_prefix is not None:
            local = BoundedPrefixToolset(local, self._resolved_prefix)
        capability = AppMCP if self._apps is not None else MCP[AgentContext]
        return capability(
            id=self._recipe.server_id,
            native=False,
            # MCP accepts any AbstractToolset at runtime, not just MCPToolset.
            local=local,  # ty: ignore[invalid-argument-type]
        )

    async def _start_toolset(
        self,
        ctx: RunContext[AgentContext],
        cache_id: str,
        client_transport: ClientTransport,
        effective_recipe: str,
        init_timeout: float,
    ) -> MCPToolset[AgentContext]:
        if self._connections is not None and (self._recipe.host_owned or self._apps is not None):
            connection = await self._connections.acquire(
                ctx.deps.thread_id,
                self._recipe.server_id,
                # Effective credentials are compared only in process memory, never persisted.
                effective_recipe,
                client_transport,
                binding=self._recipe.binding_key(apps=self._apps is not None),
                # New logical Runs can replace closed generations; existing Run
                # projections and App Views keep their original connection.
                activate=True,
                protocol=self._recipe.protocol,
                init_timeout=init_timeout,
                client_factory=None if self._apps is not None else HostClient,
                extensions=None if self._apps is not None else (),
                roots_transport=self._recipe.transport if self._recipe.roots_enabled else None,
            )
            return AppToolset(connection, self._apps.captures) if self._apps is not None else HostToolset(connection)
        if self._connections is not None and (
            self._recipe.roots_enabled or self._connections.input_handler is not None
        ):
            connection = self._connections.run_connection(
                ctx.deps.thread_id,
                self._recipe.server_id,
                effective_recipe,
                client_transport,
                binding=self._recipe.binding_key(apps=False),
                protocol=self._recipe.protocol,
                init_timeout=init_timeout,
                roots_transport=self._recipe.transport if self._recipe.roots_enabled else None,
            )
            # Logical-Run cleanup spans internal Agent attempts, but never retains
            # a default Run-local client beyond the enclosing Harness Run.
            ctx.deps._register_run_cleanup(cache_id, partial(self._connections.close_run_connection, connection))
            await connection.start()
            return HostToolset(connection)
        client = InitializationRetryClient(
            client_transport,
            mode=self._recipe.protocol,
            init_timeout=init_timeout,
            timeout=mcp_runtime_connections.DEFAULT_REQUEST_TIMEOUT_SECONDS,
        )
        return MCPToolset(client, id=self._recipe.server_id, include_instructions=True)


async def recover_mcp_task(
    connections: HostConnections,
    configuration_root: Path | None,
    oauth: McpOAuth,
    composition: ResolvedRunComposition,
    execution: StoredToolExecution,
) -> Any:
    state = execution.mcp_task
    assert state is not None
    recipe = next(
        (
            item
            for item in composition.root.mcp_servers
            if item.server_id == state.connection_id
            and state.server_id
            in {task_server_id(item.binding_key(apps=False)), task_server_id(item.binding_key(apps=True))}
        ),
        None,
    )
    if recipe is None:
        raise ToolFailed("The originating MCP task binding is unavailable.")
    transport, effective, timeout = await prepare_mcp_transport(
        recipe,
        configuration_root,
        configuration=composition.run_configuration,
        oauth=oauth,
    )
    connection = connections.run_connection(
        execution.record.thread_id,
        recipe.server_id,
        effective,
        transport,
        binding=recipe.binding_key(),
        protocol=recipe.protocol,
        init_timeout=timeout,
        roots_transport=recipe.transport if recipe.roots_enabled else None,
    )
    try:
        await connection.start()
        if not has_tasks(connection.client.server_capabilities):
            raise ToolFailed("The originating MCP server no longer supports Tasks.")
        async with connection.operation(
            operation=Operation(run_id=execution.record.run_id, tool_call_id=execution.record.tool_call_id)
        ):
            return task_value(
                await supervise_mcp_task(connection.client.session, state, input_handler=connection.task_inputs)
            )
    finally:
        with CancelScope(shield=True):
            await connections.close_run_connection(connection)


@dataclass
class _GuardedToolset(WrapperToolset[AgentContext]):
    guard: Callable[[], Awaitable[None]]

    async def get_tools(self, ctx: RunContext[AgentContext]) -> dict[str, ToolsetTool[AgentContext]]:
        await self.guard()
        return await self.wrapped.get_tools(ctx)

    async def call_tool(
        self, name: str, tool_args: dict[str, Any], ctx: RunContext[AgentContext], tool: ToolsetTool[AgentContext]
    ) -> Any:
        await self.guard()
        return await self.wrapped.call_tool(name, tool_args, ctx, tool)


async def prepare_mcp_transport(
    recipe: ResolvedMcpRecipe,
    configuration_root: Path | None,
    *,
    configuration: RunConfiguration | None = None,
    private_values: Callable[[McpPrivateValueSource], Awaitable[str]] | None = None,
    oauth: McpOAuth | None = None,
) -> tuple[ClientTransport, str, float]:
    """Resolve current credentials for a fresh Run or App operation; never persist the comparison value."""
    transport = recipe.transport
    configuration = configuration or default_ui_run_configuration()
    if isinstance(transport, McpRemoteTransport):
        configuration.authorize_url(transport.url)
        values = await resolve_mcp_values(transport.headers, configuration_root, private_values=private_values)
        auth = None
        if transport.oauth is not None:
            if oauth is None or recipe.oauth_binding is None:
                raise OAuthError(
                    "The captured MCP OAuth account is unavailable; start a new Run.", code="mcp_oauth_login_required"
                )
            # Resolve the initial account/token before entering startup isolation.
            # Later requests keep the ordinary live refresh and origin checks.
            await oauth.access_token(recipe.oauth_binding)
            auth = oauth.auth(recipe.oauth_binding, transport.url)
        client_transport = StreamableHttpTransport(
            transport.url,
            auth=auth,
            headers=values or None,
            httpx_client_factory=partial(_no_redirect_client, configuration=configuration),
        )
        init_timeout = transport.init_timeout_seconds or (30 if recipe.host_owned or recipe.apps_enabled else 5)
    elif isinstance(transport, McpCommandTransport):
        values = await resolve_mcp_values(transport.environment, configuration_root, private_values=private_values)
        client_transport = StdioTransport(
            command=transport.command, args=list(transport.arguments), env=values or None, keep_alive=False
        )
        init_timeout = 30
    else:
        raise TypeError("unsupported MCP transport")
    # Selection provenance does not change the live server binding.
    return (
        client_transport,
        repr(
            (
                transport.model_dump(),
                recipe.oauth_binding.model_dump() if recipe.oauth_binding else None,
                values,
                configuration.model_dump(mode="json"),
                recipe.protocol,
                recipe.apps_enabled,
                recipe.roots_enabled,
            )
        ),
        init_timeout,
    )


async def resolve_mcp_values(
    values: dict[str, McpValueSource],
    configuration_root: Path | None,
    *,
    private_values: Callable[[McpPrivateValueSource], Awaitable[str]] | None = None,
) -> dict[str, str]:
    """Resolve values once per Run, without adding secret bytes to its recipe."""
    files: dict[tuple[str, str], list[McpFileValueSource]] = {}
    for source in values.values():
        if isinstance(source, McpFileValueSource):
            files.setdefault((source.file, source.source_digest), []).append(source)
    literals: dict[tuple[str, str, tuple[str, ...]], str] = {}
    for (file, digest), sources in files.items():
        if configuration_root is None:
            raise RunError(
                "MCP literal values require the selected configuration directory.", code="runtime_credential_missing"
            )
        try:
            resolved = await to_thread.run_sync(read_mcp_file_values, configuration_root, tuple(sources))
        except (ConfigurationError, KeyError, TypeError) as exc:
            code = exc.code if isinstance(exc, ConfigurationError) else "mcp_source_invalid"
            error = RunError(
                "The captured MCP value source is unavailable or changed; reload configuration for a new Run.",
                code=code,
            )
        else:
            literals.update({(file, digest, path): value for path, value in resolved.items()})
            continue
        raise error
    result = {}
    for name, source in values.items():
        if isinstance(source, EnvironmentVariableSource):
            result[name] = _required_environment(source.env, purpose="MCP value")
        elif isinstance(source, McpPrivateValueSource):
            if private_values is None:
                raise RunError(
                    "Private MCP credentials are unavailable in this execution.", code="runtime_credential_missing"
                )
            result[name] = await private_values(source)
        else:
            template = literals[(source.file, source.source_digest, source.path)]
            result[name] = re.sub(
                r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}",
                lambda match: _required_environment(match[1], purpose="MCP value"),
                template,
            )
    return result


def _no_redirect_client(
    headers: dict[str, str] | None = None,
    timeout: httpx2.Timeout | None = None,
    auth: httpx2.Auth | None = None,
    *,
    follow_redirects: bool = False,
    configuration: RunConfiguration | None = None,
) -> httpx2.AsyncClient:
    """Accept the transport factory contract while retaining Host redirect policy."""
    del follow_redirects
    configuration = configuration or default_ui_run_configuration()

    async def authorize(request: httpx2.Request) -> None:
        configuration.authorize_url(str(request.url))

    verify = outbound_tls_verify()
    return EnvironmentProxyClient(
        GuardedHTTPTransport(configuration.private_network_access, verify=verify),
        verify=verify,
        headers=headers,
        timeout=timeout,
        auth=auth,
        follow_redirects=False,
        event_hooks={"request": [authorize], "response": [raise_initialization_status]},
        # Configuration allows plaintext only to literal loopback. Keep that
        # request local even when the process has an HTTP/ALL proxy configured.
        mounts={"http://": None},
    )


def _required_environment(name: str, *, purpose: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise RunError(
            f"A required {purpose} source is unavailable: environment variable {name!r} is missing or empty. "
            "Set it in the Harness UI process environment or update the MCP configuration.",
            code="runtime_credential_missing",
            details={"environment_variable": name},
        )
    return value


__all__ = ["HarnessUiMCP"]
