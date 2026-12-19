"""Freeze owned configuration collections without changing their serialized types."""

from copy import deepcopy
from typing import NoReturn

from pydantic import BaseModel


def _readonly(*args: object, **kwargs: object) -> NoReturn:
    raise TypeError("Published configuration is read-only; copy it before editing.")


class _FrozenDict(dict):
    __setitem__ = __delitem__ = __ior__ = clear = pop = popitem = setdefault = update = _readonly

    def __deepcopy__(self, memo: dict[int, object]) -> dict:
        return deepcopy(dict(self), memo)


class _FrozenList(list):
    __setitem__ = __delitem__ = __iadd__ = __imul__ = append = clear = extend = insert = pop = remove = reverse = (
        sort
    ) = _readonly

    def __deepcopy__(self, memo: dict[int, object]) -> list:
        return deepcopy(list(self), memo)


class _FrozenSet(set):
    __iand__ = __ior__ = __isub__ = __ixor__ = add = clear = difference_update = discard = intersection_update = pop = (
        remove
    ) = symmetric_difference_update = update = _readonly

    def __deepcopy__(self, memo: dict[int, object]) -> set:
        return deepcopy(set(self), memo)


def freeze(value: object) -> object:
    """Freeze a newly deserialized, unshared configuration graph before publication."""
    if isinstance(value, BaseModel):
        for key, field in value.__dict__.items():
            value.__dict__[key] = freeze(field)
        if value.__pydantic_extra__ is not None:
            object.__setattr__(value, "__pydantic_extra__", freeze(value.__pydantic_extra__))
        return value
    if isinstance(value, dict):
        return _FrozenDict((key, freeze(item)) for key, item in value.items())
    if isinstance(value, list):
        return _FrozenList(freeze(item) for item in value)
    if isinstance(value, set):
        return _FrozenSet(freeze(item) for item in value)
    if isinstance(value, tuple):
        return tuple(freeze(item) for item in value)
    return value
