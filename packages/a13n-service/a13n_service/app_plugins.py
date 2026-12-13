"""Installed App metadata and immutable accepted activation; discovery is explicit at assembly.

Apps are trusted installed code. Business database histories remain independent of the Core graph.
Tenant work enters through host-owned dispatch; process resources live on the host exit stack.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Literal
from urllib.parse import quote

from pydantic import BaseModel, ConfigDict

from a13n_service.app_provenance import APP_ID_MAX_LENGTH, APP_ID_PATTERN
from a13n_service.infra.errors import ServiceError, not_found
from a13n_service.providers.registry import ProviderKind, ProviderTypeRef, Registry

ThemeAppearance = Literal["light", "dark", "both"]
ThemeText = str | dict[str, str]
THEME_ID_PATTERN = r"^[a-z][a-z0-9]*(?:[-_][a-z0-9]+)*$"
BUILTIN_THEME_IDS: tuple[str, ...] = (
    "light",
    "dark",
    "dracula",
    "tokyo-night",
    "catppuccin-mocha",
    "nord",
    "gruvbox-dark",
    "paper",
    "catppuccin-latte",
    "github-light",
    "solarized-light",
)
BUILTIN_THEME_REFS: frozenset[str] = frozenset(f"core:{theme_id}" for theme_id in BUILTIN_THEME_IDS)
ORG_THEME_SETTING_KEY = "app_plugin_theme"


def _validate_relative_path(path: str) -> None:
    if not path or PurePosixPath(path).is_absolute() or ".." in PurePosixPath(path).parts:
        raise ValueError(f"App asset paths must be package-relative: {path}")


def _validate_theme_text(value: str | Mapping[str, str]) -> str | dict[str, str]:
    if isinstance(value, str):
        if not value.strip():
            raise ValueError("Theme text must be non-empty")
        return value
    if not value or any(
        not isinstance(k, str) or not isinstance(v, str) or not k.strip() or not v.strip() for k, v in value.items()
    ):
        raise ValueError("Theme localized text entries must be non-empty")
    return dict(value)


@dataclass(frozen=True)
class ThemeAsset:
    """A selectable Console theme/skin shipped inside an App plugin's frontend asset tree."""

    id: str
    label: str | Mapping[str, str]
    stylesheet: str
    appearance: ThemeAppearance = "both"
    description: str | Mapping[str, str] | None = None
    preview: tuple[str, ...] = ()
    title: str | None = None
    logo: str | None = None
    favicon: str | None = None

    def __post_init__(self) -> None:
        if len(self.id) > 64 or not re.fullmatch(THEME_ID_PATTERN, self.id):
            raise ValueError(f"Invalid theme ID: {self.id}")
        object.__setattr__(self, "label", _validate_theme_text(self.label))
        if self.description is not None:
            object.__setattr__(self, "description", _validate_theme_text(self.description))
        if self.appearance not in ("light", "dark", "both"):
            raise ValueError(f"Unsupported theme appearance: {self.appearance}")
        _validate_relative_path(self.stylesheet)
        if not self.stylesheet.lower().endswith(".css"):
            raise ValueError(f"Theme stylesheet must be a .css file: {self.stylesheet}")
        if self.logo is not None:
            _validate_relative_path(self.logo)
        if self.favicon is not None:
            _validate_relative_path(self.favicon)
        if self.title is not None and (not self.title.strip() or len(self.title) > 128):
            raise ValueError("Theme title must be non-empty and up to 128 characters")
        preview = tuple(self.preview)
        if len(preview) > 6 or any(not isinstance(item, str) or not item.strip() or len(item) > 64 for item in preview):
            raise ValueError("Theme preview swatches must contain up to 6 non-empty strings")
        object.__setattr__(self, "preview", preview)


@dataclass(frozen=True)
class Frontend:
    """A complete prebuilt asset tree inside an importable Python package."""

    package: str
    directory: str
    entry: str | None = None
    styles: tuple[str, ...] = ()
    themes: tuple[ThemeAsset, ...] = ()
    bridge: int = 1

    def __post_init__(self) -> None:
        themes = tuple(self.themes)
        object.__setattr__(self, "themes", themes)
        theme_ids = [theme.id for theme in themes]
        if len(set(theme_ids)) != len(theme_ids):
            raise ValueError("Duplicate theme ID in App frontend")
        if self.entry is None and not themes:
            object.__setattr__(self, "entry", "index.js")
        if self.entry is None and self.styles:
            raise ValueError("Theme-only App frontends cannot declare generic styles")
        _validate_relative_path(self.directory)
        if self.entry is not None:
            _validate_relative_path(self.entry)
        for path in self.styles:
            _validate_relative_path(path)
        if self.bridge != 1:
            raise ValueError(f"Unsupported Console App bridge: {self.bridge}")


@dataclass(frozen=True)
class AppManifest:
    """Detached process inventory: no executable callbacks or configuration values."""

    app_id: str
    name: str
    distribution: str
    version: str
    factory_keys: frozenset[str] = frozenset()
    frontend: Frontend | None = None
    has_run_seal_subscribers: bool = False
    provider_types: tuple[ProviderTypeRef, ...] = ()

    def __post_init__(self) -> None:
        if len(self.app_id) > APP_ID_MAX_LENGTH or not re.fullmatch(APP_ID_PATTERN, self.app_id):
            raise ValueError(f"Invalid App ID: {self.app_id}")
        object.__setattr__(self, "factory_keys", frozenset(self.factory_keys))
        object.__setattr__(
            self, "provider_types", tuple(sorted(set(self.provider_types), key=lambda ref: (ref.kind, ref.type)))
        )

    def asset_url(self, path: str) -> str:
        return f"/api/v1/app-plugins/{self.app_id}/assets/{quote(self.version, safe='')}/{path}"


class AppPolicy(BaseModel):
    """The `app_plugins` namespace of Organization.settings. Missing entries are disabled."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    enabled: tuple[str, ...] = ()


class AcceptedApp(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    app_id: str
    distribution: str
    version: str
    factory_keys: tuple[str, ...]
    enabled: bool
    provider_types: tuple[ProviderTypeRef, ...] = ()


class AppActivation(BaseModel):
    """Run-owned data, including disabled ownership. Empty legacy rows authorize no App factories."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    schema_version: Literal[1, 2] = 1
    organization_version: int | None = None
    apps: tuple[AcceptedApp, ...] = ()

    def factory_enabled(self, key: str, installed: AppCatalog) -> bool:
        for app in self.apps:
            if key in app.factory_keys:
                return app.enabled
        # A newly installed/owned factory cannot acquire authority from an older accepted selection.
        return installed.owner(key) is None

    def storage_dump(self) -> dict:
        if self.schema_version == 1:
            return self.model_dump(mode="json", exclude={"apps": {"__all__": {"provider_types"}}})
        return self.model_dump(mode="json")

    def provider_owner(self, kind: ProviderKind, type_: str, registry: Registry) -> str | None:
        ref = ProviderTypeRef(kind=kind, type=type_)
        for app in self.apps:
            if ref in app.provider_types:
                return app.app_id
        return registry.owner_app_id(kind, type_)

    def provider_enabled(self, kind: ProviderKind, type_: str, registry: Registry) -> bool:
        ref = ProviderTypeRef(kind=kind, type=type_)
        for app in self.apps:
            if ref in app.provider_types:
                return app.enabled
        return registry.owner_app_id(kind, type_) is None

    def require_installed(self, installed: AppCatalog) -> None:
        for accepted in self.apps:
            if not accepted.enabled:
                continue
            current = installed.find(accepted.app_id)
            if current is None or (
                current.distribution,
                current.version,
                tuple(sorted(current.factory_keys)),
                current.provider_types,
            ) != (accepted.distribution, accepted.version, accepted.factory_keys, accepted.provider_types):
                raise ServiceError(
                    "conflict",
                    "The worker's installed App does not match the accepted Run selection",
                    {"reason": "app_inventory_mismatch", "app_id": accepted.app_id},
                )


@dataclass(frozen=True)
class AppCatalog:
    apps: tuple[AppManifest, ...] = ()

    def __post_init__(self) -> None:
        ids: set[str] = set()
        keys: set[str] = set()
        for app in self.apps:
            if app.app_id in ids:
                raise ValueError(f"Duplicate App ID: {app.app_id}")
            if duplicate := keys & app.factory_keys:
                raise ValueError(f"Duplicate App factory ownership: {sorted(duplicate)}")
            ids.add(app.app_id)
            keys.update(app.factory_keys)

    def find(self, app_id: str) -> AppManifest | None:
        return next((app for app in self.apps if app.app_id == app_id), None)

    def require(self, app_id: str) -> AppManifest:
        if (app := self.find(app_id)) is None:
            raise not_found("app_plugin", app_id)
        return app

    def owner(self, factory_key: str) -> str | None:
        return next((app.app_id for app in self.apps if factory_key in app.factory_keys), None)

    @property
    def factory_keys(self) -> tuple[str, ...]:
        return tuple(sorted(key for app in self.apps for key in app.factory_keys))

    def capture(self, policy: AppPolicy, organization_version: int) -> AppActivation:
        return AppActivation(
            schema_version=2 if any(app.provider_types for app in self.apps) else 1,
            organization_version=organization_version,
            apps=tuple(
                AcceptedApp(
                    app_id=app.app_id,
                    distribution=app.distribution,
                    version=app.version,
                    factory_keys=tuple(sorted(app.factory_keys)),
                    enabled=app.app_id in policy.enabled,
                    provider_types=app.provider_types,
                )
                for app in self.apps
            ),
        )
