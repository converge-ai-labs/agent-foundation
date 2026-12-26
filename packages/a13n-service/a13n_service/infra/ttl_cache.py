"""Bounded, process-local positive cache for event-loop-owned data."""

from collections import OrderedDict
from time import monotonic


class TTLCache[K, V]:
    def __init__(self, maxsize: int, ttl: float) -> None:
        self._entries: OrderedDict[K, tuple[float, V]] = OrderedDict()
        self._maxsize = maxsize
        self._ttl = ttl
        self._next_expiry = float("inf")

    def _expire(self, now: float) -> None:
        if now < self._next_expiry:
            return
        # Insertion order determines eviction; individual lifetimes can expire out of order.
        expired = []
        self._next_expiry = float("inf")
        for key, (deadline, _) in self._entries.items():
            if deadline <= now:
                expired.append(key)
            else:
                self._next_expiry = min(self._next_expiry, deadline)
        for key in expired:
            del self._entries[key]

    def get(self, key: K) -> V | None:
        self._expire(monotonic())
        entry = self._entries.get(key)
        return entry[1] if entry is not None else None

    def put(self, key: K, value: V, *, ttl: float | None = None) -> None:
        now = monotonic()
        self._expire(now)
        lifetime = self._ttl if ttl is None else ttl
        if lifetime > 0:
            deadline = now + lifetime
            self._entries[key] = (deadline, value)
            self._next_expiry = min(self._next_expiry, deadline)
            self._entries.move_to_end(key)
            if len(self._entries) > self._maxsize:
                self._entries.popitem(last=False)

    def discard(self, key: K) -> None:
        self._entries.pop(key, None)

    def clear(self) -> None:
        self._entries.clear()
        self._next_expiry = float("inf")
