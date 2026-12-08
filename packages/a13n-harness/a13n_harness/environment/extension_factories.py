"""Explicit package discovery for trusted Environment extension factories."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from pydantic import JsonValue

from a13n_harness._entry_point_factories import EntryPointFactories, FactoryCatalog
from a13n_harness._factory_json import FrozenJsonObject, capture_json_object, is_factory_identifier
from a13n_harness.environment.models import EnvironmentError

from .extensions import EnvironmentRunExtension

ENVIRONMENT_RUN_EXTENSION_ENTRY_POINT_GROUP = "a13n_harness.environment_run_extensions"


@dataclass(frozen=True, slots=True)
class EnvironmentRunExtensionFactoryReference:
    """Installed entry-point metadata without importing its target."""

    extension_key: str
    import_target: str
    distribution_name: str | None
    distribution_version: str | None


@dataclass(frozen=True, slots=True)
class EnvironmentRunExtensionFactoryRegistration:
    """One validated extension factory and its process-local provenance."""

    extension_key: str
    class_module: str
    class_qualname: str
    import_target: str | None
    distribution_name: str | None
    distribution_version: str | None


@dataclass(frozen=True, slots=True)
class EnvironmentRunExtensionFactoryContext:
    """Detached Host-supplied input for one extension factory invocation."""

    extension_key: str
    extension_id: str
    configuration: Mapping[str, JsonValue]

    def __post_init__(self) -> None:
        try:
            if not is_factory_identifier(self.extension_key) or not is_factory_identifier(self.extension_id):
                raise ValueError("invalid extension key or ID")
            configuration = capture_json_object(self.configuration)
        except (RecursionError, TypeError, ValueError):
            raise EnvironmentError(
                "Environment run extension factory context must contain bounded identifiers and finite JSON configuration.",
                code="environment_extension_factory_context_invalid",
            ) from None
        object.__setattr__(self, "configuration", configuration)


class EnvironmentRunExtensionFactory(ABC):
    """Trusted factory for one fresh pre-entry-inert Environment run extension."""

    @classmethod
    @abstractmethod
    def extension_key(cls) -> str:
        """Return the stable Host-facing extension key."""

    @abstractmethod
    def create_extension(
        self,
        context: EnvironmentRunExtensionFactoryContext,
    ) -> EnvironmentRunExtension:
        """Create one fresh extension without acquiring external resources."""


_FACTORIES = EntryPointFactories(
    group=ENVIRONMENT_RUN_EXTENSION_ENTRY_POINT_GROUP,
    factory_type=EnvironmentRunExtensionFactory,
    factory_key=lambda factory: factory.extension_key(),
    error_type=EnvironmentError,
    code_prefix="environment_extension_factory",
    key_field="extension_key",
    label="Environment extension",
)


class EnvironmentRunExtensionFactoryCatalog(
    FactoryCatalog[EnvironmentRunExtensionFactory, EnvironmentRunExtensionFactoryRegistration]
):
    """Immutable caller-owned snapshot of selected Environment extension factories."""

    __slots__ = ()

    def __init__(
        self,
        entries: Sequence[tuple[EnvironmentRunExtensionFactoryRegistration, EnvironmentRunExtensionFactory]],
    ) -> None:
        super().__init__(_FACTORIES, entries, lambda registration: registration.extension_key)

    def require(self, extension_key: str) -> EnvironmentRunExtensionFactory:
        """Return one selected extension factory or fail with a stable Environment error."""
        return self._require(extension_key)

    def create_extension(
        self,
        context: EnvironmentRunExtensionFactoryContext,
    ) -> EnvironmentRunExtension:
        """Invoke one selected factory and validate its public return boundary."""

        if not isinstance(context, EnvironmentRunExtensionFactoryContext):
            raise EnvironmentError(
                "Environment run extension factory context is invalid.",
                code="environment_extension_factory_context_invalid",
            )
        if type(context) is not EnvironmentRunExtensionFactoryContext or not isinstance(
            context.configuration, FrozenJsonObject
        ):
            # A factory can pass its detached invocation context back into the catalog.
            context = EnvironmentRunExtensionFactoryContext(
                context.extension_key, context.extension_id, context.configuration
            )
        key = context.extension_key
        factory = self.require(key)
        configuration = context.configuration
        assert isinstance(configuration, FrozenJsonObject)
        # Construct the factory-local view without recapturing the validated JSON.
        detached_context = object.__new__(EnvironmentRunExtensionFactoryContext)
        object.__setattr__(detached_context, "extension_key", key)
        object.__setattr__(detached_context, "extension_id", context.extension_id)
        object.__setattr__(detached_context, "configuration", configuration.thaw())
        details: dict[str, JsonValue] = {
            "extension_key": key,
            "extension_id": detached_context.extension_id,
        }
        try:
            extension = factory.create_extension(detached_context)
        except Exception:
            raise EnvironmentError(
                "Environment run extension factory failed.",
                code="environment_extension_factory_failed",
                details=details,
            ) from None
        if not isinstance(extension, EnvironmentRunExtension):
            raise EnvironmentError(
                "Environment run extension factory returned an invalid extension.",
                code="environment_extension_factory_result_invalid",
                details=details,
            )
        try:
            actual_id = extension.extension_id
            if not is_factory_identifier(actual_id):
                raise ValueError("invalid extension ID")
        except Exception:
            raise EnvironmentError(
                "Environment run extension factory returned an invalid extension.",
                code="environment_extension_factory_result_invalid",
                details=details,
            ) from None
        if actual_id != detached_context.extension_id:
            raise EnvironmentError(
                "Environment run extension factory returned an extension with a mismatched ID.",
                code="environment_extension_factory_result_invalid",
                details=details,
            )
        return extension


def discover_environment_run_extension_factory_references() -> tuple[EnvironmentRunExtensionFactoryReference, ...]:
    """Discover deterministic extension-factory metadata without importing target code."""

    return tuple(
        EnvironmentRunExtensionFactoryReference(
            item.key, item.import_target, item.distribution_name, item.distribution_version
        )
        for item in _FACTORIES.discover()
    )


def build_environment_run_extension_factory_catalog(
    *,
    extension_keys: Iterable[str] = (),
    explicit_factories: Iterable[EnvironmentRunExtensionFactory] = (),
) -> EnvironmentRunExtensionFactoryCatalog:
    """Load an immutable catalog without importing unselected entry points."""
    entries = []
    for item in _FACTORIES.select(extension_keys, explicit_factories):
        cls = item.factory_class
        reference = item.reference
        registration = EnvironmentRunExtensionFactoryRegistration(
            extension_key=item.key,
            class_module=cls.__module__,
            class_qualname=cls.__qualname__,
            import_target=reference.import_target if reference is not None else None,
            distribution_name=reference.distribution_name if reference is not None else None,
            distribution_version=reference.distribution_version if reference is not None else None,
        )
        entries.append((registration, item.factory))
    return EnvironmentRunExtensionFactoryCatalog(entries)
