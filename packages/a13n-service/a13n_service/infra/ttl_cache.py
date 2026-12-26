"""Bounded, process-local positive cache for event-loop-owned data."""

from collections import OrderedDict
from time import monotonic


class TTLCache[K, V]:
    def __init__(self, maxsize: int, ttl: float) -> None:
        self._entries: OrderedDict[K, tuple[float, V]] = OrderedDict()
        self._maxsize = maxsize
        self._ttl = ttl

    def get(self, key: K) -> V | None:
        entry = self._entries.get(key)
        if entry is not None:
            if entry[0] > monotonic():
                return entry[1]
            self.discard(key)
        return None

    def put(self, key: K, value: V, *, ttl: float | None = None) -> None:
        lifetime = self._ttl if ttl is None else ttl
        if lifetime > 0:
            self._entries[key] = (monotonic() + lifetime, value)
            self._entries.move_to_end(key)
            if len(self._entries) > self._maxsize:
                self._entries.popitem(last=False)

    def discard(self, key: K) -> None:
        self._entries.pop(key, None)

    def clear(self) -> None:
        self._entries.clear()
