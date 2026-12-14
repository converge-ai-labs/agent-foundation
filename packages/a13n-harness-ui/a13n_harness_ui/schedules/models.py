"""Schedule commands, detached projections, and immutable Run provenance."""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints

from a13n_harness_ui.errors import HarnessUiError

from .rules import Rule

ScheduleStatus = Literal["enabled", "paused", "completed"]
EditableStatus = Literal["enabled", "paused"]
Trigger = Literal["timer", "manual"]
Outcome = Literal["suspended", "succeeded", "quiet", "failed", "cancelled", "skipped"]
OccurrenceStatus = Literal["dispatching", "running"] | Outcome
CreatedVia = Literal["webui", "agent"]
ResourceId = Annotated[str, StringConstraints(min_length=1, max_length=128)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=256)]
Prompt = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=65_536)]
MaxRuns = Annotated[int, Field(strict=True, gt=0, le=2**63 - 1)]
Lateness = Annotated[int, Field(strict=True, ge=60, le=86_400)]


class ScheduleError(HarnessUiError):
    """A schedule command failed before completion."""


class ExistingThread(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    mode: Literal["thread"] = "thread"
    thread_id: ResourceId


class NewThread(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    mode: Literal["new_thread"] = "new_thread"
    project_id: ResourceId | None = None
    agent_id: ResourceId | None = None
    model_id: ResourceId | None = None


Target = Annotated[ExistingThread | NewThread, Field(discriminator="mode")]


class ScheduleCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Name
    prompt: Prompt
    target: Target
    rule: Rule
    max_runs: MaxRuns | None = None
    expires_at: AwareDatetime | None = None
    max_lateness_seconds: Lateness = 300
    status: EditableStatus = "enabled"


class ScheduleUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: Annotated[int, Field(gt=0)]
    name: Name | None = None
    prompt: Prompt | None = None
    target: Target | None = None
    rule: Rule | None = None
    max_runs: MaxRuns | None = None
    expires_at: AwareDatetime | None = None
    max_lateness_seconds: Lateness | None = None
    status: EditableStatus | None = None


class ScheduleView(BaseModel):
    model_config = ConfigDict(frozen=True)

    schedule_id: str
    name: str
    prompt: str
    target: Target
    thread_title: str | None = None
    rule: Rule
    interval_anchor_at: datetime | None
    next_at: datetime | None
    last_processed_fire_at: datetime | None
    max_runs: int | None
    expires_at: datetime | None
    max_lateness_seconds: int
    status: ScheduleStatus
    reason: str | None
    run_count: int
    failure_streak: int
    version: int
    created_via: CreatedVia
    created_by_thread_id: str | None
    created_at: datetime
    updated_at: datetime
    delete_requested_at: datetime | None


class ScheduleOrigin(BaseModel):
    model_config = ConfigDict(frozen=True)

    schedule_id: str
    occurrence_id: str
    name_snapshot: str


class OccurrenceView(BaseModel):
    model_config = ConfigDict(frozen=True, from_attributes=True)

    occurrence_id: str
    schedule_id: str
    trigger: Trigger
    due_at: datetime
    covered_from_at: datetime
    status: OccurrenceStatus
    reason: str | None
    thread_id: str | None
    receipt_id: str | None
    run_id: str | None
    continuation_digest: str | None
    name_snapshot: str
    started_at: datetime | None
    finished_at: datetime | None
    revision: int
    read_revision: int
    error_code: str | None
    error_message: str | None

    @property
    def origin(self) -> ScheduleOrigin:
        return ScheduleOrigin(
            schedule_id=self.schedule_id, occurrence_id=self.occurrence_id, name_snapshot=self.name_snapshot
        )


class SchedulePage(BaseModel):
    items: tuple[ScheduleView, ...]
    next_cursor: str | None = None


class OccurrencePage(BaseModel):
    items: tuple[OccurrenceView, ...]
    next_cursor: str | None = None


class PreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rule: Rule


class PreviewView(BaseModel):
    rule: Rule
    timezone: str
    fire_times: tuple[datetime, ...]


class ScheduleRead(BaseModel):
    occurrence_id: ResourceId
    revision: Annotated[int, Field(gt=0, le=2**63 - 1)]


class ScheduleReadBatch(BaseModel):
    occurrences: Annotated[tuple[ScheduleRead, ...], Field(max_length=100)]


class AttachedScheduleSummary(BaseModel):
    active_count: int
    total_count: int
    next_at: datetime | None


class ScheduleSummary(BaseModel):
    attention_count: int
    running_count: int
    unread_count: int
    by_thread_counts: dict[str, AttachedScheduleSummary]
