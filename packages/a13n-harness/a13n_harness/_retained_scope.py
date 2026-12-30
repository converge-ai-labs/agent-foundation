"""Reference-counted ownership of task-affine async resource scopes."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterator
from contextlib import AbstractAsyncContextManager
from contextvars import Context
from copy import copy
from types import MemberDescriptorType

_UNSET = object()


def _exception_members(error: BaseException) -> Iterator[tuple[MemberDescriptorType, object]]:
    for base in type(error).__mro__:
        for member in vars(base).values():
            if not isinstance(member, MemberDescriptorType):
                continue
            try:
                value = member.__get__(error, type(error))
            except AttributeError:
                continue
            yield member, value


def _copy_failure(error: BaseException) -> BaseException:
    """Copy an error for replay without retaining the frames of the owner or a closer."""
    copies: dict[int, BaseException] = {}
    chains: list[tuple[BaseException, BaseException]] = []

    def visit(original: BaseException) -> BaseException:
        if (previous := copies.get(id(original))) is not None:
            return previous
        if isinstance(original, BaseExceptionGroup):
            clone = original.derive([visit(child) for child in original.exceptions])
        else:
            try:
                clone = copy(original)
                if clone is original:
                    raise TypeError("Exception copy returned the original")
            except TypeError:
                # Some errors require keyword-only state absent from args.
                # Use their allocator (OSError subclasses have a native layout)
                # and preserve any additional slots without invoking __init__.
                cls = type(original)
                clone = cls.__new__(cls, *original.args)
                clone.args = original.args
                for member, value in _exception_members(original):
                    # Some native slots read as None before assignment but
                    # treat an explicitly assigned None differently (OSError).
                    if getattr(clone, member.__name__, _UNSET) is not value:
                        member.__set__(clone, value)
        copies[id(original)] = clone
        clone.__dict__.update(original.__dict__)
        clone.__traceback__ = None
        chains.append((original, clone))
        return clone

    result = visit(error)
    # A group member can name its own group as its cause or context.
    while chains:
        original, clone = chains.pop()
        # Detach direct error references, including aliases in args and attributes.
        # Groups already carry detached members from derive().
        if not isinstance(original, BaseExceptionGroup) and any(
            isinstance(arg, BaseException) for arg in original.args
        ):
            clone.args = tuple(visit(arg) if isinstance(arg, BaseException) else arg for arg in original.args)
        for name, value in original.__dict__.items():
            if isinstance(value, BaseException):
                clone.__dict__[name] = visit(value)
        for member, value in _exception_members(original):
            if isinstance(value, BaseException):
                member.__set__(clone, visit(value))
        clone.__cause__ = visit(original.__cause__) if original.__cause__ is not None else None
        clone.__context__ = visit(original.__context__) if original.__context__ is not None else None
        clone.__suppress_context__ = original.__suppress_context__
    return result


class RetainedScope[T]:
    """Enter and exit in one owning task; invocation leases may outlive the caller.

    Closing releases the foreground interest. It waits for teardown only when no
    invocation holds the scope. The final invocation release waits for teardown,
    so execution completion includes release of its retained resources.
    """

    def __init__(self, manager: AbstractAsyncContextManager[T]) -> None:
        self._leases = 0
        self._closing = False
        self._released = asyncio.Event()
        ready: asyncio.Future[T] = asyncio.get_running_loop().create_future()
        self._ready: asyncio.Future[T] | None = ready
        self._cancelled = False
        self._failure: BaseException | None = None
        task = asyncio.create_task(self._own(manager, ready))
        self._task: asyncio.Task[None] | None = task
        task.add_done_callback(self._owner_done, context=Context())

    async def _own(self, manager: AbstractAsyncContextManager[T], ready: asyncio.Future[T]) -> None:
        try:
            async with manager as value:
                ready.set_result(value)
                await self._released.wait()
        except BaseException as exc:
            if not ready.done():
                ready.set_exception(exc)
                return
            raise

    def _owner_done(self, task: asyncio.Task[None]) -> None:
        # Metadata can outlive the scope. Retain the terminal outcome without
        # the owner task, its copied Context, or its exception traceback.
        self._task = None
        self._cancelled = task.cancelled()
        if not self._cancelled and (error := task.exception()) is not None:
            try:
                self._failure = _copy_failure(error)
            except Exception:
                # Active closers still receive the original from the Task. If
                # a custom error cannot be copied, later closes must still fail.
                self._failure = RuntimeError(f"Cannot replay resource teardown failure ({type(error).__qualname__})")

    async def ready(self) -> T:
        ready = self._ready
        if ready is None:
            raise RuntimeError("Resource scope is closed")
        try:
            return await asyncio.shield(ready)
        except asyncio.CancelledError:
            if not ready.done():
                ready.cancel()
                if self._task is not None:
                    self._task.cancel()
            await self.close()
            raise
        except BaseException:
            await self.close()
            raise

    def retain(self) -> Callable[[], Awaitable[None]]:
        if self._closing:
            raise RuntimeError("Resource scope no longer admits invocations")
        self._leases += 1

        async def release() -> None:
            self._leases -= 1
            if self._closing and self._leases == 0:
                await self._finish()

        return release

    async def close(self) -> None:
        self._closing = True
        if self._leases == 0:
            await self._finish()

    async def _finish(self) -> None:
        self._released.set()
        self._ready = None
        if self._task is not None:
            await asyncio.shield(self._task)
        elif self._cancelled:
            raise asyncio.CancelledError
        elif self._failure is not None:
            # Raising mutates __traceback__; the stored failure must stay detached.
            raise _copy_failure(self._failure)
