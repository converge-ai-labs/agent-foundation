"""Finding evidence, analysis scope, and the recurring investigation policy."""

from datetime import datetime
from typing import Annotated, Literal, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, model_validator
from pydantic.experimental.missing_sentinel import MISSING

from a13n_service.infra.ids import ObjectId

type Category = Literal[
    "unclear_request",
    "instruction_issue",
    "tool_design",
    "tool_usage",
    "tool_execution",
    "answer_quality",
    "context_gap",
    "workflow_issue",
    "boundary_violation",
]
type Severity = Literal["critical", "warning", "suggestion"]
type Assessment = Literal["unreviewed", "confirmed", "expected", "insufficient", "false_positive"]
type Preset = Literal["execution", "recovery", "answer"]
type AnalysisTrigger = Literal["manual", "scheduled", "run_now"]
type Cadence = Literal[3600, 21600, 86400, 604800]
type DispatchOutcome = Literal["admitted", "no_new_runs", "trace_unavailable", "authority_invalid", "admission_failed"]
type ReopenSkippedReason = Literal[
    "already_recorded",
    "automatic_reopen_disabled",
    "not_closed",
    "not_confirmed",
    "unknown_close_time",
    "evidence_predates_close",
]
DEFAULT_PRESETS: tuple[Preset, ...] = ("execution", "recovery", "answer")
TraceId = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{32}$")]
SpanId = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{16}$")]


class _Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Evidence(_Input):
    run_id: ObjectId
    trace_id: TraceId
    span_ids: list[SpanId] = Field(default_factory=list, max_length=20)


class FindingCreate(_Input):
    agent_id: ObjectId
    agent_revision_id: ObjectId | None
    title: str = Field(min_length=1, max_length=256)
    category: Category = Field(
        description="One primary issue type for the central evidenced claim, separate from analysis presets, impact and review. Put uncertainty in explanation/limitations; do not invent categories."
    )
    severity: Severity = "warning"
    explanation: str = Field(min_length=1, max_length=8192)
    suggestion: str = Field(min_length=1, max_length=8192)
    evidence: list[Evidence] = Field(
        min_length=1,
        max_length=20,
        description="Pair each trace with its owning Run. In an analysis, first read every cited trace with "
        "get_trace, get_trace_span or a list_trace_spans call that returns spans.",
    )
    limitations: str = Field(default="", max_length=4096)
    # Stable caller-supplied identity for retry-safe submission; it never changes a reviewed finding.
    source_key: str = Field(min_length=1, max_length=128)


class FindingUpdate(_Input):
    assessment: Assessment | MISSING = MISSING
    closed: bool | MISSING = MISSING
    assessment_note: str | MISSING | None = Field(default=MISSING, max_length=2048)


class Finding(FindingCreate):
    model_config = ConfigDict(from_attributes=True)
    id: str
    workspace_id: str
    analysis_id: str | None
    source_run_id: str | None
    created_by_id: str
    assessment: Assessment
    assessment_note: str
    closed: bool
    closed_at: datetime | None = None
    version: int
    created_at: datetime
    updated_at: datetime


class FindingPage(BaseModel):
    items: list[Finding]
    next_cursor: str | None


class AnalysisScope(_Input):
    agent_id: ObjectId | None = None
    session_ids: list[ObjectId] = Field(default_factory=list, max_length=20, exclude_if=lambda value: not value)
    attribute: list[str] = Field(
        default_factory=list,
        max_length=8,
        exclude_if=lambda value: not value,
        description="Exact key:value selectors on trace roots, combined with AND.",
    )
    skill_available: str | None = Field(
        default=None,
        min_length=1,
        max_length=256,
        exclude_if=lambda value: value is None,
        description="Exact recorded available Skill name for trace discovery, combined with other root selectors using AND.",
    )
    skill_accessed: str | None = Field(
        default=None,
        min_length=1,
        max_length=256,
        exclude_if=lambda value: value is None,
        description="Exact recorded accessed Skill name for trace discovery; an observed read, not proof of execution.",
    )
    trace_id: TraceId | None = None
    started_after: AwareDatetime | None = None
    started_before: AwareDatetime | None = None

    @model_validator(mode="after")
    def validate_scope(self) -> Self:
        if self.trace_id is not None and (self.started_after is not None or self.started_before is not None):
            raise ValueError("Choose one trace or a time range")
        if self.trace_id is not None and self.attribute:
            raise ValueError("Choose one trace or attribute filters")
        if self.trace_id is not None and (self.skill_available is not None or self.skill_accessed is not None):
            raise ValueError("Choose one trace or Skill filters")
        if self.session_ids:
            if self.trace_id or self.agent_id:
                raise ValueError("Choose sessions, one Agent or one trace")
            if len(set(self.session_ids)) != len(self.session_ids):
                raise ValueError("Sessions must be unique")
        return self


class InvestigationOptions(_Input):
    presets: list[Preset] = Field(default_factory=lambda: list(DEFAULT_PRESETS), min_length=1, max_length=3)
    instructions: str = Field(default="", max_length=8192, exclude_if=lambda value: not value)

    @model_validator(mode="after")
    def unique_presets(self) -> Self:
        if len(self.presets) != len(set(self.presets)):
            raise ValueError("Presets must be unique")
        return self


class AnalysisCreate(AnalysisScope, InvestigationOptions):
    pass


class Analysis(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    agent_id: str | None
    session_id: str
    thread_id: str
    run_id: str
    run_status: str
    scope: AnalysisScope
    presets: list[Preset]
    instructions: str
    trigger: AnalysisTrigger
    focus_after: datetime | None
    focus_before: datetime | None
    previous_analysis_id: str | None
    auto_reopen: bool
    read_trace_ids: list[str]
    finding_count: int
    recurrence_count: int
    cited_trace_count: int
    created_at: datetime


class AnalysisPage(BaseModel):
    items: list[Analysis]
    next_cursor: str | None


class FindingRecurrence(BaseModel):
    id: str
    finding_id: str
    source_analysis_id: str
    evidence: Evidence
    note: str
    reopened: bool
    created_at: datetime


class RecurrenceResult(BaseModel):
    recurrence: FindingRecurrence
    created: bool
    reopened: bool
    reopen_skipped_reason: ReopenSkippedReason | None = None


class RecurrencePage(BaseModel):
    items: list[FindingRecurrence]
    next_cursor: str | None


class AutomationPolicy(InvestigationOptions):
    enabled: bool = False
    cadence_seconds: Cadence = 86400
    auto_reopen: bool = True
    agent_id: ObjectId | None = None


class AutomationConfig(AutomationPolicy):
    id: str
    version: int


class AutomationStatus(BaseModel):
    next_due_at: datetime | None
    watermark: datetime | None
    last_analysis: Analysis | None
    last_successful_analysis_id: str | None
    last_dispatch_outcome: DispatchOutcome | None


class AutomationDispatch(BaseModel):
    outcome: DispatchOutcome
    analysis: Analysis | None
