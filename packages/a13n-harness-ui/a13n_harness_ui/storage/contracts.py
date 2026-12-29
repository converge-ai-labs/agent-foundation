"""Typed detached contracts for Harness UI durable heads and immutable payloads."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Annotated, Any, Literal, Self, TypedDict

from a13n_harness import DeferredToolRequests, DeferredToolResume, HarnessState, PrivateNetworkAccess, SafeFailure
from a13n_harness.environment.models import EnvironmentState
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    TypeAdapter,
    field_validator,
    model_serializer,
    model_validator,
)
from pydantic_ai.tools import DeferredToolResults

from a13n_harness_ui.conversation import ConversationExcerpt
from a13n_harness_ui.display_history import DisplayHistory, saved_display_history
from a13n_harness_ui.environment_bindings import (
    DEFAULT_BROWSER_BINDINGS,
    BrowserBindingKeys,
    EnvironmentBindingSelection,
    LocalRoots,
    validate_environment_bindings,
)
from a13n_harness_ui.goal import GoalView
from a13n_harness_ui.model_accounts.models import MainAccountSelection
from a13n_harness_ui.model_controls import ModelControlSelection
from a13n_harness_ui.schedules.models import ScheduleOrigin

from .display import DisplayArchive
from .objects import ObjectKind, ObjectRef

type Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
type ExecutionStatus = Literal["running", "succeeded", "failed", "cancelled", "lost"]

_DEFERRED_REQUESTS_ADAPTER: TypeAdapter[DeferredToolRequests] = TypeAdapter(DeferredToolRequests)


class StoredContract(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)


class Coordinator(StoredContract):
    thread_id: str
    auto_followup: bool


class AgentResourceSource(StoredContract):
    kind: Literal["agent"] = "agent"
    id: str = Field(min_length=1, max_length=128)


class AcpAgentSource(StoredContract):
    kind: Literal["acp_agent"] = "acp_agent"
    id: str = Field(max_length=128, pattern=r"^acp(?:-[a-z0-9]+)+$")


class MarkdownSubagentSource(StoredContract):
    kind: Literal["markdown"] = "markdown"
    id: str = Field(min_length=1, max_length=128)


class DynamicAgentSource(StoredContract):
    """Host-defined child; its complete definition is retained in its Run composition."""

    kind: Literal["dynamic"] = "dynamic"
    id: str = Field(min_length=1, max_length=128)


class MemoryAgentSource(StoredContract):
    """Application-owned organizer; not a selectable Agent resource."""

    kind: Literal["memory"] = "memory"
    id: str = "memory"


class LiveAgentSource(StoredContract):
    """Application-owned voice executor; not a selectable Agent resource."""

    kind: Literal["live"] = "live"
    id: Literal["live"] = "live"


COMPUTER_THREAD_ID = "thread_computer"


class ComputerAgentSource(StoredContract):
    """Application-owned realtime desktop executor."""

    kind: Literal["computer"] = "computer"
    id: Literal["computer"] = "computer"


class BotAgentSource(StoredContract):
    """Application-owned persistent assistant; not a selectable Agent resource."""

    kind: Literal["bot"] = "bot"
    id: Literal["bot"] = "bot"


class AppAgentSource(StoredContract):
    """An App-owned root whose execution profile is resolved at Run admission."""

    kind: Literal["app"] = "app"
    id: str = Field(min_length=1, max_length=64)


type AgentSource = (
    AppAgentSource
    | AgentResourceSource
    | AcpAgentSource
    | MarkdownSubagentSource
    | MemoryAgentSource
    | LiveAgentSource
    | ComputerAgentSource
    | BotAgentSource
    | DynamicAgentSource
)


WorkingDirectoryMode = Literal["custom", "project", "coordinator"]
DIRECTORY_FIELDS = frozenset({"local_roots", "environment_bindings", "default_environment", "browser_bindings"})


class WorkingDirectoryValues(TypedDict):
    local_roots: LocalRoots
    environment_bindings: tuple[EnvironmentBindingSelection, ...]
    default_environment: str | None
    browser_bindings: BrowserBindingKeys


class WorkingDirectories(StoredContract):
    local_roots: LocalRoots = ()
    environment_bindings: tuple[EnvironmentBindingSelection, ...] = Field(default=(), max_length=64)
    default_environment: str | None = Field(default=None, min_length=1, max_length=63)

    browser_bindings: BrowserBindingKeys = DEFAULT_BROWSER_BINDINGS

    def directory_values(self) -> WorkingDirectoryValues:
        return {
            "local_roots": self.local_roots,
            "environment_bindings": self.environment_bindings,
            "default_environment": self.default_environment,
            "browser_bindings": self.browser_bindings,
        }


class ResolvedThreadConfiguration(WorkingDirectories):
    working_directory_mode: WorkingDirectoryMode = "custom"
    version: int = Field(ge=1)
    project_id: str | None = Field(default=None, min_length=1, max_length=128)
    agent_source: AgentSource
    private_network_access: PrivateNetworkAccess | None = None
    default_model_id: str | None = Field(default=None, min_length=1, max_length=128)
    model_controls: ModelControlSelection = Field(default_factory=ModelControlSelection)
    environment_profile_id: str = Field(min_length=1, max_length=128)
    harness_plugin_ids: tuple[str, ...] = ()
    environment_run_extension_ids: tuple[str, ...] = ()
    mcp_server_ids: tuple[str, ...] = ()

    @model_validator(mode="after")
    def _unique_lists(self) -> Self:
        validate_environment_bindings(self.environment_bindings)
        for values in (
            self.harness_plugin_ids,
            self.environment_run_extension_ids,
            self.mcp_server_ids,
        ):
            if len(values) != len(set(values)):
                raise ValueError("Thread configuration lists must be unique and ordered")
        return self


class ThreadConfiguration(ResolvedThreadConfiguration):
    """Persisted configuration head; following modes have no directory payload."""

    @model_validator(mode="before")
    @classmethod
    def _legacy_follower(cls, value: object) -> object:
        if isinstance(value, dict) and value.get("working_directory_mode") in ("project", "coordinator"):
            return {"browser_bindings": (), **value}
        return value

    @model_validator(mode="after")
    def _working_directory_source(self) -> Self:
        if self.working_directory_mode != "custom":
            if self.project_id is None:
                raise ValueError("Following working directories requires a Project")
            if self.directory_values() != WorkingDirectories(browser_bindings=()).directory_values():
                raise ValueError("Following working directories cannot store a custom directory selection")
            if self.agent_source.kind not in {"agent", "acp_agent"}:
                raise ValueError("This Thread's working directories are managed by the Host")
        return self


class ThreadConfigurationPatch(StoredContract):
    """Patch whose ``model_fields_set`` distinguishes omitted axes."""

    project_id: str | None = None
    agent_source: AgentSource | None = None
    private_network_access: PrivateNetworkAccess | None = None
    working_directory_mode: WorkingDirectoryMode | None = None
    default_model_id: str | None = Field(default=None, min_length=1, max_length=128)
    model_controls: ModelControlSelection | None = None
    local_roots: LocalRoots | None = None
    environment_profile_id: str | None = None
    environment_bindings: tuple[EnvironmentBindingSelection, ...] | None = Field(default=None, max_length=64)
    default_environment: str | None = Field(default=None, min_length=1, max_length=63)
    browser_bindings: BrowserBindingKeys | None = None
    harness_plugin_ids: tuple[str, ...] | None = None
    environment_run_extension_ids: tuple[str, ...] | None = None
    mcp_server_ids: tuple[str, ...] | None = None

    @model_validator(mode="after")
    def _set_fields_are_not_null(self) -> Self:
        for name in self.model_fields_set:
            if (
                name not in {"project_id", "default_model_id", "default_environment", "private_network_access"}
                and getattr(self, name) is None
            ):
                raise ValueError(f"{name} cannot be null when supplied")
        if self.working_directory_mode in {"project", "coordinator"} and self.model_fields_set & DIRECTORY_FIELDS:
            raise ValueError("Choose either inherited or custom working directories")
        validate_environment_bindings(self.environment_bindings or ())
        return self

    @property
    def is_empty(self) -> bool:
        return not self.model_fields_set

    def deferred_override_fields(self) -> frozenset[str]:
        """Only an explicit source selection replaces the full captured bundle."""
        supplied = frozenset(self.model_fields_set)
        return supplied | DIRECTORY_FIELDS if "working_directory_mode" in supplied else supplied

    def apply(self, current: ThreadConfiguration) -> ThreadConfiguration:
        updates: dict[str, object] = {}
        for name in self.model_fields_set:
            updates[name] = getattr(self, name)
        if not updates:
            return current
        updates["version"] = current.version + 1
        return current.model_copy(update=updates)


class ThreadConfigurationMutation(StoredContract):
    expected_version: int = Field(ge=1)
    patch: ThreadConfigurationPatch

    @model_validator(mode="after")
    def _non_empty_patch(self) -> Self:
        if self.patch.is_empty:
            raise ValueError("Thread configuration mutation patch must not be empty")
        return self


class ThreadReadReceipt(StoredContract):
    thread_id: str = Field(min_length=1, max_length=80)
    read_state_version: int = Field(ge=0)
    completion_version: int = Field(ge=0)


class ThreadCompletion(StoredContract):
    """Latest successfully selected root result; independent of current operation state."""

    version: int = Field(ge=1)
    run_id: str = Field(min_length=1, max_length=80)
    continuation_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    completed_at: datetime


class ThreadExecution(StoredContract):
    """Latest admitted root attempt, never continuation or live control authority."""

    execution_id: str = Field(min_length=1, max_length=128)
    status: Literal["preparing", "running", "completed", "suspended", "failed", "cancelled", "unknown"]
    submitted_at: datetime
    run_id: str | None = Field(default=None, min_length=1, max_length=80)
    started_at: datetime | None = None
    completed_at: datetime | None = None
    error_code: str | None = Field(default=None, max_length=256)
    error_message: str | None = Field(default=None, max_length=4096)
    main_account: MainAccountSelection | None = None
    schedule_origin: ScheduleOrigin | None = None
    schedule_quiet: bool = False


class ThreadRunOutput(StoredContract):
    output: JsonValue = None
    output_omitted: bool = False


class RetainedActivity(StoredContract):
    kind: Literal["assistant", "reasoning", "tool"]
    text: str = Field(max_length=2048)
    occurred_at: datetime | None = None


class ThreadReadModel(StoredContract):
    """Rebuildable query data, valid only for the exact selected continuation."""

    version: Literal[1] = 1
    deferred_requests: DeferredToolRequests | None = None
    latest_activity: RetainedActivity | None = None
    goal: GoalView | None = None


class GitBranchSnapshot(StoredContract):
    branch: str | None
    # Explicit links are independent of the effective primary local root.
    primary_root: str | None = None


class Thread(StoredContract):
    memory_scope: str | None = None
    app_id: str | None = None
    app_key: str | None = None
    hidden: bool = False
    schedule_id: str | None = None
    schedule_occurrence_id: str | None = None
    thread_id: str = Field(min_length=1, max_length=80)
    parent_thread_id: str | None = Field(default=None, min_length=1, max_length=80)
    created_at: datetime
    updated_at: datetime
    metadata_version: int = Field(ge=1)
    title: str | None = Field(default=None, max_length=512)
    excerpt: ConversationExcerpt = Field(default_factory=ConversationExcerpt)
    activity_at: datetime | None = None
    touched_at: datetime | None = None
    archived: bool = False
    archived_at: datetime | None = None
    starred: bool = False
    pinned_at: datetime | None = None
    unread: bool = False
    read_state_version: int = Field(default=0, ge=0)
    history_revision: int = Field(default=0, ge=0)
    configuration: ThreadConfiguration
    initial_state: ObjectRef
    continuation: ObjectRef | None = None
    completion: ThreadCompletion | None = None
    last_execution: ThreadExecution | None = None
    read_model: ThreadReadModel | None = None
    git_branch_snapshot: GitBranchSnapshot | None = None

    @property
    def pinned(self) -> bool:
        return self.pinned_at is not None

    @field_validator("created_at", "updated_at")
    @classmethod
    def _aware_utc(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Thread timestamps must include a UTC offset")
        return value.astimezone(UTC)


class StoredThreadInitialState(StoredContract):
    schema_version: Literal["1"] = "1"
    harness_state: HarnessState
    created_at: datetime

    @field_validator("created_at")
    @classmethod
    def _aware_utc(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("created_at must include a UTC offset")
        return value.astimezone(UTC)


class StoredDeferredInput(StoredContract):
    """Accepted native input kept with a Host checkpoint until history incorporates it."""

    requests: DeferredToolRequests
    results: DeferredToolResults

    @classmethod
    def capture(cls, accepted: DeferredToolResume | None, state: HarnessState) -> StoredDeferredInput | None:
        remaining = accepted.remaining(state.message_history) if accepted is not None else None
        if remaining is None:
            return None
        # Native tagged ToolReturn values distinguish arbitrary JSON from failures.
        native = remaining.results.to_tool_call_results()
        return cls(
            requests=remaining.requests,
            results=DeferredToolResults(
                calls={
                    call.tool_call_id: native[call.tool_call_id]
                    for call in (entry.target_call for entry in remaining.requests.calls)
                },
                approvals=remaining.results.approvals,
                metadata=remaining.results.metadata,
            ),
        )

    def recover(self) -> DeferredToolResume:
        return DeferredToolResume(self.requests, self.results, recovery=True)


class ContinuationMetadata(StoredContract):
    model_config = ConfigDict(frozen=True, extra="allow", strict=True)

    harness_release: str = Field(min_length=1, max_length=128)
    run_composition: ObjectRef
    excerpt: ConversationExcerpt = Field(default_factory=ConversationExcerpt)
    deferred_requests: DeferredToolRequests | None = None
    accepted_input: StoredDeferredInput | None = None
    interactive_schedules: bool = Field(default=False, exclude_if=lambda value: not value)
    schedule_receipt_id: str | None = Field(default=None, exclude_if=lambda value: value is None)
    memory_cursors: dict[str, str | None] = Field(default_factory=dict, exclude_if=lambda value: not value)
    created_at: datetime

    @field_validator("created_at")
    @classmethod
    def _aware_utc(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("created_at must include a UTC offset")
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def _composition_kind(self) -> Self:
        if self.run_composition.object_kind is not ObjectKind.run_composition:
            raise ValueError("continuation must reference a Run composition")
        return self


class StoredContinuation(ContinuationMetadata):
    """Released inline checkpoint; read compatibility only."""

    schema_version: Literal["1"] = "1"
    harness_state: HarnessState

    @property
    def display_history(self) -> DisplayHistory | None:
        return saved_display_history(self.harness_state)


class ReferencedContinuation(ContinuationMetadata):
    """Root checkpoint manifest; each payload belongs exclusively to this checkpoint."""

    schema_version: Literal["2"] = "2"
    checkpoint_id: str = Field(min_length=1)
    native_state: ObjectRef
    display: ObjectRef | None = None
    conversation_json: str | None = None

    @model_validator(mode="after")
    def _payload_kinds(self) -> Self:
        if self.native_state.object_kind is not ObjectKind.continuation_state:
            raise ValueError("continuation must reference native state")
        if self.display is not None and self.display.object_kind is not ObjectKind.continuation_display:
            raise ValueError("continuation must reference display archive")
        return self


class Continuation(ContinuationMetadata):
    """Resolved root checkpoint, never a persisted wire format."""

    harness_state: HarnessState
    display: DisplayArchive | None = None
    display_loaded: bool = Field(default=True, exclude=True)

    @property
    def display_history(self) -> DisplayHistory | None:
        return self.display.tail if self.display is not None else None


class AppReference(BaseModel):
    """Provenance and an authority-neutral immutable MCP App snapshot reference."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    app_id: str
    thread_id: str
    run_id: str
    tool_call_id: str
    server_id: str
    tool_name: str
    snapshot: ObjectRef | None = None
    unavailable: str | None = None


class CompactChildActivity(StoredContract):
    subagent_run_id: str | None = None
    content_parts: tuple[dict[str, JsonValue], ...] = ()
    kind: Literal["text", "thinking", "tool", "failure", "completion"]
    text: str | None = Field(default=None, max_length=32 * 1024)
    tool_name: str | None = Field(default=None, min_length=1, max_length=128)
    tool_call_id: str | None = Field(default=None, min_length=1, max_length=512, exclude_if=lambda value: value is None)
    arguments: JsonValue | None = None
    result: JsonValue | None = None

    @model_validator(mode="after")
    def _consistent_shape(self) -> Self:
        if self.kind == "tool":
            if self.tool_name is None:
                raise ValueError("tool activities require tool_name")
        elif (
            self.tool_name is not None
            or self.tool_call_id is not None
            or self.arguments is not None
            or self.result is not None
            or self.content_parts
        ):
            raise ValueError("only tool activities may contain tool fields")
        if self.kind in {"text", "thinking", "failure"} and self.text is None:
            raise ValueError(f"{self.kind} activities require text")
        return self


class CompactChildDisplay(StoredContract):
    activities: tuple[CompactChildActivity, ...] = Field(default=(), max_length=512)
    mcp_apps: tuple[AppReference, ...] = Field(default=(), max_length=128)
    # The latest completed answer is retained losslessly; transport reads are paged.
    final_answer: str | None = None


class StoredPrincipal(StoredContract):
    issuer: str
    subject: str
    claims: dict[str, str]


class StoredChildAuthority(StoredContract):
    """Admitted delegation authority retained with the child checkpoint."""

    parent_composition: ObjectRef
    parent_run_id: str
    parent_identity: StoredPrincipal
    identity: StoredPrincipal
    usage_limits: dict[str, int | float | bool | None] | None
    configuration_version: int


class StoredChildCheckpoint(StoredContract):
    schema_version: Literal["1"] = "1"
    harness_release: str = Field(min_length=1, max_length=128)
    execution_id: str = Field(min_length=1, max_length=80)
    child_thread_id: str = Field(min_length=1, max_length=80)
    child_run_id: str = Field(min_length=1, max_length=80)
    segment_index: int = Field(ge=0)
    run_composition: ObjectRef
    authority: StoredChildAuthority | None = None
    harness_state: HarnessState
    deferred_requests: DeferredToolRequests | None = None
    accepted_input: StoredDeferredInput | None = None
    memory_cursors: dict[str, str | None] = Field(default_factory=dict, exclude_if=lambda value: not value)
    display: CompactChildDisplay
    display_ref: ObjectRef | None = None
    display_checkpoint_id: str | None = None
    terminal: bool
    created_at: datetime

    @field_validator("created_at")
    @classmethod
    def _aware_utc(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("created_at must include a UTC offset")
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def _matching_thread(self) -> Self:
        if self.harness_state.thread_id != self.child_thread_id:
            raise ValueError("checkpoint HarnessState must belong to child_thread_id")
        if self.run_composition.object_kind is not ObjectKind.run_composition:
            raise ValueError("checkpoint must reference a Run composition")
        if (self.display_ref is None) != (self.display_checkpoint_id is None) or (
            self.display_ref is not None and self.display_ref.object_kind != ObjectKind.continuation_display
        ):
            raise ValueError("Invalid child checkpoint display reference")
        return self

    @model_serializer(mode="plain", when_used="json")
    def _serialize(self) -> dict[str, Any]:
        state = self.harness_state
        if (
            type(state) is not HarnessState
            or not isinstance(state.message_history_json, bytes)
            or not isinstance(state.environment_states_json, bytes)
        ):
            state_payload = state.model_dump(mode="json")
        else:
            state_payload = state.model_dump(mode="json", exclude={"message_history", "environment_states"})
            state_payload["message_history"] = json.loads(state.message_history_json)
            state_payload["environment_states"] = json.loads(state.environment_states_json)
        payload: dict[str, Any] = {
            **(self.model_extra or {}),
            "schema_version": self.schema_version,
            "harness_release": self.harness_release,
            "execution_id": self.execution_id,
            "child_thread_id": self.child_thread_id,
            "child_run_id": self.child_run_id,
            "segment_index": self.segment_index,
            "run_composition": self.run_composition.model_dump(mode="json"),
            "authority": None if self.authority is None else self.authority.model_dump(mode="json"),
            "harness_state": state_payload,
            "deferred_requests": (
                None
                if self.deferred_requests is None
                else _DEFERRED_REQUESTS_ADAPTER.dump_python(self.deferred_requests, mode="json")
            ),
            "accepted_input": None if self.accepted_input is None else self.accepted_input.model_dump(mode="json"),
            **({"memory_cursors": dict(self.memory_cursors)} if self.memory_cursors else {}),
            "display": self.display.model_dump(mode="json"),
            **(
                {
                    "display_ref": self.display_ref.model_dump(mode="json"),
                    "display_checkpoint_id": self.display_checkpoint_id,
                }
                if self.display_ref is not None
                else {}
            ),
            "terminal": self.terminal,
            "created_at": self.created_at.isoformat().replace("+00:00", "Z")
            if self.created_at.utcoffset() == UTC.utcoffset(None)
            else self.created_at.isoformat(),
        }
        return payload


EXPIRED_CHILD_SOURCE_PREFIX = "expired:"


class ChildOutcome(StoredContract):
    """Inspection receipt paired with the immutable segment identity and terminal status in the head."""

    root_thread_id: str
    checkpoint_digest: Digest  # Retained final-output coordinates, not an object-store edge.
    display: ObjectRef
    mcp_apps: tuple[AppReference, ...] = ()


class ChildExecutionHead(StoredContract):
    execution_id: str
    parent_thread_id: str
    child_thread_id: str
    child_run_id: str
    segment_index: int
    run_composition: ObjectRef
    status: ExecutionStatus
    selected_checkpoint: ObjectRef | None
    outcome: ChildOutcome | None = None
    resumed_from: str | None
    failure: SafeFailure | None
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None

    @field_validator("created_at", "updated_at", "completed_at")
    @classmethod
    def _aware_utc(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("child execution timestamps must include a UTC offset")
        return value.astimezone(UTC)

    @property
    def detail_expired(self) -> bool:
        return self.outcome is not None

    @property
    def display_source_id(self) -> str | None:
        if self.outcome is not None:
            return self.outcome.display.logical_digest
        return self.selected_checkpoint.logical_digest if self.selected_checkpoint is not None else None

    @property
    def resumable(self) -> bool:
        return self.status == "succeeded" and self.selected_checkpoint is not None and not self.detail_expired


class EnvironmentBindingKey(StoredContract):
    thread_id: str = Field(min_length=1, max_length=80)
    environment_profile_id: str = Field(max_length=128)
    profile_digest: Digest
    adapter_key: str = Field(min_length=1, max_length=200)
    normalized_root: str = Field(min_length=1, max_length=4096)
    device_id: str = Field(default="", max_length=128)
    alias: str = Field(default="", max_length=63)


class StoredEnvironmentState(StoredContract):
    schema_version: Literal["1"] = "1"
    binding: EnvironmentBindingKey
    state: EnvironmentState | None = None
    created_at: datetime

    @field_validator("created_at")
    @classmethod
    def _aware_utc(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("created_at must include a UTC offset")
        return value.astimezone(UTC)


class EnvironmentBindingHead(StoredContract):
    key: EnvironmentBindingKey
    state: ObjectRef | None
    updated_at: datetime

    @field_validator("updated_at")
    @classmethod
    def _aware_utc(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Environment binding updated_at must include a UTC offset")
        return value.astimezone(UTC)


class ResourceIndexEntry(StoredContract):
    generation_digest: Digest
    resource_kind: str
    resource_id: str
    name: str
    relative_path: str
    source_digest: Digest
    normalized_digest: Digest


__all__ = [
    "AgentResourceSource",
    "AgentSource",
    "ChildExecutionHead",
    "CompactChildActivity",
    "CompactChildDisplay",
    "DynamicAgentSource",
    "EnvironmentBindingHead",
    "EnvironmentBindingKey",
    "ExecutionStatus",
    "MarkdownSubagentSource",
    "ResourceIndexEntry",
    "SafeFailure",
    "StoredChildCheckpoint",
    "StoredContinuation",
    "StoredEnvironmentState",
    "StoredThreadInitialState",
    "Thread",
    "ThreadConfiguration",
    "ThreadConfigurationMutation",
    "ThreadConfigurationPatch",
]
