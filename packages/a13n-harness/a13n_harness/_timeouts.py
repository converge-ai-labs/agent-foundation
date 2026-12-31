"""Asyncio timeouts whose cancelled timers do not retain ambient ContextVars."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from contextvars import Context


@asynccontextmanager
async def context_free_timeout(delay: float | None) -> AsyncIterator[None]:
    deadline = None if delay is None else asyncio.get_running_loop().time() + delay
    async with context_free_timeout_at(deadline):
        yield


@asynccontextmanager
async def context_free_timeout_at(deadline: float | None) -> AsyncIterator[None]:
    async with asyncio.timeout(None) as timeout:
        # Schedule the native timer in an empty context, without changing the
        # context or cancellation semantics of the task running the body.
        Context().run(timeout.reschedule, deadline)
        yield
