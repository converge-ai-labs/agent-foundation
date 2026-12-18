"""Live JPEG screen records over the Session's EIP reader data plane."""

from __future__ import annotations

import asyncio
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from struct import Struct
from typing import Self

from a13n_envd_client.eip.v1 import (
    EIP_TRANSFER_WINDOW_CHUNKS,
    ComputerCloseScreenStreamParams,
    ComputerOpenScreenStreamParams,
    ComputerOpenScreenStreamResult,
    DataFrame,
    DataFrameKind,
    DataResetStatus,
    EIPCallContext,
    EIPClient,
)
from a13n_envd_client.errors import EIPProtocolError, EIPRequestTimeoutError
from a13n_envd_client.file_transfer import _await_shared_cleanup, _expect_frame, _ignore_cleanup_failure, _peer_reset
from a13n_envd_client.requester import SessionRequester, TransferChannel

_HEADER = Struct("!4sQqIII")
_MAX_JPEG_BYTES = 4 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class ScreenFrame:
    """One JPEG frame; dimensions describe the encoded pixels."""

    sequence: int
    captured_at_ms: int
    width: int
    height: int
    jpeg: bytes


class _FrameDecoder:
    def __init__(self) -> None:
        self.buffer = bytearray()
        self._next_sequence = 1

    def pop(self) -> ScreenFrame | None:
        if len(self.buffer) < _HEADER.size:
            return None
        magic, sequence, captured_at_ms, width, height, length = _HEADER.unpack_from(self.buffer)
        if (
            magic != b"ESF1"
            or sequence != self._next_sequence
            or not 1 <= width <= 2048
            or not 1 <= height <= 2048
            or not 1 <= length <= _MAX_JPEG_BYTES
        ):
            raise EIPProtocolError("invalid EIP screen frame header")
        end = _HEADER.size + length
        if len(self.buffer) < end:
            return None
        jpeg = bytes(memoryview(self.buffer)[_HEADER.size : end])
        del self.buffer[:end]
        self._next_sequence += 1
        return ScreenFrame(sequence, captured_at_ms, width, height, jpeg)


class EIPScreenStream:
    """A single-consumer async iterator, scoped to the open stream context."""

    def __init__(
        self, requester: SessionRequester, channel: TransferChannel, opened: ComputerOpenScreenStreamResult
    ) -> None:
        self.opened = opened
        self._requester = requester
        self._channel = channel
        self._decoder = _FrameDecoder()
        self._received = 0
        self._credited = 0
        self._ended = False

    def __aiter__(self) -> Self:
        return self

    async def __anext__(self) -> ScreenFrame:
        if self._ended:
            raise StopAsyncIteration
        channel = self._channel
        while (record := self._decoder.pop()) is None:
            # Credit a chunk only once its bytes have entered the bounded parser
            # and the caller requests another frame (or a frame needs more bytes).
            if self._received != self._credited:
                await self._requester.send_data_frame(
                    channel,
                    DataFrame(
                        kind=DataFrameKind.CREDIT,
                        session_id=channel.session_id,
                        handle=channel.handle,
                        offset=self._received,
                    ),
                )
                self._credited = self._received
            frame = await channel.receive()
            if frame.kind is DataFrameKind.RESET:
                raise _peer_reset("screen stream", frame)
            if frame.offset != self._received:
                raise EIPProtocolError("screen stream data offset is not contiguous")
            if frame.kind is DataFrameKind.END:
                if self._decoder.buffer:
                    raise EIPProtocolError("screen stream ended inside a frame record")
                self._ended = True
                raise StopAsyncIteration
            if frame.kind is not DataFrameKind.CHUNK:
                raise EIPProtocolError(f"unexpected {frame.kind.name} on a screen stream")
            self._decoder.buffer.extend(frame.payload)
            self._received += len(frame.payload)
        return record

    async def _reset(self) -> None:
        self._ended = True
        self._decoder.buffer.clear()
        if self._requester.is_finished:
            return
        channel = self._channel
        if channel.peer_reset_received:
            self._requester.unregister_transfer(channel)
            return
        await self._requester.reset_transfer(
            channel,
            DataFrame(
                kind=DataFrameKind.RESET,
                session_id=channel.session_id,
                handle=channel.handle,
                offset=self._received,
                reset_status=DataResetStatus.CANCELLED,
            ),
        )
        await self._requester.wait_transfer_retired(channel)


@asynccontextmanager
async def _open_screen_stream(
    requester: SessionRequester, client: EIPClient, params: ComputerOpenScreenStreamParams
) -> AsyncIterator[EIPScreenStream]:
    # Own the open result even when cancellation arrives before its reply.
    opening = asyncio.create_task(client.computer_open_screen_stream(params), name="eip-screen-open")
    stream: EIPScreenStream | None = None

    async def close() -> None:
        try:
            if stream is not None:
                await stream._reset()
                return
        except Exception:
            # A control close can still work after HTTP transfer connection loss.
            pass
        try:
            opened = await opening
        except EIPRequestTimeoutError:
            # The requester retires any handle from a reply that arrives late.
            return
        await client.computer_close_screen_stream(
            ComputerCloseScreenStreamParams(
                context=EIPCallContext(operation_id=f"op-{secrets.token_hex(8)}"), reader=opened.reader
            )
        )

    try:
        opened = await asyncio.shield(opening)
        channel = requester.register_transfer(
            opened.reader.root, direction="screen", inbound_frames=EIP_TRANSFER_WINDOW_CHUNKS + 1
        )
        stream = EIPScreenStream(requester, channel, opened)
        await requester.send_data_frame(
            channel, DataFrame(kind=DataFrameKind.ATTACH, session_id=channel.session_id, handle=channel.handle)
        )
        _expect_frame(await channel.receive(), DataFrameKind.ATTACHED, offset=0)
        yield stream
    except BaseException:
        await _ignore_cleanup_failure(close())
        raise
    else:
        await _await_shared_cleanup(asyncio.create_task(close(), name="eip-screen-reset"))
