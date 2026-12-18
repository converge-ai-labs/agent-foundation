"""Monotonic diagnostics for submit admission and dispatch."""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from time import monotonic

from a13n_logging import get_logger

logger = get_logger(__name__)
_SLOW_SECONDS = 0.5


@dataclass(slots=True)
class _Submit:
    phases: dict[str, float] = field(default_factory=dict)


_submit: ContextVar[_Submit | None] = ContextVar("submit_timing", default=None)
_dispatch: ContextVar[float | None] = ContextVar("dispatch_started", default=None)


@contextmanager
def submit_timing(thread_id: str) -> Iterator[None]:
    sample = _Submit()
    started = monotonic()
    token = _submit.set(sample)
    try:
        yield
    finally:
        _submit.reset(token)
        elapsed = monotonic() - started
        if elapsed >= _SLOW_SECONDS:
            logger.warning(
                "Thread submit completed slowly",
                extra={"thread_id": thread_id, "elapsed_seconds": elapsed, "phases_seconds": sample.phases},
            )


@contextmanager
def submit_phase(phase: str) -> Iterator[None]:
    sample = _submit.get()
    if sample is None:
        yield
        return
    started = monotonic()
    try:
        yield
    finally:
        sample.phases[phase] = sample.phases.get(phase, 0.0) + monotonic() - started


@contextmanager
def dispatch_timing(scheduled_at: float) -> Iterator[None]:
    token = _dispatch.set(scheduled_at)
    try:
        yield
    finally:
        _dispatch.reset(token)


def report_dispatch(thread_id: str, kind: str) -> None:
    started = _dispatch.get()
    if started is None:
        return
    elapsed = monotonic() - started
    if elapsed >= _SLOW_SECONDS:
        logger.warning(
            "Root Run dispatch delayed",
            extra={"thread_id": thread_id, "kind": kind, "elapsed_seconds": elapsed},
        )
