from __future__ import annotations

import asyncio
import base64
import binascii
import secrets
from dataclasses import dataclass
from typing import Protocol, Self

from a13n_envd_client.eip.v1 import (
    EIPCallContext,
    EIPClient,
    EncodedBytes,
    OutputInfo,
    OutputReadParams,
    OutputReference,
)
from a13n_envd_client.errors import EIPProtocolError


class _ProtocolCloser(Protocol):
    async def close_for_protocol_error(self, error: EIPProtocolError) -> None: ...


@dataclass(frozen=True, slots=True)
class EIPOutputPage:
    """One contiguous page returned by ``output.read``."""

    start_offset: int
    next_offset: int
    data: bytes
    output: OutputInfo
    eof: bool


class EIPOutputReader:
    """Stateful pager for one immutable EIP output reference."""

    def __init__(
        self,
        requester: _ProtocolCloser,
        client: EIPClient,
        reference: OutputReference,
        *,
        start_offset: int = 0,
        observed: OutputInfo | None = None,
        max_wait_ms: int | None = None,
    ) -> None:
        if not isinstance(start_offset, int) or isinstance(start_offset, bool) or start_offset < 0:
            raise ValueError("start_offset must be a non-negative integer")
        if observed is not None and observed.reference != reference:
            raise ValueError("observed output does not match the requested reference")
        if observed is not None and start_offset > observed.retained_bytes:
            raise ValueError("start_offset exceeds the observed retained output")
        self._requester = requester
        self._client = client
        self._reference = reference
        self._offset = start_offset
        self._max_wait_ms = max_wait_ms
        self._observed = observed
        self._eof = bool(
            observed is not None and observed.producer_complete and start_offset == observed.retained_bytes
        )
        self._lock = asyncio.Lock()

    @property
    def reference(self) -> OutputReference:
        return self._reference

    @property
    def offset(self) -> int:
        return self._offset

    @property
    def output(self) -> OutputInfo | None:
        return self._observed

    @property
    def eof(self) -> bool:
        return self._eof

    async def read_page(self, *, wait_ms: int = 0, max_bytes: int = 65536) -> EIPOutputPage:
        async with self._lock:
            page = await read_output_page(
                self._requester,
                self._client,
                self._reference,
                start_offset=self._offset,
                observed=self._observed,
                max_wait_ms=self._max_wait_ms,
                wait_ms=wait_ms,
                max_bytes=max_bytes,
            )
            self._offset = page.next_offset
            self._observed = page.output
            self._eof = page.eof
            return page

    def __aiter__(self) -> Self:
        return self

    async def __anext__(self) -> bytes:
        while True:
            if self._eof:
                raise StopAsyncIteration
            page = await self.read_page(wait_ms=1_000)
            if page.data:
                return page.data
            if page.eof:
                raise StopAsyncIteration


def _validate_read_limits(wait_ms: int, max_bytes: int) -> None:
    if isinstance(wait_ms, bool) or not isinstance(wait_ms, int) or not 0 <= wait_ms < 2**64:
        raise ValueError("wait_ms must be a uint64 integer")
    if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or not 1 <= max_bytes <= 1048576:
        raise ValueError("max_bytes must be between 1 and 1048576")


async def read_output_page(
    requester: _ProtocolCloser,
    client: EIPClient,
    reference: OutputReference,
    *,
    start_offset: int,
    observed: OutputInfo | None,
    max_wait_ms: int | None,
    wait_ms: int,
    max_bytes: int,
) -> EIPOutputPage:
    _validate_read_limits(wait_ms, max_bytes)
    if isinstance(start_offset, bool) or not isinstance(start_offset, int) or start_offset < 0:
        raise ValueError("start_offset must be a non-negative integer")
    if observed is not None:
        if observed.reference != reference or start_offset > observed.retained_bytes:
            raise ValueError("requested output offset or reference did not match the observed stream")
        if observed.producer_complete and start_offset == observed.retained_bytes:
            return EIPOutputPage(start_offset, start_offset, b"", observed, True)
    effective_wait_ms = wait_ms if max_wait_ms is None else min(wait_ms, max_wait_ms)
    # The poll window excludes admission, I/O, and worker relay. The daemon
    # clamps the operation deadline to its negotiated ceiling independently.
    timeout_ms = min(effective_wait_ms + 1_000, 2**64 - 1) if effective_wait_ms else None
    result = await client.output_read(
        OutputReadParams(
            context=EIPCallContext(
                operation_id=_operation_id(), timeout_ms=timeout_ms if timeout_ms != effective_wait_ms else None
            ),
            reference=reference,
            start_offset=start_offset,
            wait_ms=effective_wait_ms,
            max_bytes=max_bytes,
        )
    )
    try:
        data = _decode_bytes(result.data)
        if len(data) > max_bytes:
            raise EIPProtocolError("output.read exceeded the requested page size")
        _validate_page(reference, start_offset, result.start_offset, result.next_offset, data, result.output, observed)
    except EIPProtocolError as error:
        await requester.close_for_protocol_error(error)
        raise
    return EIPOutputPage(
        result.start_offset,
        result.next_offset,
        data,
        result.output,
        result.output.producer_complete and result.next_offset == result.output.retained_bytes,
    )


def _validate_page(
    reference: OutputReference,
    requested_offset: int,
    start_offset: int,
    next_offset: int,
    data: bytes,
    output: OutputInfo,
    previous: OutputInfo | None,
) -> None:
    if output.reference != reference:
        raise EIPProtocolError("output.read changed the output reference")
    if start_offset != requested_offset:
        raise EIPProtocolError("output.read returned a non-contiguous start offset")
    if next_offset != start_offset + len(data):
        raise EIPProtocolError("output.read next offset does not match the page bytes")
    if next_offset > output.retained_bytes:
        raise EIPProtocolError("output.read page exceeds retained output")
    if not data and requested_offset < output.retained_bytes:
        raise EIPProtocolError("output.read made no progress before retained output end")
    if output.content_complete and not output.producer_complete:
        raise EIPProtocolError("output.read reported complete content from an active producer")
    if previous is None:
        return
    if output.produced_bytes < previous.produced_bytes or output.retained_bytes < previous.retained_bytes:
        raise EIPProtocolError("output.read counters moved backwards")
    if previous.producer_complete and not output.producer_complete:
        raise EIPProtocolError("output.read producer completion moved backwards")
    if previous.content_complete and not output.content_complete:
        raise EIPProtocolError("output.read content completion moved backwards")
    if previous.producer_complete and (
        output.produced_bytes != previous.produced_bytes or output.retained_bytes != previous.retained_bytes
    ):
        raise EIPProtocolError("terminal output counters changed")
    if previous.preview is not None and output.preview is not None:
        if not _decode_bytes(output.preview).startswith(_decode_bytes(previous.preview)):
            raise EIPProtocolError("output.read preview is not an immutable prefix")


def _decode_bytes(value: EncodedBytes) -> bytes:
    padding = "=" * (-len(value.data) % 4)
    try:
        return base64.b64decode(value.data + padding, validate=True)
    except (ValueError, binascii.Error) as error:  # generated validation should reject this first
        raise EIPProtocolError("output.read returned invalid base64 data") from error


def _operation_id() -> str:
    return f"op-{secrets.token_urlsafe(9)}"
