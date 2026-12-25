"""Close owned asynchronous readers when a bounded consumer stops early."""

from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from a13n_harness.environment.files import FileOperator


@asynccontextmanager
async def closing_stream[T](stream: AsyncIterator[T]) -> AsyncGenerator[AsyncIterator[T]]:
    try:
        yield stream
    finally:
        close = getattr(stream, "aclose", None)
        if close is not None:
            await close()


class InvalidFileChunk(TypeError):
    """A provider returned a non-byte chunk."""


async def read_bounded_bytes(files: "FileOperator", path: str, max_bytes: int) -> bytes | None:
    """Read the complete value or return None on overflow, without requesting an oversized range."""
    data = bytearray()
    async with closing_stream(files.read_bytes_stream(path)) as stream:
        async for chunk in stream:
            if not isinstance(chunk, bytes):
                raise InvalidFileChunk("File chunks must be bytes")
            if len(data) + len(chunk) > max_bytes:
                return None
            data.extend(chunk)
    return bytes(data)
