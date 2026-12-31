"""Configuration documents with additive fields and strict known contracts."""

from __future__ import annotations

import hashlib
import ipaddress
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Literal, Self, get_args, get_origin
from unicodedata import category
from urllib.parse import SplitResult, unquote_plus, urlsplit

from a13n_harness import PrivateNetworkAccess, RunConfiguration, ToolExecutionConfig
from a13n_harness.capabilities.browser.discovery import parse_cdp_url, validate_cdp_header
from a13n_harness.capabilities.browser.geometry import DisplaySize
from a13n_harness.compaction import BackgroundCompactionPolicy
from a13n_harness.models.codex_live import CodexLiveVoice
from a13n_harness.providers.environment.remote_envd.configuration import (
    HttpEnvdConnectionConfiguration,
    RemoteEnvdStateData,
    WebSocketEnvdConnectionConfiguration,
)
from a13n_harness.spec import FileUnderstandingPolicy, HarnessModelCharacteristics
from a13n_harness.tools.prefix import ToolPrefix, derive_tool_prefix
from a13n_harness.tools.tool_search import ToolSearchConfiguration, validate_group
from a13n_harness.toolsets.file_media import NativeInputMediaKind
from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    JsonValue,
    SerializerFunctionWrapHandler,
    StrictBool,
    ValidationInfo,
    WrapSerializer,
    field_validator,
    model_validator,
)
from pydantic_ai.messages import Authority

from a13n_harness_ui.app_plugin_types import AppPluginConfiguration
from a13n_harness_ui.content_plugins import InstalledContentPlugin
from a13n_harness_ui.environment_bindings import (
    BrowserBindingKeys,
    EnvironmentBindingSelection,
    validate_environment_bindings,
    validate_environment_selection,
)
from a13n_harness_ui.environment_profiles import built_in_environment_profile
from a13n_harness_ui.errors import ConfigurationError
from a13n_harness_ui.mcp_apps.origins import origin
from a13n_harness_ui.settings import (
    DEFAULT_MAX_OBJECT_BYTES,
    DEFAULT_SUBAGENT_DETAIL_RETENTION_DAYS,
    ObjectSizeLimit,
    ObjectStoreSettings,
    SubagentDetailRetentionDays,
)
from a13n_harness_ui.subagents import BuiltinSubagentName

MEDIA_KINDS: tuple[NativeInputMediaKind, ...] = ("image", "video", "audio", "document")

_RESOURCE_ID = r"^[a-z][a-z0-9]*(?:-[a-z0-9]+)+$"
_NAME = r"^[a-z][a-z0-9]*(?:[-_][a-z0-9]+)*$"
_CATALOG_KEY = r"^[A-Za-z0-9][A-Za-z0-9._:/-]*$"
_ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_SECRET_FIELD_NAMES = frozenset(
    {
        "access_token",
        "api_key",
        "authorization",
        "bearer_token",
        "client_secret",
        "credential",
        "password",
        "private_key",
        "refresh_token",
        "secret",
    }
)

type ResourceId = Annotated[str, Field(min_length=3, max_length=128, pattern=_RESOURCE_ID)]
type CatalogKey = Annotated[str, Field(min_length=1, max_length=200, pattern=_CATALOG_KEY)]
type ToolName = Annotated[str, Field(min_length=1, max_length=128, pattern=_CATALOG_KEY)]
type McpToolName = Annotated[str, Field(min_length=1, max_length=128)]
type RosterName = Annotated[str, Field(min_length=1, max_length=63, pattern=_NAME)]
type SourceDigest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class StrictModel(BaseModel):
    """Immutable strict behavior shared by serialized contracts."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True, allow_inf_nan=False)

    @model_validator(mode="before")
    @classmethod
    def _normalize_serialized_collections(cls, value: object) -> object:
        if not isinstance(value, dict):
            return value
        normalized = dict(value)
        for name, model_field in cls.model_fields.items():
            raw = normalized.get(name)
            if isinstance(raw, list) and _contains_tuple(model_field.annotation):
                normalized[name] = tuple(raw)
        return normalized


class ConfigurationModel(StrictModel):
    """Retain additive JSON fields without interpreting them as execution policy."""

    model_config = ConfigDict(extra="allow")
    # Pydantic uses this narrower annotation to validate retained JSON extras.
    __pydantic_extra__: dict[str, JsonValue] = Field(init=False)


class BackgroundCompactionConfiguration(BackgroundCompactionPolicy, ConfigurationModel):
    enabled: bool = True

    @model_validator(mode="before")
    @classmethod
    def _boolean_switch(cls, value: object) -> object:
        return {"enabled": value} if isinstance(value, bool) else value


class ProcessConfiguration(ConfigurationModel):
    object_store: ObjectStoreSettings = Field(default_factory=ObjectStoreSettings)
    max_object_bytes: ObjectSizeLimit = DEFAULT_MAX_OBJECT_BYTES
    subagent_detail_retention_days: SubagentDetailRetentionDays = DEFAULT_SUBAGENT_DETAIL_RETENTION_DAYS
    pricing_auto_update: bool = True
    update_check: bool = True
    terminal_update_check: bool = True
    log_level: str = Field(default="INFO", min_length=1, max_length=32)
    log_format: Literal["pretty", "json"] = "pretty"

    @field_validator("log_level")
    @classmethod
    def _normalize_log_level(cls, value: str) -> str:
        normalized = value.upper()
        if normalized not in {"CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG"}:
            raise ValueError("log_level must be a standard logging level")
        return normalized


class GlobalDefaults(ConfigurationModel):
    project: ResourceId | None = None
    agent: ResourceId | None = None
    environment_profile: ResourceId | None = None
    harness_plugins: tuple[ResourceId, ...] = ()
    environment_run_extensions: tuple[ResourceId, ...] = ()
    mcp_servers: tuple[ResourceId, ...] = ()

    @field_validator("harness_plugins", "environment_run_extensions", "mcp_servers")
    @classmethod
    def _unique_ids(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if len(value) != len(set(value)):
            raise ValueError("default resource IDs must be unique and ordered")
        return value


class TerminalDisplayConfiguration(ConfigurationModel):
    theme: Literal["auto", "dark", "light"] = "auto"
    mode: Literal["concise", "detailed"] = "concise"
    show_status: bool = True
    max_tool_result_lines: int = Field(default=5, ge=1, le=200)
    max_tool_argument_chars: int = Field(default=8192, ge=128, le=65536)


class ToolExecutionConfiguration(ToolExecutionConfig):
    """Harness UI waits inline by default while retaining immediate handoff support."""


@dataclass
class SourceAliasWarnings:
    """Validation context supplied only when loading editable source documents."""

    messages: list[str] = field(default_factory=list)


def _normalize_legacy_alias(
    value: dict[str, object], legacy: str, canonical: str, *, reject_conflicts: bool
) -> dict[str, object]:
    if legacy not in value:
        return value
    old = value[legacy]
    if reject_conflicts and canonical in value and not _alias_values_agree(canonical, old, value[canonical]):
        raise ValueError(f"{legacy} and {canonical} must agree")
    normalized = value.copy()
    del normalized[legacy]
    normalized.setdefault(canonical, old)
    return normalized


class ToolsConfiguration(ConfigurationModel):
    """Application-owned tool switches and uniform interactive waiting policy."""

    enable_ask_user_question: bool = True
    ask_user_question_mode: Literal["async", "sync"] = "async"
    interaction_timeout_seconds: float = Field(
        default=120.0,
        gt=0,
        allow_inf_nan=False,
    )
    enable_codeact: bool = True
    execution: ToolExecutionConfiguration = Field(default_factory=ToolExecutionConfiguration)

    @property
    def question_mode(self) -> Literal["async", "sync"] | None:
        return self.ask_user_question_mode if self.enable_ask_user_question else None

    @model_validator(mode="before")
    @classmethod
    def _read_question_policy(cls, value: object, info: ValidationInfo) -> object:
        if not isinstance(value, dict):
            return value
        if {"enable_user_input", "user_input_timeout_seconds"} & value.keys():
            raise ValueError("Obsolete question settings must be replaced with ask_user_question settings")
        source = info.context
        legacy = "ask_user_question_timeout_seconds"
        canonical = "interaction_timeout_seconds"
        normalized = _normalize_legacy_alias(
            value, legacy, canonical, reject_conflicts=isinstance(source, SourceAliasWarnings)
        )
        if normalized is not value and isinstance(source, SourceAliasWarnings):
            source.messages.append(f"Deprecated configuration field tools.{legacy}; use tools.{canonical}.")
        return normalized


class AgentCreationConfiguration(ConfigurationModel):
    """Unified policy governing Agents and Models for agent-initiated creation."""

    allowed_agents: tuple[ResourceId, ...] | None = None
    default_agent: ResourceId | None = None
    allowed_models: tuple[ResourceId, ...] = ()
    default_model: ResourceId | None = None

    def allows_agent(self, agent_id: str) -> bool:
        return self.allowed_agents is None or agent_id in self.allowed_agents

    def subagent_models(self, parent_model: str) -> tuple[str, ...]:
        if parent_model in self.allowed_models:
            return self.allowed_models
        return (*self.allowed_models, parent_model)

    def subagent_default_model(self, parent_model: str) -> str:
        return self.default_model or parent_model

    def select_model(self, model: str | None, *, subagent_parent_model: str | None = None) -> str:
        allowed = self.allowed_models
        default = self.default_model
        if subagent_parent_model is not None:
            allowed = self.subagent_models(subagent_parent_model)
            default = self.subagent_default_model(subagent_parent_model)
        selected = default if model is None else model
        if selected is None or selected not in allowed:
            raise ConfigurationError(
                "Choose a model from the allowed models in Settings > Agents.", code="creation_model_not_allowed"
            )
        return selected

    @field_validator("allowed_agents")
    @classmethod
    def _unique_agents(cls, value: tuple[ResourceId, ...] | None) -> tuple[ResourceId, ...] | None:
        if value is not None and len(value) != len(set(value)):
            raise ValueError("agent_creation.allowed_agents must contain unique configured Agent IDs")
        return value

    @field_validator("allowed_models")
    @classmethod
    def _unique_models(cls, value: tuple[ResourceId, ...]) -> tuple[ResourceId, ...]:
        if len(value) != len(set(value)):
            raise ValueError("agent_creation.allowed_models must contain unique configured Model IDs")
        return value

    @model_validator(mode="after")
    def _defaults_are_allowed(self) -> Self:
        if (
            self.default_agent is not None
            and self.allowed_agents is not None
            and self.default_agent not in self.allowed_agents
        ):
            raise ValueError("agent_creation.default_agent must be one of agent_creation.allowed_agents")
        if self.default_model is not None and self.default_model not in self.allowed_models:
            raise ValueError("agent_creation.default_model must be one of agent_creation.allowed_models")
        return self


class DynamicSubagentsConfiguration(ConfigurationModel):
    enabled: bool = False

    @model_validator(mode="before")
    @classmethod
    def _no_obsolete_model_policy(cls, value: object) -> object:
        if isinstance(value, dict) and {"allowed_models", "default_model"} & value.keys():
            raise ValueError(
                "Obsolete subagents.dynamic model settings (allowed_models, default_model) "
                "must be moved to top-level agent_creation"
            )
        return value


def _alias_values_agree(key: str, legacy: object, canonical: object) -> bool:
    if key == "interaction_timeout_seconds" and type(legacy) in (int, float) and type(canonical) in (int, float):
        return legacy == canonical
    if key == "allowed_models" and isinstance(legacy, (list, tuple)) and isinstance(canonical, (list, tuple)):
        return len(legacy) == len(canonical) and all(
            type(left) is type(right) and left == right for left, right in zip(legacy, canonical, strict=True)
        )
    return type(legacy) is type(canonical) and legacy == canonical


def normalize_legacy_agent_creation(
    data: dict[str, object], *, mode: Literal["source", "snapshot"]
) -> tuple[dict[str, object], tuple[str, ...]]:
    """Lift historical subagents.dynamic model policy without mutating the input."""
    subagents = data.get("subagents")
    if not isinstance(subagents, dict):
        return data, ()
    dynamic = subagents.get("dynamic")
    if not isinstance(dynamic, dict):
        return data, ()
    keys = tuple(key for key in ("allowed_models", "default_model") if key in dynamic)
    if not keys:
        return data, ()
    cleaned_dynamic = {key: item for key, item in dynamic.items() if key not in keys}
    updated: dict[str, object] = {**data, "subagents": {**subagents, "dynamic": cleaned_dynamic}}
    existing = data.get("agent_creation", {})
    if not isinstance(existing, dict):
        return updated, keys  # The configured canonical value still has to pass validation.
    merged = dict(existing)
    for key in keys:
        legacy = dynamic[key]
        if mode == "source" and key in merged and not _alias_values_agree(key, legacy, merged[key]):
            raise ValueError(f"subagents.dynamic.{key} and agent_creation.{key} must agree")
        merged.setdefault(key, legacy)
    updated["agent_creation"] = merged
    return updated, keys


class SubagentsConfiguration(ConfigurationModel):
    """Named release-owned children automatically included in the root roster."""

    include: tuple[BuiltinSubagentName, ...] = ()
    max_concurrent: int = Field(default=8, ge=1, strict=True)
    dynamic: DynamicSubagentsConfiguration = Field(default_factory=DynamicSubagentsConfiguration)

    @field_validator("include")
    @classmethod
    def _unique_names(cls, value: tuple[BuiltinSubagentName, ...]) -> tuple[BuiltinSubagentName, ...]:
        if len(value) != len(set(value)):
            raise ValueError("included built-in subagent names must be unique and ordered")
        return value


class InputConfiguration(ConfigurationModel):
    """Global user-input scheduling and captured long-text delivery policy."""

    steering_mode: Literal["immediate", "queued"] = "immediate"
    long_text_threshold_chars: int | None = Field(default=8000, ge=1)


class ShellReviewConfiguration(ConfigurationModel):
    """Optional Host shortcut; disabled leaves Agent capability policy untouched."""

    enable: bool = False
    guardian_credits: bool = False
    risk_threshold: Literal["low", "medium", "high", "extra_high"] | None = None
    model: ResourceId | None = None
    on_flagged: Literal["deny", "approval_required"] | None = None
    on_error: Literal["deny", "approval_required", "allow"] | None = None

    @field_validator("model")
    @classmethod
    def _model_id(cls, value: str | None) -> str | None:
        if value is not None:
            _require_id_prefix(value, "model-")
        return value


class SecurityConfiguration(ConfigurationModel):
    shell_review: ShellReviewConfiguration = Field(default_factory=ShellReviewConfiguration)


class McpAppsSandboxConfiguration(ConfigurationModel):
    bind: str = "127.0.0.1"
    port: int = Field(default=0, ge=0, le=65535)
    public_url: str | None = None

    @field_validator("bind")
    @classmethod
    def _bind_address(cls, value: str) -> str:
        return str(ipaddress.ip_address(value))

    @field_validator("public_url")
    @classmethod
    def _public_origin(cls, value: str | None) -> str | None:
        return None if value is None else origin(value)


class McpAppsConfiguration(ConfigurationModel):
    """App servers automatically added to every root and child Agent in WebUI."""

    enabled: bool = False
    servers: tuple[ResourceId, ...] = Field(default=(), max_length=128)
    sandbox: McpAppsSandboxConfiguration = Field(default_factory=McpAppsSandboxConfiguration)


class BotConfiguration(ConfigurationModel):
    """Built-in Bot Agent/Model selections, instructions and Host scheduling policy."""

    enabled: bool = False
    agent: ResourceId | None = None
    model: ResourceId | None = None
    files_enabled: bool | None = None
    shell_enabled: bool | None = None
    computer_enabled: bool | None = None
    instructions: str = Field(default="", max_length=1024 * 1024)
    heartbeat_enabled: bool = True
    interval_seconds: int = Field(default=3600, ge=60, le=86400)
    connector_interval_seconds: int = Field(default=60, ge=1, le=86400)


ComposerSendShortcut = Literal["enter", "mod-enter"]


class WebUiShortcutsConfiguration(ConfigurationModel):
    new_chat: Literal["off", "mod-shift-o", "mod-n"] = Field(default="off", exclude_if=lambda value: value == "off")
    search_chats: Literal["mod-f", "mod-k", "both", "off"] = Field(
        default="mod-f", exclude_if=lambda value: value == "mod-f"
    )
    toggle_sidebar: Literal["off", "mod-b", "mod-shift-s"] = Field(
        default="off", exclude_if=lambda value: value == "off"
    )
    toggle_supporting_panel: Literal["off", "mod-j"] = Field(default="off", exclude_if=lambda value: value == "off")
    open_files: Literal["off", "mod-shift-e"] = Field(default="off", exclude_if=lambda value: value == "off")
    open_changes: Literal["off", "mod-shift-g"] = Field(default="off", exclude_if=lambda value: value == "off")
    terminal: Literal["ctrl-backtick", "off"] = Field(
        default="ctrl-backtick", exclude_if=lambda value: value == "ctrl-backtick"
    )
    open_settings: Literal["off", "mod-comma"] = Field(default="off", exclude_if=lambda value: value == "off")


class WebUiSchedulesConfiguration(ConfigurationModel):
    retention_limit: int = Field(default=20, strict=True, ge=1, le=500)


class ComputerConfiguration(ConfigurationModel):
    """Settings for the built-in Live Computer executor."""

    enabled: bool = False
    model: ResourceId | None = None
    compaction_model: ResourceId | None = None
    thinking: Literal["minimal", "low", "medium", "high"] = "low"
    voice: str | None = Field(default=None, min_length=1, max_length=128)
    default_mode: Literal["guide", "control"] = "guide"
    files_enabled: bool = True
    shell_enabled: bool = True
    native_overlay: Literal["auto", "off"] = "auto"
    instructions: str = Field(default="", max_length=1024 * 1024)


class NewRunSummaryReminderConfiguration(ConfigurationModel):
    enabled: bool = False
    threshold: float = Field(default=0.50, gt=0.0, le=1.0, exclude_if=lambda value: value == 0.50)

    @model_validator(mode="before")
    @classmethod
    def _boolean_switch(cls, value: object) -> object:
        return {"enabled": value} if isinstance(value, bool) else value


class WebUiConfiguration(ConfigurationModel):
    send_shortcut: ComposerSendShortcut = Field(default="enter", exclude_if=lambda value: value == "enter")
    shortcuts: WebUiShortcutsConfiguration = Field(
        default_factory=WebUiShortcutsConfiguration, exclude_if=lambda value: value == WebUiShortcutsConfiguration()
    )
    coordinator_by_default: bool = Field(default=False, exclude_if=lambda value: not value)
    new_run_summary_reminder: NewRunSummaryReminderConfiguration = Field(
        default_factory=NewRunSummaryReminderConfiguration,
        exclude_if=lambda value: value == NewRunSummaryReminderConfiguration(),
    )
    allowed_origins: tuple[str, ...] = ()
    bot: BotConfiguration = Field(default_factory=BotConfiguration)
    computer: ComputerConfiguration = Field(
        default_factory=ComputerConfiguration, exclude_if=lambda value: value == ComputerConfiguration()
    )
    schedules: WebUiSchedulesConfiguration = Field(
        default_factory=WebUiSchedulesConfiguration,
        exclude_if=lambda value: value == WebUiSchedulesConfiguration(),
    )

    mcp_apps: McpAppsConfiguration = Field(default_factory=McpAppsConfiguration)

    @field_validator("allowed_origins")
    @classmethod
    def _allowed_origins(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(value if value == "*" else origin(value) for value in values)


DEFAULT_CODEX_DICTATION_MODEL = "gpt-6-luna"


class CodexDictationConfiguration(ConfigurationModel):
    group: ResourceId | None = None
    account: str | None = Field(default=None, pattern=r"^acct-[a-zA-Z0-9_-]+$", max_length=128)
    model: str = Field(default=DEFAULT_CODEX_DICTATION_MODEL, pattern=r"^[^\s:]+$", max_length=480)

    @model_validator(mode="after")
    def _one_source(self) -> Self:
        if self.group and self.account:
            raise ValueError("Codex dictation selects either an account or a subscription group")
        return self


class DictationConfiguration(ConfigurationModel):
    backend: Literal["model", "codex"] = "model"
    model: ResourceId | None = None
    codex: CodexDictationConfiguration = Field(default_factory=CodexDictationConfiguration)
    context_words: int = Field(default=2000, ge=0, le=10000)


class MediaUnderstandingConfiguration(ConfigurationModel):
    """Application defaults for native-first file-media understanding."""

    image: ResourceId | None = None
    video: ResourceId | None = None
    audio: ResourceId | None = None
    document: ResourceId | None = None

    @field_validator("image", "video", "audio", "document")
    @classmethod
    def _model_id(cls, value: str | None) -> str | None:
        if value is not None:
            _require_id_prefix(value, "model-")
        return value

    def selections(self) -> dict[NativeInputMediaKind, str]:
        values: dict[NativeInputMediaKind, str | None] = {
            "image": self.image,
            "video": self.video,
            "audio": self.audio,
            "document": self.document,
        }
        return {kind: value for kind, value in values.items() if value is not None}


class LiveConfiguration(ConfigurationModel):
    """Built-in voice executor using an existing Codex subscription Model."""

    enabled: bool = False
    model: ResourceId | None = None
    # Retain legacy values so immutable configuration generations remain readable.
    # Voice admission rejects them before any provider access.
    voice: CodexLiveVoice | Literal["marin", "cedar"] = "cove"
    files_enabled: bool = True
    instructions: str = Field(default="", max_length=64 * 1024)

    @model_validator(mode="after")
    def _selected_model(self) -> Self:
        if self.model is not None:
            _require_id_prefix(self.model, "model-")
        if self.enabled and self.model is None:
            raise ValueError("Enabled Live requires an existing Codex subscription Model")
        return self


class MemoryOrganizationConfiguration(ConfigurationModel):
    """WebUI-only maintenance with an optional Model override."""

    enabled: bool = True
    model: ResourceId | None = None
    instructions: str = Field(default="", max_length=64 * 1024)

    @field_validator("model")
    @classmethod
    def _model_id(cls, value: str | None) -> str | None:
        if value is not None:
            _require_id_prefix(value, "model-")
        return value


class MemoryConfiguration(ConfigurationModel):
    """Shared file memory and independently configurable organization."""

    enabled: bool = True
    auto_organize: MemoryOrganizationConfiguration = Field(default_factory=MemoryOrganizationConfiguration)


class McpConfiguration(ConfigurationModel):
    """Client lifetime and protocol policy, independent of Agent tool selection."""

    host_owned_servers: tuple[ResourceId, ...] = Field(default=(), max_length=128)
    protocol_overrides: dict[ResourceId, Literal["auto", "legacy", "2026-07-28"]] = Field(
        default_factory=dict, max_length=128
    )

    @field_validator("host_owned_servers")
    @classmethod
    def _unique_servers(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        if len(values) != len(set(values)):
            raise ValueError("Host-owned MCP server IDs must be unique")
        return values


class EnvdConfiguration(StrictModel):
    """Desired configuration of the App-owned local runtime."""

    executable: str | None = Field(default=None, min_length=1, max_length=4096)
    computer_use: bool = False
    monitoring_interval_seconds: int = Field(default=60, ge=10, le=60)

    @field_validator("executable")
    @classmethod
    def _executable_path(cls, value: str | None) -> str | None:
        if value is not None:
            from pathlib import Path

            path = Path(value).expanduser()
            if "\x00" in value or not path.is_absolute() or path.name not in {"a13n-envd", "a13n-envd.exe"}:
                raise ValueError("envd executable must be an absolute path to a13n-envd or a13n-envd.exe")
        return value


class EnvironmentVariableSource(StrictModel):
    env: str = Field(min_length=1, max_length=256)

    @field_validator("env")
    @classmethod
    def _valid_environment_name(cls, value: str) -> str:
        if not _ENV_NAME.fullmatch(value):
            raise ValueError("env must be a valid environment variable name")
        return value


class CredentialReferenceSource(StrictModel):
    credential_ref: ResourceId


type CredentialFieldSource = EnvironmentVariableSource | CredentialReferenceSource


class ApiKeyAuthentication(StrictModel):
    kind: Literal["api_key"]
    env: str | None = Field(default=None, min_length=1, max_length=256)
    credential_ref: ResourceId | None = None

    @field_validator("env")
    @classmethod
    def _valid_environment_name(cls, value: str | None) -> str | None:
        if value is not None and not _ENV_NAME.fullmatch(value):
            raise ValueError("env must be a valid environment variable name")
        return value

    @model_validator(mode="after")
    def _one_source(self) -> Self:
        if (self.env is None) == (self.credential_ref is None):
            raise ValueError("API key authentication requires exactly one of env or credential_ref")
        return self


class LocalBrowserBackend(StrictModel):
    kind: Literal["local"] = "local"


class ExternalCdpBrowserBackend(StrictModel):
    kind: Literal["external_cdp"]
    endpoint: str | CredentialFieldSource
    headers: dict[str, CredentialFieldSource] = Field(default_factory=dict, repr=False)

    @field_validator("endpoint")
    @classmethod
    def _endpoint(cls, value: str | CredentialFieldSource) -> str | CredentialFieldSource:
        if isinstance(value, str):
            try:
                parse_cdp_url(value)
                if "?" in value:
                    raise ValueError
            except ValueError:
                raise ValueError(
                    "endpoint must be a browser-level HTTP(S) or WS(S) URL without userinfo or query; "
                    "configure secret URLs through a credential source"
                ) from None
        return value

    @field_validator("headers")
    @classmethod
    def _headers(cls, value: dict[str, CredentialFieldSource]) -> dict[str, CredentialFieldSource]:
        names = [validate_cdp_header(name) for name in value]
        if len(set(names)) != len(names):
            raise ValueError("CDP header names must be unique regardless of case")
        return value


class A13nRuntimeBrowserBackend(StrictModel):
    kind: Literal["a13n_runtime"]
    base_url: str
    authentication: ApiKeyAuthentication

    @field_validator("base_url")
    @classmethod
    def _base_url(cls, value: str) -> str:
        try:
            parsed = parse_cdp_url(value)
            if parsed.scheme not in {"http", "https"} or "?" in value:
                raise ValueError
        except ValueError:
            raise ValueError("base_url must be an HTTP(S) base URL without userinfo, query or fragment") from None
        return value.rstrip("/")


type BrowserBackendConfiguration = Annotated[
    LocalBrowserBackend | ExternalCdpBrowserBackend | A13nRuntimeBrowserBackend,
    Field(discriminator="kind"),
]


class BrowserConfiguration(ConfigurationModel):
    """Host browser policy captured at App startup; never install dependencies."""

    mode: Literal["auto", "disabled"] = "auto"
    backend: BrowserBackendConfiguration = Field(default_factory=LocalBrowserBackend)
    executable: str | None = Field(default=None, min_length=1, max_length=4096)
    vnc_executable: str | None = Field(default=None, min_length=1, max_length=4096)
    default_display_size: DisplaySize | None = None

    @field_validator("executable", "vnc_executable")
    @classmethod
    def _host_path(cls, value: str | None) -> str | None:
        if value is not None:
            if "\x00" in value or not Path(value).expanduser().is_absolute():
                raise ValueError("browser paths must be absolute Host paths")
            return str(Path(value).expanduser().resolve(strict=False))
        return None

    @model_validator(mode="after")
    def _backend_fields(self) -> Self:
        if not isinstance(self.backend, LocalBrowserBackend):
            for name in ("executable", "vnc_executable", "default_display_size"):
                if getattr(self, name) is not None:
                    raise ValueError(f"browser.{name} is local-only; remove it when selecting {self.backend.kind}")
        return self


class InputPredictionConfiguration(ConfigurationModel):
    enabled: bool = False
    model: ResourceId | None = Field(default=None, exclude_if=lambda value: value is None)
    include_workers: bool = Field(default=False, exclude_if=lambda value: not value)

    @property
    def acp_enabled(self) -> bool:
        return self.enabled and self.model is not None

    @property
    def workers_enabled(self) -> bool:
        return self.enabled and self.include_workers


class InboxConfiguration(ConfigurationModel):
    enabled: bool = True
    auto_mark_read: bool = True


def _cache_switch(value: object) -> object:
    if value == "all":
        return True
    if value == "off":
        return False
    return value


class AutoPromptCacheConfiguration(ConfigurationModel):
    model_config = ConfigDict(extra="forbid")

    default: Annotated[bool | Literal["5m", "30m", "1h", "12h"], BeforeValidator(_cache_switch)] = Field(
        default=True, exclude_if=lambda value: value is True
    )
    anthropic: Annotated[bool | Literal["5m", "1h"] | None, BeforeValidator(_cache_switch)] = Field(
        default=None, exclude_if=lambda value: value is None
    )
    openai: Annotated[bool | Literal["30m", "12h"] | None, BeforeValidator(_cache_switch)] = Field(
        default=None, exclude_if=lambda value: value is None
    )

    @model_validator(mode="before")
    @classmethod
    def _accept_shorthand(cls, value: object) -> object:
        return {"default": value} if isinstance(value, (bool, str)) else value


RetentionDays = Annotated[int, Field(strict=True, gt=0)] | Literal["never"]


class ThreadRetentionConfiguration(ConfigurationModel):
    """Lifecycle policy for idle chats and archived chats."""

    archive_after_days: RetentionDays = 30
    delete_after_archive_days: RetentionDays = 7


def default_ui_run_configuration() -> RunConfiguration:
    return RunConfiguration(private_network_access="allow_local")


def _ui_run_configuration_input(value: object) -> object:
    return {"private_network_access": "allow_local", **value} if isinstance(value, dict) else value


def _serialize_ui_run_configuration(value: RunConfiguration, handler: SerializerFunctionWrapHandler) -> dict:
    data = handler(value)
    # UI omission means allow_local (also for old captures); the SDK omits deny.
    if value.private_network_access == "deny":
        data["private_network_access"] = "deny"
    else:
        data.pop("private_network_access", None)
    return data


UiRunConfiguration = Annotated[
    RunConfiguration, BeforeValidator(_ui_run_configuration_input), WrapSerializer(_serialize_ui_run_configuration)
]


class HarnessUiDocument(ConfigurationModel):
    """Root ``a13n-harness-ui.yaml`` document."""

    schema_version: Literal["1"] = "1"
    process: ProcessConfiguration = Field(default_factory=ProcessConfiguration)
    envd: EnvdConfiguration | None = Field(default=None, exclude_if=lambda value: value is None)
    browser: BrowserConfiguration = Field(default_factory=BrowserConfiguration)
    input: InputConfiguration = Field(default_factory=InputConfiguration)
    defaults: GlobalDefaults = Field(default_factory=GlobalDefaults)
    display: TerminalDisplayConfiguration = Field(default_factory=TerminalDisplayConfiguration)
    tools: ToolsConfiguration = Field(default_factory=ToolsConfiguration)
    security: SecurityConfiguration = Field(default_factory=SecurityConfiguration)
    run_configuration: UiRunConfiguration = Field(default_factory=default_ui_run_configuration)
    agent_creation: AgentCreationConfiguration = Field(
        default_factory=AgentCreationConfiguration,
        exclude_if=lambda value: value == AgentCreationConfiguration(),
    )
    subagents: SubagentsConfiguration = Field(default_factory=SubagentsConfiguration)
    webui: WebUiConfiguration = Field(default_factory=WebUiConfiguration)
    app_plugins: AppPluginConfiguration = Field(
        default_factory=AppPluginConfiguration,
        exclude_if=lambda value: value == AppPluginConfiguration(),
    )
    mcp: McpConfiguration = Field(
        default_factory=McpConfiguration,
        exclude_if=lambda value: not value.host_owned_servers and not value.protocol_overrides,
    )
    auto_prompt_cache: AutoPromptCacheConfiguration = Field(
        default_factory=AutoPromptCacheConfiguration,
        exclude_if=lambda value: value == AutoPromptCacheConfiguration(),
    )
    thread_retention: ThreadRetentionConfiguration = Field(
        default_factory=ThreadRetentionConfiguration,
        exclude_if=lambda value: value == ThreadRetentionConfiguration(),
    )
    auto_chat_title: bool = Field(default=True, exclude_if=lambda value: value)
    chat_title_model: ResourceId | None = Field(default=None, exclude_if=lambda value: value is None)
    chat_title_instructions: str = Field(default="", max_length=16 * 1024, exclude_if=lambda value: not value.strip())
    input_prediction: InputPredictionConfiguration = Field(
        default_factory=InputPredictionConfiguration, exclude_if=lambda value: value == InputPredictionConfiguration()
    )
    inbox: InboxConfiguration = Field(
        default_factory=InboxConfiguration, exclude_if=lambda value: value == InboxConfiguration()
    )
    dictation: DictationConfiguration = Field(
        default_factory=DictationConfiguration, exclude_if=lambda v: v == DictationConfiguration()
    )
    media_understanding: MediaUnderstandingConfiguration = Field(
        default_factory=MediaUnderstandingConfiguration, exclude_if=lambda value: not value.selections()
    )
    memory: MemoryConfiguration = Field(default_factory=MemoryConfiguration)
    live: LiveConfiguration | None = Field(default=None, exclude_if=lambda value: value is None)
    max_goal_iterations: int = 10
    background_compaction: BackgroundCompactionConfiguration = Field(default_factory=BackgroundCompactionConfiguration)

    @model_validator(mode="before")
    @classmethod
    def _read_agent_creation_policy(cls, value: object, info: ValidationInfo) -> object:
        if not isinstance(value, dict):
            return value
        normalized, legacy = normalize_legacy_agent_creation(value, mode="source")
        if legacy and isinstance(info.context, SourceAliasWarnings):
            info.context.messages.append(
                "Deprecated configuration fields at configuration.document.subagents.dynamic were lifted into "
                f"agent_creation: {', '.join(repr(name) for name in legacy)}"
            )
        return normalized


class WebProviderResource(ConfigurationModel):
    """Configured Web account with ordinary inputs and credential references only."""

    schema_version: Literal["1"]
    kind: Literal["web_provider"]
    id: ResourceId
    name: str = Field(min_length=1, max_length=256)
    type: CatalogKey
    configuration: dict[str, JsonValue] = Field(default_factory=dict)
    credential: dict[str, CredentialFieldSource] | None = Field(default=None, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def _valid_resource(self) -> Self:
        _require_id_prefix(self.id, "web-provider-")
        return self


class ChatGPTSubscriptionAuthentication(StrictModel):
    kind: Literal["chatgpt_subscription"]


class CodexSubscriptionAuthentication(StrictModel):
    kind: Literal["codex_subscription"]
    group: ResourceId | None = Field(default=None, exclude_if=lambda value: value is None)


class GrokSubscriptionAuthentication(StrictModel):
    kind: Literal["grok_subscription"]
    group: ResourceId | None = Field(default=None, exclude_if=lambda value: value is None)


class PluginSubscriptionAuthentication(StrictModel):
    kind: Literal["plugin_subscription"]
    provider: str = Field(pattern=r"^[a-z][a-z0-9_-]{1,62}$")
    group: ResourceId | None = Field(default=None, exclude_if=lambda value: value is None)


class CopilotSubscriptionAuthentication(StrictModel):
    kind: Literal["copilot_subscription"]


type ModelAuthentication = Annotated[
    ApiKeyAuthentication
    | ChatGPTSubscriptionAuthentication
    | CodexSubscriptionAuthentication
    | GrokSubscriptionAuthentication
    | CopilotSubscriptionAuthentication
    | PluginSubscriptionAuthentication,
    Field(discriminator="kind"),
]


def _native_model_characteristics(value: object, info: ValidationInfo) -> object:
    # Parent document normalizers turn JSON arrays into Python values before
    # nested validation. Preserve native JSON semantics for its frozenset field.
    if isinstance(value, dict):
        legacy = "context_window"
        canonical = "context_window_tokens"
        normalized = _normalize_legacy_alias(value, legacy, canonical, reject_conflicts=True)
        if normalized is not value and isinstance(info.context, SourceAliasWarnings):
            info.context.messages.append(
                f"Deprecated configuration field model_characteristics.{legacy}; use model_characteristics.{canonical}."
            )
        return HarnessModelCharacteristics.model_validate_json(json.dumps(normalized), strict=True)
    return value


type ModelCharacteristics = Annotated[HarnessModelCharacteristics, BeforeValidator(_native_model_characteristics)]


class SubscriptionGroupMember(StrictModel):
    account: str = Field(pattern=r"^acct-[a-zA-Z0-9_-]+$", max_length=128)
    weight: int = Field(default=1, ge=1, le=1000)


class SubscriptionGroupResource(ConfigurationModel):
    schema_version: Literal["1"]
    kind: Literal["subscription_group"]
    id: ResourceId
    name: str = Field(min_length=1, max_length=256)
    provider: str = Field(pattern=r"^[a-z][a-z0-9_-]{1,62}$")
    strategy: Literal["ordered", "weighted"] = "ordered"
    allow_credits: bool = False
    accounts: tuple[SubscriptionGroupMember, ...] = Field(default=(), max_length=256)

    @model_validator(mode="after")
    def _unique_accounts(self) -> Self:
        if self.allow_credits and self.provider != "codex":
            raise ValueError("Only Codex subscription groups can use extra credits")
        if len({member.account for member in self.accounts}) != len(self.accounts):
            raise ValueError("Subscription group accounts must be unique")
        return self


class ModelResource(ConfigurationModel):
    schema_version: Literal["1"]
    kind: Literal["model"]
    id: ResourceId
    name: str = Field(min_length=1, max_length=256)
    description: str = Field(default="", max_length=2048, exclude_if=lambda value: not value)
    route: str = Field(min_length=3, max_length=512)
    base_model: str | None = Field(
        default=None, pattern=r"^[^\s:]+:[^\s:]+$", max_length=512, exclude_if=lambda v: v is None
    )
    authentication: ModelAuthentication
    settings: dict[str, JsonValue] = Field(default_factory=dict)
    model_configuration: dict[str, JsonValue] = Field(default_factory=dict)
    model_characteristics: ModelCharacteristics | None = None

    def media_capabilities(self) -> tuple[NativeInputMediaKind, ...]:
        capabilities = self.model_characteristics.capabilities if self.model_characteristics is not None else None
        return tuple(kind for kind in MEDIA_KINDS if f"{kind}_understanding" in (capabilities or ()))

    @model_validator(mode="after")
    def _valid_resource(self) -> Self:
        _require_id_prefix(self.id, "model-")
        return self


class HttpDeviceTransport(StrictModel):
    kind: Literal["http"]
    configuration: HttpEnvdConnectionConfiguration


class WebSocketDeviceTransport(StrictModel):
    kind: Literal["websocket"]
    configuration: WebSocketEnvdConnectionConfiguration = Field(default_factory=WebSocketEnvdConnectionConfiguration)


type DeviceTransport = Annotated[HttpDeviceTransport | WebSocketDeviceTransport, Field(discriminator="kind")]


class PairedDeviceAuthentication(StrictModel):
    """Host-approved daemon credential; the original secret stays on the Device."""

    kind: Literal["paired"] = "paired"
    credential_digest: str = Field(pattern=r"^[0-9a-f]{64}$", repr=False)
    revoked: bool = False


type DeviceAuthentication = Annotated[ApiKeyAuthentication | PairedDeviceAuthentication, Field(discriminator="kind")]


class DeviceResource(StrictModel):
    """Credential references and connection recipe, never live Session state."""

    schema_version: Literal["1"]
    kind: Literal["device"]
    id: ResourceId
    name: str = Field(min_length=1, max_length=256)
    device_id: str = Field(min_length=1, max_length=128)
    transport: DeviceTransport
    authentication: DeviceAuthentication

    @model_validator(mode="after")
    def _valid_resource(self) -> Self:
        _require_id_prefix(self.id, "device-")
        RemoteEnvdStateData(device_id=self.device_id)
        if isinstance(self.authentication, PairedDeviceAuthentication) and not isinstance(
            self.transport, WebSocketDeviceTransport
        ):
            raise ValueError("Paired Device authentication requires WebSocket transport")
        return self


class HarnessPluginResource(ConfigurationModel):
    schema_version: Literal["1"]
    kind: Literal["harness_plugin"]
    id: ResourceId
    name: str = Field(min_length=1, max_length=256)
    plugin_key: CatalogKey
    configuration: dict[str, JsonValue] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _valid_resource(self) -> Self:
        _require_id_prefix(self.id, "plugin-")
        return self


class EnvironmentProfileResource(ConfigurationModel):
    schema_version: Literal["1"]
    kind: Literal["environment_profile"]
    id: ResourceId
    name: str = Field(min_length=1, max_length=256)
    provider_key: CatalogKey
    provider_configuration: dict[str, JsonValue] = Field(default_factory=dict)
    adapter_key: CatalogKey
    adapter_configuration: dict[str, JsonValue] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _valid_resource(self) -> Self:
        _require_id_prefix(self.id, "environment-")
        if built_in_environment_profile(self.id) is not None:
            raise ValueError("release-owned Environment profile IDs cannot be redefined")
        return self


class EnvironmentRunExtensionResource(ConfigurationModel):
    schema_version: Literal["1"]
    kind: Literal["environment_run_extension"]
    id: ResourceId
    name: str = Field(min_length=1, max_length=256)
    extension_key: CatalogKey
    configuration: dict[str, JsonValue] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _valid_resource(self) -> Self:
        _require_id_prefix(self.id, "extension-")
        return self


type ExtensionResource = Annotated[
    HarnessPluginResource | EnvironmentProfileResource | EnvironmentRunExtensionResource,
    Field(discriminator="kind"),
]


class McpFileValueSource(StrictModel):
    """Internal locator for a string in an exact user-owned MCP source file."""

    file: str = Field(pattern=r"^mcp/[^/\\\\]+\.(yaml|json)$")
    source_digest: SourceDigest
    path: tuple[str, ...] = Field(min_length=1, max_length=8)


class McpPrivateValueSource(StrictModel):
    """Opaque Connector credential locator, resolved only at the transport boundary."""

    connector_id: str = Field(min_length=1, max_length=128)
    configuration_version: int = Field(ge=1)
    key: str = Field(min_length=1, max_length=256)


type McpValueSource = EnvironmentVariableSource | McpFileValueSource | McpPrivateValueSource


class McpCommandTransport(StrictModel):
    command: str = Field(min_length=1, max_length=1024)
    arguments: tuple[str, ...] = Field(default=(), max_length=256)
    environment: dict[str, McpValueSource] = Field(default_factory=dict)

    @field_validator("arguments")
    @classmethod
    def _bounded_arguments(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if any("\x00" in item or len(item) > 16 * 1024 for item in value):
            raise ValueError("MCP command arguments must be bounded and contain no NUL")
        return value

    @field_validator("environment")
    @classmethod
    def _valid_environment_keys(cls, value: dict[str, McpValueSource]) -> dict[str, McpValueSource]:
        if any(not _ENV_NAME.fullmatch(name) for name in value):
            raise ValueError("MCP environment keys must be valid environment variable names")
        return value


class McpOAuthConfiguration(StrictModel):
    registration: Literal["dcr"] = "dcr"
    scope: str | None = Field(default=None, max_length=4096)


def parse_mcp_url(url: str) -> SplitResult:
    """Keep credentials out of URLs and plaintext connections on loopback."""
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("MCP URL must be a credential-free HTTP(S) URL")
    query_names = {unquote_plus(part.split("=", 1)[0]).lower() for part in parsed.query.split("&") if part}
    if query_names & _SECRET_FIELD_NAMES:
        raise ValueError("MCP URL query parameters must not contain credentials")
    if parsed.scheme == "http" and parsed.hostname not in {"localhost", "127.0.0.1", "::1"}:
        raise ValueError("plain HTTP MCP is limited to loopback URLs")
    return parsed


class McpRemoteTransport(StrictModel):
    url: str = Field(min_length=1, max_length=2048)
    init_timeout_seconds: float | None = Field(default=None, gt=0, exclude_if=lambda value: value is None)
    headers: dict[str, McpValueSource] = Field(default_factory=dict)
    oauth: McpOAuthConfiguration | None = Field(default=None, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def _safe_remote(self) -> Self:
        parsed = parse_mcp_url(self.url)
        if self.oauth is not None and any(name.lower() == "authorization" for name in self.headers):
            raise ValueError("managed MCP OAuth cannot be combined with an Authorization header")
        if parsed.scheme == "http" and (self.headers or self.oauth is not None):
            raise ValueError("plain HTTP MCP is limited to header-free loopback URLs")
        return self


type McpTransport = McpCommandTransport | McpRemoteTransport


def mcp_roots_enabled(transport: McpTransport, expose_roots: bool | None) -> bool:
    return isinstance(transport, McpCommandTransport) if expose_roots is None else expose_roots


class McpServerResource(ConfigurationModel):
    schema_version: Literal["1", "2"]
    kind: Literal["mcp_server"]
    id: ResourceId
    name: str = Field(min_length=1, max_length=256)
    transport: McpTransport
    expose_roots: bool | None = Field(default=None, exclude_if=lambda value: value is None)
    object_ref_tools: dict[McpToolName, bool] = Field(
        default_factory=dict,
        exclude_if=lambda value: not value,
        description="Object Reference Transport rules by original tool name; '*' matches any characters. "
        "Exact names win, then more literal characters, with false winning equally specific patterns. "
        "Use {'*': true} to enable all tools; unmatched tools retain native metadata, defaulting to false.",
    )
    on_error: Literal["skip", "raise"] = Field(default="skip", exclude_if=lambda value: value == "skip")
    authority: Authority = Field(default="operator", exclude_if=lambda value: value == "operator")
    tools: tuple[McpToolName, ...] | None = Field(default=None, exclude_if=lambda value: value is None)
    tool_prefix: ToolPrefix | StrictBool = Field(default=True, exclude_if=lambda value: value is True)

    @property
    def default_tool_prefix(self) -> str:
        return derive_tool_prefix(self.id.removeprefix("mcp-"), stable_key=self.id)

    @property
    def resolved_tool_prefix(self) -> str | None:
        if self.tool_prefix is True:
            return self.default_tool_prefix
        return self.tool_prefix if isinstance(self.tool_prefix, str) else None

    @model_validator(mode="after")
    def _valid_resource(self) -> Self:
        _require_id_prefix(self.id, "mcp-")
        if self.tools is not None and self.schema_version != "2":
            raise ValueError("MCP tool selection requires schema_version 2")
        if self.tools is not None and len(set(self.tools)) != len(self.tools):
            raise ValueError("MCP tool names must be unique")
        return self


DEFAULT_CAPABILITY_KEYS = ("file_context", "working_state", "user_interaction", "codeact")


class CapabilitySelection(ConfigurationModel):
    capability: CatalogKey
    configuration: dict[str, JsonValue] = Field(default_factory=dict)


_WEB_NATIVE_FIELDS = {
    "search": {"external_web_access", "search_context_size", "user_location", "max_uses", "provider_settings"},
    "scrape": {"max_uses", "provider_settings"},
}


def _legacy_native_web(key: str, config: dict[str, JsonValue]) -> tuple[str, dict[str, JsonValue]] | None:
    options: dict[str, JsonValue]
    if key == "NativeTool":
        nested = config.get("tool", config)
        if not isinstance(nested, dict):
            return None
        kind = nested.get("kind")
        options = {k: v for k, v in nested.items() if k != "kind"}
    elif key in {"WebSearch", "WebFetch"}:
        if config.get("local") not in (None, False) or config.get("native") not in (None, True):
            return None
        kind = "web_search" if key == "WebSearch" else "web_fetch"
        options = {k: v for k, v in config.items() if k not in {"local", "native"} and v is not None}
    else:
        return None
    if kind not in ("web_search", "web_fetch"):
        return None
    operation = "search" if kind == "web_search" else "scrape"
    if operation == "scrape" and {"enable_citations", "max_content_tokens"}.intersection(options):
        settings = options.setdefault("provider_settings", {})
        if not isinstance(settings, dict):
            return None
        anthropic = settings.get("anthropic", {})
        if not isinstance(anthropic, dict):
            return None
        options["provider_settings"] = {
            **settings,
            "anthropic": {
                **anthropic,
                **{name: options.pop(name) for name in ("enable_citations", "max_content_tokens") if name in options},
            },
        }
    return (operation, options) if options.keys() <= _WEB_NATIVE_FIELDS[operation] else None


def _upgrade_web_operation(config: dict[str, JsonValue], operation: str, *, default_mode: str) -> dict[str, JsonValue]:
    values = dict(config)
    legacy_selector = {"mode", "backend", "backend_priority"}.intersection(values)
    if "backends" in values and legacy_selector:
        raise ValueError("backends cannot be combined with legacy Web backend selection")
    mode = values.pop("mode", default_mode)
    backend = values.pop("backend", None)
    priority = values.pop("backend_priority", [])
    if mode not in ("off", "host", "native", "auto"):
        raise ValueError("Invalid legacy Web mode")
    if (
        not isinstance(priority, list)
        or not all(isinstance(item, str) for item in priority)
        or (backend is not None and not isinstance(backend, str))
    ):
        raise ValueError("Invalid legacy Web backend selection")
    if backend is not None and priority:
        raise ValueError("backend and backend_priority are mutually exclusive")
    if mode in ("off", "native") and (backend is not None or priority):
        raise ValueError("Host backend preferences require mode 'host' or 'auto'")
    if "backends" not in values:
        host: list[JsonValue] = [backend] if backend is not None else list(dict.fromkeys([*priority, "default"]))
        values["backends"] = (
            [] if mode == "off" else ["native"] if mode == "native" else ["native", *host] if mode == "auto" else host
        )
    options = {key: values.pop(key) for key in _WEB_NATIVE_FIELDS[operation] if key in values}
    backends = values["backends"]
    if options and isinstance(backends, list) and "native" in backends:
        if "native" in values:
            raise ValueError("native cannot be combined with legacy native options")
        values["native"] = options
    return values


def upgrade_web_capabilities(
    selections: tuple[CapabilitySelection, ...],
) -> tuple[CapabilitySelection, ...]:
    """Normalize historical Web recipes without modifying the retained YAML or capture."""
    lifted: dict[str, dict[str, JsonValue]] = {}
    current: CapabilitySelection | None = None
    web_position: int | None = None
    result: list[CapabilitySelection] = []
    for selection in selections:
        if selection.capability == "web":
            if current is not None:
                raise ValueError("Agent Capability selections must be unique")
            current = selection
            web_position = len(result)
            continue
        if legacy := _legacy_native_web(selection.capability, selection.configuration):
            operation, options = legacy
            if operation in lifted:
                raise ValueError(f"Native Web {operation} is configured more than once")
            lifted[operation] = options
            if web_position is None:
                web_position = len(result)
            continue
        result.append(selection)
    if web_position is None:
        return selections
    config: dict[str, JsonValue] = (
        dict(current.configuration)
        if current is not None
        else {
            "fetch": {"enabled": False},
            "download": {"enabled": False},
        }
    )
    for operation in ("search", "scrape"):
        settings = config.get(operation, {})
        if not isinstance(settings, dict):
            continue  # The Web configuration validator reports the invalid operation.
        default_mode = "off" if current is None else "host" if operation == "scrape" else "auto"
        upgraded = _upgrade_web_operation(settings, operation, default_mode=default_mode)
        if operation in lifted:
            backends = upgraded.get("backends")
            if backends is None:
                backends = ["default"]
            if not isinstance(backends, list):
                raise ValueError("Web backends must be a list")
            if "native" not in backends:
                upgraded["backends"] = ["native", *backends]
            native = upgraded.get("native") or {}
            if not isinstance(native, dict):
                raise ValueError("Native Web options must be an object")
            merged_native = {**native, **lifted[operation]}
            if operation == "search" and merged_native.get("external_web_access") is True:
                merged_native.pop("external_web_access", None)
            if merged_native:
                upgraded["native"] = merged_native
            else:
                upgraded.pop("native", None)
        config[operation] = upgraded
    result.insert(web_position, CapabilitySelection(capability="web", configuration=config))
    return tuple(result)


class MarkdownSubagentSelection(StrictModel):
    markdown: ResourceId

    @field_validator("markdown")
    @classmethod
    def _valid_id(cls, value: str) -> str:
        _require_id_prefix(value, "subagent-")
        return value


class AgentSubagentSelection(StrictModel):
    agent: ResourceId

    @field_validator("agent")
    @classmethod
    def _valid_id(cls, value: str) -> str:
        _require_id_prefix(value, "agent-")
        return value


type SubagentSelection = MarkdownSubagentSelection | AgentSubagentSelection


class _MissingModelReferenceError(ValueError):
    """A graph diagnostic containing only the authored reference and its location."""

    def __init__(self, *, path: str, field: str, model_id: str) -> None:
        self.path = path
        self.field = field
        self.model_id = model_id
        super().__init__(f"{path}: {field} references unavailable Model {model_id!r}.")


class _BotAgentKindError(ValueError):
    """An unsupported explicit Bot Agent selection."""


class _ToolSearchConfigurationError(ValueError):
    """Authored source/group diagnostic safe to expose without resource inputs."""


type HostToolDomain = Literal["browser", "schedules"]

HOST_TOOL_DOMAINS: tuple[HostToolDomain, ...] = ("browser", "schedules")


class AgentToolSearchGroup(ConfigurationModel):
    host: HostToolDomain | None = Field(default=None, exclude_if=lambda value: value is None)
    description: str = Field(min_length=1, max_length=512)
    capabilities: tuple[str, ...] = ()
    mcp_servers: tuple[ResourceId, ...] = ()
    harness_plugins: tuple[ResourceId, ...] = ()


class AgentToolSearch(ToolSearchConfiguration, ConfigurationModel):
    enabled: bool = Field(default=True, exclude_if=lambda value: value)
    groups: dict[str, AgentToolSearchGroup] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _valid_groups(self) -> Self:
        owners: dict[str, str] = {}
        host_owners: dict[HostToolDomain, str] = {}
        for name, group in self.groups.items():
            try:
                validate_group(name, group.description)
            except ValueError as exc:
                raise _ToolSearchConfigurationError(f"Invalid tool_search group {name!r}: {exc}") from exc
            sources = (*group.mcp_servers, *group.harness_plugins, *group.capabilities)
            if group.host is not None:
                if sources:
                    raise _ToolSearchConfigurationError(
                        f"ToolSearch group {name!r} cannot combine Host tools with MCP servers, Harness Plugins, or Capabilities."
                    )
                if group.host in host_owners:
                    raise _ToolSearchConfigurationError(
                        f"ToolSearch Host domain {group.host!r} is selected more than once "
                        f"({host_owners[group.host]!r}, {name!r})."
                    )
                host_owners[group.host] = name
            for source in sources:
                if source in owners:
                    raise _ToolSearchConfigurationError(
                        f"ToolSearch source {source!r} is selected more than once ({owners[source]!r}, {name!r})"
                    )
                owners[source] = name
        return self

    def selected(
        self,
        *,
        mcp_servers: tuple[str, ...],
        harness_plugins: tuple[str, ...],
        capabilities: tuple[str, ...] = (),
        include_host: bool = False,
    ) -> AgentToolSearch:
        """Capture only enabled membership, without activating dormant references."""
        return AgentToolSearch(
            enabled=self.enabled,
            groups={
                name: AgentToolSearchGroup(
                    description=group.description,
                    host=group.host if include_host else None,
                    capabilities=tuple(source for source in group.capabilities if source in capabilities),
                    mcp_servers=tuple(source for source in group.mcp_servers if source in mcp_servers),
                    harness_plugins=tuple(source for source in group.harness_plugins if source in harness_plugins),
                )
                for name, group in self.groups.items()
                if (include_host and group.host is not None)
                or any(source in mcp_servers for source in group.mcp_servers)
                or any(source in harness_plugins for source in group.harness_plugins)
                or any(source in capabilities for source in group.capabilities)
            },
            config=self.config,
        )


type AcpAgentPreset = Literal[
    "antigravity",
    "claude_code",
    "codex",
    "gemini_cli",
    "github_copilot",
    "opencode",
    "goose",
    "kimi_cli",
    "custom",
]

ACP_AGENT_PRESETS: dict[AcpAgentPreset, tuple[str, tuple[str, ...]]] = {
    "antigravity": ("agy", ("acp",)),
    "claude_code": ("claude-agent-acp", ()),
    "codex": ("codex-acp", ()),
    "gemini_cli": ("gemini", ("--acp",)),
    "github_copilot": ("copilot", ("--acp",)),
    "opencode": ("opencode", ("acp",)),
    "goose": ("goose", ("acp",)),
    "kimi_cli": ("kimi", ("acp",)),
}

ACP_PROFILE_OPTION_IDS = ("model", "thought_level", "reasoning_effort", "mode")


class AcpAgentResource(ConfigurationModel):
    schema_version: Literal["1"]
    kind: Literal["acp_agent"]
    id: ResourceId
    name: str = Field(min_length=1, max_length=256)
    description: str = Field(default="", max_length=2048, exclude_if=lambda value: not value)
    preset: AcpAgentPreset = "custom"
    command: str | None = Field(default=None, min_length=1, max_length=4096)
    args: tuple[str, ...] | None = Field(default=None, max_length=128)
    instructions: str = Field(default="", max_length=1024 * 1024)
    mcp_servers: tuple[ResourceId, ...] | None = None
    default_options: dict[str, str | bool] = Field(
        default_factory=dict, max_length=64, exclude_if=lambda value: not value
    )

    @field_validator("default_options")
    @classmethod
    def _valid_default_options(cls, options: dict[str, str | bool]) -> dict[str, str | bool]:
        for key, value in options.items():
            if not 1 <= len(key) <= 128 or key != key.strip() or any(category(char) == "Cc" for char in key):
                raise ValueError(
                    "ACP option IDs must be 1 to 128 characters without surrounding whitespace or control characters"
                )
            if value == "":
                raise ValueError("ACP option values must be non-empty strings or booleans")
        return options

    @model_validator(mode="after")
    def _valid_resource(self) -> Self:
        _require_id_prefix(self.id, "acp-")
        if self.preset == "custom" and not self.command:
            raise ValueError("Custom ACP agents require a command")
        if self.command is not None and (not self.command.strip() or "\0" in self.command):
            raise ValueError("ACP command must be a non-blank executable name or path")
        if self.args is not None and any("\0" in arg for arg in self.args):
            raise ValueError("ACP arguments cannot contain NUL")
        if self.mcp_servers is not None and len(self.mcp_servers) != len(set(self.mcp_servers)):
            raise ValueError("ACP MCP server selections must be unique and ordered")
        return self

    def argv(self) -> tuple[str, ...]:
        command, args = ACP_AGENT_PRESETS.get(self.preset, ("", ()))
        return (self.command or command, *(args if self.args is None else self.args))

    def profile_default_options(self) -> dict[str, str | bool]:
        """Project configured selection metadata without reading a peer session."""
        projected: dict[str, str | bool] = {}
        for key in ACP_PROFILE_OPTION_IDS:
            value = self.default_options.get(key)
            if isinstance(value, bool):
                projected[key] = value
            elif isinstance(value, str) and (label := " ".join(value.split())[:128].rstrip()):
                projected[key] = label
        return projected


class AcpAgentCandidate(StrictModel):
    preset: AcpAgentPreset
    command: str | None = Field(default=None, min_length=1, max_length=4096)
    args: tuple[str, ...] | None = Field(default=None, max_length=128)
    name: str | None = Field(default=None, min_length=1, max_length=128)

    @model_validator(mode="after")
    def _validate_command(self) -> Self:
        self.resource("acp-setup-preview", "ACP Agent")
        return self

    def resource(self, id: str, default_name: str, *, instructions: str = "") -> AcpAgentResource:
        return AcpAgentResource(
            schema_version="1",
            kind="acp_agent",
            id=id,
            name=self.name or default_name,
            preset=self.preset,
            command=self.command,
            args=self.args,
            instructions=instructions,
        )


class AgentResource(ConfigurationModel):
    schema_version: Literal["1"]
    kind: Literal["agent"]
    id: ResourceId
    name: str = Field(min_length=1, max_length=256)
    description: str = Field(default="", max_length=2048, exclude_if=lambda value: not value)
    model: ResourceId | None = None
    private_network_access: PrivateNetworkAccess | None = Field(default=None, exclude_if=lambda value: value is None)
    instructions: str = Field(default="", max_length=1024 * 1024)
    capabilities: tuple[CapabilitySelection, ...] = Field(default=(), max_length=128)
    harness_plugins: tuple[ResourceId, ...] | None = None
    mcp_servers: tuple[ResourceId, ...] | None = None
    tools: tuple[ToolName, ...] | None = None
    tool_search: AgentToolSearch | None = Field(default=None, exclude_if=lambda value: value is None)
    subagents: tuple[SubagentSelection, ...] = Field(default=(), max_length=256)
    file_understanding: FileUnderstandingPolicy | None = Field(default=None, exclude_if=lambda value: value is None)

    @field_validator("capabilities", mode="after")
    @classmethod
    def _upgrade_web(cls, value: tuple[CapabilitySelection, ...]) -> tuple[CapabilitySelection, ...]:
        return upgrade_web_capabilities(value)

    @model_validator(mode="after")
    def _valid_resource(self) -> Self:
        _require_id_prefix(self.id, "agent-")
        if self.model is not None:
            _require_id_prefix(self.model, "model-")
        for values in (self.harness_plugins, self.mcp_servers, self.tools):
            if values is not None and len(values) != len(set(values)):
                raise ValueError("Agent selections must be unique and ordered")
        if self.tools is not None and (obsolete := tuple(t for t in self.tools if t in {"run_thread", "steer_thread"})):
            names = ", ".join(obsolete)
            raise ValueError(
                f"Obsolete tool selector(s) in Agent.tools ({names}) must be removed; "
                "add send_thread_message only if both idle-start and active-steer behavior are desired"
            )
        # NativeTool registers one tool per entry; different native tools compose.
        capability_names = tuple(item.capability for item in self.capabilities if item.capability != "NativeTool")
        if len(capability_names) != len(set(capability_names)):
            raise ValueError("Agent Capability selections must be unique")
        return self


class ProjectRoot(ConfigurationModel):
    path: str = Field(min_length=1, max_length=4096)

    @field_validator("path")
    @classmethod
    def _absolute_path(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("Project root contains NUL")
        if not Path(value).is_absolute():
            raise ValueError("Project roots must be absolute")
        # Decoding retained bytes must not consult the current Host filesystem.
        return value


class ProjectDefaults(ConfigurationModel):
    """One creation combination; omission falls back and empty lists select none."""

    agent: ResourceId | None = Field(default=None, exclude_if=lambda value: value is None)
    environment_profile: ResourceId | None = Field(default=None, exclude_if=lambda value: value is None)
    environment_bindings: tuple[EnvironmentBindingSelection, ...] | None = Field(
        default=None, max_length=64, exclude_if=lambda value: value is None
    )
    default_environment: str | None = Field(
        default=None, min_length=1, max_length=63, exclude_if=lambda value: value is None
    )
    browser_bindings: BrowserBindingKeys | None = Field(default=None, exclude_if=lambda value: value is None)
    harness_plugins: tuple[ResourceId, ...] | None = Field(default=None, exclude_if=lambda value: value is None)
    environment_run_extensions: tuple[ResourceId, ...] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    mcp_servers: tuple[ResourceId, ...] | None = Field(default=None, exclude_if=lambda value: value is None)

    @model_validator(mode="before")
    @classmethod
    def _no_recursive_project(cls, value: object) -> object:
        if isinstance(value, dict) and "project" in value:
            raise ValueError("Project defaults cannot select another Project")
        return value

    @model_validator(mode="after")
    def _valid_selections(self) -> Self:
        for name, values in (
            ("harness_plugins", self.harness_plugins),
            ("environment_run_extensions", self.environment_run_extensions),
            ("mcp_servers", self.mcp_servers),
        ):
            if values is not None and len(values) != len(set(values)):
                raise ValueError(f"Project defaults.{name} must be unique and ordered")
        validate_environment_bindings(self.environment_bindings or ())
        return self


class ProjectResource(ConfigurationModel):
    schema_version: Literal["1"]
    kind: Literal["project"]
    id: ResourceId
    name: str = Field(min_length=1, max_length=256)
    position: int = Field(default=0)
    roots: tuple[ProjectRoot, ...] = Field(default=(), max_length=64)
    defaults: ProjectDefaults = Field(default_factory=ProjectDefaults, exclude_if=lambda value: not value.model_dump())

    @model_validator(mode="after")
    def _valid_resource(self) -> Self:
        _require_id_prefix(self.id, "project-")
        paths = tuple(item.path for item in self.roots)
        if len(paths) != len(set(paths)):
            raise ValueError("Project roots must be unique and ordered")
        if (
            not paths
            and not self.defaults.environment_bindings
            and not any(key != "host" for key in self.defaults.browser_bindings or ())
        ):
            raise ValueError("Project requires a local root, Environment binding, or Device browser binding")
        validate_environment_selection(
            self.defaults.environment_bindings or (), self.defaults.default_environment, local_roots=paths
        )
        return self


class CanonicalSubagent(ConfigurationModel):
    """Normalized canonical Markdown child resource."""

    id: ResourceId
    name: RosterName
    description: str = Field(min_length=1, max_length=4096)
    instruction: str | None = Field(default=None, min_length=1, max_length=16 * 1024)
    # Retained generations used to serialize this field. New Markdown rejects it;
    # keep decoding the historical value so admitted child Runs retain their model.
    model: ResourceId | None = Field(default=None, exclude_if=lambda value: value is None)
    tools: tuple[ToolName, ...] | None = None
    body: str = Field(default="", max_length=1024 * 1024)

    @field_validator("id")
    @classmethod
    def _valid_id(cls, value: str) -> str:
        _require_id_prefix(value, "subagent-")
        return value

    @field_validator("tools", mode="before")
    @classmethod
    def _normalize_tool_list(cls, value: object) -> object:
        if value is None:
            return None
        if isinstance(value, str):
            value = tuple(item.strip() for item in value.split(",") if item.strip())
        elif isinstance(value, list):
            value = tuple(value)
        if isinstance(value, tuple):
            return tuple(dict.fromkeys(value))
        return value


class SourceDocument(ConfigurationModel):
    relative_path: str = Field(min_length=1, max_length=4096)
    source_digest: SourceDigest
    resource_kind: str
    resource_id: ResourceId | None = None
    resource_ids: tuple[ResourceId, ...] = Field(default=(), exclude_if=lambda value: not value)
    content: str = Field(max_length=1024 * 1024)

    @property
    def indexed_resource_ids(self) -> tuple[str, ...]:
        return (self.resource_id,) if self.resource_id is not None else self.resource_ids


class LoadedHarnessUiConfiguration(ConfigurationModel):
    """One complete graph-valid configuration-tree generation."""

    def subscription_group_providers(self) -> frozenset[str]:
        providers = frozenset(
            model.authentication.kind.removesuffix("_subscription")
            for model in self.models.values()
            if model.authentication.kind in {"codex_subscription", "grok_subscription"}
        )
        if self.document.dictation.backend == "codex" and not self.document.dictation.codex.account:
            providers |= {"codex"}
        return providers

    document: HarnessUiDocument
    root_digest: SourceDigest
    source_digest: SourceDigest
    sources: tuple[SourceDocument, ...]
    content_plugins: tuple[InstalledContentPlugin, ...] = Field(default=(), max_length=256)
    content_plugin_diagnostics: tuple[str, ...] = ()
    models: dict[ResourceId, ModelResource] = Field(default_factory=dict)
    web_providers: dict[ResourceId, WebProviderResource] = Field(
        default_factory=dict, exclude_if=lambda value: not value
    )
    subscription_groups: dict[ResourceId, SubscriptionGroupResource] = Field(
        default_factory=dict, exclude_if=lambda value: not value
    )
    harness_plugins: dict[ResourceId, HarnessPluginResource] = Field(default_factory=dict)
    environment_profiles: dict[ResourceId, EnvironmentProfileResource] = Field(default_factory=dict)
    environment_run_extensions: dict[ResourceId, EnvironmentRunExtensionResource] = Field(default_factory=dict)
    mcp_servers: dict[ResourceId, McpServerResource] = Field(default_factory=dict)
    agents: dict[ResourceId, AgentResource] = Field(default_factory=dict)
    acp_agents: dict[ResourceId, AcpAgentResource] = Field(default_factory=dict, exclude_if=lambda value: not value)
    subagents: dict[ResourceId, CanonicalSubagent] = Field(default_factory=dict)
    projects: dict[ResourceId, ProjectResource] = Field(default_factory=dict)
    devices: dict[ResourceId, DeviceResource] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def _read_previous_generation(cls, value: object) -> object:
        if isinstance(value, dict) and isinstance(value.get("document"), dict):
            document, _ = normalize_legacy_agent_creation(value["document"], mode="snapshot")
            if document is not value["document"]:
                return {**value, "document": document}
        return value

    @model_validator(mode="after")
    def _validate_graph(self, info: ValidationInfo) -> Self:
        defaults = self.document.defaults
        creation = self.document.agent_creation
        if creation.allowed_agents is not None:
            for agent_id in creation.allowed_agents:
                _require_reference(agent_id, self.agents | self.acp_agents, "agent_creation.allowed_agents")
        _require_reference(creation.default_agent, self.agents | self.acp_agents, "agent_creation.default_agent")
        for model_id in creation.allowed_models:
            if model_id not in self.models:
                raise _MissingModelReferenceError(
                    path=self.sources[0].relative_path, field="agent_creation.allowed_models", model_id=model_id
                )
        for model in self.models.values():
            auth = model.authentication
            if isinstance(
                auth,
                (CodexSubscriptionAuthentication, GrokSubscriptionAuthentication, PluginSubscriptionAuthentication),
            ):
                provider = (
                    auth.provider
                    if isinstance(auth, PluginSubscriptionAuthentication)
                    else auth.kind.removesuffix("_subscription")
                )
                if auth.group:
                    _require_reference(auth.group, self.subscription_groups, f"{model.id}.authentication.group")
                group = self.subscription_groups.get(auth.group or f"{provider}-default")
                if group is not None and group.provider != provider:
                    raise ValueError(f"{model.id} requires a same-provider subscription group")
        for item in self.document.mcp.host_owned_servers:
            _require_reference(item, self.mcp_servers, "mcp.host_owned_servers")
        for item in self.document.mcp.protocol_overrides:
            _require_reference(item, self.mcp_servers, "mcp.protocol_overrides")
        _require_reference(self.document.memory.auto_organize.model, self.models, "memory.auto_organize.model")
        target = self.document.webui.computer.compaction_model
        if target is not None:
            from a13n_harness_ui.computer_models import is_computer_model

            _require_reference(target, self.models, "webui.computer.compaction_model")
            if is_computer_model(self.models[target].route):
                raise ValueError("webui.computer.compaction_model requires an ordinary request Model")
        bot_agent = self.document.webui.bot.agent
        if bot_agent in self.acp_agents:
            # Old generations remain readable while the YAML is repaired and
            # while ordinary Threads recover against an earlier generation.
            if not (
                isinstance(info.context, dict)
                and info.context.get("stored_generation") is True
                and self.document.webui.bot.model is None
            ):
                raise _BotAgentKindError(
                    "webui.bot.agent requires a native Agent; ACP Agents are not supported for Bot"
                )
        else:
            _require_reference(bot_agent, self.agents, "webui.bot.agent")
        _require_reference(self.document.webui.bot.model, self.models, "webui.bot.model")
        live = self.document.live
        if live is not None and live.model is not None:
            _require_reference(live.model, self.models, "live.model")
            if not isinstance(self.models[live.model].authentication, CodexSubscriptionAuthentication):
                raise ValueError("live.model requires codex_subscription authentication")
        _require_reference(defaults.project, self.projects, "defaults.project")
        _require_reference(defaults.agent, self.agents | self.acp_agents, "defaults.agent")
        for kind, model_id in self.document.media_understanding.selections().items():
            field = f"media_understanding.{kind}"
            _require_reference(model_id, self.models, field)
            if kind not in self.models[model_id].media_capabilities():
                raise ValueError(f"{field} requires a Model declaring {kind}_understanding: {model_id}")
        _require_reference(self.document.chat_title_model, self.models, "chat_title_model")
        _require_reference(self.document.input_prediction.model, self.models, "input_prediction.model")
        dictation = self.document.dictation
        if dictation.model:
            _require_reference(dictation.model, self.models, "dictation.model")
            if dictation.backend == "model" and "audio" not in self.models[dictation.model].media_capabilities():
                raise ValueError("dictation.model requires a Model declaring audio_understanding")
        if dictation.codex.group:
            _require_reference(dictation.codex.group, self.subscription_groups, "dictation.codex.group")
            if self.subscription_groups[dictation.codex.group].provider != "codex":
                raise ValueError("dictation.codex.group requires a Codex subscription group")
        if (
            defaults.environment_profile is not None
            and built_in_environment_profile(defaults.environment_profile) is None
        ):
            _require_reference(defaults.environment_profile, self.environment_profiles, "defaults.environment_profile")
        for item in defaults.harness_plugins:
            _require_reference(item, self.harness_plugins, "defaults.harness_plugins")
        for item in defaults.environment_run_extensions:
            _require_reference(item, self.environment_run_extensions, "defaults.environment_run_extensions")
        for item in defaults.mcp_servers:
            _require_reference(item, self.mcp_servers, "defaults.mcp_servers")

        for project in self.projects.values():
            selected = project.defaults
            for binding in selected.environment_bindings or ():
                _require_reference(binding.device_id, self.devices, f"{project.id}.defaults.environment_bindings")
            for key in selected.browser_bindings or ():
                if key != "host":
                    _require_reference(key, self.devices, f"{project.id}.defaults.browser_bindings")
            _require_reference(selected.agent, self.agents | self.acp_agents, f"{project.id}.defaults.agent")
            if (
                selected.environment_profile is not None
                and built_in_environment_profile(selected.environment_profile) is None
            ):
                _require_reference(
                    selected.environment_profile,
                    self.environment_profiles,
                    f"{project.id}.defaults.environment_profile",
                )
            for values, resources, name in (
                (selected.harness_plugins, self.harness_plugins, "harness_plugins"),
                (selected.environment_run_extensions, self.environment_run_extensions, "environment_run_extensions"),
                (selected.mcp_servers, self.mcp_servers, "mcp_servers"),
            ):
                for item in values or ():
                    _require_reference(item, resources, f"{project.id}.defaults.{name}")

        for agent in self.acp_agents.values():
            for server_id in agent.mcp_servers or ():
                _require_reference(server_id, self.mcp_servers, f"{agent.id}.mcp_servers")

        for agent in self.agents.values():
            for capability in agent.capabilities:
                if capability.capability != "web":
                    continue
                for operation in ("search", "scrape"):
                    options = capability.configuration.get(operation)
                    if not isinstance(options, dict):
                        continue
                    backends = options.get("backends")
                    if isinstance(backends, list):
                        for backend in backends:
                            if isinstance(backend, str) and backend not in {"native", "default"}:
                                _require_reference(backend, self.web_providers, f"{agent.id}.web.{operation}")
            if agent.model is not None and agent.model not in self.models:
                path = next(
                    (item.relative_path for item in self.sources if agent.id in item.indexed_resource_ids),
                    agent.id,
                )
                raise _MissingModelReferenceError(path=path, field="model", model_id=agent.model)
            for item in agent.harness_plugins or ():
                _require_reference(item, self.harness_plugins, f"{agent.id}.harness_plugins")
            for item in agent.mcp_servers or ():
                _require_reference(item, self.mcp_servers, f"{agent.id}.mcp_servers")
            if agent.tool_search is not None:
                for name, group in agent.tool_search.groups.items():
                    for values, resources, kind in (
                        (group.mcp_servers, self.mcp_servers, "mcp_servers"),
                        (group.harness_plugins, self.harness_plugins, "harness_plugins"),
                    ):
                        for item in values:
                            if item not in resources:
                                raise _ToolSearchConfigurationError(
                                    f"{agent.id}.tool_search.groups.{name}.{kind} references unknown source {item!r}"
                                )
                    if agent.tool_search.enabled:
                        for item in group.mcp_servers:
                            if self.mcp_servers[item].authority != "operator":
                                raise _ToolSearchConfigurationError(
                                    f"{agent.id}.tool_search.groups.{name}.mcp_servers: Proxy Tool Search requires "
                                    f"operator authority; leave MCP server {item!r} outside the group"
                                )
            roster_names: list[str] = []
            for selection in agent.subagents:
                if isinstance(selection, AgentSubagentSelection):
                    child = self.agents.get(selection.agent)
                    if child is None:
                        raise ValueError(f"{agent.id} selects unknown Agent {selection.agent}")
                    roster_names.append(child.id)
            if len(roster_names) != len(set(roster_names)):
                raise ValueError(f"{agent.id} has duplicate immediate roster names")
        _reject_agent_cycles(self.agents)
        return self

    @property
    def global_guidance(self) -> tuple[str, ...]:
        """Global user-role AGENTS.md content from this accepted generation."""
        source = next(
            (
                item
                for item in self.sources
                if item.relative_path == "AGENTS.md" and item.resource_kind == "instructions"
            ),
            None,
        )
        if source is not None and source.content.strip():
            return (
                f"Global guidance from the Harness UI configuration directory (AGENTS.md):\n\n{source.content.strip()}",
            )
        return ()

    def source(self, relative_path: str) -> SourceDocument:
        for item in self.sources:
            if item.relative_path == relative_path:
                return item
        raise KeyError(relative_path)

    def markdown(self, resource_id: str) -> CanonicalSubagent:
        return self.subagents[resource_id]

    @property
    def bot_agent_id(self) -> ResourceId | None:
        """Resolve Bot's execution-policy base within this accepted generation."""
        agent_id = self.document.webui.bot.agent or self.document.defaults.agent
        return agent_id if agent_id in self.agents else None

    @property
    def bot_model_id(self) -> ResourceId | None:
        """Use Bot's Model override, otherwise the selected Agent's Model."""
        if self.document.webui.bot.model is not None:
            return self.document.webui.bot.model
        agent_id = self.bot_agent_id
        return self.agents[agent_id].model if agent_id in self.agents else None

    @property
    def memory_organization_model_id(self) -> ResourceId | None:
        """Resolve organization against this generation's global Agent, never a Thread or Project."""
        override = self.document.memory.auto_organize.model
        if override is not None:
            return override
        agent_id = self.document.defaults.agent
        return self.agents[agent_id].model if agent_id in self.agents else None

    def selected_plugins(self, agent: AgentResource) -> tuple[str, ...]:
        return self.document.defaults.harness_plugins if agent.harness_plugins is None else agent.harness_plugins

    def selected_mcp_servers(self, agent: AgentResource) -> tuple[str, ...]:
        return self.document.defaults.mcp_servers if agent.mcp_servers is None else agent.mcp_servers


def canonical_digest(value: BaseModel | JsonValue | object) -> str:
    if isinstance(value, BaseModel):
        value = value.model_dump(mode="json")
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()
    return hashlib.sha256(encoded).hexdigest()


def _contains_tuple(annotation: object) -> bool:
    if get_origin(annotation) is tuple:
        return True
    return any(_contains_tuple(argument) for argument in get_args(annotation))


def _require_id_prefix(value: str, prefix: str) -> None:
    if not value.startswith(prefix):
        raise ValueError(f"resource ID must start with {prefix}")


def _require_reference(value: str | None, resources: Mapping[str, object], field: str) -> None:
    if value is not None and value not in resources:
        raise ValueError(f"{field} selects unknown resource {value}")


def _reject_agent_cycles(agents: dict[str, AgentResource]) -> None:
    graph = {
        name: tuple(item.agent for item in agent.subagents if isinstance(item, AgentSubagentSelection))
        for name, agent in agents.items()
    }
    color: dict[str, int] = {}
    for start in graph:
        if color.get(start, 0):
            continue
        stack: list[tuple[str, int]] = [(start, 0)]
        path: list[str] = []
        while stack:
            node, index = stack[-1]
            if index == 0:
                color[node] = 1
                path.append(node)
            children = graph[node]
            if index < len(children):
                child = children[index]
                stack[-1] = (node, index + 1)
                state = color.get(child, 0)
                if state == 1:
                    raise ValueError(f"Agent graph contains a cycle through {child}")
                if state == 0:
                    stack.append((child, 0))
            else:
                stack.pop()
                path.pop()
                color[node] = 2


__all__ = [
    "AgentCreationConfiguration",
    "AgentResource",
    "AgentSubagentSelection",
    "ApiKeyAuthentication",
    "CanonicalSubagent",
    "CapabilitySelection",
    "CodexSubscriptionAuthentication",
    "CopilotSubscriptionAuthentication",
    "EnvironmentProfileResource",
    "EnvironmentRunExtensionResource",
    "EnvironmentVariableSource",
    "ExtensionResource",
    "GlobalDefaults",
    "GrokSubscriptionAuthentication",
    "HarnessPluginResource",
    "HarnessUiDocument",
    "InputConfiguration",
    "LoadedHarnessUiConfiguration",
    "McpCommandTransport",
    "McpRemoteTransport",
    "McpServerResource",
    "McpTransport",
    "ModelAuthentication",
    "ModelResource",
    "ProcessConfiguration",
    "ProjectDefaults",
    "ProjectResource",
    "ProjectRoot",
    "SourceDocument",
    "SubagentSelection",
    "canonical_digest",
]
