"""Agent configuration as a revision freezes it, per-run overrides of it, and the agent API values.

Skill and subagent edges may omit `revision_id` on input; revision creation and override validation pin it
to the head's default revision, so a stored configuration always names exact revisions. Models are named by
key, every other resource by ID.
"""

from datetime import datetime
from typing import Annotated, Literal, Self

from a13n_harness import FileUnderstandingPolicy, PrivateNetworkAccess
from a13n_harness.capabilities import SkillOverride, SkillTriggerOverride, ToolReviewConfig
from a13n_harness.compaction import BackgroundCompactionPolicy
from a13n_harness.tools.client import ClientToolDefinition
from a13n_harness.tools.identity import source_tool_id, source_tool_prefix
from a13n_harness.tools.tool_search import ToolSearchConfiguration, validate_group
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    StrictBool,
    StringConstraints,
    ValidationInfo,
    field_serializer,
    model_validator,
)
from pydantic.experimental.missing_sentinel import MISSING
from pydantic_ai.usage import UsageLimits

from a13n_service.execution_policy import ExecutionOverride
from a13n_service.infra.ids import Key, ObjectId
from a13n_service.infra.labels import Labels
from a13n_service.infra.platform import PLATFORM_GROUPS, PLATFORM_TOOLS, PlatformGroup
from a13n_service.infra.reads import UnavailableConfiguration
from a13n_service.providers.model_settings import JsonSettings
from a13n_service.resources.agents.tables import AgentSource, PresetKind
from a13n_service.resources.agents.toolsets import (
    PLATFORM_SOURCE,
    AutomaticToolSearch,
    BuiltinToolsetKey,
    ToolsetOverrides,
    Toolsets,
    default_toolsets,
)
from a13n_service.resources.builtin_skills import BuiltinSkillName
from a13n_service.resources.connections.schemas import ConnectionSelection
from a13n_service.resources.environment_instances.session_configuration import SessionConfiguration
from a13n_service.resources.memories.schemas import MemoryMounts, SessionMemorySettings
from a13n_service.resources.models.schemas import MediaUnderstandingSelection

BoundedKey = Annotated[str, StringConstraints(pattern=r"^[A-Za-z_][A-Za-z0-9_.:-]{0,127}$")]
PluginKey = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_.-]{1,127}$")]
Description = Annotated[str, StringConstraints(max_length=4096)]
Instructions = Annotated[str, StringConstraints(max_length=256 * 1024)]
AgentName = Annotated[str, StringConstraints(min_length=1, max_length=128)]
AgentDescription = Annotated[str, StringConstraints(max_length=8192)]
JsonObject = dict[str, JsonValue]


ModelSettings = JsonSettings


class _Frozen(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class _Schemas(BaseModel):
    """Values with a `schema` field, which would shadow a `BaseModel` attribute under its own name."""

    model_config = ConfigDict(extra="forbid", frozen=True, validate_by_name=True, serialize_by_alias=True)


class AgentModelCharacteristics(_Frozen):
    """The agent's context policy, layered over what the model declares."""

    # Overrides the model's declared context window.
    context_window_tokens: int | None = Field(default=None, gt=0)
    proactive_context_management_threshold: float | None = Field(default=0.65, ge=0.0, le=1.0)
    compact_threshold: float = Field(default=0.90, gt=0.0, le=1.0)


class SkillSelection(_Frozen):
    skill_id: ObjectId
    revision_id: ObjectId | None = None
    expose_in_instructions: StrictBool | None = Field(default=None, exclude_if=lambda value: value is None)
    trigger_override: SkillTriggerOverride | None = Field(default=None, exclude_if=lambda value: value is None)


class SkillPolicy(_Frozen):
    """Instruction catalog and review delivery for the Agent's bound skills."""

    instruction_catalog: Literal["all", "none", "untriggered"] | None = None
    gate_mode: Literal["off", "reject", "reject_and_inline"] = "reject"
    max_inline_bytes: int = Field(default=8192, strict=True, gt=0, le=20_000)
    max_blocks_per_skill: int = Field(default=4, strict=True, gt=0, le=32, exclude_if=lambda value: value == 4)
    max_skills_per_checkpoint: int = Field(default=8, strict=True, gt=0, le=32, exclude_if=lambda value: value == 8)
    builtin_overrides: dict[BuiltinSkillName, SkillOverride] = Field(default_factory=dict)


class SharedSkillSync(_Frozen):
    """Publish mutable conventional names; the last completed publication wins."""

    mode: Literal["shared"] = "shared"
    overwrite: bool = True
    cleanup: bool = False


class IsolatedSkillSync(_Frozen):
    """Reuse immutable package directories, with a soft count budget."""

    mode: Literal["isolated"] = "isolated"
    cache_count: int = Field(default=128, ge=0)


SkillSync = Annotated[SharedSkillSync | IsolatedSkillSync, Field(discriminator="mode")]


class DelegationContextPolicy(_Frozen):
    include_task: bool = True
    history: Literal["none", "summary", "selected"] = "none"
    task_state: Literal["shared", "isolated"] = "shared"


class ChildEnvironmentPolicy(_Frozen):
    """What a child run mounts: no environment, the parent's, or a new one from `template_id`."""

    mode: Literal["none", "shared", "dedicated"] = "shared"
    template_id: ObjectId | None = None

    @model_validator(mode="after")
    def template_for_dedicated(self) -> Self:
        if (self.mode == "dedicated") != (self.template_id is not None):
            raise ValueError("Exactly dedicated child environments name a template")
        return self


class SubagentSelection(_Frozen):
    agent_id: ObjectId
    revision_id: ObjectId | None = None
    # Shown to the delegating model; the child agent's description, else its name, when omitted.
    description: Description | None = None
    context: DelegationContextPolicy = Field(default_factory=DelegationContextPolicy)
    usage_limits: UsageLimits | None = None
    environment: ChildEnvironmentPolicy = Field(default_factory=ChildEnvironmentPolicy)


class DynamicSubagents(_Frozen):
    """Root-only task-specific delegation within the parent's capability boundary."""

    enabled: bool = False
    allowed_models: frozenset[Key] = Field(default=frozenset(), max_length=128)
    default_model: Key | None = None
    default_thinking: str | bool | None = None

    @field_serializer("allowed_models")
    def ordered_models(self, value: frozenset[str]) -> list[str]:
        return sorted(value)


class Subagents(_Frozen):
    mode: Literal["inline", "async"] = "async"
    named: dict[BoundedKey, SubagentSelection] = Field(default_factory=dict, max_length=128)
    dynamic: DynamicSubagents = Field(default_factory=DynamicSubagents)

    @model_validator(mode="after")
    def dynamic_is_async(self) -> Self:
        if self.dynamic.enabled and self.mode != "async":
            raise ValueError("Dynamic subagents require async mode")
        return self


class OutputVariant(_Schemas):
    name: BoundedKey
    description: Description | None = None
    schema_: JsonObject = Field(alias="schema")
    resources: dict[BoundedKey, JsonObject] = Field(default_factory=dict, max_length=128)


class StructuredOutputAlternative(OutputVariant):
    kind: Literal["structured"]


class ClientOutputAlternative(OutputVariant):
    kind: Literal["client_tool"]
    mode: Literal["blocking"] = Field(default="blocking", exclude_if=lambda value: value == "blocking")


type OutputReference = Annotated[
    str,
    StringConstraints(
        max_length=128, pattern=r"^(text|builtin\.[A-Za-z0-9_.-]+|[A-Za-z_][A-Za-z0-9_.:-]*:[A-Za-z0-9_.-]+)$"
    ),
]
type OutputDefinition = Annotated[StructuredOutputAlternative | ClientOutputAlternative, Field(discriminator="kind")]
type OutputAlternative = OutputReference | OutputDefinition


class OutputSpec(_Schemas):
    """Plain text without a schema, one structured output, or at least two named variants.

    `resources` are the schemas `$ref`s may name besides the schema's own definitions.
    """

    name: BoundedKey | None = None
    description: Description | None = None
    schema_: JsonObject | None = Field(default=None, alias="schema")
    resources: dict[BoundedKey, JsonObject] = Field(default_factory=dict, max_length=128)
    variants: tuple[OutputVariant, ...] | None = Field(default=None, min_length=2, max_length=32)

    alternatives: tuple[OutputAlternative, ...] | None = Field(
        default=None, min_length=1, max_length=32, exclude_if=lambda value: value is None
    )

    @model_validator(mode="after")
    def one_shape(self) -> Self:
        if self.alternatives is not None:
            if self.model_fields_set - {"alternatives"} and (
                self.name is not None
                or self.description is not None
                or self.schema_ is not None
                or self.variants is not None
                or self.resources
            ):
                raise ValueError("Alternatives cannot be combined with another output shape")
            return self
        if self.variants is None:
            if self.schema_ is None and self.resources:
                raise ValueError("Resources require a schema")
        elif self.schema_ is not None or self.resources:
            raise ValueError("Variants cannot be combined with a top-level schema or resources")
        elif len({variant.name for variant in self.variants}) != len(self.variants):
            raise ValueError("Variant names must be unique")
        return self


class RetryConfig(_Frozen):
    tools: int = Field(default=0, ge=0, le=100)
    output: int = Field(default=0, ge=0, le=100)


class AgentReviewer(ToolReviewConfig):
    """The model reviewing calls whose permission is `review`, selected by model key."""

    model: Key
    model_settings: ModelSettings | None = None


class PluginSelection(_Frozen):
    """One instance of a Harness plugin factory the deployment installed."""

    instance_name: BoundedKey
    plugin_key: PluginKey
    config: JsonObject = Field(default_factory=dict)


class ToolSearchGroup(_Frozen):
    description: str = Field(min_length=1, max_length=512)
    capabilities: tuple[BuiltinToolsetKey, ...] = ()
    connections: tuple[ObjectId, ...] = Field(default=(), max_length=128)
    plugins: tuple[BoundedKey, ...] = Field(default=(), max_length=128)
    platform: bool = False
    platform_groups: tuple[PlatformGroup, ...] = Field(default=(), exclude_if=lambda value: not value)


class ToolSearch(ToolSearchConfiguration):
    """Presentation of already-selected sources, composed by Harness once per agent."""

    groups: dict[str, ToolSearchGroup] = Field(default_factory=dict, max_length=128)
    automatic: AutomaticToolSearch | None = Field(default=None, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def unique_sources(self) -> Self:
        if self.automatic is not None and self.groups:
            raise ValueError("Automatic tool discovery cannot also define custom groups")
        owners: set[tuple[str, str]] = set()
        for name, group in self.groups.items():
            validate_group(name, group.description)
            if group.platform and group.platform_groups:
                raise ValueError(f"ToolSearch group {name!r} cannot combine platform with platform_groups")
            sources = [
                *(("capability", source) for source in group.capabilities),
                *(("connection", source) for source in group.connections),
                *(("plugin", source) for source in group.plugins),
                *(("platform", source) for source in (PLATFORM_GROUPS if group.platform else group.platform_groups)),
            ]
            for source in sources:
                if source in owners:
                    raise ValueError(f"ToolSearch source {source[0]} {source[1]!r} belongs to multiple groups")
                owners.add(source)
        return self

    @property
    def connection_ids(self) -> frozenset[str]:
        return frozenset(source for group in self.groups.values() for source in group.connections)


class NativeToolSearch(_Frozen):
    """Ungrouped native discovery of selected Service tools; plugins keep their own settings."""

    mode: Literal["native"]
    sources: AutomaticToolSearch = Field(default_factory=AutomaticToolSearch)


EnvironmentPreparation = Literal["on_demand", "warmup", "eager"] | bool


class AgentConfig(_Frozen):
    execution: ExecutionOverride | None = Field(default=None, exclude_if=lambda value: value is None)
    model: Key
    # Native settings layered over the model's own defaults.
    model_settings: ModelSettings = Field(default_factory=dict)
    model_characteristics: AgentModelCharacteristics = Field(default_factory=AgentModelCharacteristics)
    compaction_model: Key | None = Field(default=None, exclude_if=lambda value: value is None)
    background_compaction: BackgroundCompactionPolicy = Field(default_factory=BackgroundCompactionPolicy)
    # Offers explicit context handoff through the Harness summarize tool.
    summarize: bool = False
    reference_duplicate_images: bool = Field(default=False, exclude_if=lambda value: not value)
    instructions: Instructions = ""
    toolsets: Toolsets = Field(default_factory=default_toolsets)
    skills: tuple[SkillSelection, ...] = Field(default=(), max_length=10_000)
    skill_sync: SkillSync = Field(default_factory=SharedSkillSync)
    skill_policy: SkillPolicy | None = Field(default=None, exclude_if=lambda value: value is None)
    connection_tools: tuple[ConnectionSelection, ...] = Field(default=(), max_length=128)
    respect_mcp_annotations: bool = False
    tool_search: ToolSearch | NativeToolSearch | None = Field(default=None, exclude_if=lambda value: value is None)
    builtin_skills: frozenset[BuiltinSkillName] = frozenset()
    client_tools: tuple[ClientToolDefinition, ...] = Field(default=(), max_length=128)
    # Offers `ask_user_question`; a question makes the run wait for the next message.
    user_questions: bool = False
    async_user_questions: bool = Field(default=False, exclude_if=lambda value: not value)
    # Inline children run inside the parent's run; async children run as child runs of their own.
    subagents: Subagents = Field(default_factory=Subagents)
    reviewer: AgentReviewer | None = None
    media_understanding: MediaUnderstandingSelection = Field(default_factory=MediaUnderstandingSelection)
    file_understanding: FileUnderstandingPolicy | None = Field(default=None, exclude_if=lambda value: value is None)
    plugins: tuple[PluginSelection, ...] = Field(default=(), max_length=128)
    output_spec: OutputSpec | None = None
    retries: RetryConfig | None = None
    # Referenced, not pinned: read when an environment is created from it, never during execution.
    default_environment_template_id: ObjectId | None = None
    default_environment_id: ObjectId | None = None
    private_network_access: PrivateNetworkAccess | None = Field(default=None, exclude_if=lambda value: value is None)
    default_session_configuration: SessionConfiguration | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    # Preserve boolean spellings in stored revisions and Run options.
    lazy_environment: EnvironmentPreparation = True
    # Added to a thread's memory mounts at its first acceptance, for names and memories it does not use yet.
    memory_mounts: MemoryMounts = ()
    # Snapshotted by a new Session at its first business acceptance unless explicitly configured.
    memory: SessionMemorySettings = Field(default_factory=SessionMemorySettings)

    @model_validator(mode="after")
    def unique_selections(self, info: ValidationInfo) -> Self:
        if self.default_environment_id is not None and self.default_environment_template_id is not None:
            raise ValueError("Choose either a default environment or a default environment template")
        if self.skill_policy is not None and self.skill_policy.builtin_overrides.keys() - self.builtin_skills:
            raise ValueError("Skill policy builtin_overrides must name selected builtin_skills")
        for label, values in (
            ("Skills", [item.skill_id for item in self.skills]),
            ("Connections", [item.connection_id for item in self.connection_tools]),
            ("Client tool names", [item.name for item in self.client_tools]),
            ("Plugin instance names", [item.instance_name for item in self.plugins]),
        ):
            if len(values) != len(set(values)):
                raise ValueError(f"{label} must be unique")
        if self.reviewer is not None and not (info.context and info.context.get("preserve_toolsets")):
            prefix = source_tool_prefix(PLATFORM_SOURCE, kind="mcp")
            identities = {source_tool_id(PLATFORM_SOURCE, tool.key, kind="mcp") for tool in PLATFORM_TOOLS}
            connection_prefixes = {
                source_tool_prefix(selection.connection_id, kind="mcp") for selection in self.connection_tools
            }
            for selector in self.reviewer.rules:
                if not selector.startswith(("mcp/", "mcp.")) or selector == "mcp/*":
                    continue
                if selector == prefix + "*" or selector in identities:
                    continue
                if any(selector.startswith(source) and selector != source for source in connection_prefixes):
                    continue
                raise ValueError("Reviewer rule references an unavailable MCP tool identity")
        if isinstance(self.tool_search, ToolSearch):
            connections = {item.connection_id for item in self.connection_tools}
            plugins = {item.instance_name for item in self.plugins}
            for name, group in self.tool_search.groups.items():
                if set(group.connections) - connections:
                    raise ValueError(f"ToolSearch group {name!r} references an unselected connection")
                if set(group.plugins) - plugins:
                    raise ValueError(f"ToolSearch group {name!r} references an unselected plugin instance")
        return self


class AgentConfigurationChanges(_Frozen):
    """Sparse typed configuration edit; supplied collections/sections replace them whole.

    Omission preserves the base revision. Null clears only nullable fields. The
    merged AgentConfig performs cross-field validation before publication.
    """

    execution: ExecutionOverride | MISSING | None = Field(default=MISSING)
    model: Key | MISSING = Field(default=MISSING)
    model_settings: ModelSettings | MISSING = Field(default=MISSING)
    model_characteristics: AgentModelCharacteristics | MISSING = Field(default=MISSING)
    compaction_model: Key | MISSING | None = Field(default=MISSING)
    background_compaction: BackgroundCompactionPolicy | MISSING = Field(default=MISSING)
    summarize: bool | MISSING = Field(default=MISSING)
    reference_duplicate_images: bool | MISSING = Field(default=MISSING)
    instructions: Instructions | MISSING = Field(default=MISSING)
    toolsets: Toolsets | MISSING = Field(default=MISSING)
    skills: tuple[SkillSelection, ...] | MISSING = Field(default=MISSING, max_length=10_000)
    skill_sync: SkillSync | MISSING = Field(default=MISSING)
    skill_policy: SkillPolicy | MISSING | None = Field(default=MISSING)
    connection_tools: tuple[ConnectionSelection, ...] | MISSING = Field(default=MISSING, max_length=128)
    respect_mcp_annotations: bool | MISSING = Field(default=MISSING)
    tool_search: ToolSearch | NativeToolSearch | MISSING | None = Field(default=MISSING)
    builtin_skills: frozenset[BuiltinSkillName] | MISSING = Field(default=MISSING)
    client_tools: tuple[ClientToolDefinition, ...] | MISSING = Field(default=MISSING, max_length=128)
    user_questions: bool | MISSING = Field(default=MISSING)
    async_user_questions: bool | MISSING = Field(default=MISSING)
    subagents: Subagents | MISSING = Field(default=MISSING)
    reviewer: AgentReviewer | MISSING | None = Field(default=MISSING)
    media_understanding: MediaUnderstandingSelection | MISSING = Field(default=MISSING)
    file_understanding: FileUnderstandingPolicy | MISSING | None = Field(default=MISSING)
    plugins: tuple[PluginSelection, ...] | MISSING = Field(default=MISSING, max_length=128)
    output_spec: OutputSpec | MISSING | None = Field(default=MISSING)
    retries: RetryConfig | MISSING | None = Field(default=MISSING)
    default_environment_template_id: ObjectId | MISSING | None = Field(default=MISSING)
    default_environment_id: ObjectId | MISSING | None = Field(default=MISSING)
    private_network_access: PrivateNetworkAccess | MISSING | None = Field(default=MISSING)
    default_session_configuration: SessionConfiguration | MISSING | None = Field(default=MISSING)
    lazy_environment: EnvironmentPreparation | MISSING = Field(default=MISSING)
    memory_mounts: MemoryMounts | MISSING = Field(default=MISSING)
    memory: SessionMemorySettings | MISSING = Field(default=MISSING)


def apply_configuration_changes(config: AgentConfig, changes: AgentConfigurationChanges) -> AgentConfig:
    """Replace explicitly supplied sections atomically; omission preserves exact pins and settings.

    Collections and nested sections are replaced as a whole. Null clears only fields
    whose owning AgentConfig type permits null; it never means 'use a default'.
    """
    return AgentConfig.model_validate(
        {**dict(config), **{name: getattr(changes, name) for name in changes.model_fields_set}}
    )


class RetryOverride(_Frozen):
    tools: int | None = Field(default=None, ge=0, le=100)
    output: int | None = Field(default=None, ge=0, le=100)


class AgentOverride(_Frozen):
    """Configuration overrides for one run. Omitted fields inherit the revision's values.

    An explicit null clears `compaction_model` and preserves the revision's value for other fields.
    `toolsets` replaces whole toolsets; `retries` replaces supplied members.
    Every other field, including `subagents`, replaces the whole value.
    """

    toolsets: ToolsetOverrides | None = None
    reviewer: AgentReviewer | None = None
    media_understanding: MediaUnderstandingSelection | None = None
    model: Key | None = None
    compaction_model: Key | MISSING | None = Field(default=MISSING)
    model_settings: ModelSettings | None = None
    model_characteristics: AgentModelCharacteristics | None = None
    reference_duplicate_images: bool | None = Field(default=None, exclude_if=lambda value: value is None)
    instructions: Instructions | None = None
    lazy_environment: EnvironmentPreparation | None = None
    plugins: tuple[PluginSelection, ...] | None = Field(default=None, max_length=128)
    skills: tuple[SkillSelection, ...] | None = Field(default=None, max_length=10_000)
    skill_sync: SkillSync | None = None
    skill_policy: SkillPolicy | None = Field(default=None, exclude_if=lambda value: value is None)
    connection_tools: tuple[ConnectionSelection, ...] | None = Field(default=None, max_length=128)
    tool_search: ToolSearch | NativeToolSearch | None = None
    builtin_skills: frozenset[BuiltinSkillName] | None = None
    subagents: Subagents | None = None
    client_tools: tuple[ClientToolDefinition, ...] | None = Field(default=None, max_length=128)
    output_spec: OutputSpec | None = None
    retries: RetryOverride | None = None


_REPLACED = (
    "model",
    "model_settings",
    "model_characteristics",
    "reference_duplicate_images",
    "reviewer",
    "media_understanding",
    "instructions",
    "lazy_environment",
    "plugins",
    "skills",
    "skill_sync",
    "skill_policy",
    "connection_tools",
    "tool_search",
    "builtin_skills",
    "client_tools",
    "output_spec",
    "subagents",
)


def apply_override(
    config: AgentConfig, override: AgentOverride, *, validation_context: dict[str, object] | None = None
) -> AgentConfig:
    """The configuration a run executes: its revision's with the override applied, validated as a whole."""
    fields: dict[str, object] = dict(config)
    fields.update((name, value) for name in _REPLACED if (value := getattr(override, name)) is not None)
    if override.compaction_model is not MISSING:
        fields["compaction_model"] = override.compaction_model
    if override.toolsets is not None:
        fields["toolsets"] = {**config.toolsets, **override.toolsets}
    if override.retries is not None:
        fields["retries"] = {**dict(config.retries or RetryConfig()), **_set(override.retries)}
    return AgentConfig.model_validate(fields, context=validation_context)


def freeze_override(override: AgentOverride, validated: AgentConfig) -> AgentOverride:
    """The override as a run freezes it: with the pins and normalized plugin configs of `validated`, the
    configuration it produced once validated."""
    changes: dict[str, object] = {}
    if override.plugins is not None:
        changes["plugins"] = validated.plugins
    if override.connection_tools is not None:
        changes["connection_tools"] = validated.connection_tools
    if override.skills is not None:
        changes["skills"] = validated.skills
    if override.subagents is not None:
        changes["subagents"] = validated.subagents
    return override.model_copy(update=changes)


def _set(value: BaseModel) -> dict[str, object]:
    return {name: item for name, item in value if item is not None}


class AgentCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: AgentName
    description: AgentDescription = ""
    labels: Labels = Field(default_factory=dict)
    config: AgentConfig


class AgentUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: AgentName | MISSING = MISSING
    description: AgentDescription | MISSING | None = MISSING
    labels: Labels | MISSING = MISSING


class AgentDuplicate(BaseModel):
    """A new head whose first revision copies `revision_id`, by default the source's default revision."""

    model_config = ConfigDict(extra="forbid")
    name: AgentName
    description: AgentDescription = ""
    labels: Labels = Field(default_factory=dict)
    revision_id: ObjectId | None = None


class AgentRevisionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    config: AgentConfig
    note: str | None = Field(default=None, max_length=2048)
    make_default: bool = True


class AgentValidate(BaseModel):
    """A configuration to check as creating a revision would, storing nothing.

    `agent_id` names the agent it would become a revision of, whose inline subagents may not lead back to it;
    omit it for a new agent.
    """

    model_config = ConfigDict(extra="forbid")
    config: AgentConfig
    agent_id: ObjectId | None = None


class Agent(BaseModel):
    id: str
    organization_id: str
    workspace_id: str
    name: str
    description: str
    labels: dict[str, str]
    default_revision_id: str | None
    source: AgentSource
    preset_kind: PresetKind | None = None
    image_url: str | None
    archived_at: datetime | None
    version: int
    created_by_id: str
    updated_by_id: str
    created_at: datetime
    updated_at: datetime


class AgentRevision(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    agent_id: str
    number: int
    config: AgentConfig
    builtin_instructions: Instructions | None = Field(
        default=None,
        description="Current deployment guidance for this builtin Agent, not a revision or Run snapshot.",
    )
    digest: str
    note: str | None
    created_by_id: str
    created_at: datetime


class AgentPage(BaseModel):
    items: list[Agent]
    next_cursor: str | None


class AgentRevisionPage(BaseModel):
    unavailable: list[UnavailableConfiguration] = Field(default_factory=list)
    items: list[AgentRevision]
    next_cursor: str | None
