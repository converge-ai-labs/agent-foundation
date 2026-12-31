"""Run-local Schedule tools shared by Native execution and the ACP host bridge."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Annotated, Literal

from a13n_harness.context import AgentContext
from a13n_harness.toolsets.output import disclose_mapping_field, disclose_sequence_field
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, JsonValue, ValidationError
from pydantic_ai import RunContext
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.toolsets import FunctionToolset

from a13n_harness_ui.errors import HarnessUiError

from .models import (
    EditableStatus,
    ExistingThread,
    Lateness,
    MaxRuns,
    Name,
    NewThread,
    OccurrencePage,
    Prompt,
    ScheduleCreate,
    ScheduleError,
    ScheduleStatus,
    ScheduleUpdate,
)
from .rules import CronRule, IntervalRule, OnceRule, Rule

if TYPE_CHECKING:
    from .controller import ScheduleActor, ScheduleController

SCHEDULE_TOOLSET_ID = "a13n-harness-ui-schedules"
PageLimit = Annotated[int, Field(ge=1, le=100)]


class RelativeOnce(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["once"]
    run_at: AwareDatetime | None = None
    in_minutes: Annotated[int, Field(gt=0, le=10_000_000)] | None = None


def _rule(rule: CronRule | IntervalRule | RelativeOnce) -> Rule:
    if not isinstance(rule, RelativeOnce):
        return rule
    if (rule.run_at is None) == (rule.in_minutes is None):
        raise ScheduleError("Provide one of run_at or in_minutes.", code="schedule_once_time_required")
    when = rule.run_at or datetime.now(UTC) + timedelta(minutes=rule.in_minutes or 0)
    return OnceRule(kind="once", run_at=when)


def _error(exc: HarnessUiError | ValidationError) -> dict[str, JsonValue]:
    return {"error_code": exc.code if isinstance(exc, HarnessUiError) else "schedule_invalid", "message": str(exc)}


class ScheduleCapability(AbstractCapability[AgentContext]):
    id = SCHEDULE_TOOLSET_ID

    def __init__(self, controller: ScheduleController, actor: ScheduleActor) -> None:
        self._controller = controller
        self._actor = actor
        self._toolset: FunctionToolset[AgentContext] = FunctionToolset(
            tools=[getattr(self, name) for name in self.local_tool_names],
            id=SCHEDULE_TOOLSET_ID,
        )

    def get_toolset(self) -> FunctionToolset[AgentContext]:
        return self._toolset

    async def list_schedules(
        self,
        ctx: RunContext[AgentContext],
        status: ScheduleStatus | None = None,
        thread_id: str | None = None,
        project_id: str | None = None,
        cursor: Annotated[str, Field(max_length=180)] | None = None,
        limit: PageLimit = 20,
    ) -> dict[str, JsonValue]:
        """List instance Schedules newest first. Continue with next_cursor and the same filters.

        thread_id matches the attached target chat. project_id follows that chat's current Project
        or the new chat's configured Project. A scheduled Run lists only its originating Schedule;
        omit all filters and cursor in a scheduled Run.
        """
        try:
            page = await self._controller.list_for_agent(
                self._actor, status=status, thread_id=thread_id, project_id=project_id, cursor=cursor, limit=limit
            )
            bounded, _ = await disclose_sequence_field(
                ctx.deps,
                page.model_dump(mode="json"),
                field="items",
                content_complete=page.next_cursor is None,
                noun="Schedule list page",
            )
            return bounded
        except HarnessUiError as exc:
            return _error(exc)

    async def create_schedule(
        self,
        name: Name,
        prompt: Prompt,
        rule: CronRule | IntervalRule | RelativeOnce,
        target: str = "self",
        project_id: str | None = "current",
        agent_id: str | None = None,
        model_id: str | None = None,
        max_runs: MaxRuns | None = None,
        expires_at: AwareDatetime | None = None,
        max_lateness_seconds: Lateness = 300,
    ) -> dict[str, JsonValue]:
        """Schedule a prompt in this chat (self), a new private chat per run (new), or an eligible Thread ID.

        Use an ordinary root, Coordinator, or thread_bot as an explicit Thread ID.

        Use five numeric fields for cron. Intervals require max_runs or expires_at. One-time rules
        take run_at with a timezone offset or in_minutes. New chats can select a Project, Agent,
        and Native Model; project_id='current' uses this chat's Project. Scheduled Runs cannot create Schedules.
        """
        try:
            if self._actor.origin is not None:
                raise ScheduleError(
                    "Scheduled Runs cannot create Schedules.", code="schedule_mutation_disallowed_in_scheduled_run"
                )
            if target != "new" and (project_id != "current" or agent_id is not None or model_id is not None):
                raise ScheduleError("Project, Agent, and Model apply to new chats.", code="schedule_target_ineligible")
            value = await self._controller.create(
                ScheduleCreate(
                    name=name,
                    prompt=prompt,
                    rule=_rule(rule),
                    max_runs=max_runs,
                    expires_at=expires_at,
                    max_lateness_seconds=max_lateness_seconds,
                    target=NewThread(project_id=project_id, agent_id=agent_id, model_id=model_id)
                    if target == "new"
                    else ExistingThread(thread_id=self._actor.thread_id if target == "self" else target),
                ),
                actor=self._actor,
            )
            return value.model_dump(mode="json")
        except (HarnessUiError, ValidationError) as exc:
            return _error(exc)

    async def update_schedule(
        self,
        schedule_id: str,
        expected_version: int,
        state: EditableStatus | None = None,
        name: Name | None = None,
        prompt: Prompt | None = None,
        rule: CronRule | IntervalRule | RelativeOnce | None = None,
        max_runs: MaxRuns | None = None,
        expires_at: AwareDatetime | None = None,
        max_lateness_seconds: Lateness | None = None,
    ) -> dict[str, JsonValue]:
        """Edit, pause, or resume an instance Schedule. List schedules to get its current version.

        An interval needs max_runs or expires_at when edited or resumed. To pause without editing,
        supply only schedule_id, expected_version, and state='paused'.
        A scheduled Run can only set state='paused' on its own Schedule, with no edits.
        """
        try:
            fields: dict[str, object] = {
                key: value
                for key, value in {
                    "status": state,
                    "name": name,
                    "prompt": prompt,
                    "rule": _rule(rule) if rule is not None else None,
                    "max_runs": max_runs,
                    "expires_at": expires_at,
                    "max_lateness_seconds": max_lateness_seconds,
                }.items()
                if value is not None
            }
            if rule is not None and isinstance(fields["rule"], OnceRule):
                if state == "paused" and self._actor.origin is not None:
                    raise ScheduleError(
                        "Pause without changing other fields.", code="schedule_mutation_disallowed_in_scheduled_run"
                    )
                fields.setdefault("max_runs", None)
                fields.setdefault("expires_at", None)
            value = await self._controller.update(
                schedule_id,
                ScheduleUpdate.model_validate(
                    {
                        "expected_version": expected_version,
                        **fields,
                    }
                ),
                actor=self._actor,
            )
            return value.model_dump(mode="json")
        except (HarnessUiError, ValidationError) as exc:
            return _error(exc)

    async def delete_schedule(
        self, schedule_id: str, expected_version: Annotated[int, Field(gt=0)]
    ) -> dict[str, JsonValue]:
        """Delete an idle Schedule. List schedules to get its current version.

        A scheduled Run can request deletion of its own Schedule; cleanup waits for it to settle.
        """
        try:
            await self._controller.delete(schedule_id, expected_version=expected_version, actor=self._actor)
            return {"schedule_id": schedule_id, "deletion_requested": True}
        except HarnessUiError as exc:
            return _error(exc)

    async def inspect_schedule_runs(
        self,
        ctx: RunContext[AgentContext],
        schedule_id: str,
        occurrence_id: str | None = None,
        cursor: str | None = None,
        limit: PageLimit = 20,
    ) -> dict[str, JsonValue]:
        """Inspect a Schedule's Run history from an interactive root.

        Omit occurrence_id to list occurrences newest due time first, using the history page's next_cursor.
        With occurrence_id, use only cursors from that occurrence's transcript page. For a generated chat,
        the transcript includes current saved history, including later human follow-ups. For an attached
        chat, use get_thread(thread_id) to inspect the chat separately from the occurrence.
        """
        try:
            detail = await self._controller.inspect_for_agent(
                self._actor, schedule_id, occurrence_id=occurrence_id, cursor=cursor, limit=limit
            )
            if isinstance(detail, OccurrencePage):
                bounded, _ = await disclose_sequence_field(
                    ctx.deps,
                    detail.model_dump(mode="json"),
                    field="items",
                    content_complete=detail.next_cursor is None,
                    noun="Schedule occurrence page",
                )
                return bounded
            result: dict[str, JsonValue] = {
                "occurrence": detail.occurrence.model_dump(mode="json"),
                "thread_id": detail.thread_id,
                "transcript": None,
                "transcript_unavailable_reason": detail.transcript_unavailable_reason,
            }
            if detail.transcript is None:
                return result
            transcript = detail.transcript.model_dump(mode="json")
            # Keep page identity and navigation ahead of transcript entries in the inline preview.
            result["transcript"] = {
                **{key: value for key, value in transcript.items() if key not in {"entries", "boundary_entries"}},
                **{key: value for key, value in transcript.items() if key in {"entries", "boundary_entries"}},
            }
            bounded, _ = await disclose_mapping_field(
                ctx.deps, result, field="transcript", content_complete=False, noun="Schedule run history page"
            )
            return bounded
        except HarnessUiError as exc:
            return _error(exc)

    local_tool_names = tuple(
        operation.__name__
        for operation in (list_schedules, create_schedule, update_schedule, delete_schedule, inspect_schedule_runs)
    )
