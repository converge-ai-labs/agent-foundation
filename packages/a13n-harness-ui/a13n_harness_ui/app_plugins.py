"""Cold App Plugin discovery and native attachment selection, independent of WebUI."""

import tomllib
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from importlib import import_module
from importlib.metadata import EntryPoint, entry_points
from pathlib import Path
from typing import cast

from a13n_harness.plugin_factories import (
    HarnessPluginFactory,
    HarnessPluginFactoryCatalog,
    HarnessPluginFactoryRegistration,
)
from a13n_logging import get_logger
from pydantic import JsonValue, TypeAdapter

from a13n_harness_ui.app_plugin_types import (
    AppHost,
    AppId,
    AppOptions,
    AppPluginConfiguration,
    AppPluginDefinition,
    AppPluginDiagnostic,
    AttachRule,
    AttachTarget,
)

APP_PLUGIN_ENTRY_POINT_GROUP = "a13n_harness_ui.app_plugins"
_ID = TypeAdapter(AppId)


def load_app_reference(reference: str) -> object:
    """Load an explicit module:attribute reference from trusted installed code."""
    module, separator, attribute = reference.partition(":")
    if not separator or not module or not attribute.isidentifier():
        raise ValueError("Expected a module:attribute reference")
    return getattr(import_module(module), attribute)


@dataclass(frozen=True, slots=True)
class AppInstallation:
    definition: AppPluginDefinition
    options: AppOptions
    origin: str
    manifest_root: Path | None
    distribution: str | None = None
    distribution_version: str | None = None


@dataclass(frozen=True, slots=True)
class NativeAttachment:
    app: AppInstallation
    rule: AttachRule
    registration: HarnessPluginFactoryRegistration
    factory: HarnessPluginFactoryCatalog
    configuration: Mapping[str, JsonValue]

    @property
    def plugin_id(self) -> str:
        return f"app.{self.app.definition.app_id}.{self.rule.attachment_id}"


class AppPluginCatalog:
    """Process-local installations and their validated native rules."""

    def __init__(self, configuration: AppPluginConfiguration, *, host: AppHost) -> None:
        self.configuration = configuration.model_copy(deep=True)
        self.host = host
        self.installations: dict[str, AppInstallation] = {}
        self.attachments: dict[str, NativeAttachment] = {}
        self._diagnostics: dict[tuple[str, str, str, str], AppPluginDiagnostic] = {}

    @property
    def diagnostics(self) -> tuple[AppPluginDiagnostic, ...]:
        return tuple(self._diagnostics.values())

    @property
    def attention_count(self) -> int:
        return len({item.app_id for item in self._diagnostics.values()})

    def diagnose(self, diagnostic: AppPluginDiagnostic, *, exc_info: bool | BaseException = False) -> None:
        if exc_info:
            get_logger(__name__).warning(
                "%s",
                diagnostic.message,
                extra={"app_id": diagnostic.app_id, "layer": diagnostic.layer, "code": diagnostic.code},
                exc_info=exc_info,
            )
        key = (diagnostic.app_id, diagnostic.origin, diagnostic.layer, diagnostic.code)
        self._diagnostics[key] = diagnostic

    @classmethod
    def discover(
        cls,
        configuration: AppPluginConfiguration,
        *,
        configuration_root: Path | None,
        host: AppHost,
    ) -> "AppPluginCatalog":
        result = cls(configuration, host=host)
        installed: list[AppInstallation] = []
        claimed: Counter[str] = Counter()
        for point in sorted(
            entry_points(group=APP_PLUGIN_ENTRY_POINT_GROUP), key=lambda value: (value.name, value.value)
        ):
            claimed[point.name] += 1
            try:
                installed.append(result._entry_point(point))
            except Exception:
                result.diagnose(
                    AppPluginDiagnostic(
                        app_id=point.name,
                        origin=point.value,
                        layer="discovery",
                        code="entry_point_invalid",
                        message="Cannot load the installed App manifest.",
                    ),
                    exc_info=True,
                )
        for path in result._manifest_paths(configuration_root):
            app_id = path.parent.name
            try:
                with path.open("rb") as stream:
                    values = tomllib.load(stream)
                parsed_id = values.get("app_id")
                if isinstance(parsed_id, str):
                    app_id = parsed_id
                claimed[app_id] += 1
                manifest = AppPluginDefinition.model_validate(values)
                installed.append(AppInstallation(manifest, result._options(app_id), str(path), path.parent))
            except Exception:
                result.diagnose(
                    AppPluginDiagnostic(
                        app_id=app_id,
                        origin=str(path),
                        layer="discovery",
                        code="manifest_invalid",
                        message="Cannot read or validate the local App manifest.",
                    ),
                    exc_info=True,
                )
        for app in sorted(installed, key=lambda item: item.definition.app_id):
            app_id = app.definition.app_id
            if claimed[app_id] > 1:
                result.diagnose(
                    AppPluginDiagnostic(
                        app_id=app_id,
                        origin=app.origin,
                        layer="discovery",
                        code="duplicate_app_id",
                        message="Multiple installations claim this App ID; none is active.",
                    )
                )
                continue
            result.installations[app_id] = app
            if app.options.enabled and app.options.harness_plugin and app.definition.runtime_ref is not None:
                result._load_runtime(app)
        return result

    def _options(self, app_id: str) -> AppOptions:
        return self.configuration.apps.get(app_id, AppOptions())

    def _entry_point(self, point: EntryPoint) -> AppInstallation:
        app_id = _ID.validate_python(point.name)
        manifest = point.load()
        if not isinstance(manifest, AppPluginDefinition) or manifest.app_id != app_id:
            raise ValueError("The App manifest must match its entry point")
        distribution = point.dist
        return AppInstallation(
            manifest,
            self._options(app_id),
            point.value,
            None,
            distribution.name if distribution is not None else None,
            distribution.version if distribution is not None else None,
        )

    def _manifest_paths(self, root: Path | None) -> tuple[Path, ...]:
        directories = ([root / "app-plugins"] if root is not None else []) + [
            Path(value).expanduser() for value in self.configuration.paths
        ]
        found: set[Path] = set()
        for directory in directories:
            if not directory.is_absolute():
                if root is None:
                    continue
                directory = root / directory
            try:
                if directory.is_dir():
                    manifest = directory / "app.toml"
                    found.update(
                        path.resolve() for path in ([manifest] if manifest.is_file() else directory.glob("*/app.toml"))
                    )
            except OSError:
                self.diagnose(
                    AppPluginDiagnostic(
                        app_id=directory.name,
                        origin=str(directory),
                        layer="discovery",
                        code="path_unavailable",
                        message="Cannot read App manifest directory.",
                    ),
                    exc_info=True,
                )
        return tuple(sorted(found))

    def _load_runtime(self, app: AppInstallation) -> None:
        reference = app.definition.runtime_ref
        assert reference is not None
        try:
            export = load_app_reference(reference)
            if callable(export):
                export = cast(Callable[[], object], export)()
            if not isinstance(export, (list, tuple)) or not all(isinstance(rule, AttachRule) for rule in export):
                raise TypeError("An App runtime supplies a sequence of AttachRule instances")
            rules: tuple[AttachRule, ...] = tuple(export)
            if len({item.attachment_id for item in rules}) != len(rules):
                raise ValueError("Duplicate App attachment ID")
        except Exception:
            self._native_diagnostic(
                app, "runtime_invalid", "Cannot load the App's native attachment rules.", exc_info=True
            )
            return
        for rule in rules:
            try:
                _ID.validate_python(rule.attachment_id)
                if len(rule.attachment_id) > 48:
                    raise ValueError("Attachment ID exceeds 48 characters")
                if not issubclass(rule.factory, HarnessPluginFactory):
                    raise TypeError("Expected a Harness Plugin factory")
                registration = HarnessPluginFactoryRegistration(
                    plugin_key=rule.factory.plugin_key(),
                    class_module=rule.factory.__module__,
                    class_qualname=rule.factory.__qualname__,
                    import_target=reference,
                    distribution_name=app.distribution,
                    distribution_version=app.distribution_version,
                )
                catalog = HarnessPluginFactoryCatalog(((registration, rule.factory()),))
                configuration = catalog.validate_configuration(registration.plugin_key, app.options.configuration)
                attachment = NativeAttachment(app, rule, registration, catalog, configuration)
                self.attachments[attachment.plugin_id] = attachment
            except Exception:
                self._native_diagnostic(
                    app,
                    "attachment_invalid",
                    "An App attachment factory or its configuration is invalid.",
                    exc_info=True,
                )

    def _native_diagnostic(
        self, app: AppInstallation, code: str, message: str, *, exc_info: bool | BaseException = False
    ) -> None:
        self.diagnose(
            AppPluginDiagnostic(
                app_id=app.definition.app_id,
                origin=app.origin,
                layer="harness",
                code=code,
                message=message,
            ),
            exc_info=exc_info,
        )

    def select(self, target: AttachTarget) -> tuple[NativeAttachment, ...]:
        selected = []
        for attachment in self.attachments.values():
            rule = attachment.rule
            if target.purpose == "app_thread" and (
                attachment.app.definition.app_id != target.owner_app_id
                or rule.selector.purposes is None
                or "app_thread" not in rule.selector.purposes
            ):
                continue
            try:
                if rule.selector.matches(target) and (rule.filter is None or rule.filter(target) is True):
                    selected.append(attachment)
            except Exception:
                self._native_diagnostic(
                    attachment.app, "filter_failed", "An App attachment filter failed.", exc_info=True
                )
        return tuple(selected)

    def report_attachment_unavailable(self, attachment: NativeAttachment) -> None:
        self._native_diagnostic(
            attachment.app, "attachment_unavailable", "An App attachment conflicts with the admitted plugin graph."
        )

    def report_attachment_failed(self, attachment: NativeAttachment, error: BaseException) -> None:
        self._native_diagnostic(
            attachment.app, "attachment_failed", "An App attachment could not be created.", exc_info=error
        )

    def inventory(self) -> dict[str, object]:
        return {
            "apps": [
                {
                    "app_id": app_id,
                    "name": app.definition.name,
                    "version": app.definition.version,
                    "enabled": app.options.enabled,
                    "harness_plugin": app.options.harness_plugin,
                    "native_attachments": sum(item.app is app for item in self.attachments.values()),
                }
                for app_id, app in self.installations.items()
            ],
            "diagnostics": [item.model_dump() for item in self.diagnostics],
        }
