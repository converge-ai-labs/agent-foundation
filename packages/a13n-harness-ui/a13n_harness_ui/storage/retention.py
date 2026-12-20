"""Plan Thread retention in batches and recheck each mutation at the SQLite writer boundary."""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from itertools import batched
from typing import Literal

from pydantic import ValidationError
from sqlalchemy import and_, func, or_, select, union_all, update
from sqlalchemy.orm import Session

from a13n_harness_ui.configuration.models import ThreadRetentionConfiguration
from a13n_harness_ui.errors import StoreConflictError
from a13n_harness_ui.restart_models import RestartBatch

from .contracts import ThreadExecution
from .database import DatabaseSessions, short_session, write_transaction
from .models import (
    ChildExecutionRecord,
    CoordinatorRecord,
    CoordinatorWorkerRecord,
    CurrentConfigurationRecord,
    DeletedThreadRecord,
    InboxItemRecord,
    PlannedRestartRecord,
    ScheduleRecord,
    ShareGrantRecord,
    ThreadConfigurationRecord,
    ThreadRecord,
    ToolExecutionHeadRecord,
    WebuiDraftRecord,
)
from .repositories import _family_members, _read_model

_MAX_DATETIME = datetime.max.replace(tzinfo=UTC)
_MIN_DATETIME = datetime.min.replace(tzinfo=UTC)
_RESERVED_SOURCES = ("bot", "live", "computer", "app", "memory")


def _after(at: datetime, days: int) -> datetime:
    return _MAX_DATETIME if days > (_MAX_DATETIME - at).days else at + timedelta(days=days)


def _cutoff(now: datetime, days: int | Literal["never"]) -> datetime | None:
    return None if days == "never" or days > (now - _MIN_DATETIME).days else now - timedelta(days=days)


@dataclass(frozen=True, slots=True)
class RetentionPlan:
    root_id: str
    coordinator_id: str | None
    workers: tuple[str, ...]
    versions: tuple[tuple[str, int], ...]
    action: Literal["archive", "delete"]
    due_at: datetime

    @property
    def guards(self) -> tuple[str, ...]:
        return tuple(sorted({self.root_id, self.coordinator_id or self.root_id, *self.workers}))


@dataclass(frozen=True, slots=True)
class RetentionSweep:
    generation: str
    policy: ThreadRetentionConfiguration
    now: datetime
    restart_payload: str | None
    restarting_roots: frozenset[str]
    restoring_threads: frozenset[str]

    def require_plan(
        self, session: Session, plan: RetentionPlan, *, busy: frozenset[str], active_children: frozenset[str]
    ) -> None:
        head = session.get(CurrentConfigurationRecord, 1)
        restart = session.get(PlannedRestartRecord, 1)
        if (
            head is None
            or head.generation_digest != self.generation
            or (restart.payload if restart is not None else None) != self.restart_payload
            or plan.due_at > self.now
            or self.plans(session, (plan.root_id,), busy=busy, active_children=active_children) != (plan,)
        ):
            raise StoreConflictError("Chat retention eligibility changed.", code="thread_retention_conflict")

    def plans(
        self,
        session: Session,
        candidates: tuple[str, ...],
        *,
        busy: frozenset[str],
        active_children: frozenset[str],
        include_owners: bool = False,
    ) -> tuple[RetentionPlan, ...]:
        # Load the whole candidate page and its ownership edges once. The writer
        # reuses this planner for a single candidate with current SQLite state.
        workers: dict[str, list[str]] = {}
        owners: dict[str, str] = {}
        for chunk in batched(candidates, 400, strict=False):
            for owner, worker in session.execute(
                select(CoordinatorWorkerRecord.coordinator_thread_id, CoordinatorWorkerRecord.worker_thread_id)
                .where(
                    or_(
                        CoordinatorWorkerRecord.coordinator_thread_id.in_(chunk),
                        CoordinatorWorkerRecord.worker_thread_id.in_(chunk),
                    )
                )
                .order_by(CoordinatorWorkerRecord.worker_thread_id)
            ):
                if owner in chunk:
                    workers.setdefault(owner, []).append(worker)
                if worker in chunk:
                    owners[worker] = owner
        if include_owners:
            extra_owners = tuple(sorted(set(owners.values()).difference(candidates)))
            for chunk in batched(extra_owners, 400, strict=False):
                for owner, worker in session.execute(
                    select(CoordinatorWorkerRecord.coordinator_thread_id, CoordinatorWorkerRecord.worker_thread_id)
                    .where(CoordinatorWorkerRecord.coordinator_thread_id.in_(chunk))
                    .order_by(CoordinatorWorkerRecord.worker_thread_id)
                ):
                    workers.setdefault(owner, []).append(worker)
            candidates = (*extra_owners, *candidates)
        root_ids = tuple(
            dict.fromkeys((*candidates, *owners.values(), *(w for group in workers.values() for w in group)))
        )
        roots = {
            row.thread_id: row
            for chunk in batched(root_ids, 400, strict=False)
            for row in session.scalars(select(ThreadRecord).where(ThreadRecord.thread_id.in_(chunk)))
        }
        preliminary: list[RetentionPlan] = []
        protection: dict[str, bool] = {}
        for identity in candidates:
            root = roots.get(identity)
            if root is None or root.parent_thread_id is not None:
                continue
            owner = owners.get(identity)
            if owner is not None and (owner not in roots or roots[owner].archived):
                # Archived Coordinators and their workers share the latest grace deadline.
                continue
            worker_ids = tuple(sorted(set(workers.get(identity, ()))))
            if any(worker not in roots for worker in worker_ids):
                continue
            family = (root, *(roots[worker] for worker in worker_ids))
            transition = self._transition(family)
            if transition is None:
                continue
            for item in family:
                if item.thread_id not in protection:
                    protection[item.thread_id] = _root_protected(item)
            if any(protection[item.thread_id] for item in family):
                continue
            action, due_at = transition
            plan = RetentionPlan(
                identity,
                owner,
                worker_ids,
                tuple((item.thread_id, item.metadata_version) for item in family),
                action,
                due_at,
            )
            if not (busy | self.restarting_roots).intersection(plan.guards):
                preliminary.append(plan)
        if not preliminary:
            return ()

        checked_roots = tuple(dict.fromkeys(identity for plan in preliminary for identity in plan.guards))
        missing_or_reserved = set(checked_roots)
        for chunk in batched(checked_roots, 400, strict=False):
            missing_or_reserved.difference_update(
                session.scalars(
                    select(ThreadConfigurationRecord.thread_id).where(
                        ThreadConfigurationRecord.thread_id.in_(chunk),
                        ThreadConfigurationRecord.agent_source_kind.not_in(_RESERVED_SOURCES),
                    )
                )
            )
        ancestry = _family_members(session, checked_roots)
        operational, protected = _related_protections(
            session, tuple(ancestry), now=self.now, active_children=active_children
        )
        busy_roots = {ancestry[identity] for identity in busy | operational if identity in ancestry}
        busy_roots.update(ancestry[identity] for identity in self.restoring_threads if identity in ancestry)
        busy_roots.update(identity for identity in checked_roots if _has_unsettled_execution(roots[identity]))
        protected_roots = {ancestry[identity] for identity in protected if identity in ancestry} | missing_or_reserved
        return tuple(
            plan
            for plan in preliminary
            if not busy_roots.intersection(plan.guards)
            and not protected_roots.intersection((plan.root_id, *plan.workers))
        )

    def _transition(self, family: tuple[ThreadRecord, ...]) -> tuple[Literal["archive", "delete"], datetime] | None:
        if all(item.archived for item in family):
            days = self.policy.delete_after_archive_days
            if days == "never" or any(item.archived_at is None for item in family):
                return None
            return "delete", max(
                max(_after(item.archived_at, days), item.archive_grace_until or item.archived_at)
                for item in family
                if item.archived_at is not None
            )
        days = self.policy.archive_after_days
        if days == "never":
            return None
        due_at = _after(
            max(
                max(
                    item.created_at,
                    item.activity_at or item.created_at,
                    item.touched_at or item.created_at,
                    item.restored_at or item.created_at,
                )
                for item in family
            ),
            days,
        )
        return ("archive", due_at) if due_at <= self.now else None


def _has_unsettled_execution(root: ThreadRecord) -> bool:
    # This is a conservative retention guard, not proof of cross-process liveness.
    if root.last_execution_json is None:
        return False
    try:
        return ThreadExecution.model_validate_json(root.last_execution_json).status in {"preparing", "running"}
    except ValidationError:
        return True


def _root_protected(root: ThreadRecord) -> bool:
    if (
        root.memory_scope is not None
        or root.app_id is not None
        or root.schedule_id is not None
        or root.pinned_at is not None
        or root.starred
    ):
        return True
    try:
        model = _read_model(root)
    except ValidationError:
        return True
    return model is None or model.deferred_requests is not None or (model.goal is not None and model.goal.active)


def _related_protections(
    session: Session, ids: tuple[str, ...], *, now: datetime, active_children: frozenset[str]
) -> tuple[set[str], set[str]]:
    operational: set[str] = set()
    protected: set[str] = set()
    for chunk in batched(ids, 200, strict=False):
        operational.update(
            session.scalars(
                union_all(
                    select(ChildExecutionRecord.parent_thread_id)
                    .where(ChildExecutionRecord.parent_thread_id.in_(chunk), ChildExecutionRecord.status == "running")
                    .distinct(),
                    select(ToolExecutionHeadRecord.thread_id)
                    .where(
                        ToolExecutionHeadRecord.thread_id.in_(chunk),
                        or_(
                            ToolExecutionHeadRecord.terminal.is_(False),
                            ToolExecutionHeadRecord.delivery_acknowledged.is_(False),
                            ToolExecutionHeadRecord.completion_state.in_(("pending", "uncertain")),
                        ),
                    )
                    .distinct(),
                )
            )
        )
        protected.update(
            session.scalars(
                union_all(
                    select(WebuiDraftRecord.thread_id).where(
                        WebuiDraftRecord.thread_id.in_(chunk), WebuiDraftRecord.unsent_since.is_not(None)
                    ),
                    select(ScheduleRecord.target_thread_id).where(
                        ScheduleRecord.target_thread_id.in_(chunk), ScheduleRecord.status.in_(("enabled", "paused"))
                    ),
                    select(InboxItemRecord.thread_id).where(
                        InboxItemRecord.thread_id.in_(chunk),
                        InboxItemRecord.kind == "needs_human",
                        InboxItemRecord.done_at.is_(None),
                    ),
                    select(ShareGrantRecord.target_id).where(
                        ShareGrantRecord.target_id.in_(chunk),
                        ShareGrantRecord.scope == "thread",
                        ShareGrantRecord.revoked_at.is_(None),
                        or_(ShareGrantRecord.expires_at.is_(None), ShareGrantRecord.expires_at > now),
                    ),
                )
            )
        )
    for chunk in batched(active_children, 400, strict=False):
        operational.update(
            session.scalars(
                select(ChildExecutionRecord.parent_thread_id).where(ChildExecutionRecord.execution_id.in_(chunk))
            )
        )
    return operational, protected


class RetentionRepository:
    def __init__(self, sessions: DatabaseSessions) -> None:
        self._sessions = sessions

    async def sweep(self, generation: str, policy: ThreadRetentionConfiguration, now: datetime) -> RetentionSweep:
        async with short_session(self._sessions) as session:
            payload = await session.scalar(select(PlannedRestartRecord.payload))
        batch = RestartBatch.model_validate_json(payload) if payload is not None else None
        return RetentionSweep(
            generation,
            policy,
            now,
            payload,
            frozenset(item.root_thread_id for item in batch.items)
            if batch and batch.state != "consumed"
            else frozenset(),
            frozenset(item.thread_id for item in batch.results if item.state == "restoring") if batch else frozenset(),
        )

    async def candidates(self, sweep: RetentionSweep, *, after: str, limit: int = 100) -> tuple[tuple[str, str], ...]:
        """Group cheap SQL candidates by family, with the Coordinator first."""
        clocks = []
        row = ThreadRecord
        archive_cutoff = _cutoff(sweep.now, sweep.policy.archive_after_days)
        if archive_cutoff is not None:
            clocks.append(
                and_(
                    row.created_at <= archive_cutoff,
                    or_(row.activity_at.is_(None), row.activity_at <= archive_cutoff),
                    or_(row.touched_at.is_(None), row.touched_at <= archive_cutoff),
                    or_(row.restored_at.is_(None), row.restored_at <= archive_cutoff),
                    or_(
                        row.archived.is_(False),
                        select(CoordinatorRecord.thread_id)
                        .where(CoordinatorRecord.thread_id == row.thread_id)
                        .exists(),
                    ),
                )
            )
        delete_cutoff = _cutoff(sweep.now, sweep.policy.delete_after_archive_days)
        if delete_cutoff is not None:
            clocks.append(
                and_(
                    row.archived.is_(True),
                    row.archived_at <= delete_cutoff,
                    or_(row.archive_grace_until.is_(None), row.archive_grace_until <= sweep.now),
                )
            )
        if not clocks:
            return ()
        owner = CoordinatorWorkerRecord
        group = func.coalesce(owner.coordinator_thread_id, row.thread_id)
        candidates = (
            select(group.label("family"), row.thread_id.label("identity"))
            .outerjoin(owner, owner.worker_thread_id == row.thread_id)
            .join(ThreadConfigurationRecord, ThreadConfigurationRecord.thread_id == row.thread_id)
            .where(
                group > after,
                row.parent_thread_id.is_(None),
                row.memory_scope.is_(None),
                row.app_id.is_(None),
                row.schedule_id.is_(None),
                row.pinned_at.is_(None),
                row.starred.is_(False),
                row.read_model_json.is_not(None),
                ThreadConfigurationRecord.agent_source_kind.not_in(_RESERVED_SOURCES),
                or_(*clocks),
            )
            .cte("retention_candidates")
        )
        families = select(candidates.c.family).distinct().order_by(candidates.c.family).limit(limit)
        statement = (
            select(candidates.c.family, candidates.c.identity)
            .where(candidates.c.family.in_(families))
            .order_by(candidates.c.family, candidates.c.family != candidates.c.identity, candidates.c.identity)
        )
        async with short_session(self._sessions) as session:
            return tuple((family, identity) for family, identity in await session.execute(statement))

    async def plans(
        self,
        sweep: RetentionSweep,
        ids: Iterable[str],
        *,
        busy: frozenset[str] = frozenset(),
        active_children: frozenset[str] = frozenset(),
        include_owners: bool = False,
    ) -> tuple[RetentionPlan, ...]:
        async with short_session(self._sessions) as session:
            return await session.run_sync(
                lambda sync: sweep.plans(
                    sync, tuple(ids), busy=busy, active_children=active_children, include_owners=include_owners
                )
            )

    async def archive(
        self, sweep: RetentionSweep, plan: RetentionPlan, *, busy: frozenset[str], active_children: frozenset[str]
    ) -> tuple[str, ...]:
        def persist(session: Session) -> tuple[str, ...]:
            sweep.require_plan(session, plan, busy=busy, active_children=active_children)
            members = tuple(identity for identity, _ in plan.versions)
            archived: set[str] = set()
            for chunk in batched(members, 400, strict=False):
                archived.update(
                    session.scalars(
                        update(ThreadRecord)
                        .where(ThreadRecord.thread_id.in_(chunk), ThreadRecord.archived.is_(False))
                        .values(
                            archived=True,
                            archived_at=sweep.now,
                            archive_grace_until=None,
                            updated_at=sweep.now,
                            metadata_version=ThreadRecord.metadata_version + 1,
                        )
                        .returning(ThreadRecord.thread_id)
                    )
                )
            return tuple(identity for identity in members if identity in archived)

        return await write_transaction(self._sessions, persist)

    async def pending_file_cleanup(self, *, after: str, limit: int = 100) -> tuple[str, ...]:
        async with short_session(self._sessions) as session:
            return tuple(
                await session.scalars(
                    select(DeletedThreadRecord.thread_id)
                    .where(DeletedThreadRecord.thread_id > after, DeletedThreadRecord.files_removed_at.is_(None))
                    .order_by(DeletedThreadRecord.thread_id)
                    .limit(limit)
                )
            )

    async def finish_file_cleanup(self, ids: tuple[str, ...]) -> None:
        def persist(session: Session) -> None:
            session.execute(
                update(DeletedThreadRecord)
                .where(DeletedThreadRecord.thread_id.in_(ids), DeletedThreadRecord.files_removed_at.is_(None))
                .values(files_removed_at=datetime.now(UTC))
            )

        await write_transaction(self._sessions, persist)
