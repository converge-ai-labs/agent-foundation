"""ASGI adapter for an authenticated reverse EIP Device carrier."""

from __future__ import annotations

from typing import TYPE_CHECKING

from a13n_logging import get_logger
from anyio import Event
from starlette.websockets import WebSocket, WebSocketDisconnect, WebSocketState

if TYPE_CHECKING:
    from a13n_envd_client.browser import CdpTunnelTransport


_LOGGER = get_logger(__name__)


class DeviceWebSocket:
    subprotocol = "eip.v1"

    def __init__(self, socket: WebSocket) -> None:
        self._socket = socket
        self._closed = Event()
        self.close_code: int | None = None
        self.close_initiator: str | None = None
        self.exception_type: str | None = None
        self._log_fields: dict[str, str | int] = {}

    def identify(self, *, device_id: str, session_id: str, generation: int) -> None:
        self._log_fields = {"device_id": device_id, "session_id": session_id, "generation": generation}

    def _settle(self, initiator: str, code: int | None, error: Exception | None = None) -> None:
        if self._closed.is_set():
            return
        self.close_code = code
        self.close_initiator = initiator
        self.exception_type = type(error).__name__ if error is not None else None
        self._closed.set()
        _LOGGER.debug(
            "device_websocket_closed",
            extra={
                **self._log_fields,
                "close_initiator": initiator,
                "close_code": code,
                "exception_type": self.exception_type,
            },
        )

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
            self._settle("transport", error.code if isinstance(error, WebSocketDisconnect) else None, error)
            raise EOFError("Device disconnected") from None

    async def recv(self) -> str | bytes:
        try:
            message = await self._socket.receive()
        except (WebSocketDisconnect, OSError) as error:
            self._settle("transport", error.code if isinstance(error, WebSocketDisconnect) else None, error)
            raise EOFError("Device disconnected") from None
        if message["type"] == "websocket.disconnect":
            code = message.get("code")
            self._settle("transport" if code in (1005, 1006, None) else "peer", code)
            raise EOFError("Device disconnected")
        value = message.get("text") if message.get("text") is not None else message.get("bytes")
        if not isinstance(value, str | bytes):
            raise OSError("Unsupported Device frame")
        return value

    async def close(self, code: int = 1000, reason: str = "") -> None:
        if self._closed.is_set():
            return
        self._settle("host", code)
        if self._socket.application_state is not WebSocketState.DISCONNECTED:
            await self._socket.close(code=code, reason=reason)

    async def wait_closed(self) -> None:
        await self._closed.wait()
