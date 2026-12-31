"""Application authority and owner-local automation for Schedules."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from contextlib import AsyncExitStack
from dataclasses import dataclass
from datetime import UTC, datetime
from time import monotonic
from typing import TYPE_CHECKING

from a13n_logging import get_logger
from anyio import CancelScope, Lock, sleep, to_thread
from pydantic import ValidationError

from a13n_harness_ui.bot_models import BOT_THREAD_ID
from a13n_harness_ui.errors import HarnessUiError, ThreadError
from a13n_harness_ui.storage.contracts import AcpAgentSource, ResolvedThreadConfiguration
from a13n_harness_ui.thread_service import RootThreadDefaults, resolve_thread_configuration

from .calendar import CalendarError
from .models import (
    ExistingThread,
    NewThread,
    OccurrencePage,
    OccurrenceView,
    Outcome,
    PreviewView,
    ScheduleCreate,
    ScheduleError,
    ScheduleOrigin,
    SchedulePage,
    ScheduleStatus,
    ScheduleUpdate,
    ScheduleView,
)
from .rules import CronRule, IntervalRule, OnceRule, Rule, normalize_rule, preview

if TYPE_CHECKING:
    from a13n_harness.context import AgentContext
    from pydantic_ai.capabilities import AbstractCapability

    from a13n_harness_ui.bot import BotController
    from a13n_harness_ui.composition import CompositionAcceptanceService, ResolvedRunComposition
    from a13n_harness_ui.configuration.models import LoadedHarnessUiConfiguration
    from a13n_harness_ui.live import HarnessUiSummaryHub
    from a13n_harness_ui.root_execution import RootRunAdmission
    from a13n_harness_ui.root_run import RootRunCoordinator
    from a13n_harness_ui.storage.contracts import Thread
    from a13n_harness_ui.storage.runtime import LocalStore
    from a13n_harness_ui.surfaces import TranscriptPage
    from a13n_harness_ui.thread_projection import ThreadProjectionService
    from a13n_harness_ui.thread_service import ThreadService

_OVERLAP = {
    "schedule_busy",
    "thread_run_active",
    "thread_deferred_pending",
    "thread_interaction_expired",
    "goal_mode_conflict",
    "bot_input_full",
}
_BOT_PAUSE = {"bot_disabled", "bot_model_missing", "bot_paused"}


@dataclass(frozen=True, slots=True)
class ScheduleActor:
    thread_id: str
    project_id: str | None
    origin: ScheduleOrigin | None = None


@dataclass(frozen=True, slots=True)
class ScheduleRunDetail:
    occurrence: OccurrenceView
    thread_id: str | None
    transcript: TranscriptPage | None = None
    transcript_unavailable_reason: str | None = None


def resolve_new_target(
    source: LoadedHarnessUiConfiguration,
    target: NewThread,
    *,
    actor: ScheduleActor | None = None,
    agent_created: bool = False,
) -> tuple[NewThread, ResolvedThreadConfiguration]:
    """Resolve independent root selections using the current accepted generation."""
    policy = source.document.agent_creation
    project_id = (
        (actor.project_id if actor else source.document.defaults.project)
        if target.project_id == "current"
        else target.project_id
    )
    agent_id = target.agent_id or (policy.default_agent if agent_created else None)
    initial = resolve_thread_configuration(source, RootThreadDefaults(project_id=project_id, agent_id=agent_id))
    agent_id = initial.agent_source.id
    if agent_created and not policy.allows_agent(agent_id):
        raise ScheduleError("Select an Agent allowed in Settings > Agents.", code="creation_agent_not_allowed")
    if isinstance(initial.agent_source, AcpAgentSource):
        if target.model_id is not None:
            raise ScheduleError("An ACP Agent selects its Model itself.", code="thread_model_invalid")
        return NewThread(project_id=project_id, agent_id=agent_id), initial
    model_id = target.model_id or (policy.default_model if agent_created else None) or source.agents[agent_id].model
    if model_id is None or model_id not in source.models:
        raise ScheduleError("Select an available Model.", code="thread_model_missing")
    if agent_created:
        policy.select_model(model_id)
    configuration = resolve_thread_configuration(
        source,
        RootThreadDefaults(
            project_id=project_id,
            agent_id=agent_id,
            default_model_id=model_id,
        ),
    )
    return NewThread(project_id=project_id, agent_id=agent_id, model_id=model_id), configuration


class ScheduleController:
    def __init__(
        self,
        *,
        store: LocalStore,
        configurations: CompositionAcceptanceService,
        threads: ThreadService,
        projections: ThreadProjectionService,
        runs: RootRunCoordinator,
        summaries: HarnessUiSummaryHub,
        bot: BotController,
        delete_thread: Callable[[str, int], Awaitable[None]],
        owned: bool,
    ) -> None:
        self.repository = store.schedules
        self._store = store
        self._configurations = configurations
        self._threads = threads
        self._projections = projections
        self._runs = runs
        self._summaries = summaries
        self._bot = bot
        self._delete_thread = delete_thread
        self._owned = owned
        self._dispatching = set[str]()
        self._cleanup = set[str]()
        self._cleanup_lock = Lock()

    def changed(self, schedule_id: str | None = None, occurrence_id: str | None = None) -> None:
        self._summaries.publish_nowait(kind="schedule", schedule_id=schedule_id, occurrence_id=occurrence_id)

    def queue_cleanup(self, schedule_id: str) -> None:
        self._cleanup.add(schedule_id)

    def capabilities(
        self, admission: RootRunAdmission, interactive: bool
    ) -> tuple[AbstractCapability[AgentContext], ...]:
        if (not interactive and admission.schedule_origin is None) or admission.thread.parent_thread_id is not None:
            return ()
        return self.root_capabilities(admission.published.value, admission.thread, admission.schedule_origin)

    def root_capabilities(
        self, composition: ResolvedRunComposition, thread: Thread, origin: ScheduleOrigin | None = None
    ) -> tuple[AbstractCapability[AgentContext], ...]:
        from .capability import ScheduleCapability

        if (
            composition.app_ingress in {"guest_prompt", "app"}
            or (thread.schedule_id is not None and origin is None)
            or composition.coordinator_thread_id is not None
            or composition.root.source_kind in {"app", "live", "memory"}
        ):
            return ()
        return (ScheduleCapability(self, ScheduleActor(composition.thread_id, composition.project_id, origin)),)

    async def _eligible_actor(self, actor: ScheduleActor) -> None:
        thread = await self._threads.get(actor.thread_id)
        if (
            thread.parent_thread_id is not None
            or thread.archived
            or thread.app_id is not None
            or (thread.schedule_id is not None and actor.origin is None)
            or thread.configuration.agent_source.kind in {"app", "live", "memory"}
            or await self._store.threads.worker_owners((actor.thread_id,))
        ):
            raise ScheduleError("Schedule tools require an eligible root chat.", code="schedule_target_ineligible")
        if actor.origin is not None and not await self.repository.matches_thread(
            actor.origin, thread_id=actor.thread_id
        ):
            raise ScheduleError(
                "The Run does not own this occurrence.", code="schedule_mutation_disallowed_in_scheduled_run"
            )

    @staticmethod
    def _authorize(actor: ScheduleActor | None, schedule_id: str | None, action: str) -> None:
        if (
            actor is not None
            and actor.origin is not None
            and (schedule_id != actor.origin.schedule_id or action not in {"pause", "delete"})
        ):
            raise ScheduleError(
                "Scheduled Runs can only list, pause, or delete their own Schedule.",
                code="schedule_mutation_disallowed_in_scheduled_run",
            )

    async def _source(self) -> LoadedHarnessUiConfiguration:
        source = await self._configurations.current()
        if source is None:
            raise ScheduleError("Set up a configuration before creating a Schedule.", code="configuration_missing")
        return source

    async def preview(self, rule: Rule) -> PreviewView:
        try:
            normalized, times = await to_thread.run_sync(lambda: preview(rule, now=datetime.now(UTC)))
        except CalendarError as exc:
            raise ScheduleError(str(exc), code=exc.code, details={"field": exc.field}) from exc
        return PreviewView(
            rule=normalized,
            timezone=normalized.timezone or "UTC" if isinstance(normalized, CronRule) else "UTC",
            fire_times=times,
        )

    async def _normalize(
        self,
        command: ScheduleCreate,
        *,
        actor: ScheduleActor | None,
        agent_created: bool,
        current: ScheduleView | None = None,
        pause_only: bool = False,
    ) -> ScheduleCreate:
        try:
            rule = normalize_rule(command.rule)
            if current is None or rule != current.rule:
                await self.preview(rule)
        except CalendarError as exc:
            raise ScheduleError(str(exc), code=exc.code, details={"field": exc.field}) from exc
        if (
            isinstance(rule, IntervalRule)
            and actor is not None
            and not pause_only
            and command.max_runs is None
            and command.expires_at is None
        ):
            raise ScheduleError(
                "Specify max_runs or expires_at for an interval Schedule.", code="schedule_interval_bound_required"
            )
        if isinstance(rule, OnceRule) and (command.max_runs is not None or command.expires_at is not None):
            raise ScheduleError(
                "One-time Schedules have one automatic slot. Remove the recurring bounds.", code="schedule_once_bounds"
            )
        target = command.target
        if isinstance(target, ExistingThread):
            if target.thread_id == BOT_THREAD_ID:
                await self._threads.bot_thread()
        elif (
            current is None
            or target != current.target
            or (current.status != "enabled" and command.status == "enabled")
            or (actor is not None and not pause_only)
        ):
            target, _ = resolve_new_target(await self._source(), target, actor=actor, agent_created=agent_created)
        return command.model_copy(update={"target": target, "rule": rule})

    async def list_for_agent(
        self,
        actor: ScheduleActor,
        *,
        status: ScheduleStatus | None = None,
        thread_id: str | None = None,
        project_id: str | None = None,
        cursor: str | None = None,
        limit: int = 20,
    ) -> SchedulePage:
        await self._eligible_actor(actor)
        if actor.origin is not None:
            if any(value is not None for value in (status, thread_id, project_id, cursor)):
                raise ScheduleError(
                    "Scheduled Runs list their own Schedule without filters or a cursor.",
                    code="schedule_mutation_disallowed_in_scheduled_run",
                )
            value = await self.repository.get(actor.origin.schedule_id)
            return SchedulePage(items=(value,))
        return await self.repository.list(
            status=status, thread_id=thread_id, project_id=project_id, cursor=cursor, limit=limit
        )

    async def inspect_for_agent(
        self,
        actor: ScheduleActor,
        schedule_id: str,
        *,
        occurrence_id: str | None,
        cursor: str | None,
        limit: int,
    ) -> OccurrencePage | ScheduleRunDetail:
        self._authorize(actor, schedule_id, "inspect")
        await self._eligible_actor(actor)
        if occurrence_id is None:
            if cursor is not None and len(cursor) > 180:
                raise ScheduleError("Invalid page cursor.", code="schedule_invalid_cursor")
            return await self.repository.history(schedule_id, cursor=cursor, limit=limit)

        schedule = await self.repository.get(schedule_id)
        occurrence = await self.repository.occurrence(schedule_id, occurrence_id)
        thread_id = occurrence.thread_id
        if thread_id is None:
            reason = (
                "skipped"
                if occurrence.status == "skipped"
                else "thread_unavailable"
                if occurrence.started_at is not None
                else "not_started"
            )
            return ScheduleRunDetail(occurrence, None, transcript_unavailable_reason=reason)
        if isinstance(schedule.target, ExistingThread):
            return ScheduleRunDetail(occurrence, thread_id, transcript_unavailable_reason="existing_thread")
        thread = await self._store.threads.get(thread_id)
        if thread is not None and thread.schedule_id == schedule_id and thread.schedule_occurrence_id == occurrence_id:
            try:
                transcript = await self._projections.transcript(thread_id=thread_id, cursor=cursor, limit=limit)
            except ThreadError as exc:
                if exc.code != "thread_missing":
                    raise
            else:
                return ScheduleRunDetail(occurrence, thread_id, transcript=transcript)
        return ScheduleRunDetail(occurrence, thread_id, transcript_unavailable_reason="thread_unavailable")

    async def create(self, command: ScheduleCreate, *, actor: ScheduleActor | None = None) -> ScheduleView:
        self._authorize(actor, None, "create")
        if actor is not None:
            await self._eligible_actor(actor)
        command = await self._normalize(command, actor=actor, agent_created=actor is not None)
        result = await self.repository.save(
            command,
            now=datetime.now(UTC),
            created_via="webui" if actor is None else "agent",
            created_by_thread_id=actor.thread_id if actor else None,
        )
        self.changed(result.schedule_id)
        return result

    async def update(
        self, schedule_id: str, command: ScheduleUpdate, *, actor: ScheduleActor | None = None
    ) -> ScheduleView:
        changes = command.model_dump(exclude={"expected_version"}, exclude_unset=True)
        pause_only = changes == {"status": "paused"}
        self._authorize(actor, schedule_id, "pause" if pause_only else "update")
        if actor is not None:
            await self._eligible_actor(actor)
        current = await self.repository.get(schedule_id)
        if actor is not None and actor.origin is not None and pause_only and current.status == "completed":
            return current
        if command.target is not None and command.target.mode != current.target.mode:
            raise ScheduleError("A Schedule cannot change target mode.", code="schedule_target_mode_immutable")
        if command.target is not None:
            changes["target"] = command.target
        if command.rule is not None:
            changes["rule"] = command.rule
        try:
            merged = ScheduleCreate.model_validate(
                {
                    **current.model_dump(
                        include={"name", "prompt", "target", "rule", "max_runs", "expires_at", "max_lateness_seconds"}
                    ),
                    "status": "paused" if current.status == "paused" else "enabled",
                    **changes,
                }
            )
        except ValidationError as exc:
            raise ScheduleError("Invalid Schedule fields.", code="schedule_invalid") from exc
        normalized = await self._normalize(
            merged,
            actor=actor,
            agent_created=current.created_via == "agent" or (actor is not None and not pause_only),
            current=current,
            pause_only=pause_only,
        )
        result = await self.repository.save(
            normalized, now=datetime.now(UTC), schedule_id=schedule_id, expected_version=command.expected_version
        )
        self.changed(result.schedule_id)
        return result

    async def delete(
        self,
        schedule_id: str,
        *,
        expected_version: int | None = None,
        stop_active: bool = False,
        actor: ScheduleActor | None = None,
    ) -> None:
        if actor is not None and stop_active:
            raise ScheduleError("Only the owner can stop active work on deletion.", code="schedule_stop_not_allowed")
        self._authorize(actor, schedule_id, "delete")
        if actor is not None:
            await self._eligible_actor(actor)
        unfinished = await self.repository.request_delete(
            schedule_id,
            now=datetime.now(UTC),
            expected_version=expected_version,
            stop_active=stop_active,
            self_delete=actor is not None and actor.origin is not None,
        )
        self.queue_cleanup(schedule_id)
        self.changed(schedule_id)
        if unfinished is not None and stop_active and self._owned:
            await self._stop(await self.repository.occurrence(schedule_id, unfinished))
        if unfinished is None or stop_active:
            await self._clean(schedule_id)

    async def _stop(self, occurrence: OccurrenceView) -> None:
        if occurrence.status == "dispatching" and occurrence.schedule_id in self._dispatching:
            return
        thread_id = occurrence.thread_id
        if thread_id is not None:
            active = await self._runs.active(thread_id)
            if (
                active is not None
                and active.receipt.receipt_id == occurrence.receipt_id
                and active.schedule_origin == occurrence.origin
            ):
                await self._runs.cancel(active.receipt.receipt_id)
                return
        if occurrence.status == "running":
            # Reconcile the terminal receipt before deciding whether a continuation needs closing.
            return
        try:
            async with AsyncExitStack() as stack:
                if occurrence.status == "suspended" and thread_id is not None:
                    await stack.enter_async_context(self._runs.require_inactive(thread_id, clear_interaction=False))
                if not await stack.enter_async_context(self.repository.execution_lock(occurrence.schedule_id)):
                    return
                if occurrence.status == "suspended" and thread_id is not None:
                    await self._threads.cancel_schedule_decision(occurrence)
                    if occurrence.continuation_digest is not None:
                        self._runs.discard_interaction(thread_id, occurrence.continuation_digest)
                    self._summaries.publish_nowait(kind="thread", thread_id=thread_id)
                settled = await self.repository.settle(
                    occurrence.origin,
                    receipt_id=occurrence.receipt_id,
                    outcome="cancelled",
                    now=datetime.now(UTC),
                    expected_status=occurrence.status,
                )
        except HarnessUiError as exc:
            if exc.code not in {"thread_run_active", "thread_continuation_conflict"}:
                raise
            return
        if settled is not None:
            self.queue_cleanup(occurrence.schedule_id)
            self.changed(occurrence.schedule_id, occurrence.occurrence_id)

    async def run_now(self, schedule_id: str) -> OccurrenceView:
        if not self._owned:
            raise ScheduleError("This App does not own schedule execution.", code="schedule_unavailable")
        if schedule_id in self._dispatching:
            raise ScheduleError("This Schedule cannot start another Run.", code="schedule_busy")
        self._dispatching.add(schedule_id)
        try:
            schedule, occurrence = await self.repository.claim_manual(schedule_id, datetime.now(UTC))
            self.changed(schedule_id, occurrence.occurrence_id)
            await self._dispatch(schedule, occurrence)
            return await self.repository.occurrence(schedule_id, occurrence.occurrence_id)
        finally:
            self._dispatching.discard(schedule_id)

    async def _dispatch(self, schedule: ScheduleView, occurrence: OccurrenceView) -> None:
        error: HarnessUiError | None = None
        phase = "target"
        try:
            if isinstance(schedule.target, ExistingThread):
                thread_id = schedule.target.thread_id
                await self.repository.validate_thread(thread_id)
                phase = "submit"
                if thread_id == BOT_THREAD_ID:
                    with CancelScope(shield=True):
                        await self._bot.deliver_schedule(occurrence.origin, schedule.prompt)
                        self.queue_cleanup(schedule.schedule_id)
                        self.changed(schedule.schedule_id, occurrence.occurrence_id)
                    return
            else:
                _, configuration = resolve_new_target(
                    await self._source(), schedule.target, agent_created=schedule.created_via == "agent"
                )
                phase = "create"
                generated = await self._threads.create_scheduled(
                    configuration=configuration,
                    title=occurrence.name_snapshot,
                    schedule_id=schedule.schedule_id,
                    occurrence_id=occurrence.occurrence_id,
                )
                thread_id = generated.thread_id
                phase = "submit"
            await self._runs.submit_prompt(
                thread_id=thread_id,
                prompt=schedule.prompt,
                touch=False,
                human_input=False,
                task_input=False,
                reject_deferred=True,
                reject_waiting_goal=True,
                schedule_origin=occurrence.origin,
            )
            return
        except HarnessUiError as exc:
            error = exc
        except Exception:
            get_logger(__name__).exception("Schedule dispatch failed for %s", occurrence.occurrence_id)
            error = ScheduleError("Could not submit the scheduled Run.", code="schedule_dispatch_failed")
        assert error is not None
        current = await self.repository.get(schedule.schedule_id)
        if current.delete_requested_at is not None and current.reason == "delete_stop_requested":
            await self.repository.settle(occurrence.origin, receipt_id=None, outcome="cancelled", now=datetime.now(UTC))
            self.queue_cleanup(schedule.schedule_id)
            self.changed(schedule.schedule_id, occurrence.occurrence_id)
            return
        overlap = error.code in _OVERLAP
        if (
            overlap
            and occurrence.trigger == "manual"
            and isinstance(schedule.target, ExistingThread)
            and schedule.target.thread_id != BOT_THREAD_ID
        ):
            # Ordinary chats reject manual dispatch without an Occurrence; Bot records a rejected delivery.
            await self.repository.discard_manual_overlap(occurrence.occurrence_id)
            self.changed(schedule.schedule_id, occurrence.occurrence_id)
            raise ScheduleError("This chat or Schedule already has unfinished work.", code="schedule_busy")
        target_invalid = phase == "target" or error.code in {
            "thread_archived",
            "thread_missing",
            "schedule_target_ineligible",
        }
        reason = (
            "overlap"
            if overlap
            else "target_invalid"
            if target_invalid
            else error.code
            if error.code in _BOT_PAUSE
            else "submit_failed"
        )
        await self.repository.settle(
            occurrence.origin,
            receipt_id=None,
            outcome="skipped" if overlap else "failed",
            now=datetime.now(UTC),
            reason=reason,
            error_code=None if overlap else error.code,
            error_message=None if overlap else str(error)[:4096],
            pause=target_invalid or error.code in _BOT_PAUSE,
        )
        self.queue_cleanup(schedule.schedule_id)
        self.changed(schedule.schedule_id, occurrence.occurrence_id)

    async def _recover(self) -> None:
        for occurrence in await self.repository.running_or_dispatching():
            if occurrence.schedule_id in self._dispatching:
                continue
            thread_id = occurrence.thread_id or await self.repository.generated_thread(occurrence.occurrence_id)
            try:
                async with AsyncExitStack() as stack:
                    if thread_id is not None:
                        await stack.enter_async_context(self._runs.configuration_fence(thread_id))
                        active = await self._runs.active(thread_id)
                        if active is not None and active.schedule_origin == occurrence.origin:
                            continue
                    if await stack.enter_async_context(self.repository.execution_lock(occurrence.schedule_id)):
                        await self._recover_occurrence(occurrence, thread_id)
            except HarnessUiError as exc:
                if exc.code != "thread_run_active":
                    raise

    async def _recover_occurrence(self, occurrence: OccurrenceView, thread_id: str | None) -> None:
        thread = await self._store.threads.get(thread_id) if thread_id is not None else None
        head = thread.last_execution if thread is not None else None
        previous = (
            head
            if head and head.execution_id == occurrence.receipt_id and head.schedule_origin == occurrence.origin
            else None
        )
        if previous is None and thread_id is not None and occurrence.receipt_id is not None:
            retained = await self._store.threads.retained_schedule_execution(thread_id, occurrence.receipt_id)
            if retained is not None and retained.schedule_origin == occurrence.origin:
                previous = retained
        outcome: Outcome = "failed"
        reason = "interrupted"
        digest = None
        if previous is not None:
            if previous == head and thread is not None and thread.continuation is not None:
                reference = thread.continuation
                if previous.status == "suspended":
                    digest = reference.logical_digest
                elif previous.status in {"preparing", "running"}:
                    # The decision checkpoint can be selected before the terminal receipt is durable.
                    selected = await self._store.read_continuation(thread.thread_id, reference)
                    if selected.schedule_receipt_id == occurrence.receipt_id and selected.deferred_requests is not None:
                        digest = reference.logical_digest
            if digest is not None:
                outcome = "suspended"
                reason = "decision_pending"
            elif previous.status == "completed":
                outcome = "quiet" if previous.schedule_quiet else "succeeded"
                reason = "recovered"
            elif previous.status == "cancelled":
                outcome = "cancelled"
                reason = "recovered"
        settled = await self.repository.settle(
            occurrence.origin,
            receipt_id=occurrence.receipt_id,
            outcome=outcome,
            expected_status=occurrence.status,
            now=previous.completed_at if previous and previous.completed_at else datetime.now(UTC),
            reason=reason,
            digest=digest,
            run_id=previous.run_id if previous else None,
            error_code=previous.error_code if previous else None,
            error_message=previous.error_message if previous else None,
        )
        if settled is not None:
            if outcome != "suspended":
                self.queue_cleanup(occurrence.schedule_id)
            self.changed(occurrence.schedule_id, occurrence.occurrence_id)

    async def _clean(self, schedule_id: str, *, limit: int | None = None) -> None:
        async with self._cleanup_lock:
            if limit is None:
                source = await self._configurations.current()
                limit = source.document.webui.schedules.retention_limit if source is not None else 20
            for thread_id, _ in await self.repository.cleanup_candidates(schedule_id, limit=limit):
                thread = await self._store.threads.get(thread_id)
                if thread is None or await self.repository.has_pending_question(thread_id):
                    continue
                try:
                    await self._delete_thread(thread_id, thread.metadata_version)
                except HarnessUiError:
                    # Recheck eligible leftovers in later passes; the deletion path owns fences.
                    continue
            if await self.repository.finish_cleanup(schedule_id, limit=limit):
                self.changed(schedule_id)

    async def sweep(self, now: datetime) -> None:
        if not self._owned:
            return
        for occurrence in await self.repository.stopping():
            await self._stop(occurrence)
        await self._recover()
        for schedule_id in await self.repository.expire(now):
            self.changed(schedule_id)
        for schedule in await self.repository.due(now):
            schedule_id = schedule.schedule_id
            if schedule_id in self._dispatching:
                continue
            self._dispatching.add(schedule_id)
            try:
                occurrence = await self.repository.claim_timer(schedule, now)
                if occurrence is None:
                    continue
                self.changed(schedule_id, occurrence.occurrence_id)
                if occurrence.status == "dispatching":
                    await self._dispatch(schedule, occurrence)
                else:
                    self.queue_cleanup(schedule_id)
            finally:
                self._dispatching.discard(schedule_id)

    async def run(self) -> None:
        if not self._owned:
            return
        started = False
        retention = None
        clean_at = 0.0
        while True:
            try:
                if not started:
                    await self._store.bot_inbox.discard_schedule()
                    started = True
                await self.sweep(datetime.now(UTC))
                source = await self._configurations.current()
                limit = source.document.webui.schedules.retention_limit if source is not None else 20
                if retention != limit or monotonic() >= clean_at:
                    self._cleanup.update(await self.repository.cleanup_ids())
                    retention, clean_at = limit, monotonic() + 30
                for schedule_id in tuple(self._cleanup):
                    self._cleanup.discard(schedule_id)
                    await self._clean(schedule_id, limit=limit)
            except Exception:
                get_logger(__name__).exception("Schedule sweep failed")
            await sleep(1)
