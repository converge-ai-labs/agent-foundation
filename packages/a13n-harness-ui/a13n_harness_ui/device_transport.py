"""ASGI adapter for an authenticated reverse EIP Device carrier."""

from __future__ import annotations

from typing import TYPE_CHECKING

from anyio import Event
from starlette.websockets import WebSocket, WebSocketDisconnect, WebSocketState

if TYPE_CHECKING:
    from a13n_envd_client.browser import CdpTunnelTransport


class DeviceWebSocket:
    subprotocol = "eip.v1"

    def __init__(self, socket: WebSocket) -> None:
        self._socket = socket
        self._closed = Event()
        self.close_code: int | None = None

    def cdp_transport(self) -> CdpTunnelTransport:
        from a13n_envd_client.browser import CdpTunnelError, CdpTunnelTransport

        async def receive() -> str | bytes | None:
            try:
                return await self.recv()
            except EOFError:
                if self.close_code is not None:
                    raise CdpTunnelError(self.close_code, "Device browser tunnel disconnected") from None
                return None

        async def send(message: bytes) -> None:
            try:
                await self.send(message)
            except EOFError:
                raise CdpTunnelError(self.close_code or 1006, "Device browser tunnel disconnected") from None

        # The WebUI uses Uvicorn's websockets-sansio: ASGI close writes the
        # close frame and closes the TCP transport without a peer round trip.
        return CdpTunnelTransport(receive=receive, send_bytes=send, close_socket=self.close)

    async def send(self, message: str | bytes) -> None:
        try:
            if isinstance(message, str):
                await self._socket.send_text(message)
            else:
                await self._socket.send_bytes(message)
        except (WebSocketDisconnect, OSError) as error:
            if isinstance(error, WebSocketDisconnect):
                self.close_code = error.code
            self._closed.set()
            raise EOFError("Device disconnected") from error

    async def recv(self) -> str | bytes:
        try:
            message = await self._socket.receive()
        except (WebSocketDisconnect, OSError) as error:
            if isinstance(error, WebSocketDisconnect):
                self.close_code = error.code
            self._closed.set()
            raise EOFError("Device disconnected") from error
        if message["type"] == "websocket.disconnect":
            self.close_code = message.get("code")
            self._closed.set()
            raise EOFError("Device disconnected")
        value = message.get("text") if message.get("text") is not None else message.get("bytes")
        if not isinstance(value, str | bytes):
            raise OSError("Unsupported Device frame")
        return value

    async def close(self, code: int = 1000, reason: str = "") -> None:
        if self._closed.is_set():
            return
        self._closed.set()
        if self._socket.application_state is not WebSocketState.DISCONNECTED:
            await self._socket.close(code=code, reason=reason)

    async def wait_closed(self) -> None:
        await self._closed.wait()
