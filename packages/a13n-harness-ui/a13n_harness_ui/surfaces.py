"""Detached bounded values exposed by the Harness UI application boundary."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated, Literal, Self

from a13n_harness import ExternalExecutionKind, PrivateNetworkAccess
from a13n_harness.context_breakdown import ContextBreakdown
from a13n_harness.toolsets.file_media import NativeInputMediaKind
from a13n_harness.toolsets.interaction import AskUserQuestionRequest
from a13n_stream_protocol import ContentMetadata
from a13n_stream_protocol.citations import Citation
from pydantic import BaseModel, ConfigDict, Field, JsonValue, field_validator, model_validator

from a13n_harness_ui.app_cards import AppCard
from a13n_harness_ui.configuration.models import DictationConfiguration, ProjectDefaults
from a13n_harness_ui.conversation import ConversationExcerpt
from a13n_harness_ui.environment_bindings import (
    BrowserBindingKeys,
    EnvironmentBindingSelection,
    LocalRoots,
    validate_environment_bindings,
)
from a13n_harness_ui.goal import GoalView
from a13n_harness_ui.live import LiveEvent, RootStreamSummary
from a13n_harness_ui.mcp_apps.models import AppReference
from a13n_harness_ui.mcp_runtime.inputs import McpInputRequestView
from a13n_harness_ui.model_accounts.models import MainAccountSelection
from a13n_harness_ui.model_controls import ModelControlSelection
from a13n_harness_ui.model_fast import FastControl, FastState
from a13n_harness_ui.model_reasoning_mode import ReasoningModeControl
from a13n_harness_ui.model_thinking import ThinkingControl
from a13n_harness_ui.schedules.models import ScheduleOrigin
from a13n_harness_ui.storage import ThreadConfigurationPatch as StoredThreadConfigurationPatch
from a13n_harness_ui.storage.contracts import (
    DIRECTORY_FIELDS,
    AgentSource,
    ResolvedThreadConfiguration,
    ThreadCompletion,
    ThreadExecution,
    ThreadReadReceipt,
    WorkingDirectoryMode,
)
from a13n_harness_ui.thread_files import InputAttachmentReference, ThreadAttachment
from a13n_harness_ui.thread_link_models import UrlLinkView

_MAX_FAILURE_MESSAGE = 32 * 1024
_MAX_DEFERRED_RESPONSE_BYTES = 1024 * 1024


class SurfaceModel(BaseModel):
    """Strict immutable base for values crossing a Harness UI surface boundary."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)


class DisplayQuery(BaseModel):
    """Select a bounded continuous display window."""

    model_config = ConfigDict(extra="forbid")
    continuation_id: str | None = Field(default=None, min_length=1, max_length=80)
    window: Literal["raw", "conversation"] = "raw"
    limit: int | None = Field(default=None, ge=1, le=128)
    cursor: str | None = Field(default=None, min_length=1, max_length=1024)
    turn_id: str | None = Field(default=None, min_length=1, max_length=256)
    item_id: str | None = Field(default=None, min_length=1, max_length=256)
    ordinal: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def validate_target(self) -> Self:
        if (self.item_id is None) != (self.ordinal is None):
            raise ValueError("Display item jumps require both item_id and ordinal.")
        if sum(value is not None for value in (self.cursor, self.turn_id, self.item_id)) > 1:
            raise ValueError("Select only one display cursor or jump target.")
        if self.window == "conversation" and self.limit is not None:
            raise ValueError("The conversation window does not accept a limit.")
        return self


class RunModelOverrides(ModelControlSelection):
    """Per-operation choices; never rewrite resources or sticky Thread heads."""

    model_id: str | None = Field(default=None, min_length=1, max_length=128)
    service_tier: Literal["auto", "default", "flex", "priority"] | None = None

    @model_validator(mode="after")
    def _exclusive_speed_override(self) -> Self:
        if self.fast is not None and self.service_tier is not None:
            raise ValueError("Select either fast or service_tier, not both.")
        return self


class AcpRunModelOverrides(RunModelOverrides):
    """An explicit null selects the configured default; omission inherits the Thread selection."""


class PeerSessionCost(SurfaceModel):
    amount: float = Field(ge=0, allow_inf_nan=False)
    currency: str = Field(min_length=1)


class PeerUsageCoverage(SurfaceModel):
    cost_partial: bool | None = None
    unknown_model_costs: int | None = Field(default=None, ge=0)
    context_breakdown: ContextBreakdown | None = None


class ContextUsageView(SurfaceModel):
    thread_id: str
    record_id: str | None = None
    input_audio_tokens: int | None = None
    context_breakdown: ContextBreakdown | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    latest_request_tokens: int | None = None
    context_window: int | None = None
    model_id: str | None = None
    thinking: str | bool | None = None
    thinking_summary: str | None = None
    peer_reported_session_cost: PeerSessionCost | None = None
    peer_usage_coverage: PeerUsageCoverage | None = None
    peer_tier: str | None = None


class AgentSourceView(SurfaceModel):
    kind: Literal["agent", "acp_agent", "markdown", "memory", "live", "computer", "bot", "dynamic", "app"]
    id: str = Field(min_length=1, max_length=128)

    @classmethod
    def from_stored(cls, source: AgentSource) -> Self:
        return cls(kind=source.kind, id=source.id)


class NewThreadDefaults(SurfaceModel):
    private_network_access: PrivateNetworkAccess | None = Field(default=None, exclude_if=lambda value: value is None)
    project_id: str | None = Field(default=None, min_length=1, max_length=128)
    agent_id: str | None = Field(default=None, min_length=1, max_length=128)
    default_model_id: str | None = Field(default=None, min_length=1, max_length=128)
    model_controls: ModelControlSelection = Field(default_factory=ModelControlSelection)
    local_roots: LocalRoots | None = None
    environment_profile_id: str | None = Field(default=None, min_length=1, max_length=128)
    environment_bindings: tuple[EnvironmentBindingSelection, ...] | None = Field(default=None, max_length=64)
    default_environment: str | None = Field(default=None, min_length=1, max_length=63)
    browser_bindings: BrowserBindingKeys | None = None
    harness_plugin_ids: tuple[str, ...] | None = None
    environment_run_extension_ids: tuple[str, ...] | None = None
    mcp_server_ids: tuple[str, ...] | None = None


class ThreadConfigurationView(SurfaceModel):
    private_network_access: PrivateNetworkAccess | None = None
    version: int = Field(ge=1)
    project_id: str | None = Field(default=None, min_length=1, max_length=128)
    agent_source: AgentSourceView
    default_model_id: str | None = Field(default=None, min_length=1, max_length=128)
    model_controls: ModelControlSelection = Field(default_factory=ModelControlSelection)
    working_directory_mode: WorkingDirectoryMode = "custom"
    working_directories_available: bool = True
    local_roots: LocalRoots = ()
    environment_profile_id: str = Field(min_length=1, max_length=128)
    environment_bindings: tuple[EnvironmentBindingSelection, ...] = ()
    default_environment: str | None = None
    browser_bindings: BrowserBindingKeys = ()
    harness_plugin_ids: tuple[str, ...] = ()
    environment_run_extension_ids: tuple[str, ...] = ()
    mcp_server_ids: tuple[str, ...] = ()


ConfigurationOrigin = Literal["explicit", "project", "coordinator", "agent", "global", "builtin", "thread"]


class ConfigurationProvenance(SurfaceModel):
    project_id: ConfigurationOrigin
    agent_source: ConfigurationOrigin
    default_model_id: ConfigurationOrigin = "agent"
    model_controls: ConfigurationOrigin = "agent"
    local_roots: ConfigurationOrigin = "builtin"
    environment_profile_id: ConfigurationOrigin
    environment_bindings: ConfigurationOrigin = "builtin"
    default_environment: ConfigurationOrigin = "builtin"
    browser_bindings: ConfigurationOrigin = "builtin"
    harness_plugin_ids: ConfigurationOrigin
    environment_run_extension_ids: ConfigurationOrigin
    mcp_server_ids: ConfigurationOrigin


class ThreadConfigurationResolution(SurfaceModel):
    configuration: ResolvedThreadConfiguration
    provenance: ConfigurationProvenance


class HostActivitySnapshot(SurfaceModel):
    state: Literal["idle", "busy", "waiting"]
    running_count: int = Field(ge=0)
    waiting_count: int = Field(ge=0)
    running_threads: tuple[str, ...]
    waiting_threads: tuple[str, ...]


class RootActivityState(StrEnum):
    inactive = "inactive"
    preparing = "preparing"
    running = "running"


class RootActivityView(SurfaceModel):
    state: RootActivityState
    receipt_id: str | None = Field(default=None, min_length=1, max_length=128)
    run_id: str | None = Field(default=None, min_length=1, max_length=80)
    available_actions: tuple[Literal["wait", "steer", "cancel"], ...] = ()

    @model_validator(mode="after")
    def _consistent_state(self) -> Self:
        if self.state is RootActivityState.inactive:
            if self.receipt_id is not None or self.run_id is not None or self.available_actions:
                raise ValueError("inactive root activity cannot expose operation authority")
        elif self.receipt_id is None:
            raise ValueError("active root activity requires a receipt")
        if self.state is RootActivityState.preparing and self.run_id is not None:
            raise ValueError("preparing root activity cannot have a Run ID")
        return self


ThreadRole = Literal["ordinary", "coordinator", "worker"]


class ThreadSummary(SurfaceModel):
    memory_scope: str | None = None
    app_id: str | None = None
    app_key: str | None = None
    hidden: bool = False
    schedule_id: str | None = None
    schedule_occurrence_id: str | None = None
    role: ThreadRole = "ordinary"
    auto_followup: bool | None = None
    unarchived_worker_count: int | None = Field(default=None, ge=0)
    thread_id: str = Field(min_length=1, max_length=80)
    coordinator_thread_id: str | None = Field(default=None, min_length=1, max_length=80)
    parent_thread_id: str | None = Field(default=None, min_length=1, max_length=80)
    created_at: datetime
    updated_at: datetime
    metadata_version: int = Field(ge=1)
    title: str | None = Field(default=None, max_length=512)
    excerpt: ConversationExcerpt = Field(default_factory=ConversationExcerpt)
    activity_at: datetime | None = None
    touched_at: datetime | None = None
    archived: bool
    archived_at: datetime | None = None
    auto_delete_at: datetime | None = None
    starred: bool = False
    pinned: bool = False
    pinned_at: datetime | None = None
    unread: bool = False
    read_state_version: int = Field(default=0, ge=0)
    configuration: ThreadConfigurationView
    continuation_state: Literal["initial", "selected"]
    root_activity: RootActivityView
    completion: ThreadCompletion | None = None
    last_execution: ThreadExecution | None = None
    goal: GoalView | None = None

    @field_validator("created_at", "updated_at")
    @classmethod
    def _aware_utc(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Thread timestamps must include a UTC offset")
        return value.astimezone(UTC)


class MemoryFileEntry(SurfaceModel):
    path: str
    version: str
    size: int
    description: str | None = None


class MemoryFileText(SurfaceModel):
    path: str
    version: str
    text: str


class ThreadLookup(SurfaceModel):
    memory: bool = False
    thread_ids: tuple[Annotated[str, Field(min_length=1, max_length=80)], ...] = Field(min_length=1, max_length=100)


class ThreadPage(SurfaceModel):
    threads: tuple[ThreadSummary, ...]
    total: int = Field(ge=0)
    next_cursor: str | None = Field(default=None, min_length=1, max_length=4096)


class ThreadReadAcknowledgement(SurfaceModel):
    threads: tuple[ThreadReadReceipt, ...] = Field(min_length=1, max_length=100)


class ThreadMetadataPatch(SurfaceModel):
    """Patch whose fields-set distinguishes an omitted title from a cleared title."""

    title: str | None = Field(default=None, max_length=512)
    archived: bool | None = None
    starred: bool | None = None
    pinned: bool | None = None
    hidden: bool | None = None

    @model_validator(mode="after")
    def _valid_patch(self) -> Self:
        if not self.model_fields_set:
            raise ValueError("Thread metadata patch must not be empty")
        if "archived" in self.model_fields_set and self.archived is None:
            raise ValueError("archived cannot be null when supplied")
        if "starred" in self.model_fields_set and self.starred is None:
            raise ValueError("starred cannot be null when supplied")
        if "pinned" in self.model_fields_set and self.pinned is None:
            raise ValueError("pinned cannot be null when supplied")
        if "hidden" in self.model_fields_set and self.hidden is None:
            raise ValueError("hidden cannot be null when supplied")
        return self


class ThreadMetadataMutation(SurfaceModel):
    expected_version: int = Field(ge=1)
    patch: ThreadMetadataPatch


class DeferredRequestView(SurfaceModel):
    request_id: str = Field(min_length=1, max_length=256)
    kind: Literal["approval", "external"]
    tool_name: str = Field(min_length=1)
    arguments: JsonValue | None = None
    arguments_omitted: bool = False
    metadata: dict[str, JsonValue] | None = None
    metadata_omitted: bool = False


class ThreadModelDisplay(SurfaceModel):
    """Read-only display summary of a Thread's effective Agent and Model."""

    agent_name: str | None = None
    model_name: str | None = None
    model_id: str | None = Field(default=None, exclude_if=lambda value: value is None)
    model_identity: str | None = None
    thinking_summary: str | None = None
    fast: FastState = "default"
    external: bool = False


class PendingPromptView(SurfaceModel):
    """Browser display and recovery for an admitted prompt outside saved history."""

    execution_id: str
    source_id: str
    parts: tuple[str | InputAttachmentReference, ...]
    can_retry: bool


class ThreadDetail(SurfaceModel):
    thread: ThreadSummary
    continuation_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    pending_prompt: PendingPromptView | None = Field(default=None, exclude_if=lambda value: value is None)
    history_revision: int = Field(default=0, ge=0)
    detail_expired: bool = False
    deferred_requests: tuple[DeferredRequestView, ...] = ()
    available_actions: tuple[Literal["run", "respond", "wait", "steer", "cancel", "archive", "clear_context"], ...] = ()
    model_display: ThreadModelDisplay | None = None
    peer_reported_session_cost: PeerSessionCost | None = None
    peer_tier: str | None = None


class HostLocation(SurfaceModel):
    alias: str
    path: str
    line: int | None = None


class AppliedEditView(SurfaceModel):
    """Observed edit content; nullable fields retain compatibility with older omitted previews."""

    alias: str | None = None
    file_path: str
    before: str | None = None
    after: str | None = None
    omitted: bool = False


class ToolImageView(SurfaceModel):
    """Host-retained tool image, served through authenticated Thread attachment access."""

    thread_id: str
    attachment: ThreadAttachment


class TranscriptPart(SurfaceModel):
    display_id: str | None = Field(default=None, description="Native display item identity, when available.")
    duration_ms: int | None = Field(default=None, ge=0, description="Recorded elapsed time for this display item.")
    text_truncated: bool = False
    citations: tuple[Citation, ...] = ()
    metadata: ContentMetadata = Field(default_factory=ContentMetadata)

    kind: Literal[
        "system",
        "user",
        "assistant",
        "thinking",
        "tool_call",
        "tool_result",
        "retry",
        "media",
        "other",
        "app_card",
    ]
    app_card: AppCard | None = None
    text: str | None = None
    tool_name: str | None = None
    tool_call_id: str | None = Field(default=None, max_length=256)
    outcome: Literal["success", "failed", "denied", "interrupted", "retried", "skipped"] | None = None
    provider: str | None = None
    applied_edit: AppliedEditView | None = None
    host_locations: tuple[HostLocation, ...] = ()
    tool_images: tuple[ToolImageView, ...] = ()
    mcp_apps: tuple[AppReference, ...] = ()
    tool_image_unavailable: bool = False
    content_parts: tuple[dict[str, JsonValue], ...] = ()
    value: JsonValue | None = None
    value_omitted: bool = False

    @model_validator(mode="after")
    def _bounded_ordinary_text(self) -> Self:
        context = (self.metadata.model_extra or {}).get("a13n.context")
        if self.text is not None and len(self.text) > 64 * 1024 and context not in ("handoff", "compaction"):
            raise ValueError("Ordinary transcript text must not exceed 65536 characters")
        return self


class TranscriptFailure(SurfaceModel):
    """A retained Run error, not a model message."""

    id: str
    run_id: str | None = None
    message: str = Field(max_length=4096)
    code: str | None = Field(default=None, max_length=256)


class TranscriptEntry(SurfaceModel):
    preview: bool = Field(default=False, exclude_if=lambda value: not value)
    position: int = Field(ge=0)
    message_kind: Literal["request", "response"]
    timestamp: datetime | None = None
    parts: tuple[TranscriptPart, ...]
    failures: tuple[TranscriptFailure, ...] = ()

    @field_validator("timestamp")
    @classmethod
    def _optional_aware_utc(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Transcript timestamps must include a UTC offset")
        return value.astimezone(UTC)


class BranchPoint(SurfaceModel):
    edit: bool
    branch: bool


class BranchPoints(SurfaceModel):
    source: str
    edit_source: str
    points: dict[str, BranchPoint]


class BranchRequest(SurfaceModel):
    expected_continuation_id: str = Field(pattern=r"^(?:initial:)?[0-9a-f]{64}$")
    turn_key: str = Field(min_length=1, max_length=512)
    side: Literal["after"]


class MessageEditSelection(SurfaceModel):
    expected_source: str = Field(pattern=r"^(?:(?:initial:)?[0-9a-f]{64}|receipt-[0-9a-f]{32})$")
    turn_key: str = Field(min_length=1, max_length=512)


class TranscriptTurn(SurfaceModel):
    """One ordinary input and its execution, including steering and resumes."""

    turn_id: str
    thread_message: bool = False
    schedule_origin: ScheduleOrigin | None = None
    schedule_quiet: bool = False
    content_revision: str | None = None
    input_position: int = Field(ge=0)
    end_position: int = Field(ge=0)
    final_position: int | None = Field(default=None, ge=0)
    output_position: int | None = Field(default=None, ge=0)
    output_preview: str | None = Field(default=None, max_length=512)
    app_positions: tuple[int, ...] = ()
    preview: str = Field(max_length=512)
    timestamp: datetime | None = None
    duration_ms: int | None = Field(
        default=None, ge=0, description="Recorded root Run time, excluding pauses between Runs."
    )
    tool_count: int = Field(default=0, ge=0)
    steering_count: int = Field(default=0, ge=0)


class InputPreview(SurfaceModel):
    turn_id: str
    preview: str = Field(max_length=512)
    output_preview: str | None = Field(default=None, max_length=512)


class InputPreviewPage(SurfaceModel):
    continuation_id: str
    turns: tuple[InputPreview, ...]
    next_cursor: str | None = None


class InputHistoryEntry(InputPreview):
    composer_source_id: str | None = Field(default=None, exclude_if=lambda value: value is None)


class InputHistoryPage(SurfaceModel):
    continuation_id: str
    history_revision: int = Field(ge=0)
    turns: tuple[InputHistoryEntry, ...]
    next_cursor: str | None = None


class TranscriptInputPage(SurfaceModel):
    continuation_id: str
    turns: tuple[TranscriptTurn, ...]
    next_cursor: str | None = None


class TranscriptPage(SurfaceModel):
    completion_version: int = Field(default=0, ge=0)
    continuation_id: str | None = Field(default=None, pattern=r"^(?:initial:)?[0-9a-f]{64}$")
    entries: tuple[TranscriptEntry, ...]
    total: int = Field(ge=0)
    next_cursor: str | None = Field(default=None, min_length=1, max_length=4096)
    newer_cursor: str | None = Field(default=None, min_length=1, max_length=4096)
    earlier_turns_cursor: str | None = Field(default=None, min_length=1, max_length=4096)
    later_turns_cursor: str | None = Field(default=None, min_length=1, max_length=4096)
    turns: tuple[TranscriptTurn, ...] = ()
    boundary_entries: tuple[TranscriptEntry, ...] = ()
    sealed_prefixes: dict[str, int] = Field(default_factory=dict)


class EnvironmentProfileSummary(SurfaceModel):
    profile_id: str = Field(min_length=1, max_length=128)
    name: str = Field(min_length=1, max_length=256)
    mode: Literal["full-control", "sandbox", "custom"]
    description: str = Field(min_length=1, max_length=1024)
    provider_key: str = Field(min_length=1, max_length=200)
    release_owned: bool
    canonical_host_paths: bool


class ProjectSummary(SurfaceModel):
    project_id: str = Field(min_length=1, max_length=128)
    name: str = Field(min_length=1, max_length=256)
    position: int
    roots: tuple[str, ...] = Field(max_length=64)
    last_active_at: datetime | None = None
    defaults: ProjectDefaults = Field(default_factory=ProjectDefaults)

    @field_validator("last_active_at")
    @classmethod
    def _optional_project_utc(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Project recency must include a UTC offset")
        return value.astimezone(UTC)


class FailureView(SurfaceModel):
    code: str = Field(min_length=1, max_length=256)
    message: str = Field(min_length=1, max_length=_MAX_FAILURE_MESSAGE)
    details: dict[str, JsonValue] | None = None
    retry_hint: str | None = Field(default=None, max_length=128)


class ContinuationSelectionView(SurfaceModel):
    status: Literal["selected", "not_available", "failed"]
    continuation_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    failure: FailureView | None = None


class EnvironmentOutcomeView(SurfaceModel):
    unchanged: int = Field(ge=0)
    published: int = Field(ge=0)
    failed: int = Field(ge=0)
    cleanup_failures: tuple[FailureView, ...] = ()


class RootExecutionView(SurfaceModel):
    status: Literal["completed", "failed", "cancelled", "suspended"]
    output: JsonValue | None = None
    output_omitted: bool = False
    failure: FailureView | None = None
    usage: dict[str, JsonValue] | None = None


class RootRunOutcomeView(SurfaceModel):
    execution: RootExecutionView
    continuation: ContinuationSelectionView
    environment: EnvironmentOutcomeView
    composition_id: str = Field(pattern=r"^[0-9a-f]{64}$")


class RootOperationStatus(StrEnum):
    preparing = "preparing"
    running = "running"
    completed = "completed"
    suspended = "suspended"
    failed = "failed"
    cancelled = "cancelled"


class RootRunReceipt(SurfaceModel):
    receipt_id: str = Field(min_length=1, max_length=128)
    thread_id: str = Field(min_length=1, max_length=80)
    submitted_at: datetime

    @field_validator("submitted_at")
    @classmethod
    def _receipt_utc(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Receipt timestamp must include a UTC offset")
        return value.astimezone(UTC)


class MessageEditReceipt(SurfaceModel):
    receipt: RootRunReceipt
    continuation_id: str
    history_revision: int = Field(default=0, ge=0)


class RootOperationFailureSummary(SurfaceModel):
    code: str = Field(min_length=1, max_length=256)
    message: str = Field(min_length=1, max_length=_MAX_FAILURE_MESSAGE)


class RootOperationSummary(SurfaceModel):
    receipt: RootRunReceipt
    status: RootOperationStatus
    started_at: datetime | None = None
    completed_at: datetime | None = None
    failure: RootOperationFailureSummary | None = None
    main_account: MainAccountSelection | None = None


class RootOperationView(SurfaceModel):
    schedule_origin: ScheduleOrigin | None = None
    receipt: RootRunReceipt
    status: RootOperationStatus
    run_id: str | None = Field(default=None, min_length=1, max_length=80)
    started_at: datetime | None = None
    completed_at: datetime | None = None
    outcome: RootRunOutcomeView | None = None
    failure: FailureView | None = None
    goal: GoalView | None = None
    main_account: MainAccountSelection | None = None
    available_actions: tuple[Literal["wait", "steer", "cancel"], ...] = ()

    @field_validator("started_at", "completed_at")
    @classmethod
    def _operation_utc(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Operation timestamps must include a UTC offset")
        return value.astimezone(UTC)


class RootControlResult(SurfaceModel):
    receipt_id: str = Field(min_length=1, max_length=128)
    accepted: bool
    enqueue_id: str | None = Field(default=None, min_length=1, max_length=256)
    delivery: Literal["unknown"] | None = Field(default=None, exclude_if=lambda value: value is None)


class ApprovalDecision(SurfaceModel):
    kind: Literal["approval"] = "approval"
    request_id: str = Field(min_length=1, max_length=256)
    approved: bool
    override_arguments: dict[str, JsonValue] | None = None
    denial_message: str | None = Field(default=None, max_length=32 * 1024)

    @model_validator(mode="after")
    def _consistent_decision(self) -> Self:
        if self.approved and self.denial_message is not None:
            raise ValueError("approved decisions cannot include a denial message")
        if not self.approved and self.override_arguments is not None:
            raise ValueError("denied decisions cannot override arguments")
        return self


class ExternalToolResult(SurfaceModel):
    kind: Literal["external"] = "external"
    request_id: str = Field(min_length=1, max_length=256)
    result: JsonValue | None = None
    denied: bool = False
    denial_message: str | None = Field(default=None, max_length=32 * 1024)

    @model_validator(mode="after")
    def _consistent_result(self) -> Self:
        if self.denied and self.denial_message is None:
            raise ValueError("denied external results require a message")
        if self.denied and self.result is not None:
            raise ValueError("denied external results cannot include a result")
        if not self.denied and self.denial_message is not None:
            raise ValueError("successful external results cannot include a denial message")
        return self


type DeferredResponseItem = Annotated[ApprovalDecision | ExternalToolResult, Field(discriminator="kind")]


class ThreadContextClear(SurfaceModel):
    expected_continuation_id: str = Field(pattern=r"^[0-9a-f]{64}$")


class ThreadGoalEdit(SurfaceModel):
    objective: str = Field(min_length=1)
    expected_revision: int = Field(ge=1)
    expected_goal_id: str | None = None
    expected_continuation_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    notify: bool = False


class ThreadGoalCancel(SurfaceModel):
    expected_continuation_id: str = Field(pattern=r"^[0-9a-f]{64}$")


class ThreadDeferredResponse(SurfaceModel):
    expected_continuation_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    responses: tuple[DeferredResponseItem, ...] = Field(max_length=256)

    @model_validator(mode="after")
    def _unique_requests(self) -> Self:
        request_ids = tuple(item.request_id for item in self.responses)
        if len(request_ids) != len(set(request_ids)):
            raise ValueError("Deferred response request IDs must be unique")
        if len(self.model_dump_json().encode("utf-8")) > _MAX_DEFERRED_RESPONSE_BYTES:
            raise ValueError("Deferred response exceeds the surface payload limit")
        return self


class ChildToolCallView(SurfaceModel):
    subagent_run_id: str | None = None
    content_parts: tuple[dict[str, JsonValue], ...] = ()
    tool_call_id: str = Field(min_length=1, max_length=256)
    tool_name: str = Field(min_length=1, max_length=256)
    status: Literal["running", "success", "failed", "denied", "interrupted"]
    arguments: JsonValue | None = None
    result: JsonValue | None = None


class ChildActivityView(SurfaceModel):
    sequence: int = Field(ge=0)
    output_preview: str = Field(default="", max_length=32 * 1024)
    output_truncated: bool = False
    active_tool_calls: tuple[ChildToolCallView, ...] = Field(default=(), max_length=20)
    recent_tool_calls: tuple[ChildToolCallView, ...] = Field(default=(), max_length=20)
    dropped_tool_calls: int = Field(default=0, ge=0)


class ChildExecutionModel(SurfaceModel):
    name: str
    identity: str
    thinking: str


class ChildExecutionView(SurfaceModel):
    model: ChildExecutionModel | None = None
    execution_id: str = Field(min_length=1, max_length=80)
    root_thread_id: str = Field(min_length=1, max_length=80)
    parent_thread_id: str = Field(min_length=1, max_length=80)
    child_thread_id: str = Field(min_length=1, max_length=80)
    child_run_id: str = Field(min_length=1, max_length=80)
    segment_index: int = Field(ge=0)
    composition_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    subagent_name: str = Field(min_length=1, max_length=128)
    child_definition_id: str = Field(min_length=1, max_length=256)
    persisted_status: Literal["running", "succeeded", "failed", "cancelled", "lost"]
    local_status: Literal["active", "unavailable"]
    resumed_from: str | None = Field(default=None, min_length=1, max_length=80)
    failure: FailureView | None = None
    resumable: bool
    detail_expired: bool = False
    # List summaries omit activity; inspect one execution to load its payloads.
    activity: ChildActivityView | None = None
    mcp_apps: tuple[AppReference, ...] = ()
    available_actions: tuple[Literal["wait", "steer", "cancel"], ...] = ()
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None = None

    @field_validator("created_at", "updated_at", "completed_at")
    @classmethod
    def _child_utc(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Child execution timestamps must include a UTC offset")
        return value.astimezone(UTC)


class ChildExecutionPage(SurfaceModel):
    executions: tuple[ChildExecutionView, ...]
    total: int = Field(ge=0)
    next_cursor: str | None = Field(default=None, min_length=1, max_length=4096)


class ChildControlResult(SurfaceModel):
    execution_id: str = Field(min_length=1, max_length=80)
    accepted: bool
    enqueue_id: str | None = Field(default=None, min_length=1, max_length=256)
    persisted_status: Literal["running", "succeeded", "failed", "cancelled", "lost"] | None = None


class TaskView(SurfaceModel):
    task_id: str = Field(min_length=1, max_length=64)
    version: int = Field(ge=1)
    subject: str = Field(min_length=1, max_length=512)
    active_form: str | None = Field(default=None, max_length=512)
    status: Literal["pending", "in_progress", "completed"]
    owner: str | None = Field(default=None, max_length=256)
    blocks: tuple[str, ...] = Field(default=(), max_length=256)
    blocked_by: tuple[str, ...] = Field(default=(), max_length=256)


class NoteView(SurfaceModel):
    key: str = Field(min_length=1, max_length=512)
    value: str = Field(max_length=64 * 1024)


class NotePage(SurfaceModel):
    continuation_id: str | None = Field(default=None, pattern=r"^(?:initial:)?[0-9a-f]{64}$")
    notes: tuple[NoteView, ...] = Field(default=(), max_length=256)
    total: int = Field(default=0, ge=0)
    omitted: int = Field(default=0, ge=0)


class TaskPage(SurfaceModel):
    continuation_id: str | None = Field(default=None, pattern=r"^(?:initial:)?[0-9a-f]{64}$")
    version: int | None = Field(default=None, ge=1)
    tasks: tuple[TaskView, ...] = Field(default=(), max_length=256)
    total: int = Field(default=0, ge=0)
    omitted: int = Field(default=0, ge=0)
    available: bool = True


class TaskWorkSummary(SurfaceModel):
    available: bool = True
    source: Literal["embedded", "provider_observed", "unavailable"] = "embedded"
    version: int | None = None
    total: int = Field(default=0, ge=0)
    pending: int = Field(default=0, ge=0)
    in_progress: int = Field(default=0, ge=0)
    completed: int = Field(default=0, ge=0)
    active: TaskView | None = None
    page: TaskPage | None = None


class NoteWorkSummary(SurfaceModel):
    available: bool = True
    version: int | None = None
    total: int = Field(default=0, ge=0)
    page: NotePage | None = None


class ThreadWork(SurfaceModel):
    """Current work observations; sections are independently owned, not atomic."""

    thread_id: str
    epoch: str
    sequence: int = Field(ge=0)
    source: Literal["live", "saved", "unavailable"]
    run_id: str | None = None
    revision: int | None = None
    continuation_id: str | None = None
    base_continuation_id: str | None = None
    tasks: TaskWorkSummary
    notes: NoteWorkSummary
    children: ChildStatusCounts


class ExternalQuestionView(SurfaceModel):
    kind: Literal["ask_user_question"]
    awaiting_response: bool
    arguments: AskUserQuestionRequest


class ExternalClientToolView(SurfaceModel):
    kind: Literal["client_tool"]
    awaiting_response: bool
    arguments: dict[str, JsonValue]


type ExternalToolExecutionView = Annotated[ExternalQuestionView | ExternalClientToolView, Field(discriminator="kind")]


class ToolExecutionResponse(SurfaceModel):
    status: Literal["succeeded", "failed"]
    value: JsonValue = None
    error: str | None = Field(default=None, min_length=1, max_length=4096)

    @model_validator(mode="after")
    def matching_outcome(self) -> Self:
        fields = self.model_fields_set
        if self.status == "succeeded" and "value" in fields and "error" not in fields:
            return self
        if self.status == "failed" and self.error and self.error.strip() and "value" not in fields:
            return self
        raise ValueError("Supply value on success or a nonempty error on failure.")


class ToolExecutionView(SurfaceModel):
    """Detached execution status; output is read separately without acknowledgement."""

    execution_id: str
    thread_id: str
    run_id: str
    tool_call_id: str
    tool_name: str
    status: Literal["queued", "running", "succeeded", "failed", "cancelled", "lost"]
    created_at: datetime
    completed_at: datetime | None = None
    result_available: bool = False
    foreground_released: bool = False
    delivery_acknowledged: bool = False
    cancel_requested: bool = False
    available_actions: tuple[Literal["cancel"], ...] = ()
    external_kind: ExternalExecutionKind | None = None
    external: ExternalToolExecutionView | None = None


class ToolExecutionOutputView(SurfaceModel):
    execution: ToolExecutionView
    input: str | None = None
    input_truncated: bool = False
    text: str | None = None
    state: Literal["available", "pending", "expired", "unavailable"]
    truncated: bool = False
    live: bool = False


class ThreadFocusSnapshot(SurfaceModel):
    epoch: str = Field(min_length=1, max_length=80)
    cutover_sequence: int = Field(ge=0)
    thread: ThreadDetail
    root_operation: RootOperationView | None = None
    mcp_inputs: tuple[McpInputRequestView, ...] = ()
    tool_executions: tuple[ToolExecutionView, ...] = ()
    recent_events: tuple[LiveEvent, ...] = ()
    root_stream: RootStreamSummary | None = None


class LaunchProjectSelected(SurfaceModel):
    kind: Literal["selected"] = "selected"
    directory: str = Field(min_length=1, max_length=4096)
    project: ProjectSummary
    configuration_path: str | None = Field(default=None, max_length=4096)


class LaunchProjectUnmatched(SurfaceModel):
    kind: Literal["unmatched"] = "unmatched"
    directory: str = Field(min_length=1, max_length=4096)
    configuration_path: str | None = Field(default=None, max_length=4096)


class LaunchProjectAmbiguous(SurfaceModel):
    kind: Literal["ambiguous"] = "ambiguous"
    directory: str = Field(min_length=1, max_length=4096)
    projects: tuple[ProjectSummary, ...] = Field(min_length=2, max_length=64)
    configuration_path: str | None = Field(default=None, max_length=4096)


type LaunchProjectResolution = Annotated[
    LaunchProjectSelected | LaunchProjectUnmatched | LaunchProjectAmbiguous,
    Field(discriminator="kind"),
]


class PendingDecisionSummary(SurfaceModel):
    kind: Literal["question", "approval", "external", "mixed"]
    count: int = Field(ge=1, le=256)


class ActiveWorkSummary(SurfaceModel):
    root_operations: int = Field(default=0, ge=0)
    child_executions: int = Field(default=0, ge=0)


class ChildStatusCounts(SurfaceModel):
    running: int = Field(default=0, ge=0)
    succeeded: int = Field(default=0, ge=0)
    failed: int = Field(default=0, ge=0)
    cancelled: int = Field(default=0, ge=0)
    lost: int = Field(default=0, ge=0)
    active: int = Field(default=0, ge=0)
    unavailable: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def _running_partition(self) -> Self:
        if self.active + self.unavailable != self.running:
            raise ValueError("active and unavailable children must partition running children")
        return self


class ActivitySummary(SurfaceModel):
    kind: Literal["assistant", "reasoning", "tool", "child", "decision", "failure", "notice"]
    text: str = Field(min_length=1, max_length=2048)
    occurred_at: datetime | None = None

    @field_validator("occurred_at")
    @classmethod
    def _optional_activity_utc(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Activity timestamp must include a UTC offset")
        return value.astimezone(UTC)


class ThreadActivityView(SurfaceModel):
    thread: ThreadSummary
    project_name: str = Field(min_length=1, max_length=256)
    agent_name: str = Field(min_length=1, max_length=256)
    environment_name: str = Field(min_length=1, max_length=256)
    git_branch: str | None = None
    git_detached: bool = False
    url_links: tuple[UrlLinkView, ...] = ()
    default_device_name: str | None = None
    default_device_remote: bool = False
    additional_device_count: int = Field(default=0, ge=0)
    active_worker_count: int = Field(default=0, ge=0)
    waiting_worker: bool = False
    pending_decision: PendingDecisionSummary | None = None
    latest_operation: RootOperationSummary | None = None
    children: ChildStatusCounts = Field(default_factory=ChildStatusCounts)
    latest_activity: ActivitySummary | None = None
    available_actions: tuple[Literal["open", "archive", "respond", "wait", "steer", "cancel"], ...] = ("open",)


class ThreadActivityPage(SurfaceModel):
    project_id: str | None = Field(default=None, min_length=1, max_length=128)
    rows: tuple[ThreadActivityView, ...]
    active_rows: tuple[ThreadActivityView, ...] = ()
    starred_rows: tuple[ThreadActivityView, ...] = ()
    pending_rows: tuple[ThreadActivityView, ...] = ()
    total: int = Field(ge=0)
    next_cursor: str | None = Field(default=None, min_length=1, max_length=4096)


class AgentSummary(SurfaceModel):
    kind: Literal["agent", "acp_agent"] = "agent"
    agent_id: str = Field(min_length=1, max_length=128)
    name: str = Field(min_length=1, max_length=256)
    description: str = ""
    model_id: str | None = Field(default=None, min_length=1, max_length=128)
    preset: str | None = Field(default=None, min_length=1, max_length=64, exclude_if=lambda value: value is None)
    default_options: dict[str, str | bool] = Field(default_factory=dict, exclude_if=lambda value: not value)
    source_path: str = Field(min_length=1, max_length=4096)
    tool_search_mcp_servers: tuple[str, ...] = Field(default=(), exclude_if=lambda value: not value)


class SelectableResourceSummary(SurfaceModel):
    resource_id: str = Field(min_length=1, max_length=128)
    name: str = Field(min_length=1, max_length=256)
    kind: Literal["harness_plugin", "environment_run_extension", "mcp_server"]
    implementation_key: str | None = Field(default=None, min_length=1, max_length=200)
    source_path: str = Field(min_length=1, max_length=4096)
    selected_tool_count: int | None = Field(default=None, ge=0, exclude_if=lambda value: value is None)


class ModelSubscriptionSummary(SurfaceModel):
    provider: Literal["codex"]
    group_id: str = Field(min_length=1, max_length=128)


class ModelSummary(SurfaceModel):
    model_id: str = Field(min_length=1, max_length=128)
    name: str = Field(min_length=1, max_length=256)
    description: str = ""
    route: str = Field(min_length=1)
    thinking: ThinkingControl | None = None
    fast: FastControl | None = None
    reasoning_mode: ReasoningModeControl | None = None
    media_capabilities: tuple[NativeInputMediaKind, ...] = ()
    subscription: ModelSubscriptionSummary | None = Field(default=None, exclude_if=lambda value: value is None)


class ThreadSelectorCatalog(SurfaceModel):
    dictation: DictationConfiguration | None = None
    media_understanding: dict[NativeInputMediaKind, str] = Field(default_factory=dict)
    media_understanding_environment: tuple[NativeInputMediaKind, ...] = ()
    agents: tuple[AgentSummary, ...]
    models: tuple[ModelSummary, ...] = ()
    environments: tuple[EnvironmentProfileSummary, ...]
    harness_plugins: tuple[SelectableResourceSummary, ...]
    environment_run_extensions: tuple[SelectableResourceSummary, ...]
    mcp_servers: tuple[SelectableResourceSummary, ...]


class ThreadConfigurationPatch(SurfaceModel):
    private_network_access: PrivateNetworkAccess | None = None
    project_id: str | None = Field(default=None, min_length=1, max_length=128)
    agent_id: str | None = Field(default=None, min_length=1, max_length=128)
    default_model_id: str | None = Field(default=None, min_length=1, max_length=128)
    model_controls: ModelControlSelection | None = None
    working_directory_mode: WorkingDirectoryMode | None = None
    local_roots: LocalRoots | None = None
    environment_profile_id: str | None = Field(default=None, min_length=1, max_length=128)
    environment_bindings: tuple[EnvironmentBindingSelection, ...] | None = Field(default=None, max_length=64)
    default_environment: str | None = Field(default=None, min_length=1, max_length=63)
    browser_bindings: BrowserBindingKeys | None = None
    harness_plugin_ids: tuple[str, ...] | None = None
    environment_run_extension_ids: tuple[str, ...] | None = None
    mcp_server_ids: tuple[str, ...] | None = None

    @model_validator(mode="after")
    def _non_empty_and_non_null(self) -> Self:
        if not self.model_fields_set:
            raise ValueError("Thread configuration patch must not be empty")
        if self.working_directory_mode in {"project", "coordinator"} and self.model_fields_set & DIRECTORY_FIELDS:
            raise ValueError("Choose either inherited or custom working directories")
        values = self.model_dump(exclude_unset=True)
        for name, value in values.items():
            if (
                name not in {"project_id", "default_model_id", "default_environment", "private_network_access"}
                and value is None
            ):
                raise ValueError(f"{name} cannot be null when supplied")
            if name != "environment_bindings" and isinstance(value, tuple) and len(value) != len(set(value)):
                raise ValueError(f"{name} must be unique and ordered")
        validate_environment_bindings(self.environment_bindings or ())
        return self


class ThreadConfigurationMutationInput(SurfaceModel):
    expected_version: int = Field(ge=1)
    patch: ThreadConfigurationPatch


class ProjectDefaultsPatch(StoredThreadConfigurationPatch):
    """Stored-axis preview patch, distinct from the root selection command schema."""


class ProjectDefaultsPreview(SurfaceModel):
    thread_id: str
    project_id: str
    defaults_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    expected_version: int = Field(ge=1)
    patch: ProjectDefaultsPatch
    current: ResolvedThreadConfiguration
    replacement: ResolvedThreadConfiguration


class ProjectDefaultsApply(SurfaceModel):
    expected_version: int = Field(ge=1)
    defaults_digest: str = Field(pattern=r"^[0-9a-f]{64}$")


class ThreadDeletionActiveItem(SurfaceModel):
    thread_id: str = Field(min_length=1, max_length=128)
    title: str | None = None
    role: ThreadRole
    archived: bool
    active_root: bool
    active_subagents: int = Field(ge=0)
    active_tools: int = Field(ge=0)


class ThreadDeletionPreview(SurfaceModel):
    schedule_count: int = 0
    thread_id: str = Field(min_length=1, max_length=128)
    expected_version: int = Field(ge=1)
    role: ThreadRole
    worker_count: int = Field(ge=0)
    archived_worker_count: int = Field(ge=0)
    active_count: int = Field(ge=0)
    active_worker_count: int = Field(ge=0)
    active_items: tuple[ThreadDeletionActiveItem, ...]
    workers_digest: str = Field(pattern=r"^[0-9a-f]{64}$")


class ProjectPathCompletion(SurfaceModel):
    project_id: str = Field(min_length=1, max_length=128)
    mount: str = Field(min_length=1, max_length=128)
    relative_path: str = Field(min_length=1, max_length=4096)
    kind: Literal["file", "directory"]
    display: str = Field(min_length=1, max_length=8192)


class ProjectPathCompletionPage(SurfaceModel):
    project_id: str = Field(min_length=1, max_length=128)
    query: str = Field(default="", max_length=512)
    items: tuple[ProjectPathCompletion, ...] = Field(max_length=100)
    truncated: bool = False


class SkillCatalogItemView(SurfaceModel):
    item_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    name: str = Field(min_length=1, max_length=256)
    description: str = Field(min_length=1, max_length=16 * 1024)
    source_id: str = Field(min_length=1, max_length=256)
    alias: str = Field(min_length=1)
    logical_path: str = Field(min_length=1, max_length=4096)


class SkillCatalogView(SurfaceModel):
    catalog_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    context_kind: Literal["draft", "idle", "active"]
    thread_id: str | None = Field(default=None, min_length=1, max_length=80)
    receipt_id: str | None = Field(default=None, min_length=1, max_length=128)
    items: tuple[SkillCatalogItemView, ...] = Field(max_length=512)


class SkillReference(SurfaceModel):
    catalog_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    item_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    name: str = Field(min_length=1, max_length=256)


class QuestionOptionView(SurfaceModel):
    label: str = Field(min_length=1, max_length=256)
    description: str = Field(min_length=1, max_length=4096)


class QuestionView(SurfaceModel):
    question: str = Field(min_length=1, max_length=8192)
    header: str = Field(min_length=1, max_length=12)
    options: tuple[QuestionOptionView, ...] = Field(min_length=2, max_length=4)
    multi_select: bool = False


class StructuredQuestionRequestView(SurfaceModel):
    request_id: str = Field(min_length=1, max_length=256)
    kind: Literal["question"] = "question"
    tool_name: str = Field(min_length=1)
    questions: tuple[QuestionView, ...] = Field(min_length=1, max_length=4)
    metadata: dict[str, JsonValue] | None = None
    metadata_omitted: bool = False


class ApprovalRequestView(SurfaceModel):
    request_id: str = Field(min_length=1, max_length=256)
    kind: Literal["approval"] = "approval"
    tool_name: str = Field(min_length=1)
    arguments: JsonValue | None = None
    arguments_omitted: bool = False
    metadata: dict[str, JsonValue] | None = None
    metadata_omitted: bool = False
    override_allowed: bool = True


class ExternalRequestView(SurfaceModel):
    request_id: str = Field(min_length=1, max_length=256)
    kind: Literal["external"] = "external"
    tool_name: str = Field(min_length=1)
    arguments: JsonValue | None = None
    arguments_omitted: bool = False
    metadata: dict[str, JsonValue] | None = None
    metadata_omitted: bool = False


type DecisionRequestView = Annotated[
    StructuredQuestionRequestView | ApprovalRequestView | ExternalRequestView,
    Field(discriminator="kind"),
]


class DecisionExtension(SurfaceModel):
    continuation_id: str = Field(pattern=r"^[0-9a-f]{64}$")


class DecisionDeadlineView(DecisionExtension):
    expires_at: datetime
    server_time: datetime
    can_extend: bool


class McpInputDeadlineView(SurfaceModel):
    request_id: str
    expires_at: datetime
    server_time: datetime
    can_extend: bool


class DecisionBatchView(SurfaceModel):
    continuation_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    requests: tuple[DecisionRequestView, ...] = Field(min_length=1, max_length=256)
    expires_at: datetime | None = None
    server_time: datetime | None = None
    can_extend: bool = False


class QuestionResponse(SurfaceModel):
    kind: Literal["question"] = "question"
    request_id: str = Field(min_length=1, max_length=256)
    answers: dict[str, str | tuple[str, ...]] = Field(default_factory=dict)
    response: str | None = Field(default=None, min_length=1, max_length=64 * 1024)


class DecisionResponseBatch(SurfaceModel):
    expected_continuation_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    responses: tuple[ApprovalDecision | ExternalToolResult | QuestionResponse, ...] = Field(max_length=256)

    @model_validator(mode="after")
    def _unique_requests(self) -> Self:
        request_ids = tuple(item.request_id for item in self.responses)
        if len(request_ids) != len(set(request_ids)):
            raise ValueError("Decision response request IDs must be unique")
        if len(self.model_dump_json().encode("utf-8")) > _MAX_DEFERRED_RESPONSE_BYTES:
            raise ValueError("Decision response exceeds the surface payload limit")
        return self


class ReviewView(SurfaceModel):
    lifecycle: Literal["pending", "running", "closed", "unavailable"]
    kind: Literal["json", "shell", "task", "child", "diff", "generic"]
    title: str = Field(min_length=1, max_length=512)
    # Review text reuses already selected source content; presentation length
    # belongs to the reader, not a second validation cap on successful output.
    summary: str | None = None
    content: str | None = None
    value: JsonValue | None = None
    truncated: bool = False
    omitted: bool = False
    unavailable_reason: str | None = Field(default=None, max_length=2048)


__all__ = [
    "ActiveWorkSummary",
    "ActivitySummary",
    "AgentSourceView",
    "AgentSummary",
    "ApprovalDecision",
    "ApprovalRequestView",
    "ChildActivityView",
    "ChildControlResult",
    "ChildExecutionPage",
    "ChildExecutionView",
    "ChildStatusCounts",
    "ChildToolCallView",
    "ContinuationSelectionView",
    "DecisionBatchView",
    "DecisionRequestView",
    "DecisionResponseBatch",
    "DeferredRequestView",
    "DeferredResponseItem",
    "EnvironmentOutcomeView",
    "EnvironmentProfileSummary",
    "ExternalRequestView",
    "ExternalToolResult",
    "FailureView",
    "LaunchProjectAmbiguous",
    "LaunchProjectResolution",
    "LaunchProjectSelected",
    "LaunchProjectUnmatched",
    "NewThreadDefaults",
    "NotePage",
    "NoteView",
    "PendingDecisionSummary",
    "ProjectPathCompletion",
    "ProjectPathCompletionPage",
    "ProjectSummary",
    "QuestionOptionView",
    "QuestionResponse",
    "QuestionView",
    "ReviewView",
    "RootActivityState",
    "RootActivityView",
    "RootControlResult",
    "RootExecutionView",
    "RootOperationStatus",
    "RootOperationView",
    "RootRunOutcomeView",
    "RootRunReceipt",
    "SelectableResourceSummary",
    "SkillCatalogItemView",
    "SkillCatalogView",
    "SkillReference",
    "StructuredQuestionRequestView",
    "SurfaceModel",
    "TaskPage",
    "TaskView",
    "ThreadActivityPage",
    "ThreadActivityView",
    "ThreadConfigurationMutationInput",
    "ThreadConfigurationPatch",
    "ThreadConfigurationView",
    "ThreadDeferredResponse",
    "ThreadDetail",
    "ThreadFocusSnapshot",
    "ThreadMetadataMutation",
    "ThreadMetadataPatch",
    "ThreadPage",
    "ThreadSelectorCatalog",
    "ThreadSummary",
    "TranscriptEntry",
    "TranscriptPage",
    "TranscriptPart",
]
