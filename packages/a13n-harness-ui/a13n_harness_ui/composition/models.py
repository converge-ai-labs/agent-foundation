"""Immutable recipes captured before Host credential resolution for one UI Run."""

from __future__ import annotations

from typing import ClassVar, Literal, Self, get_args, get_origin

from a13n_harness import ToolExecutionConfig
from a13n_harness.spec import FileUnderstandingPolicy
from a13n_harness.tools.prefix import ToolPrefix
from a13n_harness.toolsets.file_media import NativeInputMediaKind
from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator
from pydantic_ai.messages import Authority

from a13n_harness_ui.app_plugin_types import AppHost, AppIngress
from a13n_harness_ui.configuration import McpTransport, ModelAuthentication
from a13n_harness_ui.configuration.models import (
    AcpAgentResource,
    AgentCreationConfiguration,
    AgentToolSearch,
    BackgroundCompactionConfiguration,
    CapabilitySelection,
    DeviceResource,
    ModelCharacteristics,
    NewRunSummaryReminderConfiguration,
    SubagentsConfiguration,
    SubscriptionGroupResource,
    UiRunConfiguration,
    WebProviderResource,
    default_ui_run_configuration,
    mcp_roots_enabled,
    normalize_legacy_agent_creation,
    upgrade_web_capabilities,
)
from a13n_harness_ui.connectors.models import Capture as ConnectorCapture
from a13n_harness_ui.environment_bindings import (
    DEFAULT_BROWSER_BINDINGS,
    BrowserBindingKeys,
    EnvironmentBindingSelection,
    validate_environment_selection,
)
from a13n_harness_ui.errors import CompositionError
from a13n_harness_ui.mcp_oauth.models import OAuthBinding
from a13n_harness_ui.model_prompt_cache import ANTHROPIC_BLOCK_CACHE_KEYS
from a13n_harness_ui.model_thinking import ThinkingSelection
from a13n_harness_ui.notification_origin import BrowserId
from a13n_harness_ui.storage.contracts import WorkingDirectoryMode
from a13n_harness_ui.surfaces import RunModelOverrides


class CompositionModel(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    @model_validator(mode="before")
    @classmethod
    def _normalize_tuples(cls, value: object) -> object:
        if not isinstance(value, dict):
            return value
        normalized = dict(value)
        for name, field in cls.model_fields.items():
            if isinstance(normalized.get(name), list) and _contains_tuple(field.annotation):
                normalized[name] = tuple(normalized[name])
        return normalized


class DependencyProvenance(CompositionModel):
    kind: Literal[
        "capability",
        "harness_plugin",
        "app_attachment",
        "environment_provider",
        "environment_run_extension",
        "environment_adapter",
        "model_provider",
    ]
    key: str = Field(min_length=1, max_length=200)
    source: Literal["installed", "host"]
    class_module: str = Field(min_length=1, max_length=512)
    class_qualname: str = Field(min_length=1, max_length=512)
    import_target: str | None = Field(default=None, min_length=1, max_length=1024)
    distribution_name: str | None = Field(default=None, min_length=1, max_length=256)
    distribution_version: str | None = Field(default=None, min_length=1, max_length=128)
    app_version: str | None = Field(default=None, min_length=1, max_length=128, exclude_if=lambda value: value is None)


class ModelCreationChoice(CompositionModel):
    id: str
    name: str
    description: str = ""


class AgentCreationChoice(CompositionModel):
    id: str
    name: str
    description: str = ""
    kind: Literal["agent", "acp_agent"]
    model_id: str | None = None
    default_options: dict[str, str | bool] = Field(default_factory=dict, exclude_if=lambda value: not value)


def task_guidance(description: str) -> str:
    return " ".join(description.split())[:1024].rstrip()


def creation_choice_line(
    resource_id: str, name: str, description: str, default_id: str | None, *, detail: str | None = None
) -> str:
    qualifications = [value for value in (name if name != resource_id else None, detail) if value]
    label = f"{resource_id} ({'; '.join(qualifications)})" if qualifications else resource_id
    if resource_id == default_id:
        label += " (default)"
    guidance = task_guidance(description)
    return f"- {label}: {guidance}" if guidance else f"- {label}"


class ResolvedModelRecipe(CompositionModel):
    description: str = Field(default="", exclude_if=lambda value: not value)
    model_id: str = Field(min_length=1, max_length=128)
    route: str = Field(min_length=3, max_length=512)
    base_model: str | None = Field(
        default=None, pattern=r"^[^\s:]+:[^\s:]+$", max_length=512, exclude_if=lambda v: v is None
    )
    authentication: ModelAuthentication
    model_provider: DependencyProvenance | None = Field(default=None, exclude_if=lambda value: value is None)
    subscription_group: SubscriptionGroupResource | None = Field(default=None, exclude_if=lambda value: value is None)
    settings: dict[str, JsonValue] = Field(default_factory=dict)
    model_configuration: dict[str, JsonValue] = Field(default_factory=dict)
    model_characteristics: ModelCharacteristics | None = None
    thinking_override: ThinkingSelection | None = Field(default=None, exclude_if=lambda value: value is None)
    automatic_cache_keys: tuple[str, ...] = Field(default=(), exclude_if=lambda value: not value)

    @model_validator(mode="before")
    @classmethod
    def _read_legacy_cache_provenance(cls, value: object) -> object:
        # The earlier boolean marked only the three synthesized Anthropic block settings.
        if not isinstance(value, dict) or "automatic_anthropic_cache" not in value:
            return value
        keys = ANTHROPIC_BLOCK_CACHE_KEYS if value["automatic_anthropic_cache"] is True else ()
        updated = {key: item for key, item in value.items() if key != "automatic_anthropic_cache"}
        updated.setdefault("automatic_cache_keys", keys)
        return updated

    def settings_with_overrides(self, overrides: dict[str, JsonValue]) -> dict[str, JsonValue]:
        settings = dict(self.settings)
        if "cache" in overrides or "anthropic_cache" in overrides:
            for key in self.automatic_cache_keys:
                settings.pop(key, None)
        return {**settings, **overrides}


class ResolvedCapabilityRecipe(CompositionModel):
    capability: str = Field(min_length=1, max_length=200)
    configuration: dict[str, JsonValue] = Field(default_factory=dict)
    model: ResolvedModelRecipe | None = None
    guardian_credits: bool = Field(default=False, exclude_if=lambda value: not value)


class ResolvedPluginRecipe(CompositionModel):
    plugin_id: str = Field(min_length=1, max_length=128)
    plugin_key: str = Field(min_length=1, max_length=200)
    app_id: str | None = Field(default=None, exclude_if=lambda value: value is None)
    configuration: dict[str, JsonValue] = Field(default_factory=dict)


class ResolvedMcpRecipe(CompositionModel):
    server_id: str = Field(min_length=1, max_length=128)
    transport: McpTransport
    expose_roots: bool | None = Field(default=None, exclude_if=lambda value: value is None)
    object_ref_tools: dict[str, bool] = Field(default_factory=dict, exclude_if=lambda value: not value)
    on_error: Literal["skip", "raise"] = Field(default="skip", exclude_if=lambda value: value == "skip")
    authority: Authority = Field(default="operator", exclude_if=lambda value: value == "operator")
    oauth_binding: OAuthBinding | None = Field(default=None, exclude_if=lambda value: value is None)
    tools: tuple[str, ...] | None = Field(default=None, exclude_if=lambda value: value is None)
    tool_prefix: ToolPrefix | None = Field(default=None, exclude_if=lambda value: value is None)
    tool_prefix_explicit: bool = Field(default=False, exclude_if=lambda value: not value)
    apps_enabled: bool = Field(default=False, exclude_if=lambda value: not value)
    # Historical recipes were all generically selected, including Apps-enabled ones.
    generic_selected: bool = Field(default=True, exclude_if=lambda value: value)
    host_owned: bool = Field(default=False, exclude_if=lambda value: not value)
    protocol: Literal["auto", "legacy", "2026-07-28"] = Field(default="auto", exclude_if=lambda value: value == "auto")

    @property
    def roots_enabled(self) -> bool:
        return mcp_roots_enabled(self.transport, self.expose_roots)

    def binding_key(self, *, apps: bool | None = None) -> str:
        base = (
            self.transport.model_dump_json(),
            self.protocol,
            self.apps_enabled if apps is None else apps,
            self.roots_enabled,
        )
        return repr(base if self.oauth_binding is None else (*base, self.oauth_binding.model_dump_json()))


class ResolvedRunExtensionRecipe(CompositionModel):
    extension_id: str = Field(min_length=1, max_length=128)
    extension_key: str = Field(min_length=1, max_length=200)
    configuration: dict[str, JsonValue] = Field(default_factory=dict)


class ResolvedContentPlugin(CompositionModel):
    plugin_id: str = Field(min_length=8, max_length=128)
    version: str = Field(min_length=1, max_length=128)
    commit: str = ""
    path: str = Field(min_length=1, max_length=4096)
    skills_path: str | None = Field(default=None, min_length=1, max_length=4096)


class ResolvedEnvironmentProfile(CompositionModel):
    profile_id: str = Field(min_length=1, max_length=128)
    behavior_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    provider_key: str = Field(min_length=1, max_length=200)
    provider_configuration: dict[str, JsonValue] = Field(default_factory=dict)
    adapter_key: str = Field(min_length=1, max_length=200)
    adapter_configuration: dict[str, JsonValue] = Field(default_factory=dict)


class ResolvedEnvironmentBinding(CompositionModel):
    selection: EnvironmentBindingSelection
    device: DeviceResource

    @model_validator(mode="after")
    def _matching_device(self) -> Self:
        if self.selection.device_id != self.device.id:
            raise ValueError("Captured binding must name its Device resource")
        return self


class ResolvedEnvironmentTarget(CompositionModel):
    """One Bot-accessible Project recipe, captured without opening its execution."""

    target_id: str = Field(min_length=1, max_length=128)
    name: str = Field(min_length=1)
    project_id: str | None = None
    project_roots: tuple[str, ...] = Field(default=(), max_length=64)
    admitted_project_roots: tuple[str, ...] | None = Field(
        default=None, max_length=64, exclude_if=lambda value: value is None
    )
    environment_profile: ResolvedEnvironmentProfile
    environment_bindings: tuple[ResolvedEnvironmentBinding, ...] = Field(default=(), max_length=64)
    default_environment: str | None = None
    session_versions: dict[str, int] = Field(default_factory=dict)
    unavailable: str | None = None


class ResolvedAgentNode(CompositionModel):
    source_kind: Literal["agent", "markdown", "memory", "live", "computer", "bot", "dynamic", "app"]
    source_id: str = Field(min_length=1, max_length=128)
    roster_name: str = Field(min_length=1, max_length=128)
    # Bot retains its built-in identity while recording its execution-policy source.
    base_agent_id: str | None = Field(default=None, exclude_if=lambda value: value is None)
    system_prompt: tuple[str, ...] = Field(default=(), max_length=16)
    instructions: tuple[str, ...] = Field(default=(), max_length=16)
    # None preserves legacy captures; an empty tuple explicitly clears global guidance.
    global_guidance: tuple[str, ...] | None = Field(default=None, max_length=1)
    model: ResolvedModelRecipe
    capabilities: tuple[ResolvedCapabilityRecipe, ...] = Field(default=(), max_length=128)
    harness_plugins: tuple[ResolvedPluginRecipe, ...] = Field(default=(), max_length=128)
    # Up to 128 generic servers plus 128 independently selected WebUI Apps.
    mcp_servers: tuple[ResolvedMcpRecipe, ...] = Field(default=(), max_length=256)
    tools: tuple[str, ...] | None = Field(default=None, max_length=256)
    tool_search: AgentToolSearch | None = Field(default=None, exclude_if=lambda value: value is None)
    children: tuple[ResolvedSubagent, ...] = Field(default=(), max_length=256)
    file_understanding: FileUnderstandingPolicy | None = Field(default=None, exclude_if=lambda value: value is None)

    def runtime_capabilities(self) -> tuple[ResolvedCapabilityRecipe, ...]:
        selections = tuple(
            CapabilitySelection(capability=item.capability, configuration=item.configuration)
            for item in self.capabilities
        )
        originals = {id(selection): item for selection, item in zip(selections, self.capabilities, strict=True)}
        return tuple(
            originals[id(selection)]
            if id(selection) in originals
            else ResolvedCapabilityRecipe(capability=selection.capability, configuration=selection.configuration)
            for selection in upgrade_web_capabilities(selections)
        )

    @model_validator(mode="before")
    @classmethod
    def _decode_combined_prompt(cls, value: object) -> object:
        if isinstance(value, dict) and value.get("system_prompt") is None:
            # Historical captures froze the entire system prompt in instructions.
            # Decode it once without consulting today's release-owned prompt.
            return {**value, "system_prompt": value.get("instructions", ()), "instructions": ()}
        return value

    @model_validator(mode="after")
    def _unique_members(self) -> Self:
        names = tuple(item.name for item in self.children)
        if len(names) != len(set(names)):
            raise ValueError("resolved immediate roster names must be unique")
        for values in (
            tuple(item.capability for item in self.capabilities if item.capability != "NativeTool"),
            tuple(item.plugin_id for item in self.harness_plugins),
            tuple(item.server_id for item in self.mcp_servers),
        ):
            if len(values) != len(set(values)):
                raise ValueError("resolved Agent selections must be unique")
        return self


class ResolvedSubagent(CompositionModel):
    name: str = Field(min_length=1, max_length=128)
    description: str = Field(min_length=1, max_length=4096)
    instruction: str | None = Field(default=None, min_length=1, max_length=16 * 1024)
    source_kind: Literal["agent", "markdown"]
    source_id: str = Field(min_length=1, max_length=128)
    definition: ResolvedAgentNode


class ResolvedAcpNode(CompositionModel):
    source_kind: Literal["acp_agent"] = "acp_agent"
    source_id: str
    roster_name: str
    resource: AcpAgentResource
    global_guidance: tuple[str, ...] = ()
    capabilities: tuple[ResolvedCapabilityRecipe, ...] = Field(default=(), max_length=128)
    mcp_servers: tuple[ResolvedMcpRecipe, ...] = Field(default=(), max_length=256)
    shell_review: ResolvedCapabilityRecipe | None = Field(default=None, exclude_if=lambda value: value is None)
    model: ClassVar[None] = None
    children: ClassVar[tuple[()]] = ()
    harness_plugins: ClassVar[tuple[()]] = ()
    tools: ClassVar[None] = None
    tool_search: ClassVar[None] = None
    base_agent_id: ClassVar[None] = None


def normalize_codex_model_overrides(
    model: ResolvedModelRecipe | None, overrides: RunModelOverrides | None
) -> RunModelOverrides | None:
    """Keep the supported choices when capturing or inheriting a Codex selection."""
    if (
        model is None
        or not model.route.startswith("openai-codex:")
        or overrides is None
        or overrides.reasoning_mode is None
    ):
        return overrides
    remaining = overrides.model_copy(update={"reasoning_mode": None})
    return remaining if remaining.model_dump(exclude_none=True) else None


class ResolvedRunComposition(CompositionModel):
    origin_browser_id: BrowserId | None = Field(default=None, exclude_if=lambda value: value is None)
    schema_version: Literal["1"] = "1"
    web_providers: tuple[WebProviderResource, ...] = Field(default=(), exclude_if=lambda value: not value)
    package_prompt_revision: str = Field(min_length=1, max_length=128)
    generation_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    thread_id: str = Field(min_length=1, max_length=80)
    thread_configuration_version: int = Field(ge=1)
    coordinator_configuration_version: int | None = Field(default=None, ge=1)
    project_id: str | None = Field(default=None, min_length=1, max_length=128)
    # Historical captures copied their resolved directory bundle as custom.
    working_directory_mode: WorkingDirectoryMode = Field(default="custom", exclude_if=lambda value: value == "custom")
    project_roots: tuple[str, ...] = Field(default=(), max_length=64)
    admitted_project_roots: tuple[str, ...] | None = Field(
        default=None, max_length=64, exclude_if=lambda value: value is None
    )
    memory_organization: bool = Field(default=False, exclude_if=lambda value: not value)
    new_run_summary_reminder: NewRunSummaryReminderConfiguration = Field(
        default_factory=NewRunSummaryReminderConfiguration,
        exclude_if=lambda value: value == NewRunSummaryReminderConfiguration(),
    )
    background_compaction: BackgroundCompactionConfiguration = Field(
        default_factory=lambda: BackgroundCompactionConfiguration(enabled=False),
        exclude_if=lambda value: value == BackgroundCompactionConfiguration(enabled=False),
    )
    # Missing in old captures means memory was not attached to that Run.
    memory_enabled: bool = Field(default=False, exclude_if=lambda value: not value)
    # Older captures do not grant Bot Note authority without an explicit policy capture.
    bot_notes_enabled: bool = Field(default=False, exclude_if=lambda value: not value)
    # Missing in old captures keeps the Inbox tool those Runs already had.
    inbox_enabled: bool = Field(default=True, exclude_if=lambda value: value)
    # Missing in old captures keeps root creation tools when an Agent or creation Model exists.
    can_create_threads: bool = Field(default=True, exclude_if=lambda value: value)
    run_configuration: UiRunConfiguration = Field(
        default_factory=default_ui_run_configuration, exclude_if=lambda value: value == default_ui_run_configuration()
    )
    tool_execution: ToolExecutionConfig = Field(default_factory=ToolExecutionConfig)
    # Old captures retain their legacy blocking surface.
    ask_user_question_mode: Literal["async", "sync"] | None = Field(
        default="sync", exclude_if=lambda value: value == "sync"
    )
    agent_creation: AgentCreationConfiguration = Field(
        default_factory=AgentCreationConfiguration,
        exclude_if=lambda value: value == AgentCreationConfiguration(),
    )
    creation_models: tuple[ModelCreationChoice, ...] = Field(default=(), exclude_if=lambda value: not value)
    creation_agents: tuple[AgentCreationChoice, ...] = Field(default=(), exclude_if=lambda value: not value)
    subagents: SubagentsConfiguration = Field(default_factory=SubagentsConfiguration)

    role: Literal["ordinary", "coordinator", "worker"] | None = None
    coordinator_thread_id: str | None = None
    owner_app_id: str | None = Field(default=None, exclude_if=lambda value: value is None)
    app_key: str | None = Field(default=None, exclude_if=lambda value: value is None)
    app_host: AppHost | None = Field(default=None, exclude_if=lambda value: value is None)
    app_ingress: AppIngress | None = Field(default=None, exclude_if=lambda value: value is None)
    app_coordinator_thread_id: str | None = Field(default=None, exclude_if=lambda value: value is None)
    # The explicit Model selection that a later admission may inherit. The effective Model lives on root.
    model_overrides: RunModelOverrides | None = Field(default=None, exclude_if=lambda value: value is None)
    media_understanding: dict[NativeInputMediaKind, ResolvedModelRecipe] = Field(
        default_factory=dict, exclude_if=lambda value: not value
    )
    content_plugins: tuple[ResolvedContentPlugin, ...] = Field(default=(), max_length=256)
    connectors: tuple[ConnectorCapture, ...] = Field(default=(), exclude_if=lambda value: not value)
    root: ResolvedAgentNode | ResolvedAcpNode
    environment_profile: ResolvedEnvironmentProfile
    # Local Envd admission adds Thread grants to environment_profile. Retain the input for new children.
    base_environment_profile: ResolvedEnvironmentProfile | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    environment_bindings: tuple[ResolvedEnvironmentBinding, ...] = Field(default=(), max_length=64)
    default_environment: str | None = Field(default=None, min_length=1, max_length=63)
    # Missing from historical captures. Keep their canonical serialization unchanged.
    browser_bindings: BrowserBindingKeys = Field(
        default=DEFAULT_BROWSER_BINDINGS, exclude_if=lambda value: value == DEFAULT_BROWSER_BINDINGS
    )
    session_versions: dict[str, int] = Field(default_factory=dict)
    # Bot target Session selections are separate from its native workspace.
    environment_scope: str | None = Field(default=None, exclude_if=lambda value: value is None)
    environment_targets: tuple[ResolvedEnvironmentTarget, ...] = Field(default=(), exclude_if=lambda value: not value)
    environment_run_extensions: tuple[ResolvedRunExtensionRecipe, ...] = Field(default=(), max_length=128)
    dependencies: tuple[DependencyProvenance, ...] = ()

    def require_native_root(self) -> ResolvedAgentNode:
        if isinstance(self.root, ResolvedAcpNode):
            raise CompositionError("This operation requires a native Agent.", code="native_agent_required")
        return self.root

    def agent_nodes(self) -> tuple[ResolvedAgentNode, ...]:
        values: list[ResolvedAgentNode] = []
        pending = [self.root] if isinstance(self.root, ResolvedAgentNode) else []
        while pending:
            node = pending.pop()
            values.append(node)
            pending.extend(reversed(tuple(item.definition for item in node.children)))
        return tuple(values)

    # Historical Run snapshots can still carry retired preferences or subagents.dynamic model policy.
    @model_validator(mode="before")
    @classmethod
    def _read_previous_capture(cls, value: object) -> object:
        if not isinstance(value, dict):
            return value
        normalized = (
            {key: item for key, item in value.items() if key != "webui_sidekick"}
            if "webui_sidekick" in value
            else value
        )
        normalized, _ = normalize_legacy_agent_creation(normalized, mode="snapshot")
        return normalized

    @model_validator(mode="after")
    def _valid_environment_selection(self) -> Self:
        if self.admitted_project_roots is not None and len(self.admitted_project_roots) != len(self.project_roots):
            raise ValueError("Admitted roots must match the ordered Project root selection")
        validate_environment_selection(
            tuple(item.selection for item in self.environment_bindings),
            self.default_environment,
            local_roots=self.project_roots,
        )
        return self


def _contains_tuple(annotation: object) -> bool:
    if get_origin(annotation) is tuple:
        return True
    return any(_contains_tuple(argument) for argument in get_args(annotation))


ResolvedAgentNode.model_rebuild()
ResolvedSubagent.model_rebuild()

__all__ = [
    "DependencyProvenance",
    "ResolvedAgentNode",
    "ResolvedCapabilityRecipe",
    "ResolvedContentPlugin",
    "ResolvedEnvironmentProfile",
    "ResolvedMcpRecipe",
    "ResolvedModelRecipe",
    "ResolvedPluginRecipe",
    "ResolvedRunComposition",
    "ResolvedRunExtensionRecipe",
    "ResolvedSubagent",
]
