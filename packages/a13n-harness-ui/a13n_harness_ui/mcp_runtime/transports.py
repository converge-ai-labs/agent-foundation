"""Observe transport loss and authorize SDK requests without reproducing MCP."""

from __future__ import annotations

from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import AbstractContextManager, asynccontextmanager, nullcontext
from dataclasses import replace
from typing import Any, Unpack

from fastmcp.client.transports import ClientTransport, StreamableHttpTransport
from fastmcp.client.transports.base import SessionKwargs, TransportOptions
from mcp import ClientSession
from mcp.shared.exceptions import MCPError
from mcp.shared.jsonrpc_dispatcher import JSONRPCDispatcher
from mcp.types import INVALID_REQUEST
from mcp_types.version import HANDSHAKE_PROTOCOL_VERSIONS


class ObservedTransport(ClientTransport):
    """Use the SDK2 dispatcher/session extension points; never retry a business call."""

    def __init__(
        self,
        wrapped: ClientTransport,
        on_closed: Callable[[], None],
        before_request: Callable[[Any], Awaitable[None]] | None = None,
        request_window: Callable[[Any, float | None], AbstractContextManager[None]] | None = None,
    ) -> None:
        self.wrapped = wrapped
        self.on_closed = on_closed
        self.before_request = before_request
        self.request_window = request_window
        self.legacy_only = wrapped.legacy_only

    @asynccontextmanager
    async def connect_session(
        self,
        *,
        transport_options: TransportOptions | None = None,
        **session_kwargs: Unpack[SessionKwargs],
    ) -> AsyncGenerator[ClientSession]:
        options = transport_options or TransportOptions()
        on_closed, before_request, wrapped = self.on_closed, self.before_request, self.wrapped
        request_window = self.request_window

        class ObservedDispatcher(JSONRPCDispatcher):
            async def run(self, *args: Any, **kwargs: Any) -> None:
                try:
                    await super().run(*args, **kwargs)
                finally:
                    on_closed()

        class ObservedSession(options.session_class):  # ty: ignore[unsupported-base]  # Preserve the transport-provided session class.
            def __init__(self, read_stream: Any, write_stream: Any, **kwargs: Any) -> None:
                super().__init__(dispatcher=ObservedDispatcher(read_stream, write_stream), **kwargs)

            async def send_request(
                self,
                request: Any,
                result_type: Any,
                request_read_timeout_seconds: float | None = None,
                *args: Any,
                **kwargs: Any,
            ) -> Any:
                if before_request is not None:
                    await before_request(request)
                try:
                    with request_window(request, request_read_timeout_seconds) if request_window else nullcontext():
                        return await super().send_request(
                            request, result_type, request_read_timeout_seconds, *args, **kwargs
                        )
                except MCPError as exc:
                    # Session termination exists only in the handshake era. A modern
                    # stateless 404, per-request interruption or business error is not
                    # evidence that the owning client generation has been lost.
                    if (
                        self.protocol_version in HANDSHAKE_PROTOCOL_VERSIONS
                        and isinstance(wrapped, StreamableHttpTransport)
                        and wrapped.get_session_id() is not None
                        and exc.error.code == INVALID_REQUEST
                        and exc.error.message == "Session terminated"
                    ):
                        on_closed()
                    raise

        async with wrapped.connect_session(
            transport_options=replace(options, session_class=ObservedSession), **session_kwargs
        ) as session:
            yield session

    async def close(self) -> None:
        await self.wrapped.close()

    def get_session_id(self) -> str | None:
        return self.wrapped.get_session_id()
