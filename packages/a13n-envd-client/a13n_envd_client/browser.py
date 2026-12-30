"""Message framing and an accepted WebSocket adapter for the a13n.cdp.v1 tunnel."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterator
from contextlib import suppress
from typing import Never

CDP_SUBPROTOCOL = "a13n.cdp.v1"
CDP_TUNNEL_TOKEN_HEADER = "X-A13n-Tunnel-Token"
CDP_MAX_FRAME_BYTES = 256 * 1024
CDP_MAX_MESSAGE_BYTES = 32 * 1024 * 1024
_PAYLOAD_BYTES = CDP_MAX_FRAME_BYTES - 1
_WRITE_TIMEOUT = 10.0
_ASSEMBLY_TIMEOUT = 30.0
_CLOSE_TIMEOUT = 2.0


class CdpTunnelError(Exception):
    """Terminal tunnel failure with a WebSocket close code."""

    def __init__(self, close_code: int, message: str) -> None:
        self.close_code = close_code
        super().__init__(message)


def encode_cdp_message(message: str) -> Iterator[bytes]:
    """Encode one CDP text message as an ordered sequence of binary messages."""
    if len(message) > CDP_MAX_MESSAGE_BYTES:
        raise CdpTunnelError(1009, "CDP message exceeds 32 MiB")
    try:
        payload = message.encode("utf-8")
    except UnicodeEncodeError:
        raise CdpTunnelError(1007, "invalid CDP UTF-8") from None
    if not payload:
        raise CdpTunnelError(1002, "empty CDP message")
    if len(payload) > CDP_MAX_MESSAGE_BYTES:
        raise CdpTunnelError(1009, "CDP message exceeds 32 MiB")
    return (
        bytes([int(offset + _PAYLOAD_BYTES >= len(payload))]) + payload[offset : offset + _PAYLOAD_BYTES]
        for offset in range(0, len(payload), _PAYLOAD_BYTES)
    )


class CdpMessageDecoder:
    """Incrementally reassemble a single ordered CDP message at a time."""

    def __init__(self) -> None:
        self._pending = bytearray()

    @property
    def assembling(self) -> bool:
        return bool(self._pending)

    def feed(self, frame: bytes | str) -> str | None:
        """Return the full text at END, or ``None`` if more chunks are needed."""
        if not isinstance(frame, bytes) or not 2 <= len(frame) <= CDP_MAX_FRAME_BYTES:
            raise CdpTunnelError(1002, "invalid CDP binary frame")
        flags = frame[0]
        if flags not in (0, 1) or (flags == 0 and len(frame) != CDP_MAX_FRAME_BYTES):
            raise CdpTunnelError(1002, "invalid CDP chunk flags or length")
        if len(self._pending) + len(frame) - 1 > CDP_MAX_MESSAGE_BYTES:
            raise CdpTunnelError(1009, "CDP message exceeds 32 MiB")
        self._pending.extend(memoryview(frame)[1:])
        if flags == 0:
            return None
        try:
            return self._pending.decode("utf-8")
        except UnicodeDecodeError:
            raise CdpTunnelError(1007, "invalid CDP UTF-8") from None
        finally:
            self._pending.clear()

    def eof(self) -> Never:
        """Raise on EOF: a partial CDP message is never delivered."""
        partial = self.assembling
        self._pending.clear()
        raise CdpTunnelError(1006, "incomplete CDP message at EOF" if partial else "CDP tunnel reached EOF")


class CdpTunnelTransport:
    """Adapt an accepted binary WebSocket to Harness's structural BrowserCdpTransport.

    The Host owns upgrade admission and subprotocol negotiation. ``receive`` returns
    the next complete WebSocket binary or text message, or ``None`` on EOF. It may
    raise ``CdpTunnelError`` with a known peer close code. The WebSocket server owns
    control frames. Configure its message limit to admit at least CDP_MAX_FRAME_BYTES.
    The close callback must settle on cancellation. Supply ``abort_socket`` if
    cancelling a graceful close can leave the underlying connection open.
    """

    def __init__(
        self,
        *,
        receive: Callable[[], Awaitable[bytes | str | None]],
        send_bytes: Callable[[bytes], Awaitable[None]],
        close_socket: Callable[[int], Awaitable[None]],
        abort_socket: Callable[[], None] | None = None,
    ) -> None:
        self._receive = receive
        self._send_bytes = send_bytes
        self._close_socket = close_socket
        self._abort_socket = abort_socket
        self._read_lock = asyncio.Lock()
        self._write_lock = asyncio.Lock()
        self._close_code: int | None = None
        self._cancel_io: set[Callable[[], bool]] = set()
        self._close_task: asyncio.Task[None] | None = None
        self._writer: asyncio.Task[None] | None = None
        self.timeout_kind: str | None = None
        self.exception_type: str | None = None

    @property
    def connected(self) -> bool:
        return self._close_code is None

    @property
    def close_code(self) -> int | None:
        return self._close_code

    def _ensure_open(self) -> None:
        if self._close_code is not None:
            raise CdpTunnelError(self._close_code, "CDP tunnel is closed")

    async def _io[T](self, callback: Callable[[], Awaitable[T]]) -> T:
        self._ensure_open()
        task = asyncio.ensure_future(callback())
        cancel = task.cancel
        self._cancel_io.add(cancel)
        try:
            return await task
        except asyncio.CancelledError:
            self._ensure_open()
            raise
        finally:
            self._cancel_io.discard(cancel)

    async def send(self, message: str, /) -> None:
        caller = asyncio.current_task()
        cancelling_before = caller.cancelling() if caller is not None else 0
        await self._write_lock.acquire()
        writer_owns_lock = False

        async def write() -> None:
            nonlocal writer_owns_lock
            writer_owns_lock = True
            try:
                # A cancellation request can precede this task even when the
                # shield has not yet woken the caller to deliver it.
                if caller is not None and (caller.cancelling() > cancelling_before or caller.cancelled()):
                    return
                await self._write_message(message)
            finally:
                self._write_lock.release()

        def settled(task: asyncio.Task[None]) -> None:
            if self._writer is task:
                self._writer = None
            if not task.cancelled():
                task.exception()  # A cancelled request no longer collects its writer's failure.

        task = self._writer = asyncio.create_task(write())
        task.add_done_callback(settled)
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            if not writer_owns_lock:
                task.cancel()
                self._write_lock.release()
            # Once started, only the bounded writer can retire the stream; holding
            # the lock through END prevents another request interleaving its frames.
            raise

    async def _write_message(self, message: str) -> None:
        self._ensure_open()
        frames = encode_cdp_message(message)  # Invalid input before any write leaves the stream untouched.
        loop = asyncio.get_running_loop()
        message_deadline: float | None = None
        timeout_kind = "write"
        try:
            for frame in frames:
                now = loop.time()
                if message_deadline is None and frame[0] == 0:
                    message_deadline = now + _ASSEMBLY_TIMEOUT
                write_deadline = now + _WRITE_TIMEOUT
                if message_deadline is not None and message_deadline <= write_deadline:
                    write_deadline = message_deadline
                    timeout_kind = "assembly"
                async with asyncio.timeout_at(write_deadline):
                    await self._io(lambda frame=frame: self._send_bytes(frame))
        except asyncio.CancelledError:
            # The caller is shielded. Cancellation here means the writer itself
            # was interrupted and the last frame's delivery is unknown.
            await self._finish(1011)
            raise
        except CdpTunnelError as error:
            await self._finish(error.close_code, error=error)
            raise
        except Exception as error:
            await self._finish(1011, error=error, timeout_kind=timeout_kind)
            raise CdpTunnelError(1011, "CDP tunnel write failed") from None

    async def recv(self) -> str:
        async with self._read_lock:
            self._ensure_open()
            try:
                decoder = CdpMessageDecoder()
                async with asyncio.timeout(None) as deadline:
                    while True:
                        frame = await self._io(self._receive)
                        if frame is None:
                            decoder.eof()
                        message = decoder.feed(frame)
                        if message is not None:
                            return message
                        if deadline.when() is None:
                            deadline.reschedule(asyncio.get_running_loop().time() + _ASSEMBLY_TIMEOUT)
            except asyncio.CancelledError:
                await self._finish(1011)
                raise
            except CdpTunnelError as error:
                await self._finish(error.close_code, error=error)
                raise
            except Exception as error:
                await self._finish(1011, error=error, timeout_kind="assembly")
                raise CdpTunnelError(1011, "CDP tunnel read failed") from None

    async def close(self) -> None:
        await self._finish(1000)

    async def _finish(self, code: int, *, error: Exception | None = None, timeout_kind: str | None = None) -> None:
        if self._close_task is None:
            self._close_code = code
            self.exception_type = type(error).__name__ if error is not None else None
            self.timeout_kind = timeout_kind if isinstance(error, TimeoutError) else None
            for cancel in self._cancel_io:
                cancel()
            self._close_task = asyncio.create_task(self._close(1000 if code in (1005, 1006, 1015) else code))
        await asyncio.shield(self._close_task)

    async def _close(self, code: int) -> None:
        try:
            async with asyncio.timeout(_CLOSE_TIMEOUT):
                await self._close_socket(code)
        except Exception:
            if self._abort_socket is not None:
                # The WebSocket may already be closed or have lost the connection.
                with suppress(Exception):
                    self._abort_socket()
