"""Explicit package discovery for trusted Harness plugin factories."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, ClassVar

from pydantic import BaseModel, JsonValue
from pydantic_ai.output import ToolOutput

from a13n_harness._entry_point_factories import EntryPointFactories, FactoryCatalog
from a13n_harness._factory_json import FrozenJsonObject, capture_json_object, is_factory_identifier
from a13n_harness.errors import PluginError
from a13n_harness.plugins import AbstractHarnessPlugin, PluginSource

HARNESS_PLUGIN_ENTRY_POINT_GROUP = "a13n_harness.plugins"


@dataclass(frozen=True, slots=True)
class HarnessPluginFactoryReference:
    """Installed entry-point metadata without importing its target."""

    plugin_key: str
    import_target: str
    distribution_name: str | None
    distribution_version: str | None


@dataclass(frozen=True, slots=True)
class HarnessPluginFactoryRegistration:
    """One validated factory and its process-local provenance."""

    plugin_key: str
    class_module: str
    class_qualname: str
    import_target: str | None
    distribution_name: str | None
    distribution_version: str | None


@dataclass(frozen=True, slots=True)
class HarnessPluginFactoryContext:
    """Detached standardized envelope supplied to one plugin factory invocation."""

    plugin_key: str
    plugin_id: str
    configuration: Mapping[str, JsonValue]
    extensions: Mapping[str, JsonValue]

    def __post_init__(self) -> None:
        try:
            if not is_factory_identifier(self.plugin_key) or not is_factory_identifier(self.plugin_id):
                raise ValueError("invalid plugin key or ID")
            configuration = capture_json_object(self.configuration)
            extensions = capture_json_object(self.extensions)
            if not all(is_factory_identifier(namespace) for namespace in extensions):
                raise ValueError("invalid extension namespace")
        except (RecursionError, TypeError, ValueError):
            raise PluginError(
                "Harness plugin factory context must contain bounded finite JSON.",
                code="plugin_factory_context_invalid",
            ) from None
        object.__setattr__(self, "configuration", configuration)
        object.__setattr__(self, "extensions", extensions)


class HarnessPluginFactory(ABC):
    """Trusted package boundary that validates configuration and creates plugins."""

    configuration_model: ClassVar[type[BaseModel] | None] = None
    display_name: ClassVar[str] = ""
    description: ClassVar[str] = ""

    @classmethod
    @abstractmethod
    def plugin_key(cls) -> str:
        """Return the stable configuration-facing factory key."""

    def validate_configuration(self, configuration: Mapping[str, JsonValue]) -> BaseModel:
        """Validate using the declared model; legacy factories may override this method.

        The same model supplies editor schemas through ``model_json_schema()``.
        Keep validation and schema generation free of I/O and credentials.
        """
        if self.configuration_model is None:
            raise NotImplementedError("Declare configuration_model or implement validate_configuration")
        return self.configuration_model.model_validate(dict(configuration))

    def output_tools(self, context: HarnessPluginFactoryContext) -> Mapping[str, ToolOutput[Any]]:
        """Declare opt-in terminal handlers for a configured instance without opening resources."""
        return {}

    @abstractmethod
    def create_plugin(
        self,
        context: HarnessPluginFactoryContext,
    ) -> AbstractHarnessPlugin:
        """Create one concrete plugin from the standardized factory context."""


_FACTORIES = EntryPointFactories(
    group=HARNESS_PLUGIN_ENTRY_POINT_GROUP,
    factory_type=HarnessPluginFactory,
    factory_key=lambda factory: factory.plugin_key(),
    error_type=PluginError,
    code_prefix="plugin_factory",
    key_field="plugin_key",
    label="Harness plugin",
)


def _snapshot_context(context: HarnessPluginFactoryContext) -> HarnessPluginFactoryContext:
    if not isinstance(context, HarnessPluginFactoryContext):
        raise PluginError(
            "Harness plugin factory requires a HarnessPluginFactoryContext.",
            code="plugin_factory_context_invalid",
        )
    if (
        type(context) is HarnessPluginFactoryContext
        and isinstance(context.configuration, FrozenJsonObject)
        and isinstance(context.extensions, FrozenJsonObject)
    ):
        return context
    # A factory can pass its detached invocation context back into the catalog.
    return HarnessPluginFactoryContext(context.plugin_key, context.plugin_id, context.configuration, context.extensions)


class HarnessPluginFactoryCatalog(FactoryCatalog[HarnessPluginFactory, HarnessPluginFactoryRegistration]):
    """Immutable snapshot of selected Harness plugin factories."""

    __slots__ = ()

    def __init__(
        self,
        entries: Sequence[tuple[HarnessPluginFactoryRegistration, HarnessPluginFactory]],
    ) -> None:
        super().__init__(_FACTORIES, entries, lambda registration: registration.plugin_key)

    def require(self, plugin_key: str) -> HarnessPluginFactory:
        """Return one selected factory or fail with a stable plugin error."""
        return self._require(plugin_key)

    def validate_configuration(
        self,
        plugin_key: str,
        configuration: Mapping[str, JsonValue],
    ) -> Mapping[str, JsonValue]:
        """Validate one selected factory configuration and return detached normalized JSON."""

        factory = self.require(plugin_key)
        try:
            normalized = factory.validate_configuration(MappingProxyType(capture_json_object(configuration).thaw()))
            if not isinstance(normalized, BaseModel):
                raise TypeError("plugin configuration validator must return a BaseModel")
            dumped = normalized.model_dump(mode="json")
            return capture_json_object(dumped)
        except Exception:
            raise PluginError(
                "Harness plugin factory configuration is invalid.",
                code="plugin_factory_configuration_invalid",
                details={"plugin_key": plugin_key},
            ) from None

    def plugin_source(
        self,
        context: HarnessPluginFactoryContext,
        *,
        enabled: bool = True,
    ) -> PluginSource:
        """Defer creation from accepted configuration, with the same input contract as create_plugin."""
        context = _snapshot_context(context)
        return PluginSource(context.plugin_id, lambda: self._create_plugin(context), enabled)

    def create_plugin(
        self,
        context: HarnessPluginFactoryContext,
    ) -> AbstractHarnessPlugin:
        """Invoke one selected factory and validate its public return boundary."""
        return self._create_plugin(_snapshot_context(context))

    def _create_plugin(self, context: HarnessPluginFactoryContext) -> AbstractHarnessPlugin:
        key = context.plugin_key
        factory = self.require(key)
        configuration = context.configuration
        extensions = context.extensions
        assert isinstance(configuration, FrozenJsonObject) and isinstance(extensions, FrozenJsonObject)
        # Construct the factory-local view without recapturing the validated JSON.
        detached_context = object.__new__(HarnessPluginFactoryContext)
        object.__setattr__(detached_context, "plugin_key", key)
        object.__setattr__(detached_context, "plugin_id", context.plugin_id)
        object.__setattr__(detached_context, "configuration", configuration.thaw())
        object.__setattr__(detached_context, "extensions", extensions.thaw())
        details: dict[str, JsonValue] = {
            "plugin_key": key,
            "plugin_id": detached_context.plugin_id,
        }
        try:
            plugin = factory.create_plugin(detached_context)
        except Exception:
            raise PluginError(
                "Harness plugin factory failed.",
                code="plugin_factory_failed",
                details=details,
            ) from None
        if not isinstance(plugin, AbstractHarnessPlugin):
            raise PluginError(
                "Harness plugin factory returned an invalid plugin.",
                code="plugin_factory_result_invalid",
                details=details,
            )
        try:
            result_plugin_id = plugin.plugin_id
        except Exception:
            raise PluginError(
                "Harness plugin factory returned a plugin with an invalid ID.",
                code="plugin_factory_result_invalid",
                details=details,
            ) from None
        if result_plugin_id != detached_context.plugin_id:
            raise PluginError(
                "Harness plugin factory result ID does not match the requested plugin ID.",
                code="plugin_factory_result_invalid",
                details=details,
            )
        return plugin


def discover_harness_plugin_factory_references() -> tuple[HarnessPluginFactoryReference, ...]:
    """Discover deterministic plugin metadata without importing target code."""

    return tuple(
        HarnessPluginFactoryReference(item.key, item.import_target, item.distribution_name, item.distribution_version)
        for item in _FACTORIES.discover()
    )


def build_harness_plugin_factory_catalog(
    *,
    plugin_keys: Iterable[str] = (),
    explicit_factories: Iterable[HarnessPluginFactory] = (),
) -> HarnessPluginFactoryCatalog:
    """Load an immutable catalog without importing unselected entry points."""
    entries = []
    for item in _FACTORIES.select(plugin_keys, explicit_factories):
        cls = item.factory_class
        reference = item.reference
        registration = HarnessPluginFactoryRegistration(
            plugin_key=item.key,
            class_module=cls.__module__,
            class_qualname=cls.__qualname__,
            import_target=reference.import_target if reference is not None else None,
            distribution_name=reference.distribution_name if reference is not None else None,
            distribution_version=reference.distribution_version if reference is not None else None,
        )
        entries.append((registration, item.factory))
    return HarnessPluginFactoryCatalog(entries)
