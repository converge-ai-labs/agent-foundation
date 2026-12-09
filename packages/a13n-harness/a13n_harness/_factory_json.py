"""Immutable bounded JSON snapshots for the public factory contexts."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from json.encoder import encode_basestring
from math import isfinite
from types import MappingProxyType

from pydantic import JsonValue

_MAX_BYTES = 1024 * 1024
_MAX_DEPTH = 64
_MAX_IDENTIFIER_LENGTH = 200

type _Scalar = str | bool | int | float | None
type _FrozenValue = _Scalar | tuple[_FrozenValue, ...] | Mapping[str, _FrozenValue]


def is_factory_identifier(value: object) -> bool:
    return isinstance(value, str) and bool(value) and value == value.strip() and len(value) <= _MAX_IDENTIFIER_LENGTH


def _thaw(value: _FrozenValue) -> JsonValue:
    if isinstance(value, Mapping):
        return {key: _thaw(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [_thaw(item) for item in value]
    return value


@dataclass(frozen=True, slots=True, init=False, eq=False, repr=False)
class FrozenJsonObject(Mapping[str, JsonValue]):
    """Public mapping view whose reads return detached JSON values."""

    _items: Mapping[str, _FrozenValue]

    def __init__(self, value: Mapping[object, object]) -> None:
        object.__setattr__(self, "_items", _freeze_object(value))

    def __getitem__(self, key: str) -> JsonValue:
        return _thaw(self._items[key])

    def __iter__(self) -> Iterator[str]:
        return iter(self._items)

    def __len__(self) -> int:
        return len(self._items)

    def thaw(self) -> dict[str, JsonValue]:
        return {key: _thaw(value) for key, value in self._items.items()}


def capture_json_object(value: object) -> FrozenJsonObject:
    """Freeze a finite JSON object while charging its compact UTF-8 size."""
    if type(value) is FrozenJsonObject:
        return value
    if not isinstance(value, Mapping):
        raise ValueError("expected a JSON object")

    return FrozenJsonObject(value)


def _freeze_object(value: Mapping[object, object]) -> Mapping[str, _FrozenValue]:
    remaining = _MAX_BYTES
    active: set[int] = set()

    def spend(size: int) -> None:
        nonlocal remaining
        remaining -= size
        if remaining < 0:
            raise ValueError("JSON object is too large")

    def text(item: str) -> str:
        item = str.__str__(item)
        if len(item) > remaining:
            raise ValueError("JSON string is too large")
        spend(len(encode_basestring(item).encode("utf-8")))
        return item

    def freeze(item: object, depth: int) -> _FrozenValue:
        if depth > _MAX_DEPTH:
            raise ValueError("JSON nesting is too deep")
        if isinstance(item, str):
            return text(item)
        if item is None or isinstance(item, bool):
            spend(5 if item is False else 4)
            return item
        if isinstance(item, int):
            integer = int.__int__(item)
            spend(len(str(integer)))
            return integer
        if isinstance(item, float):
            number = float.__float__(item)
            if not isfinite(number):
                raise ValueError("JSON numbers must be finite")
            spend(len(repr(number)))
            return number
        if not isinstance(item, Mapping | list):
            raise ValueError("value is not JSON")
        item_id = id(item)
        if item_id in active:
            raise ValueError("JSON objects cannot contain cycles")
        active.add(item_id)
        spend(2)
        try:
            if isinstance(item, Mapping):
                result: dict[str, _FrozenValue] = {}
                for key, child in item.items():
                    if not isinstance(key, str):
                        raise ValueError("JSON object keys must be strings")
                    spend(2 if result else 1)  # colon and, after the first entry, comma
                    key = text(key)
                    result[key] = freeze(child, depth + 1)
                return MappingProxyType(result)
            items = []
            for child in item:
                if items:
                    spend(1)
                items.append(freeze(child, depth + 1))
            return tuple(items)
        finally:
            active.remove(item_id)

    root = freeze(value, 0)
    assert isinstance(root, Mapping)
    return root
