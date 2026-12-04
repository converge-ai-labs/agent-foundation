"""Surface-neutral App Plugin manifest, configuration, and Run admission types."""

from collections.abc import Callable
from dataclasses import dataclass, field
from ntpath import isreserved
from typing import Annotated, Literal

from a13n_harness.plugin_factories import HarnessPluginFactory
from pydantic import BaseModel, ConfigDict, Field, JsonValue, StringConstraints, field_validator

AppId = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9]*(?:[-_][a-z0-9]+)*$", max_length=64)]
AppSurface = Literal["home", "notification_presenter"]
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


class AppPluginConfiguration(_Value):
    paths: tuple[str, ...] = ()
    apps: dict[AppId, AppOptions] = Field(default_factory=dict)
    surfaces: AppSurfaces = Field(default_factory=AppSurfaces)

    @field_validator("paths", mode="before")
    @classmethod
    def _decode_yaml_paths(cls, value: object) -> object:
        return tuple(value) if isinstance(value, list) else value


class FrontendAssets(_Value):
    """A complete prebuilt asset tree, relative to a local manifest or package resources."""

    directory: str
    package: str | None = None
    entry: str = "index.js"
    styles: tuple[str, ...] = ()
    surfaces: tuple[AppSurface, ...] = ()
    bridge: Literal[1] = 1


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
