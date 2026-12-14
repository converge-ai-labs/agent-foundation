"""Run-local Schedule tools shared by Native execution and the ACP host bridge."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Annotated, Literal

from a13n_harness.context import AgentContext
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError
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
    Prompt,
    ScheduleCreate,
    ScheduleError,
    ScheduleUpdate,
)
from .rules import CronRule, IntervalRule, OnceRule, Rule

if TYPE_CHECKING:
    from .controller import ScheduleActor, ScheduleController

SCHEDULE_TOOLSET_ID = "a13n-harness-ui-schedules"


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


def _error(exc: HarnessUiError | ValidationError) -> dict[str, object]:
    return {"error_code": exc.code if isinstance(exc, HarnessUiError) else "schedule_invalid", "message": str(exc)}


class ScheduleCapability(AbstractCapability[AgentContext]):
    id = SCHEDULE_TOOLSET_ID

    def __init__(self, controller: ScheduleController, actor: ScheduleActor) -> None:
        self._controller = controller
        self._actor = actor
        self._toolset: FunctionToolset[AgentContext] = FunctionToolset(
            tools=[self.list_schedules, self.create_schedule, self.update_schedule, self.delete_schedule],
            id=SCHEDULE_TOOLSET_ID,
        )

    def get_toolset(self) -> FunctionToolset[AgentContext]:
        return self._toolset

    async def list_schedules(self) -> dict[str, object]:
        """List this chat's Schedules. A scheduled Run sees only the Schedule that triggered it."""
        try:
            items = await self._controller.list_for_agent(self._actor)
            return {"items": [item.model_dump(mode="json") for item in items]}
        except HarnessUiError as exc:
            return _error(exc)

    async def create_schedule(
        self,
        name: Name,
        prompt: Prompt,
        rule: CronRule | IntervalRule | RelativeOnce,
        target: Literal["self", "new"] = "self",
        project_id: str | None = "current",
        agent_id: str | None = None,
        model_id: str | None = None,
        max_runs: MaxRuns | None = None,
        expires_at: AwareDatetime | None = None,
        max_lateness_seconds: Lateness = 300,
    ) -> dict[str, object]:
        """Schedule a prompt in this chat (self) or in a new private scheduled chat per run (new).

        Use five numeric fields for cron. Intervals require max_runs or expires_at. One-time rules
        take run_at with a timezone offset or in_minutes. New chats can select a Project, Agent,
        and Native Model; project_id='current' uses this chat's Project. Scheduled Runs cannot create Schedules.
        """
        try:
            if self._actor.origin is not None:
                raise ScheduleError(
                    "Scheduled Runs cannot create Schedules.", code="schedule_mutation_disallowed_in_scheduled_run"
                )
            if target == "self" and (project_id != "current" or agent_id is not None or model_id is not None):
                raise ScheduleError("Project, Agent, and Model apply to new chats.", code="schedule_target_ineligible")
            value = await self._controller.create(
                ScheduleCreate(
                    name=name,
                    prompt=prompt,
                    rule=_rule(rule),
                    max_runs=max_runs,
                    expires_at=expires_at,
                    max_lateness_seconds=max_lateness_seconds,
                    target=ExistingThread(thread_id=self._actor.thread_id)
                    if target == "self"
                    else NewThread(project_id=project_id, agent_id=agent_id, model_id=model_id),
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
    ) -> dict[str, object]:
        """Edit or pause a Schedule using its version from list_schedules.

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

    async def delete_schedule(self, schedule_id: str) -> dict[str, object]:
        """Disable and delete a Schedule. A scheduled Run can delete its own Schedule after it settles."""
        try:
            await self._controller.delete(schedule_id, actor=self._actor)
            return {"schedule_id": schedule_id, "deletion_requested": True}
        except HarnessUiError as exc:
            return _error(exc)
