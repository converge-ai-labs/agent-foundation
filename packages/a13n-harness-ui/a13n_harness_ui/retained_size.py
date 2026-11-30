"""Conservative resident byte accounting for detached JSON and Pydantic value trees."""

from sys import getsizeof

from pydantic import BaseModel


def retained_size(value: object, *, count_once: bool = False) -> int:
    """Count reachable containers and scalars, optionally sharing references within one entry."""
    return _retained_size(value, set() if count_once else None)


def _retained_size(value: object, seen: set[int] | None) -> int:
    if seen is not None:
        identity = id(value)
        if identity in seen:
            return 0
        seen.add(identity)
    size = getsizeof(value)
    if isinstance(value, BaseModel):
        return size + _retained_size(value.__dict__, seen) + _retained_size(value.model_fields_set, seen)
    if isinstance(value, dict):
        return size + sum(_retained_size(key, seen) + _retained_size(entry, seen) for key, entry in value.items())
    if isinstance(value, (tuple, list, set, frozenset)):
        return size + sum(_retained_size(entry, seen) for entry in value)
    return size
