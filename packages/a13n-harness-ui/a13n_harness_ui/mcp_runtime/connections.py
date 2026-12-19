"""Process-local MCP registry, independent of an Agent Run or browser View."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextvars import ContextVar
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol

from a13n_harness.mcp_inputs import McpInputResponse, McpTaskInputRequest

from a13n_harness_ui.configuration.models import McpServerResource, McpTransport, mcp_roots_enabled

if TYPE_CHECKING:
    from fastmcp.client.elicitation import ElicitResult
    from fastmcp.client.transports import ClientTransport
    from mcp.client.extension import ClientExtension
    from mcp.types import ElicitRequestParams

    from ._connection import Connection, HostClient


DEFAULT_REQUEST_TIMEOUT_SECONDS = 60


@dataclass(frozen=True)
class Operation:
    run_id: str | None = None
    tool_call_id: str | None = None
    view_id: str | None = None


operation_context: ContextVar[Operation | None] = ContextVar("mcp_operation", default=None)


class InputHandler(Protocol):
    async def __call__(
        self,
        connection: Connection,
        operation: Operation,
        params: ElicitRequestParams,
        *,
        upstream: float | None = None,
    ) -> ElicitResult[Any]: ...

    async def collect(
        self, connection: Connection, operation: Operation, prompt: McpTaskInputRequest
    ) -> McpInputResponse: ...


type LocalRootsForThread = Callable[[str], Awaitable[tuple[str, ...]]]


@dataclass(frozen=True)
class ThreadRoots:
    paths: Callable[[], Awaitable[tuple[str, ...]]]
    enabled: Callable[[], bool]


def __getattr__(name: str) -> Any:
    if name in {"Connection", "HostClient"}:
        from . import _connection

        return getattr(_connection, name)
    raise AttributeError(name)


class Connections:
    """Host client registry, with no idle or viewer-based eviction."""

    def __init__(
        self,
        *,
        client_factory: type[HostClient] | None = None,
        extensions: Sequence[ClientExtension] = (),
        input_handler: InputHandler | None = None,
        local_roots_for_thread: LocalRootsForThread | None = None,
        cleanup_timeout_seconds: float = 10,
    ) -> None:
        self._cleanup_timeout = cleanup_timeout_seconds
        self._connections: dict[tuple[str, str], Connection] = {}
        self._lock = asyncio.Lock()
        self._retired: set[Connection] = set()
        self._run_connections: set[Connection] = set()
        self._local_roots_for_thread = local_roots_for_thread
        self._roots_transports: dict[str, McpTransport] = {}
        self._closed = False
        self._client_factory, self._extensions, self._input_handler = client_factory, extensions, input_handler

    @property
    def cleanup_timeout_seconds(self) -> float:
        return self._cleanup_timeout

    @property
    def input_handler(self) -> InputHandler | None:
        return self._input_handler

    async def acquire(
        self,
        thread_id: str,
        server_id: str,
        recipe: str,
        transport: ClientTransport,
        *,
        binding: str | None = None,
        activate: bool = False,
        protocol: str = "auto",
        init_timeout: float = 30,
        client_factory: type[HostClient] | None = None,
        extensions: Sequence[ClientExtension] | None = None,
        roots_transport: McpTransport | None = None,
    ) -> Connection:
        from ._connection import Connection, HostClient

        roots = self._roots_scope(thread_id, server_id, roots_transport) if roots_transport is not None else None
        async with self._lock:
            if self._closed:
                raise RuntimeError("MCP connection registry is closed.")
            key = (thread_id, server_id)
            existing = self._connections.get(key)
            starting = (
                existing is not None and not existing._ready.done() and not existing.retired and not existing._closed
            )
            if existing is not None and existing.recipe == recipe and (existing.connected or starting or not activate):
                if not starting:
                    existing.require_admission()
                connection = existing
            else:
                if existing is not None:
                    existing.retire()
                    self._retired = {item for item in self._retired if item._task is not None and not item._task.done()}
                    self._retired.add(existing)
                connection = Connection(
                    thread_id,
                    server_id,
                    recipe,
                    transport,
                    binding,
                    protocol=protocol,
                    init_timeout=init_timeout,
                    client_factory=client_factory or self._client_factory or HostClient,
                    extensions=self._extensions if extensions is None else extensions,
                    input_handler=self._input_handler,
                    roots=roots,
                    cleanup_timeout_seconds=self._cleanup_timeout,
                )
                self._connections[key] = connection
        await connection.start()
        connection.require_admission()
        return connection

    def run_connection(
        self,
        thread_id: str,
        server_id: str,
        recipe: str,
        transport: ClientTransport,
        *,
        binding: str | None = None,
        protocol: str,
        init_timeout: float,
        roots_transport: McpTransport | None,
    ) -> Connection:
        from ._connection import Connection

        roots = self._roots_scope(thread_id, server_id, roots_transport) if roots_transport is not None else None
        if self._closed:
            raise RuntimeError("MCP connection registry is closed.")
        connection = Connection(
            thread_id,
            server_id,
            recipe,
            transport,
            binding,
            protocol=protocol,
            init_timeout=init_timeout,
            input_handler=self._input_handler,
            roots=roots,
            cleanup_timeout_seconds=self._cleanup_timeout,
        )
        if roots is not None:
            self._run_connections.add(connection)
        return connection

    async def close_run_connection(self, connection: Connection) -> None:
        self._run_connections.discard(connection)
        await connection.close()

    def _roots_scope(self, thread_id: str, server_id: str, transport: McpTransport) -> ThreadRoots:
        async def paths() -> tuple[str, ...]:
            return await self._local_roots_for_thread(thread_id) if self._local_roots_for_thread is not None else ()

        def enabled() -> bool:
            return self._roots_transports.get(server_id) == transport

        return ThreadRoots(paths, enabled)

    def update_roots_configuration(self, servers: Mapping[str, McpServerResource]) -> None:
        # Revoke disclosure to already-open sessions when the transport changes or opts out.
        self._roots_transports = {
            key: server.transport
            for key, server in servers.items()
            if mcp_roots_enabled(server.transport, server.expose_roots)
        }

    def root_thread_ids(self) -> frozenset[str]:
        return frozenset(
            connection.thread_id
            for connection in (*self._connections.values(), *self._run_connections)
            if connection.connected and connection.roots is not None
        )

    async def notify_thread_roots_changed(self, thread_id: str) -> None:
        await asyncio.gather(
            *(
                connection.notify_roots_changed()
                for connection in (*self._connections.values(), *self._run_connections)
                if connection.thread_id == thread_id and connection.roots is not None
            )
        )

    def get(self, thread_id: str, server_id: str) -> Connection | None:
        return self._connections.get((thread_id, server_id))

    def current(self) -> tuple[Connection, ...]:
        return tuple(self._connections.values())

    def retain_bindings(self, bindings: set[tuple[str, str]]) -> None:
        for connection in self._connections.values():
            if connection.binding is None or (connection.server_id, connection.binding) not in bindings:
                connection.retire()

    def retain_thread_connections(self, thread_id: str, allowed: Callable[[Connection], bool]) -> None:
        for connection in self._connections.values():
            if connection.thread_id == thread_id and not allowed(connection):
                connection.retire()

    async def close_integration(self, thread_id: str, server_id: str) -> None:
        connection = self.get(thread_id, server_id)
        if connection is not None:
            await connection.close()

    async def close_thread(self, thread_id: str) -> None:
        async with self._lock:
            selected = {item for item in self._retired if item.thread_id == thread_id}
            self._retired.difference_update(selected)
            for key in tuple(self._connections):
                if key[0] == thread_id:
                    selected.add(self._connections.pop(key))
        await asyncio.gather(*(connection.close() for connection in selected))

    async def close(self) -> None:
        async with self._lock:
            self._closed = True
            selected = {*self._connections.values(), *self._retired, *self._run_connections}
            self._run_connections.clear()
            self._connections.clear()
            self._retired.clear()
        await asyncio.gather(*(connection.close() for connection in selected))
