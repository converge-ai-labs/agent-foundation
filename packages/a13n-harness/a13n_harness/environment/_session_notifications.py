"""Run-local notifications for Envd Session replacement."""

from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from weakref import WeakMethod

type SessionReplacementNotifier = Callable[[str], Awaitable[None]]
_SESSION_REPLACEMENT_NOTIFIER: ContextVar[SessionReplacementNotifier | None] = ContextVar(
    "envd_session_replacement_notifier", default=None
)


def weak_session_replacement_notifier(notify: SessionReplacementNotifier) -> SessionReplacementNotifier:
    """Keep copied task and timer contexts from owning the bound Run."""
    target = WeakMethod(notify)

    async def forward(session_id: str) -> None:
        if (callback := target()) is not None:
            await callback(session_id)

    return forward


@contextmanager
def envd_session_notifications(notify: SessionReplacementNotifier) -> Iterator[None]:
    """Bind notices to the originating Run or invocation, including retained tasks."""
    token = _SESSION_REPLACEMENT_NOTIFIER.set(notify)
    try:
        yield
    finally:
        _SESSION_REPLACEMENT_NOTIFIER.reset(token)
