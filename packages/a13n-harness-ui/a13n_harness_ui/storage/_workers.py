"""Settlement of admitted storage work before releasing lifecycle fences."""

import asyncio

from anyio import CancelScope


async def settle_worker[T](future: asyncio.Future[T]) -> T:
    """Join a shielded worker even if its caller receives repeated cancellation."""
    with CancelScope(shield=True):
        while not future.done():
            try:
                return await asyncio.shield(future)
            except asyncio.CancelledError:
                continue
    return future.result()
