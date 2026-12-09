"""Surface-neutral App Plugin manifest, configuration, and Run admission types."""

from collections.abc import Callable
from dataclasses import dataclass, field
from ntpath import isreserved
from typing import Annotated, Literal

from a13n_harness.plugin_factories import HarnessPluginFactory
from pydantic import BaseModel, ConfigDict, Field, JsonValue, StringConstraints, field_validator, model_validator

AppId = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9]*(?:[-_][a-z0-9]+)*$", max_length=64)]
AppSurface = Literal["home", "notification_presenter"]
AppThemeAppearance = Literal["light", "dark", "both"]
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
AppThemeRef = Annotated[
    str,
    StringConstraints(
        pattern=r"^(?:core|system|[a-z][a-z0-9]*(?:[-_][a-z0-9]+)*:[a-z][a-z0-9]*(?:[-_][a-z0-9]+)*)$",
        max_length=129,
    ),
]
AppText = str | dict[str, str]
AppHost = Literal["webui", "terminal", "cli", "acp_stdio", "embedded"]
AppIngress = Literal["owner_browser", "guest_prompt", "terminal", "cli", "acp_client", "connector", "system", "app"]
AppPurpose = Literal["conversation", "bot", "live_executor", "memory_organization", "app_thread"]
AppRunRole = Literal["ordinary", "coordinator", "worker", "subagent"]
AppAgentKind = Literal["agent", "markdown", "dynamic", "bot", "live", "memory", "app"]


class _Value(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class AppOptions(_Value):
    enabled: bool = True
    harness_plugin: bool = True
    configuration: dict[str, JsonValue] = Field(default_factory=dict)
    development_assets: str | None = None
    model: str | None = Field(default=None, min_length=1, max_length=128)
    agent: str | None = Field(default=None, min_length=1, max_length=128)
    instructions: str = Field(default="", max_length=1024 * 1024)


class AppModelProfile(_Value):
    default_instructions: str = Field(default="", max_length=1024 * 1024)
    label: str | None = Field(default=None, min_length=1, max_length=128)
    description: str | None = Field(default=None, min_length=1, max_length=2048)


class AppSurfaces(_Value):
    home: AppId | None = None
    notification_presenter: AppId | None = None
    notification_urgent: Literal["core", "presenter"] = "core"
    theme: AppThemeRef | None = None


class AppPluginConfiguration(_Value):
    paths: tuple[str, ...] = ()
    apps: dict[AppId, AppOptions] = Field(default_factory=dict)
    surfaces: AppSurfaces = Field(default_factory=AppSurfaces)

    @field_validator("paths", mode="before")
    @classmethod
    def _decode_yaml_paths(cls, value: object) -> object:
        return tuple(value) if isinstance(value, list) else value


def _validate_app_text(value: AppText) -> AppText:
    if isinstance(value, str):
        if not value.strip():
            raise ValueError("Theme text must be non-empty")
        return value
    if not value or any(not k.strip() or not v.strip() for k, v in value.items()):
        raise ValueError("Theme localized text entries must be non-empty")
    return value


class AppThemeDefinition(_Value):
    """A selectable WebUI theme/skin contribution shipped in an App's frontend assets."""

    id: AppId
    label: AppText
    description: AppText | None = None
    appearance: AppThemeAppearance = "both"
    stylesheet: str = Field(min_length=1, max_length=256)
    preview: tuple[str, ...] = Field(default=(), max_length=6)
    title: str | None = Field(default=None, min_length=1, max_length=128)
    logo: str | None = Field(default=None, min_length=1, max_length=256)
    favicon: str | None = Field(default=None, min_length=1, max_length=256)

    @field_validator("label")
    @classmethod
    def _valid_label(cls, value: AppText) -> AppText:
        return _validate_app_text(value)

    @field_validator("description")
    @classmethod
    def _valid_description(cls, value: AppText | None) -> AppText | None:
        return None if value is None else _validate_app_text(value)

    @field_validator("title")
    @classmethod
    def _valid_title(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("Theme title must be non-empty")
        return value

    @field_validator("stylesheet")
    @classmethod
    def _css_stylesheet(cls, value: str) -> str:
        if not value.lower().endswith(".css"):
            raise ValueError("Theme stylesheet must be a .css file")
        return value

    @field_validator("preview")
    @classmethod
    def _valid_preview(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if any(not item.strip() or len(item) > 64 for item in value):
            raise ValueError("Theme preview swatch values must be non-empty strings up to 64 characters")
        return value


class FrontendAssets(_Value):
    """A complete prebuilt asset tree, relative to a local manifest or package resources."""

    directory: str
    package: str | None = None
    entry: str | None = Field(default=None, min_length=1)
    styles: tuple[str, ...] = ()
    themes: tuple[AppThemeDefinition, ...] = ()
    surfaces: tuple[AppSurface, ...] = ()
    bridge: Literal[1] = 1

    @model_validator(mode="after")
    def _validate_contributions(self) -> "FrontendAssets":
        theme_ids = [theme.id for theme in self.themes]
        if len(set(theme_ids)) != len(theme_ids):
            raise ValueError("Duplicate theme ID in frontend assets")
        if self.entry is None and not self.themes:
            object.__setattr__(self, "entry", "index.js")
        if self.entry is None and self.surfaces:
            raise ValueError("Frontend surfaces require an entry module")
        if self.entry is None and self.styles:
            raise ValueError("Frontend styles require an entry module")
        return self


class AppPluginDefinition(_Value):
    app_id: AppId
    name: str = Field(min_length=1, max_length=128)
    version: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9.+_-]*$", max_length=128)
    runtime_ref: str | None = None
    web_ref: str | None = None
    frontend: FrontendAssets | None = None
    model_profile: AppModelProfile | None = None

    @field_validator("app_id")
    @classmethod
    def _portable_app_id(cls, value: str) -> str:
        if value == "core":
            raise ValueError("The core App ID is reserved by the host")
        if isreserved(value):
            raise ValueError("The App ID is reserved on Windows")
        return value


@dataclass(frozen=True, slots=True, kw_only=True)
class AttachTarget:
    host: AppHost
    ingress: AppIngress
    purpose: AppPurpose
    role: AppRunRole
    source_kind: AppAgentKind
    source_id: str
    thread_id: str
    root_thread_id: str
    project_id: str | None = None
    parent_thread_id: str | None = None
    coordinator_thread_id: str | None = None
    base_agent_id: str | None = None
    roster_name: str | None = None
    owner_app_id: AppId | None = None
    app_key: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class AttachSelector:
    hosts: frozenset[AppHost] | None = None
    ingresses: frozenset[AppIngress] | None = None
    purposes: frozenset[AppPurpose] = frozenset({"conversation", "bot", "live_executor"})
    roles: frozenset[AppRunRole] | None = None
    source_kinds: frozenset[AppAgentKind] | None = None
    source_ids: frozenset[str] | None = None
    project_ids: frozenset[str | None] | None = None
    thread_ids: frozenset[str] | None = None

    def matches(self, target: AttachTarget) -> bool:
        if self.ingresses is None and target.ingress == "guest_prompt":
            return False
        return all(
            values is None or value in values
            for values, value in (
                (self.hosts, target.host),
                (self.ingresses, target.ingress),
                (self.purposes, target.purpose),
                (self.roles, target.role),
                (self.source_kinds, target.source_kind),
                (self.source_ids, target.source_id),
                (self.project_ids, target.project_id),
                (self.thread_ids, target.thread_id),
            )
        )


@dataclass(frozen=True, slots=True)
class AttachRule:
    attachment_id: str
    factory: type[HarnessPluginFactory]
    selector: AttachSelector = field(default_factory=AttachSelector)
    filter: Callable[[AttachTarget], bool] | None = None


class AppPluginDiagnostic(_Value):
    app_id: str
    origin: str
    layer: Literal["discovery", "harness", "backend", "frontend", "surface"]
    code: str
    message: str
