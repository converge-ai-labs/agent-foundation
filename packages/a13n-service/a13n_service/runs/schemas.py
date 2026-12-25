"""What callers submit to threads and read back about sessions, threads, input and runs."""

import hashlib
import json
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Annotated, Literal, Self
from urllib.parse import urlsplit

from a13n_harness.configuration import PrivateNetworkAccess, RunConfiguration, RunConfigurationInput
from a13n_harness.environment.models import EnvironmentPermissionSet
from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    StringConstraints,
    field_validator,
    model_validator,
)
from pydantic.experimental.missing_sentinel import MISSING

from a13n_service.app_provenance import AppIdFilter
from a13n_service.execution_policy import ExecutionOverride
from a13n_service.infra.errors import ServiceError
from a13n_service.infra.http import PageLimit
from a13n_service.infra.ids import ObjectId
from a13n_service.infra.labels import Labels
from a13n_service.infra.reads import ReadView, UnavailableConfiguration, tool_response
from a13n_service.resources.agents.schemas import AgentConfig, AgentOverride, AgentRevision
from a13n_service.resources.connections.headers import normalize_headers
from a13n_service.resources.memories.schemas import MemoryMount, MemoryMounts, SessionMemorySettings
from a13n_service.runs import MAX_READ_WINDOW
from a13n_service.runs.browsers.schemas import BrowserBinding, BrowserBindingInput, BrowserBindingsInput
from a13n_service.runs.display import Item
from a13n_service.runs.environments.schemas import (
    DEFAULT_MOUNT_PERMISSIONS,
    MAX_MOUNTS,
    MountCreate,
    MountView,
    SessionBindingName,
    SessionConfiguration,
    WorkingDirectory,
)
from a13n_service.runs.history import MessageHistory
from a13n_service.runs.memories.schemas import RunMemoryMount
from a13n_service.tenancy.schemas import PrincipalSummary

type RunStatus = Literal["accepted", "running", "waiting", "completed", "failed", "cancelled"]
type Trigger = Literal[
    "realtime",
    "input",
    "queued",
    "resume",
    "child_result",
    "child_message",
    "tool_result",
    "browser_handback",
    "desktop_handback",
    "spawned",
]
type Lineage = Literal["root", "continue", "fork"]
type EntryKind = Literal[
    "message", "child_result", "child_message", "tool_result", "browser_handback", "desktop_handback"
]
type EntryStatus = Literal["pending", "assigned", "consumed", "failed", "withdrawn"]
type Delivery = Literal["steer", "next_run"]
type WaitReason = Literal["approval", "call", "multiple", "desktop_control"]
type Sealed = Literal["waiting", "completed", "failed", "cancelled"]

MAX_FAILURE_MESSAGE_CHARS = 4096
MAX_JSON_DEPTH = 32
MAX_RESUME_BYTES = 262144


def canonical_json(value: object) -> bytes:
    """The one serialization used for sizes and digests of stored payloads and requests."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()


def require_output_size(output: JsonValue, limit: int) -> None:
    if len(canonical_json(output)) > limit:
        raise ServiceError("payload_too_large", "Run output exceeds its byte limit", {"limit": limit})


class _Frozen(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class MessageAuthorQuery(_Frozen):
    entry_id: list[Annotated[str, Field(min_length=1, max_length=72)]] = Field(min_length=1, max_length=100)


class MessageAuthor(_Frozen):
    entry_id: str
    principal_id: str
    submitted_at: datetime
    principal: PrincipalSummary | None


class MessageAuthors(_Frozen):
    items: list[MessageAuthor]


class Failure(_Frozen):
    code: str = Field(min_length=1, max_length=128)
    message: str = Field(max_length=MAX_FAILURE_MESSAGE_CHARS)

    @classmethod
    def of(cls, error: ServiceError) -> "Failure":
        """A refusal as a failure; a conflict's reason names it more precisely than `conflict`."""
        reason = error.details.get("reason") if error.code == "conflict" else None
        return cls(
            code=reason if isinstance(reason, str) else error.code, message=error.message[:MAX_FAILURE_MESSAGE_CHARS]
        )


class TextPart(_Frozen):
    type: Literal["text"]
    text: str = Field(min_length=1, max_length=65536)


class AssetPart(_Frozen):
    type: Literal["asset"]
    asset_id: ObjectId


class UrlPart(_Frozen):
    type: Literal["url"]
    url: str = Field(min_length=8, max_length=2048)

    @field_validator("url")
    @classmethod
    def plain_http(cls, value: str) -> str:
        parsed = urlsplit(value)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError("URL input requires a plain HTTP(S) URL")
        return value


class JsonPart(_Frozen):
    type: Literal["json"]
    value: JsonValue

    @field_validator("value")
    @classmethod
    def bounded(cls, value: JsonValue) -> JsonValue:
        def check(item: JsonValue, depth: int) -> None:
            if depth > MAX_JSON_DEPTH:
                raise ValueError("Structured input nesting exceeds its limit")
            children = item.values() if isinstance(item, dict) else item if isinstance(item, list) else ()
            for child in children:
                check(child, depth + 1)

        check(value, 0)
        return value


type Part = Annotated[TextPart | AssetPart | UrlPart | JsonPart, Field(discriminator="type")]


class MessagePayload(_Frozen):
    content: tuple[Part, ...] = Field(min_length=1, max_length=32)

    def text(self) -> str:
        return "\n".join(part.text for part in self.content if isinstance(part, TextPart))


class UsageLimit(_Frozen):
    requests: int = Field(ge=1, le=10000)


class RequestContext(_Frozen):
    """Explicit business headers, frozen in accepted Run options and kept out of model projections."""

    headers: dict[str, str] = Field(default_factory=dict, repr=False)

    @field_validator("headers")
    @classmethod
    def normalized_headers(cls, value: dict[str, str]) -> dict[str, str]:
        headers = normalize_headers(value)
        if headers.keys() & {"api-key", "x-api-key", "x-goog-api-key", "user-agent"}:
            raise ValueError("Reserved authentication or transport header")
        return headers


class _RunEnvironment(_Frozen):
    session_binding: SessionBindingName = "default"
    session_configuration: SessionConfiguration | None = None
    working_directory: WorkingDirectory | None = None
    permission_ceiling: EnvironmentPermissionSet = DEFAULT_MOUNT_PERMISSIONS


class FreshRunEnvironment(_RunEnvironment):
    """Reserve a primary instance for this accepted Run without changing Thread mounts."""

    mode: Literal["fresh"]
    template_id: ObjectId


class ExistingRunEnvironment(_RunEnvironment):
    """Use this exact primary instance for the Run; absence never triggers allocation."""

    mode: Literal["existing"]
    environment_id: ObjectId


class NoPrimaryEnvironment(_Frozen):
    """Skip the primary mount for this Run. Named mounts remain available."""

    mode: Literal["none"]


type RunEnvironment = Annotated[
    FreshRunEnvironment | ExistingRunEnvironment | NoPrimaryEnvironment, Field(discriminator="mode")
]


class RunOptionsInput(_Frozen):
    """What a message may choose for the run it starts. A steer joins a run with the defaults or equal options."""

    labels: Labels = Field(default_factory=dict)
    context: RequestContext | None = Field(default=None, exclude_if=lambda value: value is None, repr=False)
    configuration: RunConfigurationInput | None = None
    execution: ExecutionOverride | None = Field(default=None, exclude_if=lambda value: value is None)
    max_usage: UsageLimit | None = None
    environment: RunEnvironment | None = Field(default=None, exclude_if=lambda value: value is None)
    # Changes to the revision's configuration for this run only. Submission validates them; acceptance freezes
    # them into the run's options with their pins resolved, validating them again in any later transaction.
    overrides: AgentOverride | None = None

    def digest(self) -> str:
        """Joining choices as submitted; Run configuration is compared separately to its accepted snapshot."""
        return hashlib.sha256(
            canonical_json(self.model_dump(mode="json", exclude={"configuration", "execution", "context"}))
        ).hexdigest()


class RunOptions(RunOptionsInput):
    """Options frozen at acceptance; older Runs may omit the configuration."""

    configuration: RunConfiguration | None = None


def context_response[T: BaseModel](value: T) -> T:
    """Project typed Run options at HTTP response boundaries before fragmenting MCP reads.

    Input and storage serialization stay unchanged. Business JSON keys named context are not touched.
    """
    if not tool_response.get():
        return value
    if isinstance(value, RunOptionsInput):
        return value.model_copy(update={"context": None})
    updates: dict[str, object] = {}
    for name in type(value).model_fields:
        item = getattr(value, name)
        if isinstance(item, BaseModel):
            updates[name] = context_response(item)
        elif isinstance(item, list):
            updates[name] = [context_response(child) if isinstance(child, BaseModel) else child for child in item]
    return value.model_copy(update=updates)


def _normalize_mcp_headers(value: dict[str, dict[str, str]]) -> dict[str, dict[str, str]]:
    normalized = {connection: normalize_headers(headers) for connection, headers in value.items()}
    if sum(len(name) + len(item) for headers in normalized.values() for name, item in headers.items()) > 16384:
        raise ValueError("Caller headers exceed their byte limit")
    return normalized


# A thread's caller headers by connection, normalized and bounded wherever they are accepted.
type McpHeaders = Annotated[
    dict[ObjectId, dict[str, str]], Field(max_length=32), AfterValidator(_normalize_mcp_headers)
]


# A new thread's desired mounts, added with the checks of `POST .../threads/{thread}/environments` before its
# first run is accepted; a `workspace` mount replaces the primary sandbox the agent's template would reserve.
type InitialMounts = Annotated[tuple[MountCreate, ...], Field(max_length=MAX_MOUNTS)]


SessionTitle = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=256)]


class SessionOrigin(_Frozen):
    """Caller-supplied display context, not execution provenance or an authorization boundary."""

    application: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=256)] | None = None
    external_id: str | None = Field(default=None, min_length=1, max_length=512)


class SessionCreate(_Frozen):
    # Keep historical inline Session creation digests when callers use the default.
    auto_recreate_lost_environment: bool = Field(default=True, exclude_if=lambda value: value is True)
    private_network_access: PrivateNetworkAccess | None = Field(default=None, exclude_if=lambda value: value is None)
    title: SessionTitle | None = None
    origin: SessionOrigin | None = None
    labels: Labels = Field(default_factory=dict)
    # Omitted/null inherits the first accepted business Agent revision's defaults.
    memory: SessionMemorySettings | None = None


class Message(_Frozen):
    kind: Literal["message"] = "message"
    delivery: Delivery = "steer"
    input: MessagePayload
    agent_id: ObjectId
    agent_revision_id: ObjectId | None = None
    options: RunOptionsInput = Field(default_factory=RunOptionsInput)


class NewThread(Message):
    message_history: MessageHistory = Field(default_factory=list)
    session_id: ObjectId | None = None
    # Preserve the canonical digest of requests submitted before this optional field existed.
    session: SessionCreate | None = Field(default=None, exclude_if=lambda value: value is None)
    mcp_headers: McpHeaders = Field(default_factory=dict)
    execution: ExecutionOverride | None = Field(default=None, exclude_if=lambda value: value is None)
    environments: InitialMounts = ()
    browser_binding: BrowserBindingInput | None = Field(default=None, exclude_if=lambda value: value is None)
    browser_bindings: BrowserBindingsInput = Field(default_factory=list, exclude_if=lambda value: not value)
    # Mounted with the checks of `POST .../threads/{thread}/memories` before the first run is accepted.
    memories: MemoryMounts = ()

    @model_validator(mode="after")
    def exclusive_browser_bindings(self) -> Self:
        if self.browser_binding is not None and self.browser_bindings:
            raise ValueError("Specify browser_binding or browser_bindings, not both")
        return self

    @model_validator(mode="after")
    def new_or_existing_session(self) -> Self:
        if self.session_id is not None and self.session is not None:
            raise ValueError("Session creation details cannot be combined with session_id")
        return self


class Fork(Message):
    # Leave out the origin thread's desired mounts, which a fork otherwise shares.
    fresh_environments: bool = False
    # Mounted in addition to the shared ones.
    environments: InitialMounts = ()
    # Mounted in addition to the origin thread's memory mounts, which a fork copies.
    memories: MemoryMounts = ()


class ThreadUpdate(_Frozen):
    labels: Labels | MISSING = MISSING
    mcp_headers: McpHeaders | MISSING = MISSING
    execution: ExecutionOverride | MISSING | None = MISSING


class EntryUpdate(_Frozen):
    """Pending entries only; the original request digest never changes."""

    delivery: Delivery | MISSING = MISSING
    input: MessagePayload | MISSING = MISSING
    agent_revision_id: ObjectId | MISSING | None = MISSING
    options: RunOptionsInput | MISSING = MISSING


class InboxOrder(_Frozen):
    entry_ids: tuple[ObjectId, ...] = Field(min_length=1, max_length=512)

    @field_validator("entry_ids")
    @classmethod
    def unique(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if len(set(value)) != len(value):
            raise ValueError("Entry IDs must be unique")
        return value


class Approve(_Frozen):
    action: Literal["approve"]


class Deny(_Frozen):
    action: Literal["deny"]
    reason: str | None = Field(default=None, max_length=4096)


class Returned(_Frozen):
    """A JSON tool result. Built-in question values are validated by the Harness."""

    status: Literal["returned"]
    value: JsonValue


class Failed(_Frozen):
    """An explicit external tool failure, including an intentional unanswered question."""

    status: Literal["failed"]
    message: str = Field(min_length=1, max_length=4096, pattern=r"\S")


type ApprovalDecision = Annotated[Approve | Deny, Field(discriminator="action")]
type CallResult = Annotated[Returned | Failed, Field(discriminator="status")]
type ToolCallId = Annotated[str, Field(min_length=1, max_length=1024, pattern=r"\S")]


class Resume(_Frozen):
    """The complete result batch, submitted and stored on the successor without omission defaults."""

    approvals: dict[ToolCallId, ApprovalDecision]
    calls: dict[ToolCallId, CallResult]
    input: MessagePayload | None = None

    @model_validator(mode="after")
    def bounded(self) -> "Resume":
        if self.approvals.keys() & self.calls.keys():
            raise ValueError("A call ID cannot occur in both result categories")
        if len(self.approvals) + len(self.calls) > 128:
            raise ValueError("Resume supports at most 128 results")
        if len(canonical_json(self.model_dump(mode="json"))) > MAX_RESUME_BYTES:
            raise ValueError("Resume request exceeds its byte limit")
        return self


class PendingCall(_Frozen):
    tool_call_id: ToolCallId
    tool_name: str
    arguments: dict[str, JsonValue]
    presentation: dict[str, JsonValue] | None = None
    terminal: bool = Field(default=False, exclude_if=lambda value: not value)


class Pending(_Frozen):
    """Public projection; complete native requests and private metadata stay in the checkpoint."""

    approvals: tuple[PendingCall, ...]
    calls: tuple[PendingCall, ...]

    @model_validator(mode="before")
    @classmethod
    def historical_null(cls, value: object) -> object:
        # Old native approval/call checkpoints carried an unused null desktop field.
        if isinstance(value, dict) and value.get("desktop_control_id") is None:
            return {key: item for key, item in value.items() if key != "desktop_control_id"}
        return value

    @model_validator(mode="after")
    def bounded(self) -> "Pending":
        items = (*self.approvals, *self.calls)
        if not 1 <= len(items) <= 128:
            raise ValueError("Pending requires one to 128 calls")
        if len({item.tool_call_id for item in items}) != len(items):
            raise ValueError("Pending call IDs must be unique across categories")
        return self

    @property
    def reason(self) -> WaitReason:
        if self.approvals and self.calls:
            return "multiple"
        return "approval" if self.approvals else "call"


class HistoricalDesktopPending(_Frozen):
    """Read-only projection of sealed desktop suspensions predating Computer-scoped control."""

    approvals: tuple[PendingCall, ...]
    calls: tuple[PendingCall, ...]
    desktop_control_id: str


type RealtimeCompletionReason = Literal["duration_limit", "idle_timeout"]


class Outcome(_Frozen):
    """How a run ends. A worker commits a completed or waiting outcome in its final checkpoint before sealing."""

    status: Sealed
    reason: RealtimeCompletionReason | None = None
    output: JsonValue = None
    pending: Pending | None = None
    failure: Failure | None = None

    @model_validator(mode="after")
    def consistent(self) -> "Outcome":
        if (self.status == "waiting") != (self.pending is not None):
            raise ValueError("Only a waiting outcome carries pending requests, and it requires them")
        if (self.status in {"failed", "cancelled"}) != (self.failure is not None):
            raise ValueError("Failed and cancelled outcomes require failure details; other outcomes cannot carry them")
        if self.status != "completed" and (self.output is not None or self.reason is not None):
            raise ValueError("Only a completed outcome carries output or a completion reason")
        return self

    @classmethod
    def failed(cls, code: str, message: str) -> "Outcome":
        return cls(status="failed", failure=Failure(code=code, message=message[:MAX_FAILURE_MESSAGE_CHARS]))

    @classmethod
    def refused(cls, error: ServiceError) -> "Outcome":
        return cls(status="failed", failure=Failure.of(error))

    @classmethod
    def cancelled(cls) -> "Outcome":
        return cls(status="cancelled", failure=Failure(code="cancelled", message="The run was interrupted"))


class EnvironmentMount(_Frozen):
    name: str
    environment_id: str
    session_binding: str = "default"
    session_version: int = 0
    session_configuration: SessionConfiguration = Field(default_factory=SessionConfiguration)
    working_directory: str | None = None
    permission_ceiling: EnvironmentPermissionSet = DEFAULT_MOUNT_PERMISSIONS

    @property
    def directory_override(self) -> str | None:
        return self.working_directory or self.session_configuration.working_directory


class SpaceOrganizationStatus(_Frozen):
    session_id: str | None = None
    history_gap: bool = False
    pending: bool = False
    active_run_id: str | None = None
    last_run_id: str | None = None
    due_at: datetime | None = None
    processed_seq: int = 0
    failure: Failure | None = None


class SessionUpdate(_Frozen):
    auto_recreate_lost_environment: bool | MISSING = MISSING
    private_network_access: PrivateNetworkAccess | MISSING | None = MISSING
    # Omission preserves the value; explicit null clears it.
    title: SessionTitle | MISSING | None = MISSING
    origin: SessionOrigin | MISSING | None = MISSING
    labels: Labels | MISSING = MISSING
    memory: SessionMemorySettings | MISSING = MISSING


class SessionQuery(_Frozen):
    """One page of the session list and its filters. Agent, status and trigger match the session's latest run,
    the one its preview shows."""

    view: ReadView = "detailed"
    title: str | None = Field(default=None, min_length=1, max_length=256, description="Literal title substring")
    event_target: bool = Field(default=False, description="Only Sessions eligible for new-thread connector events")
    text_query: str | None = Field(
        default=None, max_length=1024, description="All search terms must match one run's retained user/assistant text"
    )
    q: str | None = Field(
        default=None,
        max_length=1024,
        description="Session/thread ID, title, origin, label value or retained conversation text",
    )
    application: str | None = Field(default=None, min_length=1, max_length=128)
    app_id: AppIdFilter | None = None
    agent_id: str | None = Field(default=None, max_length=72)
    status: tuple[RunStatus, ...] = Field(default=(), max_length=6)
    trigger: tuple[Trigger, ...] = Field(default=(), max_length=5)
    updated_after: AwareDatetime | None = None
    updated_before: AwareDatetime | None = None
    label: tuple[str, ...] = Field(default=(), max_length=8)
    sort: Literal["updated_at", "runs", "cost"] = "updated_at"
    direction: Literal["asc", "desc"] = "desc"
    limit: PageLimit = 50
    cursor: str | None = None


class SessionPreview(BaseModel):
    """The session's latest run, summarized for a list row."""

    run_id: str
    thread_id: str
    agent_id: str
    agent_name: str
    status: RunStatus
    trigger: Trigger
    input_text: str | None
    output_text: str | None


class SessionView(BaseModel):
    auto_recreate_lost_environment: bool
    private_network_access: PrivateNetworkAccess | None = None
    schedule_id: str | None = None
    model_config = ConfigDict(from_attributes=True)
    app_id: str | None = Field(default=None, json_schema_extra={"readOnly": True})
    id: str
    workspace_id: str
    title: str | None = None
    origin: SessionOrigin | None = None
    labels: dict[str, str]
    created_by_id: str
    last_run_id: str | None
    run_count: int
    cost: Decimal | None
    unpriced_requests: int
    memory: SessionMemorySettings = Field(default_factory=SessionMemorySettings)
    purpose: Literal["conversation", "memory_organization"] = "conversation"
    preview: SessionPreview | None = None
    version: int
    created_at: datetime
    updated_at: datetime


class SessionPage(BaseModel):
    items: list[SessionView]
    next_cursor: str | None


class ThreadView(BaseModel):
    schedule_occurrence_id: str | None = None
    model_config = ConfigDict(from_attributes=True)
    purpose: Literal["conversation", "memory_organization"] = "conversation"
    app_id: str | None = Field(default=None, json_schema_extra={"readOnly": True})
    id: str
    workspace_id: str
    session_id: str
    origin: Literal["new", "fork", "child"]
    origin_thread_id: str | None
    origin_run_id: str | None
    origin_tool_call_id: str | None
    # The subagent edge that spawned a child thread; NULL unless `origin` is `child`.
    subagent: str | None
    current_run_id: str | None
    # The most recently sealed run: the history the thread's next run continues.
    last_run_id: str | None
    mcp_headers: dict[str, dict[str, str]]
    execution: ExecutionOverride | None = None
    labels: dict[str, str]
    archived_at: datetime | None
    version: int
    created_at: datetime
    updated_at: datetime


class ThreadDetail(ThreadView):
    environment_mounts: list[MountView]


class ThreadPage(BaseModel):
    items: list[ThreadView]
    next_cursor: str | None


class ThreadReference(BaseModel):
    id: str
    origin: Literal["new", "fork", "child"]
    subagent: str | None
    origin_number: int
    origin_count: int


class ThreadNavigation(ThreadReference):
    """Bounded navigation metadata; positions count the complete Session before filtering."""

    session_id: str
    origin_thread: ThreadReference | None
    created_at: datetime


class ThreadNavigationPage(BaseModel):
    items: list[ThreadNavigation]
    next_cursor: str | None


class EntryView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    app_id: str | None = Field(default=None, json_schema_extra={"readOnly": True})
    id: str
    thread_id: str
    kind: EntryKind
    delivery: Delivery
    position: int
    status: EntryStatus
    principal_id: str
    input: dict[str, JsonValue]
    agent_id: str | None
    agent_revision_id: str | None
    options: RunOptionsInput
    child_run_id: str | None
    origin_run_id: str | None
    assigned_run_id: str | None
    blocked_by_run_id: str | None = None
    incorporated_checkpoint_seq: int | None
    failure: Failure | None
    created_at: datetime
    finished_at: datetime | None


class EntryPage(BaseModel):
    unavailable: list[UnavailableConfiguration] = Field(default_factory=list)
    items: list[EntryView]
    next_cursor: str | None


class ScheduleOrigin(BaseModel):
    schedule_id: str
    occurrence_id: str


class RunView(BaseModel):
    finding_analysis_id: str | None = None
    schedule_origin: ScheduleOrigin | None = None
    model_config = ConfigDict(from_attributes=True)
    app_id: str | None = Field(default=None, json_schema_extra={"readOnly": True})
    trigger_app_id: str | None = Field(default=None, json_schema_extra={"readOnly": True})
    id: str
    workspace_id: str
    session_id: str
    thread_id: str
    agent_id: str
    agent_revision_id: str | None
    revision_selection: Literal["pinned", "default", "inherited", "snapshot"]
    principal_id: str
    status: RunStatus
    trigger: Trigger
    lineage: Lineage
    parent_run_id: str | None
    source_entry_id: str | None
    # The source entry's input: the request a Console shows for this run. Resumed runs carry `resume` instead.
    input: dict[str, JsonValue] | None = None
    resume: Resume | None
    resumed_by_id: str | None
    wait_reason: WaitReason | None
    pending: Pending | HistoricalDesktopPending | None
    environment_mounts: list[EnvironmentMount]
    browser_binding: BrowserBinding | None = None
    browser_bindings: list[BrowserBinding] = Field(default_factory=list)
    memory_mounts: list[MemoryMount | RunMemoryMount]
    # The options its message chose, frozen at acceptance; a resume or child result inherits its origin's.
    options: RunOptions
    current_attempt_id: str | None
    # Attempts charged to `max_attempts`: the initial one and each recovery. A handoff is not charged, so the
    # attempt list can hold more.
    attempts: int
    max_attempts: int
    output: "JsonValue | None"
    failure: Failure | None
    usage_at_seal: dict[str, JsonValue] | None
    labels: dict[str, str]
    cancel_requested_at: datetime | None
    version: int
    created_at: datetime
    started_at: datetime | None
    sealed_at: datetime | None
    updated_at: datetime

    @field_validator("browser_bindings", mode="before")
    @classmethod
    def historical_browser_bindings(cls, value: object) -> object:
        return [] if value is None else value

    @model_validator(mode="after")
    def project_browser_binding(self) -> Self:
        if not self.browser_bindings and self.browser_binding is not None:
            self.browser_bindings = [self.browser_binding]
        self.browser_binding = self.browser_bindings[0] if self.browser_bindings else None
        return self


class RunQuery(_Frozen):
    """Workspace execution search, newest first by seal time with sealed bounds, otherwise by creation time."""

    text_query: str | None = Field(
        default=None, max_length=1024, description="All search terms must match one run's retained user/assistant text"
    )
    agent_id: ObjectId | None = None
    session_id: ObjectId | None = None
    thread_id: ObjectId | None = None
    principal_id: ObjectId | None = None
    status: Literal["accepted", "running", "waiting", "completed", "failed", "cancelled"] | None = None
    created_after: AwareDatetime | None = None
    created_before: AwareDatetime | None = None
    sealed_after: AwareDatetime | None = Field(default=None, description="Inclusive lower bound on Run seal time.")
    sealed_before: AwareDatetime | None = Field(default=None, description="Exclusive upper bound on Run seal time.")
    agent_revision_id: ObjectId | None = None
    limit: PageLimit = 50
    cursor: str | None = None

    @model_validator(mode="after")
    def ordered_time_range(self) -> Self:
        if (
            self.created_after is not None
            and self.created_before is not None
            and self.created_after >= self.created_before
        ):
            raise ValueError("created_after must precede created_before")
        if self.sealed_after is not None and self.sealed_before is not None and self.sealed_after >= self.sealed_before:
            raise ValueError("sealed_after must precede sealed_before")
        return self


class RunSummaryQuery(_Frozen):
    sealed_after: AwareDatetime = Field(description="Exclusive lower bound on Run seal time.")
    sealed_before: AwareDatetime | None = Field(default=None, description="Inclusive upper bound; defaults to now.")
    agent_id: ObjectId | None = None
    agent_revision_id: ObjectId | None = None
    session_ids: list[ObjectId] = Field(default_factory=list, max_length=20)

    @model_validator(mode="after")
    def ordered_time_range(self) -> Self:
        if (
            self.sealed_before is not None
            and not timedelta(0) < self.sealed_before - self.sealed_after <= MAX_READ_WINDOW
        ):
            raise ValueError("the window must end after it starts and span at most 31 days")
        return self


class RunCounts(BaseModel):
    total: int = 0
    completed: int = 0
    failed: int = 0
    cancelled: int = 0
    retried: int = 0


class RunSample(BaseModel):
    run_id: str
    kind: Literal["failed", "recovered", "completed", "cancelled"]


class RunSummaryGroup(RunCounts):
    agent_id: str
    agent_name: str
    agent_revision_id: str | None
    samples: list[RunSample] = Field(max_length=3)


class RunSummary(RunCounts):
    groups: list[RunSummaryGroup]
    omitted_groups: int


class RunInputPreview(BaseModel):
    text: str = Field(max_length=200, description="At most 200 Unicode code points of input text, in content order.")
    truncated: bool


class RunListItem(BaseModel):
    app_id: str | None = Field(default=None, json_schema_extra={"readOnly": True})
    trigger_app_id: str | None = Field(default=None, json_schema_extra={"readOnly": True})
    """Run discovery metadata. Full input, results and execution settings belong to the Run detail read."""

    model_config = ConfigDict(from_attributes=True)
    id: str
    workspace_id: str
    session_id: str
    thread_id: str
    agent_id: str
    agent_revision_id: str | None
    principal_id: str
    status: RunStatus
    trigger: Trigger
    lineage: Lineage
    parent_run_id: str | None
    source_entry_id: str | None
    current_attempt_id: str | None
    attempts: int
    max_attempts: int
    wait_reason: WaitReason | None
    version: int
    created_at: datetime
    started_at: datetime | None
    sealed_at: datetime | None
    updated_at: datetime
    input_preview: RunInputPreview


class RunPage(BaseModel):
    items: list[RunListItem]
    next_cursor: str | None


class ThreadRunItem(RunListItem):
    """Bounded navigation metadata and recorded model usage within one Thread."""

    number: int
    cost: Decimal | None
    model_calls: int
    unpriced_requests: int


class ThreadRunPage(BaseModel):
    """Chronological history or a metric ranking, retaining each item's chronological number."""

    items: list[ThreadRunItem]
    next_cursor: str | None
    previous_cursor: str | None
    total: int


class RunAgent(BaseModel):
    """The agent a run executes: its frozen revision, and that revision's configuration with the run's override
    applied. Models, connections and templates the configuration names stay live."""

    revision: AgentRevision | None
    definition_id: str
    source: Literal["revision", "thread_snapshot"]
    config: AgentConfig

    @property
    def original_config(self) -> AgentConfig:
        return self.revision.config if self.revision else self.config


class RunLabels(_Frozen):
    labels: Labels


class RunContent(BaseModel):
    """One immutable saved display value, possibly truncated, read under the owning run's authority."""

    id: str
    media_type: Literal["text/plain", "application/json"]
    value: JsonValue
    truncated: bool = False


class RunItems(BaseModel):
    """Items of a run's committed display, in ordinal order, with the run they describe. Ordinals are dense from 1,
    so the first item's ordinal tells whether earlier ones exist."""

    run: RunView
    items: list[Item]
    # Execution sealed: the items are final.
    complete: bool


class Attempts(BaseModel):
    items: list["AttemptView"]


class AttemptView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    run_id: str
    number: int
    status: Literal["leased", "running", "succeeded", "yielded", "failed", "cancelled"]
    start_reason: Literal["initial", "recovery", "handoff"]
    replaces_attempt_id: str | None
    worker_build: str
    harness_run_id: str | None
    yield_reason: str | None
    failure: Failure | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class Submitted(BaseModel):
    """A submission receipt: the entry and, when the thread was idle, the run it started."""

    thread: ThreadView
    entry: EntryView
    run: RunView | None
