"""Deadline arithmetic shared by the interactive Host surfaces."""

from dataclasses import dataclass
from datetime import datetime, timedelta

_MAX_EXTENSION_SECONDS = 600


@dataclass(slots=True)
class InteractionDeadline:
    base_timeout: float
    ceiling: float
    deadline: float

    @classmethod
    def start(cls, now: float, base_timeout: float, upstream: float = float("inf")) -> "InteractionDeadline":
        initial = min(now + base_timeout, upstream)
        return cls(base_timeout, min(initial + _MAX_EXTENSION_SECONDS, upstream), initial)

    def server_time(self, expires_at: datetime, now: float) -> datetime:
        """Pair UTC expiry with its monotonic clock, even if the wall clock changes."""
        return expires_at - timedelta(seconds=self.deadline - now)

    def can_extend(self, now: float) -> bool:
        return now < self.deadline < self.ceiling

    def extend(self, now: float) -> bool:
        if not self.can_extend(now):
            return False
        candidate = min(max(self.deadline, now + self.base_timeout), self.ceiling)
        if candidate == self.deadline:
            return False
        self.deadline = candidate
        return True
