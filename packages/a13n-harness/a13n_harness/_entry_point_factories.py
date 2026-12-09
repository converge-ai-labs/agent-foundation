"""Shared package selection for the two class-based Harness factory families."""

from __future__ import annotations

import importlib.metadata
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from importlib.metadata import EntryPoint
from types import MappingProxyType
from typing import Protocol

from pydantic import JsonValue

from a13n_harness._factory_json import is_factory_identifier

_MAX_DIAGNOSTIC_LENGTH = 200


class _ErrorType(Protocol):
    def __call__(self, message: str, *, code: str, details: dict[str, JsonValue] | None = None) -> Exception: ...


@dataclass(frozen=True, slots=True)
class FactoryReference:
    key: str
    import_target: str
    distribution_name: str | None
    distribution_version: str | None


@dataclass(frozen=True, slots=True)
class FactorySelection[FactoryT]:
    key: str
    factory: FactoryT
    factory_class: type[FactoryT]
    reference: FactoryReference | None = None


@dataclass(frozen=True, slots=True)
class EntryPointFactories[FactoryT]:
    group: str
    factory_type: type[FactoryT]
    factory_key: Callable[[FactoryT], str]
    error_type: _ErrorType
    code_prefix: str
    key_field: str
    label: str

    def error(
        self,
        code: str,
        message: str,
        *,
        key: str | None = None,
        reference: FactoryReference | None = None,
    ) -> Exception:
        details: dict[str, JsonValue] = {}
        if reference is not None:
            key = reference.key
            if reference.distribution_name is not None:
                details["distribution_name"] = reference.distribution_name[:_MAX_DIAGNOSTIC_LENGTH]
            if reference.distribution_version is not None:
                details["distribution_version"] = reference.distribution_version[:_MAX_DIAGNOSTIC_LENGTH]
        if key is not None:
            details[self.key_field] = key[:_MAX_DIAGNOSTIC_LENGTH]
        return self.error_type(f"{self.label} {message}", code=f"{self.code_prefix}_{code}", details=details or None)

    def validate_key(self, value: str) -> str:
        if not is_factory_identifier(value):
            raise self.error(
                "key_invalid", "factory keys must be bounded non-blank strings without surrounding whitespace."
            )
        return value

    def _factory_key(self, factory: FactoryT, reference: FactoryReference | None = None) -> str:
        try:
            key = self.factory_key(factory)
        except Exception:
            raise self.error("key_invalid", "factory key could not be read.", reference=reference) from None
        if not is_factory_identifier(key):
            raise self.error("key_invalid", "factory key is invalid.", reference=reference)
        return key

    def _entry_points(self) -> tuple[EntryPoint, ...]:
        try:
            return tuple(importlib.metadata.entry_points(group=self.group))
        except Exception:
            raise self.error("load_failed", "entry-point metadata could not be enumerated.") from None

    def _entry_point_name(self, entry: EntryPoint) -> str:
        try:
            return entry.name
        except Exception:
            raise self.error("load_failed", "entry-point metadata could not be read.") from None

    def _reference(self, entry: EntryPoint, key: str) -> FactoryReference:
        try:
            target = entry.value
            distribution = entry.dist
            name = distribution.metadata.get("Name") if distribution is not None else None
            version = distribution.version if distribution is not None else None
        except Exception:
            raise self.error("load_failed", "entry-point metadata could not be read.", key=key) from None
        return FactoryReference(
            key,
            target,
            name if isinstance(name, str) and name else None,
            version if isinstance(version, str) and version else None,
        )

    def discover(self) -> tuple[FactoryReference, ...]:
        references = (self._reference(entry, self._entry_point_name(entry)) for entry in self._entry_points())
        return tuple(
            sorted(
                references,
                key=lambda item: (
                    item.key,
                    item.distribution_name or "",
                    item.distribution_version or "",
                    item.import_target,
                ),
            )
        )

    def _load(self, key: str, entry: EntryPoint) -> FactorySelection[FactoryT]:
        reference = self._reference(entry, key)
        try:
            loaded = entry.load()
        except Exception:
            raise self.error("load_failed", "factory entry point could not be loaded.", reference=reference) from None
        if not isinstance(loaded, type) or not issubclass(loaded, self.factory_type):
            raise self.error(
                "target_invalid",
                f"factory entry point must load a subclass of {self.factory_type.__name__}.",
                reference=reference,
            )
        try:
            factory = loaded()
        except Exception:
            raise self.error(
                "load_failed", "factory class must support safe no-argument construction.", reference=reference
            ) from None
        if self._factory_key(factory, reference) != key:
            raise self.error("key_invalid", "entry-point name and factory key do not match.", reference=reference)
        return FactorySelection(key, factory, loaded, reference)

    def select(
        self, keys: Iterable[str], explicit_factories: Iterable[FactoryT]
    ) -> tuple[FactorySelection[FactoryT], ...]:
        selected = tuple(self.validate_key(key) for key in keys)
        selected_set: set[str] = set()
        for key in selected:
            if key in selected_set:
                raise self.error("duplicate", "factory key was selected more than once.", key=key)
            selected_set.add(key)

        explicit: dict[str, FactorySelection[FactoryT]] = {}
        for factory in explicit_factories:
            if not isinstance(factory, self.factory_type):
                raise self.error("target_invalid", f"explicit factories must implement {self.factory_type.__name__}.")
            key = self._factory_key(factory)
            if key in explicit:
                raise self.error("duplicate", "factory key was supplied more than once.", key=key)
            explicit[key] = FactorySelection(key, factory, type(factory))

        collisions = selected_set & explicit.keys()
        if collisions:
            raise self.error("duplicate", "selected and explicit factories have colliding keys.", key=min(collisions))
        if not selected:
            return tuple(explicit.values())

        discovered: dict[str, list[EntryPoint]] = {}
        for entry in self._entry_points():
            key = self._entry_point_name(entry)
            if key in selected_set:
                discovered.setdefault(key, []).append(entry)
        for key in selected:
            if key not in discovered:
                raise self.error("missing", "selected factory entry point was not found.", key=key)
        for key in selected:
            if len(discovered[key]) != 1:
                raise self.error("duplicate", "selected factory entry point is ambiguous.", key=key)

        return (*(self._load(key, discovered[key][0]) for key in selected), *explicit.values())


class FactoryCatalog[FactoryT, RegistrationT](Mapping[str, FactoryT]):
    """Shared immutable index; public facades expose their typed registrations."""

    __slots__ = ("_factories", "_family", "_registrations")

    def __init__(
        self,
        family: EntryPointFactories[FactoryT],
        entries: Sequence[tuple[RegistrationT, FactoryT]],
        key_of: Callable[[RegistrationT], str],
    ) -> None:
        factories = {key_of(registration): factory for registration, factory in entries}
        if len(factories) != len(entries):
            raise family.error("duplicate", "factory keys must be unique.")
        self._family = family
        self._factories = MappingProxyType(factories)
        self._registrations = tuple(registration for registration, _factory in entries)

    def __getitem__(self, key: str) -> FactoryT:
        return self._factories[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self._factories)

    def __len__(self) -> int:
        return len(self._factories)

    @property
    def registrations(self) -> tuple[RegistrationT, ...]:
        """Return registrations in selected-then-explicit order."""
        return self._registrations

    def _require(self, key: str) -> FactoryT:
        key = self._family.validate_key(key)
        factory = self._factories.get(key)
        if factory is None:
            raise self._family.error("missing", "required factory is not selected.", key=key)
        return factory
